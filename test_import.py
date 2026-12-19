"""Run with python -m unittest -v. Real Codex checks use a disposable home."""
import json
from hashlib import sha256
from http.client import HTTPConnection
from io import BytesIO
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile, BadZipFile

from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from app import QApplication, BrowserPicker, QDialog, Window, ShareDialog, Results, STYLE
from archive import Conversation, read_export, parse_chat
from attachments import Attachments
from sources import parse_markdown, read_files, read_share
from codex_bridge import AppServer, Result, canonical, default_workspace, find_codex, import_chat, source_path, transcript
from private_link import (EXTENSION_ORIGIN, HISTORY, SIDEBAR, listen, parse_history_page,
                          parse_preview, parse_sidebar, private_target)


def node(parent, role, *parts, **kwargs):
    return {"parent": parent, "message": {"author": {"role": role},
            "content": {"content_type": "text", "parts": list(parts)}, **kwargs}}


def example():
    return {"id": "a", "title": "中文标题 🎉", "update_time": 1760000000, "current_node": "last",
            "mapping": {
                "root": {"parent": None, "message": None},
                "start": node("root", "system", "private"),
                "q": node("start", "user", "提问 <html>"),
                "old": node("q", "assistant", "discard"),
                "hidden": node("q", "assistant", "secret",
                               metadata={"is_visually_hidden_from_conversation": True}),
                "internal": node("hidden", "assistant", "call", recipient="python"),
                "tool": node("internal", "tool", "output"),
                "a": node("tool", "assistant", "回复\n" + chr(96)*3 + "\n  code\n" + chr(96)*3),
                "follow": node("a", "user", {"asset_pointer": "x"}, "再问一次"),
                "last": node("follow", "assistant", "完成"),
            }}


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.zip = self.root / "export.zip"
        self.project = self.root / "测试 项目"
        self.project.mkdir()
        self.chat = parse_chat(example())

    def write(self, **entries):
        with ZipFile(self.zip, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, json.dumps(data, ensure_ascii=False))


class ArchiveTests(Fixture):
    def test_export_classification(self):
        self.write(**{"conversations.json": [dict(example(), is_archived=True, gizmo_id="g-p-design"),
                                             dict(example(), gizmo_id="g-custom-gpt")]})
        chats, skipped = read_export(self.zip)
        self.assertEqual(skipped, 0)
        self.assertTrue(chats[0].archived)
        self.assertEqual(chats[0].project, "g-p-design")
        self.assertFalse(chats[1].project)
        self.assertFalse(chats[1].archived)

    def test_active_branch(self):
        self.write(**{"conversations.json": [example(), {"mapping": {}}], "../ignored": "x"})
        chats, skipped = read_export(self.zip)
        self.assertEqual(skipped, 1)
        self.assertEqual(chats, [self.chat])
        self.assertEqual([s for _, s in self.chat.messages],
                         ["提问 <html>", "回复\n" + chr(96)*3 + "\n  code\n" + chr(96)*3, "再问一次", "完成"])
        self.assertIn("图片或附件未迁移", self.chat.warnings)

    def test_shards(self):
        self.write(**{"export/conversations-000.json": [example()],
                      "export/conversations-001.json": [dict(example(), title="B", update_time=2000000000)]})
        self.assertEqual([c.title for c in read_export(self.zip)[0]], ["B", self.chat.title])

    def test_broken_branch(self):
        raw = example()
        raw["mapping"]["q"]["parent"] = "last"
        with self.assertRaises(ValueError):
            parse_chat(raw)
        with self.assertRaises(ValueError):
            parse_chat(dict(example(), current_node="missing"))

    def test_invalid_zip(self):
        self.zip.write_bytes(b"broken")
        with self.assertRaises(BadZipFile):
            read_export(self.zip)
        self.write(**{"accounts.json": []})
        with self.assertRaises(ValueError):
            read_export(self.zip)

    def test_path_and_cleanup(self):
        self.assertEqual(canonical(r"\\?\C:\foo\bar"), canonical(r"C:\foo\bar"))
        path = self.root / "temp.jsonl"
        with self.assertRaises(RuntimeError):
            with transcript(path, self.chat, self.project):
                self.assertTrue(path.exists())
                raise RuntimeError
        self.assertFalse(path.exists())
        path.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            with transcript(path, self.chat, self.project):
                self.fail()
        self.assertEqual(path.read_bytes(), b"original")
        self.assertNotEqual(source_path(self.chat, self.project), source_path(self.chat, self.root))


