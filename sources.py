"""Convert local transcripts and public ChatGPT shares to the same preview as ZIP exports."""
from itertools import chain
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

import ijson

from archive import Conversation, parse_chat, read_export


EXTENSIONS = {".zip", ".md", ".markdown", ".json"}
USER_NAMES = ("user", "human", "you", "you said", "用户", "我", "你", "你说", "我说", "提问")
ASSISTANT_NAMES = ("assistant", "ai", "chatgpt", "chatgpt said", "chatgpt 说", "chatgpt说", "助手", "回答")
ROLE = re.compile(
    r"^ {0,3}(?:#{1,6}\s+)?(?:\d+[.)、]?\s+)?(?:\*\*)?"
    r"(" + "|".join(USER_NAMES + ASSISTANT_NAMES) + r")"
    r"(?:\*\*)?\s*(?:[:：](?:\*\*)?\s*(.*))?$", re.I)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def make_chat(title, messages, chat_id="", notes=()):
    if not messages or messages[0][0] != "user":
        raise ValueError("会话需要以用户的文本消息开始。")
    return Conversation(str(chat_id or ""), " ".join(title.split()) or "未命名会话",
                        0, messages, tuple(notes))


def parse_markdown(text, filename):
    """Only split role labels outside fenced code blocks."""
    title = filename
    messages = []
    lines = []
    role = None
    fence = None

    def flush():
        body = "\n".join(lines).strip()
        if role and body:
            messages.append((role, body))
        lines.clear()

    for line in text.splitlines():
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
        elif (match := ROLE.fullmatch(line.rstrip())) and (
                match[2] is not None or line.lstrip().startswith(("#", "**"))):
            flush()
            role = "user" if match[1].lower() in USER_NAMES else "assistant"
            lines.append(match[2] or "")
            continue
        elif not role and line.startswith("# "):
            title = line[2:].strip()
        lines.append(line)
    flush()
    if role is None and text.strip():
        return make_chat(title, [("user", text.strip())], notes=["未识别角色标记，全文作为一条用户消息"])
    return make_chat(title, messages)


def from_messages(rows, title, chat_id=""):
    messages = []
    notes = set()
    for row in rows:
        if not isinstance(row, dict) or "role" not in row:
            raise ValueError("JSON 消息必须包含 role 和 content。")
        name = str(row["role"]).strip().lower()
        if name in ("system", "developer", "tool", "function"):
            continue
        if name not in USER_NAMES + ASSISTANT_NAMES:
            raise ValueError("无法识别消息角色，请使用 user 或 assistant。")
        content = row.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, str):
                    parts.append(part)
                elif (isinstance(part, dict) and part.get("type") in ("text", "input_text", "output_text")
                      and isinstance(part.get("text"), str)):
                    parts.append(part["text"])
                else:
                    notes.add("已忽略非文本内容")
            content = "\n".join(parts)
        if not isinstance(content, str):
            raise ValueError("JSON 消息的 content 需要是文本或文本片段数组。")
        if content.strip():
            messages.append(("user" if name in USER_NAMES else "assistant", content.strip()))
    return make_chat(title, messages, chat_id, sorted(notes))


def read_json(path):
    with path.open("rb") as stream:
        if stream.peek(3).startswith(b"\xef\xbb\xbf"):
            stream.read(3)
        while stream.peek(1)[:1].isspace():
            stream.read(1)
        if stream.peek(1).startswith(b"["):
            # An official conversations.json can be large. Keep one raw conversation at a time.
            items = ijson.items(stream, "item")
            first = next(items, None)
            rows = chain([first], items)
            if isinstance(first, dict) and "role" in first:
                return [from_messages(rows, path.stem)], 0
        else:
            obj = json.load(stream)
            if not isinstance(obj, dict):
                raise ValueError("需要会话对象或消息数组。")
            rows = obj.get("conversations", [obj])
            if not isinstance(rows, list):
                raise ValueError("conversations 需要是会话数组。")

        chats, skipped = [], 0
        for row in rows:
            try:
                if isinstance(row, dict) and "mapping" in row:
                    chats.append(parse_chat(row))
                elif isinstance(row, dict) and isinstance(row.get("messages"), list):
                    chats.append(from_messages(row["messages"], str(row.get("title") or path.stem),
                                               row.get("conversation_id") or row.get("id")))
                else:
                    raise ValueError("需要 ChatGPT 导出数据，或带有 messages 数组的会话。")
            except (ValueError, TypeError, AttributeError, OverflowError):
                skipped += 1
        if not chats:
            raise ValueError("未找到有效会话。请使用官方导出 JSON 或包含 role 和 content 的消息数组。")
        return chats, skipped


def read_files(paths, progress=lambda _: None):
    chats, skipped = [], 0
    for index, path in enumerate(paths, 1):
        progress(f"正在读取文件 {index} / {len(paths)}")
        ext = path.suffix.lower()
        try:
            if ext == ".zip":
                batch, count = read_export(path, progress)
            elif ext == ".json":
                batch, count = read_json(path)
            elif ext in (".md", ".markdown"):
                batch, count = [parse_markdown(path.read_text(encoding="utf-8-sig"), path.stem)], 0
            else:
                raise ValueError("仅支持 ZIP、Markdown 和 JSON 文件。")
        except (ijson.JSONError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path.name} 的 JSON 格式有误，请检查文件是否完整。") from exc
        except UnicodeError as exc:
            raise ValueError(f"请将 {path.name} 保存为 UTF-8。") from exc
        except ValueError as exc:
            raise ValueError(f"{path.name}：{exc}") from exc
        chats.extend(batch)
        skipped += count
    chats.sort(key=lambda c: c.updated, reverse=True)
    return chats, skipped


SHARE = re.compile(r"https://(?:chatgpt\.com|chat\.openai\.com)/share/"
                   r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/?(?:[?#]\S*)?", re.I)
MAX_SHARE_BYTES = 32 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_share(link):
    match = SHARE.fullmatch(link.strip())
    if not match:
        raise ValueError("请粘贴完整的 https://chatgpt.com/share/… 公开分享链接。")
    # Construct a fixed public endpoint. Never forward query parameters or browser credentials.
    url = "https://chatgpt.com/backend-api/share/" + match[1].lower()
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "ChatGPT2Codex/0.2"})
    fallback = "请检查分享是否仍有效，或改用 ZIP、Markdown 或 JSON 文件。"
    try:
        with build_opener(NoRedirect()).open(request, timeout=25) as response:
            data = response.read(MAX_SHARE_BYTES + 1)
    except HTTPError as exc:
        exc.close()
        raise ValueError(f"分享链接无法访问（HTTP {exc.code}）。{fallback}") from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise ValueError("连接 ChatGPT 失败，请检查网络连接或稍后重试。") from exc
    if len(data) > MAX_SHARE_BYTES:
        raise ValueError("分享内容超过 32 MB，请改用本地文件。")
    try:
        raw = json.loads(data)
        if not raw.get("mapping") and raw.get("linear_conversation"):
            nodes = raw["linear_conversation"]
            raw["mapping"] = {node["id"]: node for node in nodes}
            raw["current_node"] = nodes[-1]["id"]
        chat = parse_chat(raw)
    except (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError) as exc:
        raise ValueError("未能读取公开分享的对话文本。" + fallback) from exc
    return [chat], 0
