"""Receive one selected conversation's files and bind them to visible messages."""
import base64
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import NamedTuple
from urllib.parse import unquote

MAX_FILE = 64 * 1024 * 1024
IMAGES = {".png", ".jpg", ".webp", ".gif"}
DOCUMENTS = {".pdf", ".txt", ".csv", ".md", ".json", ".docx", ".xlsx", ".pptx",
             ".mp3", ".wav", ".mp4", ".zip", ".xml", ".rtf", ".tsv", ".log"}
ERRORS = {"large": "超过 64 MB", "missing": "文件不存在或已过期", "denied": "无访问权限",
          "disk": "校验或保存失败", "unsupported": "无法识别附件", "origin": "不支持的下载地址",
          "network": "网络异常", "format": "返回格式异常", "empty": "空文件",
          "size": "文件长度不匹配", "unavailable": "服务端未提供下载"}


def safe_name(name):
    base = re.split(r"[\\/]", name)[-1]
    return re.sub(r"[^\w.\-]+", "_", base).strip(" .")[-80:] or "attachment"


def filename(name, data):
    clean = Path(safe_name(name))
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]", clean.name.split(".")[0], re.I):
        clean = Path("_" + clean.name)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = ".png"
    elif data.startswith(b"\xff\xd8\xff"):
        ext = ".jpg"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        ext = ".gif"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        ext = ".webp"
    elif data.startswith(b"%PDF-"):
        ext = ".pdf"
    else:
        ext = clean.suffix.lower()
        if ext not in DOCUMENTS:
            return clean.name + ".bin"
    return clean.stem + ext


class Missing(NamedTuple):
    index: int
    name: str
    error: str

    def reference(self):
        return f"附件未下载 · {self.name} · {ERRORS.get(self.error, '暂时不可用')}"


def link_target(path):
    target = path.as_posix()
    if any(c in target for c in " ()"):
        target = f"<{target}>"
    return target


def reference(path):
    kind = "本地图片" if path.suffix in IMAGES else "本地附件"
    return f"{kind} [{path.name}]({link_target(path)})"


# The extension only supplies the basename. Match within the same assistant
# message, skipping Markdown code, and never guess between duplicate names.
SANDBOX_LINK = re.compile(
    r"```[\s\S]*?(?:```|\Z)|~~~[\s\S]*?(?:~~~|\Z)|`[^`\n]*`"
    r"|!?\[(?P<label>[^\[\]\n]*)\]\(sandbox:(?://[\w.-]*)?"
    r"(?P<path>/mnt/data/[^)\n<>]+)\)"
)


def replace_download(text, name, path):
    def replace(match):
        if not match["path"] or unquote(match["path"]).rsplit("/", 1)[-1] != name:
            return match[0]
        if path is None:
            return match["label"]
        return f"[{match['label'] or safe_name(name)}]({link_target(path)})"

    return SANDBOX_LINK.sub(replace, text)


def update_summary(chat):
    chat.warnings = chat.warnings[:1] + (f"本地文件 {len(chat.files)} 个 · 未下载 {len(chat.missing)} 项",)


def restore(chat, position, source, root):
    missing = chat.missing[position]
    role, text = chat.messages[missing.index]
    before, marker, after = text.rpartition("\n\n" + missing.reference())
    if not marker:
        raise ValueError("找不到原消息中的附件标记")
    with source.open("rb") as f:
        data = f.read(MAX_FILE + 1)
    if not data or len(data) > MAX_FILE:
        raise ValueError("文件为空或超过 64 MB")
    path = Attachments(root, chat.id).save(source.name, data, sha256(data).hexdigest())
    chat.messages[missing.index] = role, before + "\n\n" + reference(path) + after
    chat.files = tuple(dict.fromkeys((*chat.files, path)))
    chat.missing = chat.missing[:position] + chat.missing[position + 1:]
    update_summary(chat)


class Attachments:
    def __init__(self, root, chat_id):
        self.chat_id = chat_id
        self.folder = root.absolute() / sha256(chat_id.encode()).hexdigest()[:16]
        self.saved = {}
        self.slot = -1
        self.data = bytearray()

    def receive(self, chunk):
        if not isinstance(chunk, dict) or chunk.get("id") != self.chat_id:
            raise ValueError("附件会话不匹配")
        slot, offset = chunk.get("slot"), chunk.get("offset")
        if (type(slot) is not int or slot < 0 or type(offset) is not int
                or not isinstance(chunk.get("name"), str) or not isinstance(chunk.get("data"), str)):
            raise ValueError("附件格式不正确")
        if slot > self.slot and offset == 0:
            self.data.clear()
            self.slot = slot
        if slot != self.slot or slot in self.saved or offset != len(self.data):
            raise ValueError("附件分块顺序异常")
        part = base64.b64decode(chunk["data"], validate=True)
        if not part or len(part) > 512 * 1024 or offset + len(part) > MAX_FILE:
            raise ValueError("附件大小异常")
        self.data.extend(part)
        if chunk.get("digest"):
            digest = sha256(self.data).hexdigest()
            if digest != chunk["digest"]:
                raise ValueError("附件摘要不匹配")
            self.saved[slot] = self.save(chunk["name"], self.data, digest)
            self.data.clear()

    def save(self, name, data, digest):
        # Codex uses the actual basename for assistant file cards.
        path = self.folder / digest[:16] / filename(name, data)
        if path.resolve() != path:
            raise ValueError("附件路径异常")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.stat().st_size != len(data) or sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError("已有文件内容不同")
        else:
            temp = NamedTemporaryFile(dir=path.parent, delete=False)
            tmp = Path(temp.name)
            try:
                with temp:
                    temp.write(data)
                tmp.rename(path)
            finally:
                tmp.unlink(missing_ok=True)
        return path

    def attach(self, chat, rows):
        if not isinstance(rows, list):
            chat.files_skipped = True
            chat.warnings += ("附件未读取，请更新扩展",)
            return
        if not rows:
            return
        names = Counter()
        for slot, row in enumerate(rows):
            if not isinstance(row, dict) or row.get("slot") != slot:
                raise ValueError("附件序号不正确")
            index = row.get("index")
            if type(index) is not int or not 0 <= index < len(chat.messages):
                raise ValueError("附件消息不匹配")
            name = row.get("name", "attachment")
            if not isinstance(name, str):
                raise ValueError("附件名称不正确")
            names[index, name] += 1

        paths, failures = [], []
        for slot, row in enumerate(rows):
            index, name = row["index"], row.get("name", "attachment")
            role, text = chat.messages[index]
            path = self.saved.get(slot)
            if path:
                paths.append(path)
            if role == "assistant" and names[index, name] == 1 and "sandbox:" in text:
                updated = replace_download(text, name, path)
                if path and updated != text:
                    chat.messages[index] = role, updated
                    continue
                text = updated
            if path:
                ref = reference(path)
            else:
                missing = Missing(index, safe_name(name), row.get("error", "disk"))
                failures.append(missing)
                ref = missing.reference()
            chat.messages[index] = role, text + "\n\n" + ref
        chat.files = tuple(dict.fromkeys(paths))
        chat.missing = tuple(failures)
        update_summary(chat)