SHARE_URL = "https://chatgpt.com/share/12345678-1234-1234-1234-123456789abc"
PRIVATE_ID = "12345678-1234-1234-1234-123456789abc"
PRIVATE_URL = "https://chatgpt.com/c/" + PRIVATE_ID
PREVIEW = {"id": PRIVATE_ID, "title": "私人会话", "messages": [
    {"role": "user", "content": "第一条"}, {"role": "assistant", "content": "第二条"}]}


class PrivateTests(unittest.TestCase):
    def test_browser_preview_requires_exact_selected_transcript(self):
        raw = [PRIVATE_ID, [[row["role"], row["content"]] for row in PREVIEW["messages"]]]
        digest = sha256(json.dumps(raw, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        payload = dict(PREVIEW, digest=digest, omitted=True)
        chat = parse_preview(payload, PRIVATE_ID, structured=True)
        self.assertIn("非文本", chat.warnings[-1])
        self.assertTrue(chat.files_skipped)
        self.assertFalse(parse_preview(dict(payload, files=[]), PRIVATE_ID, structured=True).files_skipped)
        for rows in (payload["messages"][:-1], [dict(payload["messages"][0], content="截断")]):
            with self.assertRaises(ValueError):
                parse_preview(dict(payload, messages=rows), PRIVATE_ID, structured=True)
        with self.assertRaises(ValueError):
            parse_preview(PREVIEW, PRIVATE_ID, structured=True)

    def test_history_id_validation(self):
        row = {"id": "../invalid", "title": "title", "project": "", "archived": False}
        with self.assertRaises(ValueError):
            parse_history_page({"stage": "project", "items": [row]})
        with self.assertRaises(ValueError):
            parse_history_page({"stage": "other", "items": []})

    def test_sidebar_titles_and_paths(self):
        data = [{"title": " A  B ", "path": "/c/" + PRIVATE_ID + "?ignored=true"},
                {"title": "duplicate", "path": "/c/" + PRIVATE_ID},
                {"title": "A B", "path": "/g/g-project/c/abcd1234"}]
        self.assertEqual(parse_sidebar(data), [("A B", PRIVATE_URL),
                         ("A B", "https://chatgpt.com/g/g-project/c/abcd1234")])
        for path in ("https://other.example/c/12345678", "//other.example", "/share/12345678", "/c/../../a"):
            with self.assertRaises(ValueError):
                parse_sidebar([{"title": "other", "path": path}])

    def test_batch_rejects_stale_preview_and_continues_after_failure(self):
        other = "https://chatgpt.com/c/abcd1234"
        with listen(PRIVATE_ID, ("127.0.0.1", 0), remaining=[other]) as server:
            def post(path, nonce, data=None):
                conn = HTTPConnection(*server.server_address, timeout=2)
                try:
                    body = None if data is None else json.dumps(data)
                    conn.request("POST", path, body, {"Content-Type": "application/json",
                                 "Origin": EXTENSION_ORIGIN, "X-Import-Nonce": nonce,
                                 "X-Import-State": "failed", "X-Chat-Id": server.chat_id,
                                 "X-Import-Marker": server.digest})
                    response = conn.getresponse()
                    return response.status, json.load(response)
                finally:
                    conn.close()
            old_nonce = server.nonce
            self.assertEqual(post("/claim", "")[0], 200)
            self.assertEqual(post("/state", old_nonce), (200, {"next": other + "#chatgpt2codex=" + server.digest}))
            self.assertNotEqual(old_nonce, server.nonce)
            self.assertEqual(post("/preview", old_nonce, PREVIEW)[0], 403)
            self.assertEqual(post("/claim", "")[0], 200)
            self.assertEqual(post("/preview", server.nonce, PREVIEW)[0], 400)
            self.assertEqual(post("/preview", server.nonce, dict(PREVIEW, id="abcd1234"))[0], 200)
            self.assertTrue(server.finished)
            self.assertIsNone(server.results[0])
            self.assertEqual(server.results[1].id, "abcd1234")

    def test_automatic_claim_is_bound_to_one_request(self):
        with listen(PRIVATE_ID, ("127.0.0.1", 0)) as server:
            def post(path, **headers):
                client = HTTPConnection(*server.server_address, timeout=2)
                try:
                    client.request("POST", path, headers={"Content-Type": "application/json",
                                   "Origin": EXTENSION_ORIGIN, **headers})
                    response = client.getresponse()
                    return response.status, json.load(response)
                finally:
                    client.close()

            def claim(marker, chat_id):
                return post("/claim", **{"X-Import-Marker": marker, "X-Chat-Id": chat_id})

            self.assertEqual(claim("expired", PRIVATE_ID)[0], 403)
            self.assertEqual(claim(server.digest, "other")[0], 403)
            self.assertEqual(server.state, "")
            self.assertEqual(claim(server.digest, PRIVATE_ID), (200, {"nonce": server.nonce}))
            self.assertEqual(claim(server.digest, PRIVATE_ID)[0], 403)
            self.assertEqual(server.state, "loading")
            self.assertEqual(post("/state", **{"X-Import-State": "reading", "X-Import-Nonce": "old"})[0], 403)
            self.assertEqual(post("/state", **{"X-Import-State": "reading", "X-Import-Nonce": server.nonce})[0], 200)
            self.assertEqual(server.state, "reading")

    def test_private_target(self):
        self.assertEqual(private_target(PRIVATE_URL + "?x=1#frag"), (PRIVATE_URL, PRIVATE_ID))
        self.assertEqual(private_target(PRIVATE_URL.replace("chatgpt.com", "chat.openai.com"))[0], PRIVATE_URL)
        project = PRIVATE_URL.replace("/c/", "/g/g-test-project/c/")
        self.assertEqual(private_target(project), (project, PRIVATE_ID))
        for invalid in (SHARE_URL, PRIVATE_URL + "/x", PRIVATE_URL.replace(".com/", ".com.example/"),
                        PRIVATE_URL.replace("https:", "http:"), "https://chatgpt.com/c/../../bad"):
            with self.assertRaises(ValueError):
                private_target(invalid)

    def test_local_receiver(self):
        with listen(PRIVATE_ID, ("127.0.0.1", 0)) as server:
            def post(path, data, origin=EXTENSION_ORIGIN, nonce=""):
                client = HTTPConnection(*server.server_address, timeout=2)
                try:
                    client.request("POST", path, json.dumps(data), {"Content-Type": "application/json",
                                   "Origin": origin, "X-Import-Nonce": nonce})
                    response = client.getresponse()
                    return response.status, json.load(response)
                finally:
                    client.close()

            self.assertEqual(post("/prepare", {}, "https://example.com")[0], 403)
            status, challenge = post("/prepare", {})
            self.assertEqual(status, 200)
            nonce = challenge["nonce"]
            self.assertEqual(challenge["digest"], sha256(f"{nonce}:{PRIVATE_ID}".encode()).hexdigest())
            self.assertEqual(post("/preview", PREVIEW, nonce="wrong")[0], 403)
            self.assertEqual(post("/preview", dict(PREVIEW, id="other"), nonce=nonce)[0], 400)
            self.assertEqual(post("/preview", dict(PREVIEW, messages=[]), nonce=nonce)[0], 400)
            self.assertIsNone(server.chat)
            self.assertEqual(post("/preview", PREVIEW, nonce=nonce)[0], 200)
            self.assertEqual(server.chat.messages, [("user", "第一条"), ("assistant", "第二条")])
            self.assertEqual(post("/preview", PREVIEW, nonce=nonce)[0], 403)
        self.assertEqual(server.socket.fileno(), -1)


class SourceTests(Fixture):
    def test_markdown_roles_and_code(self):
        text = ("# 标题\n## 01 User\n提问\n## 02 Assistant\n~~~\nUser: 原样保留\n~~~\n"
                "**你说：** 继续\n###### ChatGPT said:\n好的")
        chat = parse_markdown(text, "file")
        self.assertEqual(chat.title, "标题")
        self.assertEqual(chat.messages, [("user", "提问"), ("assistant", "~~~\nUser: 原样保留\n~~~"),
                                         ("user", "继续"), ("assistant", "好的")])
        self.assertTrue(parse_markdown("普通文本", "file").warnings)
        with self.assertRaises(ValueError):
            parse_markdown("", "empty")

    def test_local_files(self):
        md = self.root / "问答.markdown"
        md.write_text("用户：您好\n助手：欢迎", encoding="utf-8")
        path = self.root / "export.json"
        path.write_text(json.dumps([example(), {}]), encoding="utf-8")
        chats, skipped = read_files([md, path])
        self.assertEqual(skipped, 1)
        self.assertEqual(chats[0], self.chat)
        self.assertEqual(chats[1].messages, [("user", "您好"), ("assistant", "欢迎")])
        path.write_text(json.dumps(example()), encoding="utf-8")
        self.assertEqual(read_files([path]), ([self.chat], 0))

    def test_json_messages(self):
        rows = [{"role": "system", "content": "hidden"},
                {"role": "user", "content": [{"type": "input_text", "text": "question"}]},
                {"role": "assistant", "content": "answer"}]
        path = self.root / "messages.json"
        for raw in (rows, {"messages": rows}, [{"title": "topic", "messages": rows}]):
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps(raw).encode())
            chats, skipped = read_files([path])
            self.assertEqual(skipped, 0)
            self.assertEqual(chats[0].messages, [("user", "question"), ("assistant", "answer")])
        for invalid in ("[]", "{}", "[{", '[{"role":"user"}]'):
            path.write_text(invalid, encoding="utf-8")
            with self.assertRaises(ValueError):
                read_files([path])

    @patch("sources.build_opener")
    def test_share_url(self, opener):
        for url in ("http://127.0.0.1/share/x", SHARE_URL.replace("/share/", "/c/"),
                    SHARE_URL.replace(".com/", ".com.example/"), SHARE_URL + "/extra"):
            with self.assertRaises(ValueError):
                read_share(url)
        opener.assert_not_called()
        request = opener.return_value.open
        request.return_value = BytesIO(json.dumps(example()).encode())
        self.assertEqual(read_share(SHARE_URL + "?utm_source=x#frag"), ([self.chat], 0))
        self.assertEqual(request.call_args.args[0].full_url, SHARE_URL.replace("/share/", "/backend-api/share/"))
        request.return_value = BytesIO(b"<html>login</html>")
        with self.assertRaisesRegex(ValueError, "公开分享"):
            read_share(SHARE_URL)
        request.side_effect = TimeoutError()
        with self.assertRaisesRegex(ValueError, "网络"):
            read_share(SHARE_URL)


class GuiTests(Fixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root), HOME=str(self.root),
                                     USERPROFILE=str(self.root)))

    def test_history_download_and_text_buttons_are_explicit(self):
        window = Window()
        self.addCleanup(window.close)
        for download in (False, True):
            def choose(picker):
                self.assertFalse(picker.submit.isEnabled())
                self.assertFalse(picker.text_only.isEnabled())
                picker.server.state = "loading"
                row = dict(id=PRIVATE_ID, title="示例", archived=False, project="")
                picker.server.pages.put(parse_history_page({"stage": "active", "items": [row]}))
                picker.server.list_done = True
                picker.poll()
                picker.select_visible.click()
                (picker.submit if download else picker.text_only).click()
                return picker.result()

            def isolated(chat_id):
                return listen(chat_id, ("127.0.0.1", 0))

            with patch("app.listen", isolated), patch("app.QDesktopServices.openUrl", return_value=True), \
                    patch("app.BrowserPicker.exec", choose), patch.object(window, "read_private") as read:
                window.pick_browser()
                read.assert_called_once()
                self.assertTrue(read.call_args.kwargs["structured"])
                self.assertEqual(read.call_args.kwargs["download"], download)

    def test_sandbox_only_without_download_warns_before_import(self):
        rows = [{"role": "user", "content": "问题"},
                {"role": "assistant", "content": "[下载](sandbox:/mnt/data/a.docx)"}]
        raw = [PRIVATE_ID, [[row["role"], row["content"]] for row in rows]]
        digest = sha256(json.dumps(raw, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        chat = parse_preview(dict(PREVIEW, messages=rows, digest=digest, omitted=False), PRIVATE_ID, structured=True)
        self.assertTrue(chat.files_skipped)
        window = Window()
        self.addCleanup(window.close)
        window.project = self.project
        window.loaded(([chat], 0), preselect=True)
        window.verify_previews(1)
        self.assertIn("1 个会话未读取附件", window.status.text())

        def cancel(dialog):
            self.assertEqual(dialog.defaultButton().text(), "取消")
            self.assertIn("读取并下载附件", dialog.informativeText())
            self.assertIn("未读取附件", dialog.detailedText())

        with patch("app.QMessageBox.exec", cancel), patch.object(window, "work") as work:
            window.start_import()
            work.assert_not_called()

    def test_select_visible_and_verify_all_rendered_text(self):
        with listen(HISTORY, ("127.0.0.1", 0)) as server:
            server.state = "loading"
            picker = BrowserPicker(None, server)
            self.addCleanup(picker.close)
            rows = [dict(id=f"sample-{i:02}", title=f"样本{i}", archived=False, project="") for i in range(23)]
            server.pages.put(parse_history_page({"stage": "active", "items": rows}))
            server.list_done = True
            picker.poll()
            picker.select_visible.click()
            self.assertEqual(len(picker.chosen()), 23)
            picker.search.setText("样本22")
            picker.select_visible.click()
            self.assertEqual(len(picker.chosen()), 22)
        window = Window()
        self.addCleanup(window.close)
        chats = [parse_preview(dict(PREVIEW, id=row["id"], title=row["title"]), row["id"]) for row in rows]
        for i, chat in enumerate(chats):
            chat.messages = [("user", f"第{i}条\r\n\n  <b>& 🐾"), ("assistant", "代码\n    x = 1\n\n完成")]
        window.loaded((chats, 0), preselect=True)
        with patch("app.QMessageBox.warning") as warning, patch("app.import_chat") as write:
            window.verify_previews(23)
            warning.assert_not_called()
            self.assertIn("23 / 23", window.status.text())
            self.assertIn("46 条消息", window.status.text())
            self.assertEqual(window.rows.currentRow(), 0)
            self.assertIn("第0条\n\n  <b>& 🐾", window.text.toPlainText())
            self.assertTrue(window.run_btn.isEnabled())
            self.assertIsNone(window.project)
            write.assert_not_called()

    def test_interrupted_history_preserves_already_received_rows(self):
        with listen(HISTORY, ("127.0.0.1", 0)) as server:
            server.state = "loading"
            picker = BrowserPicker(None, server)
            self.addCleanup(picker.close)
            row = {"id": PRIVATE_ID, "title": "测试", "archived": False, "project": ""}
            server.pages.put(parse_history_page({"stage": "active", "items": [row]}))
            picker.poll()
            self.assertTrue(picker.timer.isActive())
            server.last_activity -= 61
            picker.poll()
            self.assertFalse(picker.timer.isActive())
            self.assertIn("超时", picker.warning.text())
            self.assertIn(PRIVATE_ID, picker.by_id)

    def test_history_totals_incomplete_projects_and_login_failure(self):
        with listen(HISTORY, ("127.0.0.1", 0)) as server:
            server.state = "loading"
            picker = BrowserPicker(None, server)
            self.addCleanup(picker.close)
            counts = {"unique": 0, "total": 0, "finished": True}
            server.pages.put(parse_history_page({"stage": "active", "items": [], "counts": counts}))
            picker.poll()
            self.assertIn("0 / 0", picker.status.toolTip())
            server.pages.put(parse_history_page({"stage": "projects", "items": [],
                                                 "counts": dict(counts, unique=2, total=None)}))
            server.pages.put(parse_history_page({"stage": "project", "items": [], "error": "login"}))
            server.list_done = True
            picker.poll()
            self.assertIn("无法确认", picker.status.text())
            self.assertIn("部分项目未读完", picker.warning.text())
            self.assertIn("登录状态不可用", picker.warning.text())

    def test_account_history_merges_flags_and_warns_about_partial_results(self):
        with listen(HISTORY, ("127.0.0.1", 0)) as server:
            server.state = "loading"
            picker = BrowserPicker(None, server)
            picker.setAttribute(Qt.WA_DontShowOnScreen)
            self.addCleanup(picker.close)
            row = {"id": PRIVATE_ID, "title": "草稿", "archived": True, "project": ""}
            server.pages.put(parse_history_page({"stage": "archived", "items": [row]}))
            picker.poll()
            picker.rows.item(0).setCheckState(Qt.Checked)
            server.pages.put(parse_history_page({"stage": "project", "items": [
                dict(row, archived=False, project="测试项目")], "error": "missing"}))
            server.list_done = True
            picker.poll()
            self.assertEqual(picker.chosen(), [("草稿", PRIVATE_URL)])
            self.assertIn("不完整", picker.warning.text())
            picker.search.setText("测试项目")
            for index, hidden in enumerate((False, True, False, False)):
                picker.category.setCurrentIndex(index)
                self.assertEqual(picker.rows.item(0).isHidden(), hidden)

    def test_export_category_filters(self):
        window = Window()
        self.addCleanup(window.close)
        chat = parse_chat(dict(example(), is_archived=True, project_name="迁移计划"))
        window.loaded(([chat, self.chat], 0))
        window.category.setCurrentIndex(2)
        self.assertEqual(window.count.text(), "1")
        self.assertIn("来源项目 · 迁移计划", window.details.text())
        self.assertIn("迁移计划", window.rows.currentItem().toolTip())
        window.category.setCurrentIndex(3)
        window.search.setText("迁移计划")
        window.filter_rows()
        self.assertEqual(window.count.text(), "1")
        window.loaded(([self.chat], 0))
        self.assertEqual(window.category.currentIndex(), 0)
        self.assertIn("来源项目 · 未提供", window.details.text())

    def test_directory_is_optional_and_clearable(self):
        window = Window()
        self.addCleanup(window.close)
        window.loaded(([self.chat], 0), preselect=True)
        self.assertTrue(window.run_btn.isEnabled())
        with patch("app.QFileDialog.getExistingDirectory", return_value=str(self.project)):
            window.pick_folder()
        self.assertEqual(window.project, self.project)
        self.assertFalse(window.clear_dir.isHidden())
        window.clear_dir.click()
        self.assertIsNone(window.project)
        self.assertEqual(window.folder.text(), "")
        self.assertTrue(window.run_btn.isEnabled())
        with patch("app.QMessageBox.exec", lambda box: box.accept()), patch.object(window, "work") as work:
            window.start_import()
            work.assert_not_called()
        results = Results(window, [Result("示例", "test-id", cwd=self.project)], None)
        self.assertIn(str(self.project), results.command.text())
        self.assertIn("test-id", results.command.text())

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def test_load_preview_search_select(self):
        self.write(**{"conversations.json": [example(), dict(example(), title="Second")]})
        window = Window()
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        self.addCleanup(window.close)
        window.load_zip(self.zip)
        self.wait_loaded(window)
        self.assertIn("提问 <html>", window.text.toPlainText())
        self.assertFalse(window.run_btn.isEnabled())
        window.project = self.project
        for count in (1, 0, 1):
            QTest.mouseClick(window.rows.viewport(), Qt.LeftButton, pos=QPoint(18, 30))
            self.assertEqual(len(window.checked()), count)
            self.assertEqual(window.run_btn.isEnabled(), bool(count))
        window.search.setText("second")
        window.filter_rows()
        self.assertEqual(window.title.text(), "Second")
        window.toggle_all()
        self.assertEqual(len(window.checked()), 2)
        window.search.setText("no matches")
        window.filter_rows()
        self.assertEqual(window.stack.currentIndex(), 2)
        window.search.setText("再问一次")
        window.filter_rows()
        self.assertEqual(window.count.text(), "2")

    def test_new_sources(self):
        window = Window()
        self.addCleanup(window.close)
        md = self.root / "demo.md"
        md.write_text("User: question\nAssistant: answer", encoding="utf-8")
        with patch("app.QFileDialog.getOpenFileNames", return_value=([str(md)], "")):
            window.pick_files()
        self.wait_loaded(window)
        self.assertEqual(window.title.text(), "demo")

        def submit(dialog):
            dialog.link.setText(SHARE_URL)
            return QDialog.Accepted

        with patch("app.ShareDialog.exec", submit), patch("sources.build_opener") as opener:
            opener.return_value.open.return_value = BytesIO(json.dumps(example()).encode())
            window.pick_share()
            self.wait_loaded(window)
        self.assertEqual(window.chats, [self.chat])

    def test_sidebar_keeps_selection_during_loading(self):
        with listen(SIDEBAR, ("127.0.0.1", 0)) as server:
            server.state = "loading"
            server.entries = [("first", PRIVATE_URL)]
            picker = BrowserPicker(None, server)
            picker.setAttribute(Qt.WA_DontShowOnScreen)
            self.addCleanup(picker.close)
            picker.poll()
            self.assertFalse(picker.submit.isEnabled())
            picker.rows.item(0).setCheckState(Qt.Checked)
            picker.search.setText("second")
            server.entries = server.entries + [("second", "https://chatgpt.com/c/abcd1234")]
            server.list_done = True
            picker.poll()
            self.assertEqual(picker.chosen(), [("first", PRIVATE_URL)])
            self.assertTrue(picker.rows.item(0).isHidden())
            self.assertFalse(picker.rows.item(1).isHidden())
            self.assertTrue(picker.submit.isEnabled())
            self.assertIn("筛选外 1", picker.count.text())

    def test_private_paste_only(self):
        dialog = ShareDialog(None)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.link.insert(SHARE_URL)
        self.assertFalse(dialog.auto_open.isActive())
        dialog.link.selectAll()
        dialog.link.insert("not a link")
        self.assertFalse(dialog.auto_open.isActive())
        dialog.link.clear()
        QTest.keyClicks(dialog.link, PRIVATE_URL)
        self.assertFalse(dialog.auto_open.isActive())
        dialog.link.selectAll()
        dialog.link.insert(PRIVATE_URL + "?source=test")
        QTest.qWait(400)
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_private_dialog_and_preview(self):
        window = Window()
        self.addCleanup(window.close)
        dialog = ShareDialog(window)
        dialog.link.setText(PRIVATE_URL)
        self.assertIn("浏览器", dialog.submit.text())
        self.assertFalse(dialog.setup.isHidden())
        dialog.link.setText(SHARE_URL)
        self.assertTrue(dialog.setup.isHidden())
        dialog.link.setText("https://example.com")
        self.assertFalse(dialog.submit.isEnabled())

        def receive(url):
            self.assertEqual(url.toString(), PRIVATE_URL + "#chatgpt2codex=" + server.digest)
            server.chat = parse_preview(PREVIEW, PRIVATE_ID)
            return True

        with listen(PRIVATE_ID, ("127.0.0.1", 0)) as server, patch("app.listen") as service:
            service.return_value.__enter__.return_value = server
            with patch("app.QDesktopServices.openUrl", side_effect=receive):
                window.read_private(PRIVATE_URL)
            self.assertEqual(window.chats, [server.chat])
            self.assertEqual(window.checked(), [])

    def wait_loaded(self, window):
        deadline = time.monotonic() + 5
        while window.job and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertIsNone(window.job)


@unittest.skipUnless(os.environ.get("TEST_CODEX") == "1", "Set TEST_CODEX=1 to test a local Codex binary")
class CodexTests(Fixture):
    def test_round_trip(self):
        self.write(**{"conversations.json": [example()]})
        chat = read_export(self.zip)[0][0]
        binary = find_codex()
        home = self.root / "isolated"
        home.mkdir()
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE", "PROGRAMDATA"}}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), CODEX_HOME=str(home),
                   APPDATA=str(self.root), LOCALAPPDATA=str(self.root), CODEX_CLI_PATH=binary,
                   HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(Path.home(), self.root)
            first = import_chat(chat, self.project)
            self.assertFalse(first.error, first.error)
            self.assertFalse(first.reused)
            second = import_chat(chat, self.project)
            self.assertTrue(second.reused)
            self.assertFalse(second.error, second.error)
            self.assertEqual(first.thread_id, second.thread_id)
            self.assertFalse(source_path(chat, self.project).exists())
            with AppServer() as server:
                rows = server.call("thread/list", limit=20)["data"]
                self.assertEqual([row["id"] for row in rows], [first.thread_id])
                self.assertEqual(rows[0]["name"], chat.title)
            md = self.root / "示例.md"
            md.write_text("## User\n问题\n## Assistant\n答案", encoding="utf-8")
            js = self.root / "chat.json"
            js.write_text(json.dumps([{"role": "user", "content": "Hello"},
                                      {"role": "assistant", "content": "Hi"}]), encoding="utf-8")
            extra, _ = read_files([md, js])
            extra.append(parse_preview(PREVIEW, PRIVATE_ID))
            with patch("sources.build_opener") as opener:
                opener.return_value.open.return_value = BytesIO(json.dumps(dict(example(), id="share")).encode())
                extra.extend(read_share(SHARE_URL)[0])
            ids = {first.thread_id}
            for session in extra:
                result = import_chat(session, self.project)
                self.assertFalse(result.error, result.error)
                ids.add(result.thread_id)
            self.assertEqual(len(ids), 5)
            self.assertEqual(list(self.project.iterdir()), [])

            # Verify references through the real migration parser, including
            # user-uploaded images and assistant-generated Word files.
            files = self.root / "附件 测试"
            files.mkdir()
            image = files / "示例.jpg"
            word = files / "方案.docx"
            image.write_bytes(b"image-fixture")
            word.write_bytes(b"docx-fixture")
            linked = Conversation("linked", "附件回读", 0, [
                ("user", "问题"),
                ("assistant", "[下载](sandbox:/mnt/data/方案.docx)"),
            ])
            attachments = Attachments(files, linked.id)
            attachments.saved = {0: image, 1: word}
            attachments.attach(linked, [{"index": i, "slot": i, "name": p.name}
                                        for i, p in enumerate((image, word))])
            self.assertEqual(linked.messages[0][1], f"问题\n\n本地图片 [示例.jpg](<{image.as_posix()}>)")
            self.assertEqual(linked.messages[1][1], f"[下载](<{word.as_posix()}>)")
            imported = import_chat(linked, self.project)
            self.assertFalse(imported.error, imported.error)
            self.assertFalse(source_path(linked, self.project).exists())
            self.assertEqual(image.read_bytes(), b"image-fixture")
            self.assertEqual(word.read_bytes(), b"docx-fixture")
            self.assertEqual(list(self.project.iterdir()), [])

            default = import_chat(linked)
            self.assertFalse(default.error, default.error)
            self.assertNotEqual(default.thread_id, imported.thread_id)
            self.assertTrue(default.cwd.is_relative_to(self.root / "ChatGPT2Codex" / "workspaces"))
            self.assertTrue(default.cwd.is_dir())
            self.assertEqual(default.cwd, default_workspace(linked))
            self.assertFalse(source_path(linked, default.cwd).exists())
            reused = import_chat(linked)
            self.assertTrue(reused.reused)
            self.assertEqual(reused.thread_id, default.thread_id)
            self.assertFalse(reused.error, reused.error)
            self.assertNotEqual(default_workspace(extra[0]), default_workspace(extra[1]))
