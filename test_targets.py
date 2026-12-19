"""Synthetic accounts and isolated Codex data only. No real provider requests."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import QApplication, TargetDialog, Window, resume_command
from archive import Conversation
from codex_bridge import (AppServer, Result, default_workspace, find_codex, import_chat,
                          migrate, source_path)
from targets import read_target


CONFIG = """model_provider = "proxy"
model = "gpt-5.4"
cli_auth_credentials_store = "file"
[model_providers.proxy]
name = "Local proxy"
base_url = "http://127.0.0.1:1/v1"
env_key = "MOCK_KEY"
[model_providers.other]
name = "Other"
base_url = "http://127.0.0.1:2/v1"
env_key = "MOCK_KEY"
"""


class Isolated(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.home = self.root / ".codex"
        self.home.mkdir()
        self.cfg = self.home / "config.toml"
        self.cfg.write_text(CONFIG, encoding="utf8")
        self.settings = self.root / ".cc-switch/settings.json"
        self.settings.parent.mkdir()
        self.settings.write_text('{"currentProviderCodex":"first"}', encoding="utf8")
        self.chat = Conversation("same-id", "Synthetic", 0, [("user", "one"), ("assistant", "two")])
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE", "PROGRAMDATA"}}
        env.update(HOME=tmp, USERPROFILE=tmp, APPDATA=tmp, LOCALAPPDATA=tmp, CODEX_HOME=str(self.home),
                   MOCK_KEY="synthetic-token", HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1")
        if os.getenv("TEST_CODEX") == "1":
            env["CODEX_CLI_PATH"] = find_codex()
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.assertEqual(Path.home(), self.root)


class TargetTests(Isolated):
    def test_scope_and_display(self):
        first = read_target()
        self.assertIn("CC Switch", first.summary)
        self.assertNotIn("synthetic-token", repr(first))
        self.assertNotEqual(first.scope, read_target(isolation="other").scope)
        self.assertNotEqual(first.scope, read_target(override="other").scope)
        original = default_workspace(self.chat)
        self.chat.source_account = "a" * 64
        self.assertNotEqual(original, default_workspace(self.chat))
        os.environ["MOCK_KEY"] = "other-token"
        self.assertNotEqual(first.scope, read_target().scope)
        os.environ["MOCK_KEY"] = "synthetic-token"
        self.cfg.write_text(CONFIG.replace("127.0.0.1:1/v1", "user:secret@localhost:1/key/path?q=secret"), encoding="utf8")
        target = read_target()
        self.assertEqual(target.endpoint, "http://localhost:1")
        self.assertNotIn("secret", repr(target))
        self.assertNotEqual(first.scope, target.scope)
        self.cfg.write_text(CONFIG.replace("/v1", "/v2"), encoding="utf8")
        self.assertNotEqual(first.scope, read_target().scope)

    def test_cc_switch_after_confirmation_aborts_before_server(self):
        previous = read_target()
        self.settings.write_text('{"currentProviderCodex":"second"}', encoding="utf8")
        self.assertNotEqual(previous.scope, read_target().scope)
        with patch("codex_bridge.AppServer") as start, self.assertRaisesRegex(ValueError, "变化"):
            import_chat(self.chat, target=previous)
        start.assert_not_called()

    def test_unexpected_effective_provider_stops_before_any_migration(self):
        with patch("codex_bridge.AppServer") as start:
            server = start.return_value.__enter__.return_value
            server.call.return_value = {"config": {"model_provider": "other"}}
            with self.assertRaisesRegex(ValueError, "服务商"):
                import_chat(self.chat)
            server.call.assert_called_once_with("config/read")

    def test_changed_provider_on_existing_thread_never_resumes_or_renames_it(self):
        from targets import digest
        target = read_target()
        legacy = source_path(self.chat, self.root)
        folder = "chatgpt2codex-" + digest(target.scope, self.chat.source_account)
        entry = {"itemType": "SESSIONS", "target": "old",
                 "source": str(legacy.parent.with_name(folder) / legacy.name)}
        with patch("codex_bridge.AppServer") as start, patch("codex_bridge.check_server"), \
                patch("codex_bridge.migrate", return_value="old"):
            server = start.return_value.__enter__.return_value
            server.call.side_effect = [{"data": [{"successes": [entry]}]},
                                       {"thread": {"modelProvider": "other"}}]
            with self.assertRaisesRegex(RuntimeError, "已有会话"):
                import_chat(self.chat, self.root, target=target)
            self.assertEqual([c.args[0] for c in server.call.call_args_list],
                             ["externalAgentConfig/import/readHistories", "thread/read"])

    def test_account_change_and_token_refresh(self):
        self.cfg.write_text("", encoding="utf8")
        auth = self.home / "auth.json"
        def login(account, token):
            auth.write_text(json.dumps({"tokens": {"account_id": account, "access_token": token}}), encoding="utf8")
            return read_target()
        first = login("user-1", "mock-access")
        self.assertNotIn("user-1", repr(first))
        self.assertNotIn("mock-access", repr(first))
        self.assertEqual(first, login("user-1", "refreshed"))
        self.assertNotEqual(first.scope, login("user-2", "refreshed").scope)

    def test_dialog_and_resume_command(self):
        app = QApplication.instance() or QApplication([])
        window = Window()
        self.addCleanup(window.close)
        dialog = TargetDialog(window)
        dialog.provider.setCurrentIndex(dialog.provider.findData("other"))
        self.assertIn("127.0.0.1:2", dialog.detail.text())
        self.assertEqual(dialog.policy.count(), 3)
        self.assertTrue(dialog.apply.isEnabled())
        dialog.close()
        home = self.root / "demo's home"
        home.mkdir()
        result = Result("demo", "fake-thread", target=read_target(home))
        command = resume_command(result, self.root)
        self.assertIn("demo''s home", command)
        self.assertIn("model_provider", command)
        self.assertIn("finally", command)
        self.assertNotIn("synthetic-token", command)
        result.error = "wrong target"
        self.assertFalse(resume_command(result, self.root))
        app.processEvents()


@unittest.skipUnless(os.environ.get("TEST_CODEX") == "1", "Requires isolated Codex integration")
class ProviderTests(Isolated):
    def test_providers_switch_copy_and_legacy_preservation(self):
        self.chat.source_account = "a" * 64
        work = self.root / "project"
        work.mkdir()
        cfg = self.cfg.read_bytes()
        # Reproduce a pre-0.8 migration without the target fingerprint.
        with AppServer() as server:
            legacy = migrate(server, source_path(self.chat, work), self.chat, work)
        sessions = self.home / "sessions"
        def hashes():
            return {p: hashlib.sha256(p.read_bytes()).digest() for p in sessions.rglob("*.jsonl")}
        old = hashes()
        self.assertTrue(old)
        def run(target=None, policy="reuse"):
            result = import_chat(self.chat, work, target=target, policy=policy)
            self.assertFalse(result.error, result.error)
            return result
        self.assertTrue(run(policy="skip").skipped)
        first = run()
        self.assertNotEqual(legacy, first.thread_id)
        self.assertEqual(first.thread_id, run().thread_id)
        old.update(hashes())
        other = run(read_target(override="other"))
        self.assertNotEqual(other.thread_id, first.thread_id)
        self.assertEqual(other.thread_id, run(read_target(override="other")).thread_id)
        self.assertNotEqual(first.thread_id, run(policy="copy").thread_id)
        self.assertEqual(first.thread_id, run().thread_id)
        self.settings.write_text('{"currentProviderCodex":"another-upstream"}', encoding="utf8")
        changed = run()
        self.assertNotIn(changed.thread_id, [first.thread_id, other.thread_id])
        self.assertEqual(changed.thread_id, run().thread_id)
        self.chat.source_account = "b" * 64
        self.assertNotEqual(changed.thread_id, run().thread_id)
        self.assertEqual(self.cfg.read_bytes(), cfg)
        self.assertEqual(json.loads(self.settings.read_bytes()), {"currentProviderCodex":"another-upstream"})
        self.assertFalse((self.home / "auth.json").exists())
        for p, value in old.items():
            self.assertEqual(hashes()[p], value)

    def test_separate_home_and_effective_provider(self):
        alternate = self.root / "alternate"
        alternate.mkdir()
        config = alternate / "config.toml"
        config.write_text(CONFIG, encoding="utf8")
        auth = alternate / "auth.json"
        auth.write_text('{"OPENAI_API_KEY":"synthetic-key"}', encoding="utf8")
        original_auth = auth.read_bytes()
        original = config.read_bytes()
        target = read_target(alternate, "other")
        result = import_chat(self.chat, target=target)
        self.assertFalse(result.error, result.error)
        self.assertEqual(Path(os.environ["CODEX_HOME"]), self.home)
        self.assertFalse((self.home / "sessions").exists())
        self.assertTrue(list((alternate / "sessions").rglob("*.jsonl")))
        self.assertEqual(config.read_bytes(), original)
        self.assertEqual(auth.read_bytes(), original_auth)
        with AppServer(target) as server:
            row, = server.call("thread/list", limit=20)["data"]
            self.assertEqual(row["id"], result.thread_id)
            self.assertEqual(row["modelProvider"], "other")
