import base64
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from archive import Conversation
from attachments import Attachments, filename, restore
from codex_bridge import transcript
from private_link import listen


class AttachmentTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.files = Attachments(self.root, "selected")
        self.chat = Conversation("selected", "test", 0, [("user", "问"), ("assistant", "答")])

    def chunk(self, data, **kwargs):
        return dict({"id": "selected", "name": "../A [B].txt", "slot": 0, "offset": 0,
                     "data": base64.b64encode(data).decode(), "digest": sha256(data).hexdigest()}, **kwargs)

    def test_reference_survives_serialization_and_cleanup(self):
        self.files.receive(self.chunk(b"abc", digest=""))
        self.assertFalse(self.files.folder.exists())
        self.files.receive(self.chunk(b"d", offset=3, digest=sha256(b"abcd").hexdigest()))
        self.files.attach(self.chat, [{"index": 0, "slot": 0},
                                      {"index": 1, "slot": 1, "name": "lost", "error": "missing"}])
        saved, = self.chat.files
        self.assertEqual(saved.parent, self.files.folder / sha256(b"abcd").hexdigest()[:16])
        self.assertEqual(saved.name, "A_B_.txt")
        self.assertEqual(self.chat.file_errors, ("missing",))
        path = self.root / "fixture.jsonl"
        with transcript(path, self.chat, self.root):
            first, second = [json.loads(line)["message"]["content"]
                             for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertIn(saved.as_posix(), first)
            self.assertIn("附件未下载", second[0]["text"])
        self.assertFalse(path.exists())
        self.assertEqual(saved.read_bytes(), b"abcd")

    def test_reject_wrong_chat_offset_digest(self):
        for overrides in (dict(id="unselected"), dict(offset=1), dict(digest="bad")):
            with self.assertRaises(ValueError):
                self.files.receive(self.chunk(b"a", **overrides))
        self.assertFalse(self.files.folder.exists())

    def test_do_not_overwrite_user_changes(self):
        self.files.receive(self.chunk(b"one"))
        path = self.files.saved[0]
        path.write_bytes(b"user edit")
        with self.assertRaises(ValueError):
            self.files.receive(self.chunk(b"one", slot=1))
        self.assertEqual(path.read_bytes(), b"user edit")

    def test_names_and_signatures(self):
        self.assertTrue(filename("a.lnk", b"test").endswith(".bin"))
        self.assertEqual(filename(r"..\a.jpg", b"\x89PNG\r\n\x1a\n"), "a.png")
        self.assertEqual(filename("CON.txt", b"test"), "_CON.txt")
        self.assertEqual(filename("COM1.extra.txt", b"test"), "_COM1.extra.txt")

    def test_same_name_different_content_and_legacy_files(self):
        name = "测试报告.docx"
        self.files.folder.mkdir(parents=True)
        old = self.files.folder / (sha256(b"old").hexdigest()[:16] + "-" + name)
        old.write_bytes(b"old")
        for i, data in enumerate((b"old", b"new", b"new")):
            self.files.receive(self.chunk(data, slot=i, name=name))
        first, second, again = self.files.saved.values()
        self.assertEqual(first.name, name)
        self.assertEqual(second.name, name)
        self.assertNotEqual(first.parent, second.parent)
        self.assertEqual(again, second)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual(second.read_bytes(), b"new")

    def test_word_link_is_replaced_in_place_without_duplicate(self):
        self.chat.messages[1] = ("assistant", "请看[下载方案](sandbox:/mnt/data/方案%20A.docx)。")
        self.files.receive(self.chunk(b"document", name="方案 A.docx"))
        self.files.attach(self.chat, [{"index": 1, "slot": 0, "name": "方案 A.docx"}])
        self.assertEqual(self.chat.messages[1][1], f"请看[下载方案]({self.chat.files[0].as_posix()})。")

    def test_image_is_a_file_link_without_stray_exclamation(self):
        self.files.receive(self.chunk(b"\xff\xd8\xff", name="photo.jpg"))
        self.files.attach(self.chat, [{"index": 0, "slot": 0, "name": "photo.jpg"}])
        self.assertEqual(self.chat.messages[0][1], f"问\n\n本地图片 [photo.jpg]({self.chat.files[0].as_posix()})")

    def test_only_matching_assistant_links_are_rewritten(self):
        other = "[外链](https://example.org/x.png) `[代码](sandbox:/mnt/data/x.png)`"
        self.chat.messages[0] = ("user", "[用户](sandbox:/mnt/data/x.png)")
        self.chat.messages[1] = ("assistant", other + "\n![图](sandbox://host/mnt/data/x.png)")
        self.files.receive(self.chunk(b"\x89PNG\r\n\x1a\n", name="x.png"))
        self.files.attach(self.chat, [{"index": 1, "slot": 0, "name": "x.png"}])
        self.assertEqual(self.chat.messages[0][1], "[用户](sandbox:/mnt/data/x.png)")
        self.assertEqual(self.chat.messages[1][1], other + f"\n[图]({self.chat.files[0].as_posix()})")

    def test_missing_download_is_not_clickable_and_can_be_restored(self):
        self.chat.messages[1] = ("assistant", "[下载](sandbox:/mnt/data/test.docx)")
        self.files.attach(self.chat, [{"index": 1, "slot": 0, "name": "test.docx", "error": "missing"}])
        self.assertNotIn("sandbox:", self.chat.messages[1][1])
        self.assertIn("附件未下载", self.chat.messages[1][1])
        source = self.root / "原件.docx"
        source.write_bytes(b"copy")
        restore(self.chat, 0, source, self.root)
        self.assertEqual(self.chat.messages[1][1].count(self.chat.files[0].as_posix()), 1)
        self.assertNotIn("未下载", self.chat.messages[1][1])

    def test_ambiguous_names_do_not_redirect_to_the_wrong_file(self):
        original = "[一](sandbox:/mnt/data/a/x.txt) [二](sandbox:/mnt/data/b/x.txt)"
        self.chat.messages[1] = ("assistant", original)
        for i in range(2):
            self.files.receive(self.chunk(bytes([i]), slot=i, name="x.txt"))
        self.files.attach(self.chat, [{"index": 1, "slot": i, "name": "x.txt"} for i in range(2)])
        text = self.chat.messages[1][1]
        self.assertTrue(text.startswith(original))
        self.assertEqual(len(self.chat.files), 2)
        for path in self.chat.files:
            self.assertEqual(text.count(path.as_posix()), 1)

    def test_restore_only_selected_message(self):
        self.files.attach(self.chat, [{"index": i, "slot": i, "name": "x.txt", "error": "missing"}
                                      for i in range(2)])
        original = self.chat.messages[0]
        source = self.root / "原件.txt"
        source.write_bytes(b"copy")
        restore(self.chat, 1, source, self.root)
        self.assertEqual(self.chat.messages[0], original)
        self.assertEqual(len(self.chat.missing), 1)
        self.assertEqual(self.chat.files[0].read_bytes(), b"copy")
        self.assertIn(self.chat.files[0].as_posix(), self.chat.messages[1][1])
        self.assertNotIn("未下载", self.chat.messages[1][1])

    def test_opt_in_and_rotation(self):
        with listen("selected", ("127.0.0.1", 0), structured=True) as server:
            self.assertIsNone(server.assets)
        with listen("selected", ("127.0.0.1", 0), structured=True, download_dir=self.root,
                    remaining=["https://chatgpt.com/c/selected2"]) as server:
            server.assets.receive(self.chunk(b"a"))
            server.advance(self.chat)
            self.assertFalse(server.assets.saved)
            self.assertEqual(server.assets.chat_id, "selected2")
