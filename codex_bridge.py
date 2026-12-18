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
    def __init__(self):
        self.proc = subprocess.Popen(
            [find_codex(), "app-server", "--listen", "stdio://"],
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


def default_workspace(chat: Conversation):
    # The session migration API requires a real cwd, even without a sidebar project.
    key = chat.id or json.dumps(chat.messages, ensure_ascii=False)
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChatGPT2Codex" / "workspaces"
    return base / hashlib.sha256(key.encode()).hexdigest()[:16]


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


def import_chat(chat: Conversation, project: Path | None = None):
    if project is None:
        project = default_workspace(chat)
        if project.resolve() != project.absolute():
            raise ValueError("默认工作目录指向其他位置，请手动选择工作目录")
        project.mkdir(parents=True, exist_ok=True)
    project = project.resolve(strict=True)
    if not project.is_dir():
        raise ValueError("请选择有效的工作目录")
    path = source_path(chat, project)
    result = Result(chat.title, cwd=project)
    with AppServer() as server:
        history = server.call("externalAgentConfig/import/readHistories")
        for batch in history["data"]:
            for entry in batch.get("successes", []):
                if entry.get("itemType") == "SESSIONS" and canonical(entry["source"]) == canonical(path):
                    result.thread_id = entry["target"]
                    result.reused = True
                    break
            if result.reused:
                break
        if not result.reused:
            result.thread_id = migrate(server, path, chat, project)
        tid = result.thread_id
        try:
            if not result.reused:
                server.call("thread/name/set", threadId=tid, name=chat.title)
            server.call("thread/resume", threadId=tid, excludeTurns=True)
            thread = server.call("thread/read", threadId=tid, includeTurns=True)["thread"]
            if canonical(thread["cwd"]) != canonical(project) or not thread.get("canAcceptDirectInput"):
                raise RuntimeError("项目路径或续聊状态未通过校验")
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
