"""Read the visible text branch of ChatGPT exports without extracting ZIP members."""
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import ijson
from attachments import Missing


@dataclass
class Conversation:
    id: str
    title: str
    updated: float
    messages: list[tuple[str, str]]
    warnings: tuple[str, ...] = ()
    archived: bool = False
    project: str = ""
    files: tuple[Path, ...] = ()
    missing: tuple[Missing, ...] = ()
    files_skipped: bool = False
    source_account: str = ""

    @property
    def file_errors(self):
        return tuple(item.error for item in self.missing)

    @property
    def date(self):
        try:
            return datetime.fromtimestamp(self.updated).strftime("%Y-%m-%d") if self.updated else ""
        except (OverflowError, OSError, ValueError):
            return ""


def parse_chat(chat):
    nodes = chat.get("mapping")
    if not isinstance(nodes, dict) or not nodes:
        raise ValueError("缺少对话树")
    notes = set()
    key = chat.get("current_node")
    if not key:
        # Some exports omit current_node. Pick the newest leaf, never flatten sibling replies.
        leaves = [k for k, node in nodes.items() if not node.get("children")]
        key = max(leaves, key=lambda k: float((nodes[k].get("message") or {}).get("create_time") or 0))
        notes.add("无当前分支标记，已选择最新分支")

    seen = set()
    messages = []
    while key is not None:
        if key in seen or key not in nodes:
            raise ValueError("对话分支断裂或存在循环")
        seen.add(key)
        node = nodes[key]
        key = node.get("parent")
        msg = node.get("message") or {}
        meta = msg.get("metadata") or {}
        role = (msg.get("author") or {}).get("role")
        if role not in ("user", "assistant") or meta.get("is_visually_hidden_from_conversation"):
            continue
        if msg.get("recipient") not in (None, "all") or msg.get("channel") in ("analysis", "commentary"):
            continue
        body = msg.get("content") or {}
        kind = body.get("content_type", "text")
        if kind not in ("text", "multimodal_text", "code"):
            notes.add("已忽略非文本消息")
            continue
        parts = body.get("parts") or [body.get("text", "")]
        if not isinstance(parts, list):
            raise ValueError("无效的消息内容")
        strings = [part for part in parts if isinstance(part, str)]
        if len(parts) != len(strings) or meta.get("attachments"):
            notes.add("图片或附件未迁移")
        text = "\n".join(strings).strip()
        if text:
            messages.append((role, text))
    messages.reverse()
    if not messages or messages[0][0] != "user":
        raise ValueError("没有以用户提问开始的可导入文本")
    title = " ".join(str(chat.get("title") or "未命名会话").split()) or "未命名会话"
    project = chat.get("project_name") or chat.get("project_id")
    if not project and str(chat.get("gizmo_id", "")).startswith("g-p-"):
        project = chat["gizmo_id"]
    return Conversation(str(chat.get("conversation_id") or chat.get("id") or ""),
                        title, float(chat.get("update_time") or chat.get("create_time") or 0),
                        messages, tuple(sorted(notes)), chat.get("is_archived") is True,
                        str(project or "")[:150])


def read_export(path: Path, progress=lambda _: None):
    chats, skipped = [], 0
    with zipfile.ZipFile(path) as archive:
        members = [m for m in archive.infolist()
                   if re.fullmatch(r"conversations(?:[-_]\d+)?\.json", Path(m.filename).name, re.I)
                   and "__MACOSX/" not in m.filename]
        if not members:
            raise ValueError("未找到 conversations.json 或编号分片。请打开 ChatGPT 官方导出 ZIP。")
        for index, member in enumerate(members, 1):
            with archive.open(member) as stream:
                for raw in ijson.items(stream, "item"):
                    try:
                        chats.append(parse_chat(raw))
                    except (ValueError, TypeError, AttributeError, OverflowError):
                        skipped += 1
                    if (len(chats) + skipped) % 100 == 0:
                        progress(f"读取文件 {index}/{len(members)}  ·  已找到 {len(chats)} 个会话")
    if not chats:
        raise ValueError(f"未找到可导入的文本会话，跳过 {skipped} 个空白、无效或非文本会话。")
    chats.sort(key=lambda c: c.updated, reverse=True)
    return chats, skipped
