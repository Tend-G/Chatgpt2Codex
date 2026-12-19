"""Import text sessions via the local Codex app-server. Never submit a model turn."""
import hashlib
import json
import os
import shutil
import subprocess
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from archive import Conversation
from targets import Target, digest, read_target, route_signature


def find_codex():
    explicit = os.environ.get("CODEX_CLI_PATH")
    if explicit:
        if Path(explicit).is_file():
            return str(Path(explicit).resolve())
        raise FileNotFoundError("CODEX_CLI_PATH 指向的文件不存在")
    binary = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if binary:
        return binary
    if os.name == "nt":
        folder = Path(os.environ["LOCALAPPDATA"]) / "OpenAI/Codex/bin"
        builds = list(folder.glob("*/codex.exe"))
        if builds:
            return str(max(builds, key=lambda file: file.stat().st_mtime))
        npm = shutil.which("codex.cmd")
        if npm:
            candidates = Path(npm).parent.glob("node_modules/@openai/codex/**/codex.exe")
            for file in candidates:
                if file.parent.name == "codex":
                    return str(file)
    raise FileNotFoundError("找不到 Codex。请安装 Codex，或将 CODEX_CLI_PATH 设为 codex.exe 完整路径。")


class AppServer:
    def __init__(self, target=None):
        args = [find_codex(), "app-server", "--listen", "stdio://"]
        env = None
        if target:
            env = dict(os.environ, CODEX_HOME=str(target.home))
            if target.override:
                args.extend(["-c", f'model_provider="{target.provider}"'])
        self.proc = subprocess.Popen(
            args, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.counter = 0
        self.completed = {}

    def __enter__(self):
        try:
            self.call("initialize", clientInfo={"name": "chatgpt2codex", "version": "0.1.0"})
            self.send({"method": "initialized"})
            return self
        except Exception:
            self.close()
            raise

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=4)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        finally:
            self.proc.stdout.close()

    def __exit__(self, *_):
        self.close()

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def call(self, method, **params):
        self.counter += 1
        self.send({"method": method, "params": params, "id": self.counter})
        return self.receive(request=self.counter)

    def receive(self, request=None, migration=None):
        timer = threading.Timer(120, self.proc.kill)
        timer.start()
        try:
            while True:
                if migration and migration in self.completed:
                    return self.completed.pop(migration)
                line = self.proc.stdout.readline()
                if not line:
                    raise RuntimeError("Codex 服务已退出或超时。请检查版本及会话列表后重试。")
                msg = json.loads(line)
                if msg.get("method") == "externalAgentConfig/import/completed":
                    info = msg["params"]
                    self.completed[info["importId"]] = info
                elif "method" in msg and "id" in msg:
                    self.send({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported"}})
                elif request is not None and msg.get("id") == request:
                    if "error" in msg:
                        raise RuntimeError(msg["error"]["message"][:400])
                    return msg["result"]
        finally:
            timer.cancel()


def canonical(path):
    # Codex reports extended-length Windows paths in migration history.
    return os.path.normcase(os.path.normpath(str(path).removeprefix("\\\\?\\")))


def default_workspace(chat: Conversation, target=None):
    # The session migration API requires a real cwd, even without a sidebar project.
    key = chat.id or json.dumps(chat.messages, ensure_ascii=False)
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChatGPT2Codex" / "workspaces"
    return base / digest((target or read_target()).scope, chat.source_account, key)[:16]


def source_path(chat: Conversation, project: Path):
    payload = json.dumps([canonical(project), chat.id, chat.messages], ensure_ascii=False)
    digest = hashlib.sha256(payload.encode()).digest()
    filename = str(uuid.UUID(bytes=digest[:16], version=5)) + ".jsonl"
    return Path.home() / ".claude/projects/chatgpt2codex" / filename


@contextmanager
def transcript(path, chat, project):
    path.parent.mkdir(parents=True, exist_ok=True)
    parent = None
    start = datetime.now(timezone.utc) - timedelta(seconds=len(chat.messages))
    # Exclusive creation prevents overwriting an existing file or a concurrent import.
    with_file = path.open("x", encoding="utf-8", newline="\n")
    try:
        with with_file as file:
            for index, (role, text) in enumerate(chat.messages):
                uid = str(uuid.uuid4())
                msg = {"role": role, "content": text}
                if role == "assistant":
                    msg.update(id="msg_" + uid.replace("-", ""), type="message",
                               content=[{"type": "text", "text": text}],
                               model="external-transcript", stop_reason="end_turn")
                row = dict(type=role, uuid=uid, parentUuid=parent, sessionId=path.stem,
                           cwd=str(project), message=msg, isSidechain=False, userType="external",
                           timestamp=(start + timedelta(seconds=index)).isoformat())
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
                parent = uid
        yield
    finally:
        path.unlink(missing_ok=True)


def migrate(server, path, chat, project):
    item = dict(itemType="SESSIONS", description="ChatGPT2Codex", cwd=None,
                details={"sessions": [dict(path=str(path), cwd=str(project), title=chat.title)]})
    with transcript(path, chat, project):
        response = server.call("externalAgentConfig/import", migrationItems=[item],
                               migrationSource="claude-code", providerId="chatgpt2codex",
                               source="chatgpt2codex")
        result = server.receive(migration=response["importId"])
    for group in result["itemTypeResults"]:
        if group.get("failures"):
            raise RuntimeError(group["failures"][0]["message"][:400])
        for entry in group.get("successes", []):
            if canonical(entry["source"]) == canonical(path):
                return entry["target"]
    raise RuntimeError("Codex 未返回会话 ID，请先检查会话列表。")


def visible_messages(thread):
    for turn in thread["turns"]:
        for item in turn["items"]:
            if item["type"] == "userMessage":
                text = "\n".join(p["text"] for p in item["content"] if p["type"] == "text")
                yield "user", text.strip()
            elif item["type"] == "agentMessage":
                yield "assistant", item["text"].strip()


@dataclass
class Result:
    title: str
    thread_id: str = ""
    reused: bool = False
    error: str = ""
    cwd: Path | None = None
    target: Target | None = None
    skipped: bool = False
    note: str = ""


def check_server(server, target):
    cfg = server.call("config/read")["config"]
    provider = cfg.get("model_provider") or "openai"
    if provider != target.provider or route_signature(provider, cfg)[1] != target.route:
        raise ValueError("Codex 生效的服务商或接口与所选目标不同，已停止导入。请检查配置并刷新。")
    target.check()


def matching_imports(history, legacy):
    """Find possible duplicates only inside this importer's transcript directories."""
    legacy = Path(canonical(legacy))
    for batch in history["data"]:
        for entry in batch.get("successes", []):
            if entry.get("itemType") != "SESSIONS":
                continue
            old = Path(canonical(entry["source"]))
            if (old.name == legacy.name and old.parent.parent == legacy.parent.parent
                    and (old.parent.name == "chatgpt2codex" or old.parent.name.startswith("chatgpt2codex-"))):
                yield old.parent.name, entry["target"]


def import_chat(chat: Conversation, project: Path | None = None, *, target=None, policy="reuse"):
    if policy not in ("reuse", "skip", "copy"):
        raise ValueError("未知重复导入策略")
    target = target or read_target()
    target.check()
    automatic = project is None
    if project is None:
        project = default_workspace(chat, target)
        if project.resolve() != project.absolute():
            raise ValueError("默认工作目录指向其他位置，请手动选择工作目录")
    elif not project.is_dir():
        raise ValueError("请选择有效的工作目录")
    project = project.resolve()
    # Keep the 0.7.x filename for conflict detection, never trust it as a target identity.
    original = project
    if automatic:
        key = chat.id or json.dumps(chat.messages, ensure_ascii=False)
        original = project.parent / hashlib.sha256(key.encode()).hexdigest()[:16]
    legacy = source_path(chat, original)
    scope = digest(target.scope, chat.source_account)
    folder = "chatgpt2codex-" + scope
    result = Result(chat.title, cwd=project, target=target)
    with AppServer(target) as server:
        check_server(server, target)
        history = server.call("externalAgentConfig/import/readHistories")
        matches = dict(matching_imports(history, legacy))
        if matches and policy == "skip":
            result.skipped = True
            result.note = "已有迁移记录，按选择跳过，未打开历史会话。"
            return result
        if policy == "copy":
            folder += "-copy-" + uuid.uuid4().hex[:16]
        # Read only. A switcher might have reassigned even a target-scoped thread.
        while folder in matches:
            tid = matches.pop(folder)
            thread = server.call("thread/read", threadId=tid, includeTurns=True)["thread"]
            if thread.get("modelProvider") == target.provider:
                result.thread_id = tid
                result.reused = True
                break
            result.note = "原会话的服务商已变化，已保留原件。"
            folder = "chatgpt2codex-" + digest(scope, tid)
        if not result.reused:
            target.check()
            if matches and not result.note:
                result.note = "已保留其他目标或旧版的会话。"
            if automatic:
                project.mkdir(parents=True, exist_ok=True)
            path = legacy.parent.with_name(folder) / legacy.name
            result.thread_id = migrate(server, path, chat, project)
            if any(e.get("target") == result.thread_id for batch in history["data"]
                   for e in batch.get("successes", [])):
                raise RuntimeError("迁移接口返回了已有会话，已停止，未改名或恢复。")
        tid = result.thread_id
        try:
            if not result.reused:
                thread = server.call("thread/read", threadId=tid, includeTurns=True)["thread"]
                if thread.get("modelProvider") != target.provider:
                    raise RuntimeError("新会话的服务商与确认目标不符，请勿续聊")
                server.call("thread/name/set", threadId=tid, name=chat.title)
                resumed = server.call("thread/resume", threadId=tid, excludeTurns=True)
                if resumed.get("modelProvider") != target.provider:
                    raise RuntimeError("恢复后的服务商与目标不符，请勿续聊")
                thread = server.call("thread/read", threadId=tid, includeTurns=True)["thread"]
                if not thread.get("canAcceptDirectInput"):
                    raise RuntimeError("续聊状态未通过校验")
            if canonical(thread["cwd"]) != canonical(project) or thread.get("modelProvider") != target.provider:
                raise RuntimeError("工作目录或服务商未通过校验")
            target.check()
            if not result.reused and thread.get("name") != chat.title:
                raise RuntimeError("会话标题未通过校验")
            actual = list(visible_messages(thread))
            expected = [(role, text.replace("\r\n", "\n")) for role, text in chat.messages]
            actual = [(role, text.replace("\r\n", "\n")) for role, text in actual]
            if actual[:len(expected)] != expected:
                raise RuntimeError("回读的消息内容或顺序不一致")
        except Exception as exc:
            result.error = f"已有导入记录，校验失败。{exc}"
    return result
