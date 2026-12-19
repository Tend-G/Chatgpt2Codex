"""One local browser request for sidebar titles or selected ChatGPT transcripts."""
from collections import deque
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from queue import SimpleQueue
import re
import secrets
from threading import Thread
from time import monotonic

from sources import from_messages
from attachments import Attachments

ADDRESS = ("127.0.0.1", 49736)
EXTENSION_ORIGIN = "chrome-extension://hmegobdmlmmhlogieolekdofehhnfdpf"
MAX_BYTES = 32 * 1024 * 1024
SIDEBAR = "@sidebar"
HISTORY = "@history"
HISTORY_STAGES = {"active": "普通会话", "archived": "归档会话", "projects": "项目列表", "project": "项目会话"}
HISTORY_ERRORS = {"login": "登录状态不可用", "denied": "访问受限", "limit": "请求频率受限",
                  "format": "返回格式异常", "missing": "返回记录不完整", "repeat": "分页重复",
                  "network": "网络或服务异常"}
AUTO_STATES = {
    "login": "登录失效，请重新登录 ChatGPT 后重试。",
    "limit": "请求受到限流，请稍后重试。",
    "interrupted": "读取中断，请检查网络及扩展版本。",
    "loading": "已连接扩展，正在等待会话加载…",
    "reading": "正在读取对话，请保持该标签页打开…",
    "changed": "浏览器账号、工作区或会话已变化，请刷新后重新选择。",
    "empty": "未等到完整会话。请确认已登录且有权查看，再重新粘贴链接。",
    "failed": "未能完整读取页面。请重新尝试或改用 ZIP 文件。",
    "large": "对话内容超过 32 MB，请改用 ZIP 文件。",
}
PRIVATE = re.compile(r"https://(?:chatgpt\.com|chat\.openai\.com)/"
                     r"(?:(g/g-[a-z0-9_-]+)/)?c/([a-z0-9_-]{8,128})/?(?:[?#]\S*)?", re.I)


def private_target(link):
    match = PRIVATE.fullmatch(link.strip())
    if not match:
        raise ValueError("请粘贴 ChatGPT 私人会话地址，例如 https://chatgpt.com/c/…")
    prefix, chat_id = match.groups()
    return "https://chatgpt.com/" + (prefix + "/" if prefix else "") + "c/" + chat_id, chat_id


def parse_sidebar(payload):
    if not isinstance(payload, list) or len(payload) > 5000:
        raise ValueError("无效的会话列表")
    entries = {}
    for item in payload:
        if not isinstance(item, dict) or not isinstance(item.get("title"), str):
            raise ValueError("无效的标题")
        path = item.get("path")
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError("无效的会话地址")
        url, chat_id = private_target("https://chatgpt.com" + path)
        title = " ".join(item["title"].split())[:200]
        entries.setdefault(chat_id, (title or "未命名会话", url))
    return list(entries.values())


def parse_history_page(payload):
    stage = HISTORY_STAGES.get(payload.get("stage"))
    error = payload.get("error")
    rows = payload.get("items")
    if (not stage or (error and error not in HISTORY_ERRORS)
            or not isinstance(rows, list) or len(rows) > 100):
        raise ValueError("无效的历史分页")
    counts = payload.get("counts")
    if counts is not None:
        if not isinstance(counts, dict) or type(counts.get("finished")) is not bool:
            raise ValueError("无效的分页状态")
        unique, total = counts.get("unique"), counts.get("total")
        if (type(unique) is not int or unique < 0 or
                total is not None and (type(total) is not int or total < 0)):
            raise ValueError("无效的历史数量")
        if counts["finished"] and total is not None and unique != total:
            error = error or "missing"
        counts = (unique, total, counts["finished"])
    page = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                or not re.fullmatch(r"[\w-]{8,128}", row["id"], re.ASCII)
                or not isinstance(row.get("title"), str)
                or not isinstance(row.get("project"), str)
                or type(row.get("archived")) is not bool):
            raise ValueError("无效的历史记录")
        title = " ".join(row["title"].split())[:200] or "未命名会话"
        project = " ".join(row["project"].split())[:150]
        page.append((row["id"], title, row["archived"], project))
    return stage, HISTORY_ERRORS.get(error, ""), page, counts


def parse_preview(payload, chat_id, *, structured=False):
    if not isinstance(payload, dict) or payload.get("id") != chat_id:
        raise ValueError("浏览器会话与链接不匹配")
    messages = payload.get("messages")
    if not isinstance(messages, list) or not all(
        isinstance(row, dict) and row.get("role") in ("user", "assistant")
        and isinstance(row.get("content"), str) and row["content"].strip() for row in messages
    ):
        raise ValueError("消息格式不正确")
    title = payload.get("title")
    if not isinstance(title, str):
        raise ValueError("缺少会话标题")
    chat = from_messages(messages, title[:200] or "私人会话", chat_id)
    if structured:
        data = json.dumps([chat.id, chat.messages], ensure_ascii=False, separators=(",", ":"))
        if payload.get("digest") != sha256(data.encode()).hexdigest():
            raise ValueError("会话正文校验失败")
        chat.warnings = ("已校验当前分支文本",)
        has_download = any(role == "assistant" and "sandbox:" in text and "/mnt/data/" in text
                           for role, text in chat.messages)
        if payload.get("omitted") or has_download:
            chat.files_skipped = not isinstance(payload.get("files"), list)
            chat.warnings += ("仅文字 · 未读取附件或其他非文本内容" if chat.files_skipped
                              else "未识别到可下载的非文本内容",)
        return chat
    chat.warnings = ("来自浏览器页面，请核对首尾消息及条数",)
    return chat


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data=None):
        body = json.dumps(data or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        server = self.server
        if (self.headers.get("Host") != "%s:%s" % server.server_address
                or self.headers.get("Origin") != EXTENSION_ORIGIN
                or self.headers.get_content_type() != "application/json"
                or server.chat is not None or server.list_done or server.finished):
            return self.reply(403)
        if self.path == "/prepare":
            if server.chat_id in (SIDEBAR, HISTORY) or server.batch:
                return self.reply(403)
            # The extension must already have the selected tab's ID to verify this challenge.
            return self.reply(200, {"nonce": server.nonce, "digest": server.digest})
        if self.path == "/claim":
            if (server.state or self.headers.get("X-Import-Marker") != server.digest
                    or self.headers.get("X-Chat-Id") != server.chat_id):
                return self.reply(403)
            server.state = "loading"
            server.last_activity = monotonic()
            grant = {"nonce": server.nonce}
            if server.assets:
                grant["download"] = True
            if server.structured:
                grant["source"] = server.source_account
            return self.reply(200, grant)
        if self.headers.get("X-Import-Nonce") != server.nonce:
            return self.reply(403)
        if self.path == "/state":
            state = self.headers.get("X-Import-State")
            if not server.state or state not in AUTO_STATES:
                return self.reply(400)
            server.state = state
            server.last_activity = monotonic()
            if server.structured and state in ("login", "limit", "interrupted", "changed"):
                server.finished = True
                return self.reply(200)
            if server.batch and state in ("failed", "empty", "large"):
                return self.reply(200, server.advance(None))
            return self.reply(200)
        endpoint = {SIDEBAR: "/sidebar", HISTORY: "/history"}.get(server.chat_id, "/preview")
        if self.path == "/asset" and server.assets and server.state == "reading":
            endpoint = "/asset"
        if self.path != endpoint:
            return self.reply(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= (1024 * 1024 if endpoint == "/asset" else MAX_BYTES):
                return self.reply(413)
            body = self.rfile.read(size)
            if len(body) != size:
                return self.reply(400)
            payload = json.loads(body)
            if endpoint == "/asset":
                server.last_activity = monotonic()
                try:
                    server.assets.receive(payload)
                except (ValueError, OSError):
                    return self.reply(200, {"failed": True})
                return self.reply(200)
            if endpoint != "/preview":
                if not server.state or not isinstance(payload, dict) or type(payload.get("done")) is not bool:
                    return self.reply(400)
                if endpoint == "/history":
                    source = payload.get("source", "")
                    if not isinstance(source, str) or (source and not re.fullmatch("[0-9a-f]{64}", source)):
                        return self.reply(400)
                    if server.source_account and source != server.source_account:
                        return self.reply(403)
                    server.source_account = source
                    server.pages.put(parse_history_page(payload))
                    server.last_activity = monotonic()
                else:
                    server.entries = parse_sidebar(payload.get("items"))
                server.list_done = payload["done"]
            else:
                try:
                    chat = parse_preview(payload, server.chat_id, structured=server.structured)
                    if server.structured and payload.get("source", "") != server.source_account:
                        server.state, server.finished = "changed", True
                        return self.reply(403)
                    chat.source_account = server.source_account
                    if server.assets:
                        server.assets.attach(chat, payload.get("files"))
                except ValueError:
                    if server.structured and isinstance(payload, dict) and payload.get("id") == server.chat_id:
                        return self.reply(200, server.advance(None))
                    raise
                if server.batch:
                    return self.reply(200, server.advance(chat))
                server.chat = chat
        except (ValueError, TypeError, RecursionError):
            return self.reply(400)
        self.reply(200)


class PreviewServer(HTTPServer):
    allow_reuse_address = False

    def arm(self, chat_id):
        self.last_activity = monotonic()
        self.state = ""
        self.chat_id = chat_id
        self.assets = Attachments(self.download_dir, chat_id) if self.download_dir else None
        self.nonce = secrets.token_hex(24)
        self.digest = sha256(f"{self.nonce}:{chat_id}".encode()).hexdigest()

    def advance(self, chat):
        # Only the desktop selection determines the next URL. Rotate the nonce for each page.
        self.results.append(chat)
        if not self.pending:
            self.finished = True
            return {}
        url, chat_id = self.pending.popleft()
        self.arm(chat_id)
        return {"next": url + "#chatgpt2codex=" + self.digest}

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(3)
        return client, address


@contextmanager
def listen(chat_id, address=ADDRESS, *, remaining=None, structured=False, download_dir=None, source_account=""):
    if source_account and not re.fullmatch("[0-9a-f]{64}", source_account):
        raise ValueError("来源标识无效")
    with PreviewServer(address, Receiver) as server:
        server.source_account = source_account
        server.chat = None
        server.entries = []
        server.pages = SimpleQueue()
        server.list_done = False
        server.batch = remaining is not None
        server.structured = structured
        server.download_dir = download_dir if structured and chat_id not in (SIDEBAR, HISTORY) else None
        if server.download_dir and source_account:
            server.download_dir = server.download_dir / source_account[:16]
        server.results = []
        server.finished = False
        server.pending = deque(private_target(url) for url in (remaining or []))
        server.arm(chat_id)
        thread = Thread(target=server.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
