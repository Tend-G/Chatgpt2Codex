"""ChatGPT2Codex desktop importer."""
import os
import shutil
import sys
from html import escape
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer, QRectF, QUrl
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QIcon, QFont, QTextCursor, QDesktopServices, QImageReader
from PySide6.QtWidgets import (
    QApplication, QWidget, QMainWindow, QPushButton, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QVBoxLayout, QHBoxLayout, QFrame, QFileDialog, QMessageBox,
    QTextBrowser, QSplitter, QStackedWidget, QDialog, QStyle, QStyledItemDelegate, QComboBox,
)

from sources import EXTENSIONS, SHARE, read_files, read_share
from private_link import AUTO_STATES, HISTORY, HISTORY_STAGES, PRIVATE, SIDEBAR, listen, private_target
from codex_bridge import import_chat, Result
from targets import current_home, read_target
from attachments import IMAGES, restore

TEAL = "#097767"
ATTACHMENTS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChatGPT2Codex" / "attachments"
INK = "#182e32"
FADE = "#65777b"
CATEGORIES = ["全部会话", "普通会话", "已归档", "项目会话"]


def matches_category(index, archived, project):
    return (True, not archived and not project, archived, bool(project))[index]


STYLE = """
QWidget {font: 10pt "Microsoft YaHei UI"; color:#182e32;}
QMainWindow,QDialog {background:#f4f7f7;}
QFrame#panel {background:white; border:1px solid #dde5e5; border-radius:14px;}
QLabel#brand {font-size:20px; font-weight:700;}
QLabel#heading {font-size:17px; font-weight:600;}
QLabel#hint {font-size:13px; color:#65777b;}
QLabel#tag {font-size:12px; font-weight:bold; color:#097767; background:#e3f4ef;
            border-radius:9px; padding:3px 9px;}
QLabel#hero {font-size:23px; font-weight:600;}
QLineEdit {background:#f6f8f9; border:1px solid #e2e8e9; border-radius:9px;
           padding:9px 12px; selection-background-color:#097767;}
QLineEdit:focus {border:1px solid #249986;}
QPushButton {background:white; border:1px solid #cfdcdb; border-radius:9px;
             padding:9px 16px; font-weight:600;}
QPushButton:hover {background:#eff8f5; border-color:#7db7ac;}
QPushButton:pressed {background:#d9f0e9;}
QPushButton#action {background:#097767; color:white; border:1px solid #097767;
                     padding:10px 22px;}
QPushButton#action:hover {background:#09665a;}
QPushButton#link {background:transparent; border:0; color:#097767; padding:4px; font-size:13px;}
QPushButton#link:hover {color:#054c43; text-decoration:underline;}
QPushButton:disabled,QPushButton#link:disabled {color:#a1afaf;}
QPushButton#action:disabled {background:#dce5e4; color:#859693; border-color:#dce5e4;}
QListWidget,QTextBrowser {border:0; background:white; alternate-background-color:#f4f8f7; outline:0;}
QListWidget::item {padding:10px; border-radius:8px;}
QListWidget::item:selected {background:#e3f4ef; color:#097767;}
QScrollBar:vertical {width:9px; background:transparent;}
QScrollBar::handle:vertical {background:#cedbd9; min-height:36px; border-radius:4px;}
QScrollBar::sub-line:vertical,QScrollBar::add-line:vertical {height:0px;}
QSplitter::handle {background:transparent;}
QToolTip {background:#183f3a; color:white; padding:5px;}
"""


def label(text="", name="hint"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    return widget


def button(text, slot, name=""):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setCursor(Qt.PointingHandCursor)
    widget.clicked.connect(slot)
    return widget


def panel():
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    return frame, layout


def artwork(logo=False):
    size = QSize(44, 44) if logo else QSize(212, 120)
    canvas = QPixmap(size * 2)
    canvas.setDevicePixelRatio(2)
    canvas.fill(Qt.transparent)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    if not logo:
        p.setBrush(QColor("#e6f6f1"))
        p.drawEllipse(18, 9, 176, 104)
        p.translate(108, 65)
        p.rotate(-9)
        p.setBrush(QColor("#b1dcd2"))
        p.drawRoundedRect(-58, -41, 85, 75, 12, 12)
        p.setPen(QPen(QColor("#92c7ba"), 1.5))
        p.setBrush(QColor("white"))
        p.drawRoundedRect(-49, -48, 84, 77, 10, 10)
        p.setPen(QPen(QColor("#a6c9c2"), 4, Qt.SolidLine, Qt.RoundCap))
        for i, length in enumerate((45, 55, 37)):
            p.drawLine(-33, -28 + i * 13, length - 33, -28 + i * 13)
        p.rotate(9)
        p.translate(2, -14)
        p.scale(1.27, 1.27)
        p.setPen(Qt.NoPen)
    p.setBrush(QColor(TEAL))
    p.drawRoundedRect(0, 0, 44, 44, 12, 12)
    p.setPen(QPen(QColor("white"), 2.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawRoundedRect(QRectF(9, 11, 25, 19), 5, 5)
    p.drawLine(14, 30, 14, 34)
    p.drawLine(14, 34, 20, 30)
    p.drawLine(16, 21, 27, 21)
    p.drawLine(23, 17, 27, 21)
    p.drawLine(23, 25, 27, 21)
    p.end()
    return canvas


class ChatRow(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(180, 68)

    def paint(self, p, option, index):
        chat = index.data(Qt.UserRole)
        rect = option.rect.adjusted(0, 2, -2, -2)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if option.state & QStyle.State_Selected:
            p.setBrush(QColor("#e4f5ef"))
            p.drawRoundedRect(rect, 9, 9)
        elif option.state & QStyle.State_MouseOver:
            p.setBrush(QColor("#f4f8f7"))
            p.drawRoundedRect(rect, 9, 9)
        x, y = rect.left() + 11, rect.top()
        checked = index.data(Qt.CheckStateRole) in (Qt.Checked, Qt.Checked.value)
        p.setBrush(QColor(TEAL if checked else "white"))
        p.setPen(QPen(QColor(TEAL if checked else "#aabbba"), 1.3))
        p.drawRoundedRect(x, y+24, 16, 16, 4, 4)
        if checked:
            p.setPen(QPen(QColor("white"), 2))
            p.drawLine(x+4, y+32, x+7, y+35)
            p.drawLine(x+7, y+35, x+13, y+28)
        p.setPen(QColor(INK))
        font = QFont(option.font)
        font.setPixelSize(14)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        p.drawText(x+29, y+26, p.fontMetrics().elidedText(chat.title, Qt.ElideRight, rect.width()-50))
        font.setPixelSize(12)
        font.setWeight(QFont.Normal)
        p.setFont(font)
        p.setPen(QColor(FADE))
        meta = "    ".join(filter(None, [f"项目 · {chat.project}" if chat.project else "",
                                        "归档" if chat.archived else "", chat.date,
                                        f"{len(chat.messages)} 条消息"]))
        p.drawText(x+29, y+47, p.fontMetrics().elidedText(meta, Qt.ElideRight, rect.width()-50))
        p.restore()

    def editorEvent(self, event, model, option, index):
        if event.type() == event.Type.MouseButtonRelease and event.button() == Qt.LeftButton:
            if event.position().x() < option.rect.left() + 38:
                checked = index.data(Qt.CheckStateRole) in (Qt.Checked, Qt.Checked.value)
                return model.setData(index, Qt.Unchecked if checked else Qt.Checked, Qt.CheckStateRole)
        elif event.type() == event.Type.KeyPress and event.key() == Qt.Key_Space:
            return super().editorEvent(event, model, option, index)
        return False


class Job(QThread):
    progress = Signal(str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, task):
        super().__init__()
        self.task = task

    def run(self):
        try:
            self.done.emit(self.task(self.progress.emit))
        except Exception as exc:
            self.failed.emit("处理失败，请检查文件或 Codex 配置。\n" + str(exc)[:350])


def extension_folder():
    source = Path(__file__).resolve().parent / "browser_extension"
    if not getattr(sys, "frozen", False):
        return source
    # A PyInstaller one-file extraction directory disappears when the application exits.
    folder = Path(os.environ["LOCALAPPDATA"]) / "ChatGPT2Codex" / "browser-extension-0.8.0"
    if not folder.exists():
        shutil.copytree(source, folder)
    return folder


def open_extension(parent):
    try:
        folder = extension_folder()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.information(parent, "扩展文件夹", str(folder))
    except OSError as exc:
        QMessageBox.warning(parent, "无法准备扩展", str(exc))


class ShareDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("从 ChatGPT 链接读取")
        self.setMinimumWidth(570)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        layout.addWidget(label("粘贴私人会话或公开分享链接", "heading"))
        self.link = QLineEdit()
        self.link.setPlaceholderText("https://chatgpt.com/c/…  或  https://chatgpt.com/share/…")
        self.link.setClearButtonEnabled(True)
        layout.addWidget(self.link)
        self.tip = label()
        layout.addWidget(self.tip)
        self.setup, help_box = panel()
        help_box.addWidget(label("首次设置或升级至 0.8.0", "heading"))
        help_box.addWidget(label("1. 在已登录 ChatGPT 的默认浏览器中打开扩展管理页。\n    Chrome 使用 chrome://extensions，Edge 使用 edge://extensions。\n2. 移除旧版 ChatGPT2Codex 扩展，开启「开发者模式」。\n3. 点击「加载已解压的扩展程序」，选择下方文件夹。\n4. 允许扩展在 chatgpt.com 上运行。设置完成后无需点击扩展。"))
        help_box.addWidget(button("打开 0.8.0 扩展文件夹", lambda: open_extension(self)), 0, Qt.AlignLeft)
        layout.addWidget(self.setup)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        self.submit = button("读取会话", self.accept, "action")
        self.submit.setDefault(True)
        self.previous_text = ""
        self.auto_open = QTimer(self, singleShot=True, interval=250)
        self.auto_open.timeout.connect(self.accept)
        self.link.textEdited.connect(self.edited)
        self.link.textChanged.connect(self.update_link)
        self.update_link("")
        actions.addWidget(self.submit)
        layout.addLayout(actions)

    def edited(self, text):
        self.auto_open.stop()
        # A bulk edit (keyboard or context-menu paste) can start an import. Single
        # keystrokes must never submit a partially typed conversation ID.
        prefix = os.path.commonprefix([self.previous_text, text])
        if len(text) - len(prefix) > 1 and PRIVATE.fullmatch(text.strip()):
            self.auto_open.start()
        self.previous_text = text

    def update_link(self, text):
        text = text.strip()
        private = PRIVATE.fullmatch(text)
        public = SHARE.fullmatch(text)
        self.setup.setVisible(not public)
        self.submit.setEnabled(bool(private or public))
        self.submit.setText("打开浏览器并预览" if private else "读取会话")
        if public:
            self.tip.setText("将连接 ChatGPT 读取已公开的分享，然后在本机预览。")
        elif private or not text:
            self.tip.setText("粘贴完整私人链接后将自动打开浏览器，并在这里显示预览。\n仅读取这次指定的会话，导入 Codex 前仍需你确认。")
        else:
            self.tip.setText("请使用完整的 ChatGPT 会话链接（/c/…）或公开分享链接（/share/…）。")
        self.adjustSize()


class BrowserPicker(QDialog):
    def __init__(self, parent, server):
        super().__init__(parent)
        self.setWindowTitle("从浏览器选择会话")
        self.resize(660, 580)
        self.server = server
        self.history = server.chat_id == HISTORY
        self.by_id = {}
        self.issues = set()
        self.index_counts = {}
        self.finished_projects = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("ChatGPT 账号历史" if self.history else "ChatGPT 侧栏会话", "heading"))
        self.account = label()
        top.addWidget(self.account)
        top.addStretch()
        top.addWidget(button("切换到侧栏" if self.history else "切换到账号历史", lambda: self.done(3), "link"))
        top.addWidget(button("刷新列表", lambda: self.done(2), "link"))
        layout.addLayout(top)
        layout.addWidget(label("分页读取当前工作区的普通、归档和项目会话。仅在选中后读取正文。"
                               if self.history else "仅列出当前账号侧栏中加载的会话。勾选后点击「读取选中」，才会读取正文。"))
        frame, box = panel()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索标题或项目名称" if self.history else "搜索会话标题")
        search_bar = QHBoxLayout()
        search_bar.addWidget(self.search, 1)
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        self.category.setMinimumSize(120, 36)
        self.category.setVisible(self.history)
        search_bar.addWidget(self.category)
        box.addLayout(search_bar)
        self.status = label("正在连接默认浏览器中的 ChatGPT 扩展…")
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        self.warning = label()
        self.warning.setStyleSheet("color:#9b5010")
        self.warning.setWordWrap(True)
        self.warning.hide()
        box.addWidget(self.warning)
        self.rows = QListWidget()
        self.rows.setUniformItemSizes(True)
        self.rows.setAlternatingRowColors(True)
        box.addWidget(self.rows, 1)
        self.setup = label("请在已登录 ChatGPT 的默认浏览器打开扩展管理页。\nChrome 使用 chrome://extensions，Edge 使用 edge://extensions。\n首次使用或升级时，移除旧版，开启开发者模式，\n加载下方 0.8.0 扩展文件夹，允许访问 ChatGPT，再点击「刷新列表」。")
        self.setup.setAlignment(Qt.AlignCenter)
        box.addWidget(self.setup, 1)
        self.folder_button = button("打开 0.8.0 扩展文件夹", lambda: open_extension(self))
        box.addWidget(self.folder_button, 0, Qt.AlignCenter)
        self.rows.hide()
        layout.addWidget(frame, 1)
        actions = QHBoxLayout()
        self.count = label()
        self.download = False
        if self.history:
            hint = label("选择下载时，图片和附件将立即保存到本机，取消导入也会保留。单个文件最多 64 MB。")
            hint.setWordWrap(True)
            hint.setToolTip(str(ATTACHMENTS))
            layout.addWidget(hint)
        actions.addWidget(self.count)
        self.select_visible = button("全选当前列表", self.toggle_visible, "link")
        actions.addWidget(self.select_visible)
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        self.text_only = button("仅读取文字", self.accept)
        self.text_only.setVisible(self.history)
        actions.addWidget(self.text_only)
        self.submit = button("读取并下载附件" if self.history else "读取选中", self.read_selected, "action")
        actions.addWidget(self.submit)
        layout.addLayout(actions)
        self.search.textChanged.connect(self.filter_titles)
        self.category.currentIndexChanged.connect(self.filter_titles)
        self.rows.itemChanged.connect(self.update_count)
        self.update_count()
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    def read_selected(self):
        self.download = self.history
        self.accept()

    def items(self):
        return (self.rows.item(i) for i in range(self.rows.count()))

    def chosen(self):
        return [(i.data(Qt.UserRole + 1) or i.text(), i.data(Qt.UserRole))
                for i in self.items() if i.checkState() == Qt.Checked]

    def update_count(self):
        selected = [i for i in self.items() if i.checkState() == Qt.Checked]
        hidden = sum(i.isHidden() for i in selected)
        self.count.setText(f"已选 {len(selected)} 个" + (f"（筛选外 {hidden} 个）" if hidden else ""))
        self.submit.setEnabled(bool(selected))
        self.text_only.setEnabled(bool(selected))
        visible = self.rows.count() - sum(i.isHidden() for i in self.items())
        self.select_visible.setEnabled(bool(visible))
        self.select_visible.setText("取消当前全选" if visible and len(selected) - hidden == visible else "全选当前列表")

    def toggle_visible(self):
        shown = [item for item in self.items() if not item.isHidden()]
        state = Qt.Unchecked if all(i.checkState() == Qt.Checked for i in shown) else Qt.Checked
        self.rows.blockSignals(True)
        for item in shown:
            item.setCheckState(state)
        self.rows.blockSignals(False)
        self.update_count()

    def filter_titles(self):
        key = self.search.text().strip().casefold()
        category = self.category.currentIndex()
        for item in self.items():
            archived, project = item.data(Qt.UserRole + 2) or (False, "")
            matches = matches_category(category, archived, project)
            item.setHidden(not matches or key not in item.text().casefold())
        self.update_count()

    def poll_history(self):
        server = self.server
        self.account.setText("来源 " + server.source_account[:8] if server.source_account else "来源账号未识别")
        # A closed tab cannot report its own failure. Each fetch/retry sends a
        # heartbeat first, so this deadline is per page, not per account.
        if not server.list_done and server.state == "loading" and monotonic() - server.last_activity > 60:
            server.list_done = True
            self.issues.add("浏览器连接中断或超时，请保持网页打开并刷新列表")
        done = server.list_done
        stage = "账号历史"
        if server.pages.empty() and not done and server.state == "loading":
            if not self.by_id and not self.issues:
                self.status.setText("扩展已连接，正在请求当前工作区的会话索引…")
            return
        first = not self.by_id
        self.rows.blockSignals(True)
        while not server.pages.empty():
            stage, error, rows, counts = server.pages.get_nowait()
            if counts:
                unique, total, finished = counts
                if stage == HISTORY_STAGES["project"]:
                    self.finished_projects += int(finished)
                else:
                    self.index_counts[stage] = (unique, total)
            if error:
                self.issues.add(f"{stage}（{error}）")
            for chat_id, title, archived, project in rows:
                item = self.by_id.get(chat_id)
                if item is None:
                    item = QListWidgetItem()
                    self.by_id[chat_id] = item
                    item.setCheckState(Qt.Unchecked)
                    item.setData(Qt.UserRole, "https://chatgpt.com/c/" + chat_id)
                    self.rows.addItem(item)
                else:
                    old_archived, old_project = item.data(Qt.UserRole + 2)
                    archived = archived or old_archived
                    project = project or old_project
                    if title == "未命名会话":
                        title = item.data(Qt.UserRole + 1)
                item.setData(Qt.UserRole + 1, title)
                item.setData(Qt.UserRole + 2, (archived, project))
                tags = ("[归档]  " if archived else "") + (f"[项目 · {project}]  " if project else "")
                item.setText(tags + title)
                item.setToolTip(item.data(Qt.UserRole))
        self.rows.blockSignals(False)
        self.filter_titles()
        if first and self.by_id:
            self.show_rows()
        if server.state != "loading":
            self.issues.add(AUTO_STATES.get(server.state, "读取中断"))
            done = True
        if done:
            self.timer.stop()
            expected = self.index_counts.get(HISTORY_STAGES["projects"])
            if expected and self.finished_projects != expected[0]:
                self.issues.add("部分项目未读完")
        if self.issues:
            self.warning.setText("列表可能不完整 · " + "、".join(sorted(self.issues)) +
                                 "。请确认已登录且扩展为 0.8.0，或切换到侧栏、使用官方 ZIP。")
            self.warning.show()
            if done and not self.by_id:
                self.status.setText("未能读取账号历史，无法确认会话数量。")
                return
        detail = [f"{name}  {n}" + (f" / {total}" if total is not None else "")
                  for name, (n, total) in self.index_counts.items()]
        if HISTORY_STAGES["projects"] in self.index_counts:
            detail.append(f"已读完 {self.finished_projects} 个项目")
        self.status.setToolTip("\n".join(detail))
        flags = [item.data(Qt.UserRole + 2) for item in self.by_id.values()]
        archived = sum(a for a, _ in flags)
        projects = sum(bool(p) for _, p in flags)
        prefix = "已返回" if done else f"正在读取{stage} · 已返回"
        self.status.setText(f"{prefix} {len(flags)} 条（去重）  ·  归档 {archived}  ·  项目 {projects}  ·  两类可重叠")

    def show_rows(self):
        self.setup.hide()
        self.folder_button.hide()
        self.rows.show()
        self.raise_()
        self.activateWindow()

    def poll(self):
        server = self.server
        if not server.state:
            return
        if self.history:
            self.poll_history()
            return
        done = server.list_done
        entries = server.entries
        start = self.rows.count()
        if len(entries) > start:
            self.rows.blockSignals(True)
            for title, url in entries[start:]:
                item = QListWidgetItem(title)
                item.setData(Qt.UserRole, url)
                item.setToolTip(url)
                item.setCheckState(Qt.Unchecked)
                self.rows.addItem(item)
            self.rows.blockSignals(False)
            self.filter_titles()
            if start == 0:
                self.show_rows()
        if done or server.state != "loading":
            self.timer.stop()
            self.status.setText(f"已读取 {len(entries)} 个会话标题" if entries else
                                "未找到会话。请检查登录状态和侧栏，再刷新列表。")
        elif entries:
            self.status.setText(f"已找到 {len(entries)} 个会话，正在加载更多…")
        else:
            self.status.setText("已连接。请确认已登录，并展开 ChatGPT 侧栏。")

    def done(self, result):
        self.timer.stop()
        super().done(result)


class BrowserWait(QDialog):
    def __init__(self, parent, server, total=1):
        super().__init__(parent)
        self.total = total
        self.completed = 0
        self.setWindowTitle("等待浏览器读取")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(16)
        self.status = label("正在连接浏览器扩展…", "heading")
        layout.addWidget(self.status)
        layout.addWidget(label("会话加载后将自动读取。请保持新打开的标签页不变。\n若无法连接，请确认默认浏览器已登录并允许 0.8.0 扩展在 ChatGPT 运行。"))
        layout.addWidget(label("账号历史仅读取选中分支。连接中断 60 秒后停止，已下载的附件会保留。"
                               if server.structured else "每条会话最多等待 5 分钟。取消会停止读取，已读取的会话可继续预览。"))
        layout.addWidget(button("取消等待", self.reject), 0, Qt.AlignRight)
        self.timer = QTimer(self, interval=200)
        self.timer.timeout.connect(lambda: self.poll(server))
        self.timer.start()
        self.timeout = QTimer(self, interval=300000, singleShot=True)
        self.timeout.timeout.connect(lambda: self.done(2))
        self.timeout.start()

    def poll(self, server):
        if server.structured and not server.finished and monotonic() - server.last_activity > 60:
            server.state = "interrupted"
            server.finished = True
        if server.chat is not None or server.finished:
            self.accept()
        else:
            if self.completed != len(server.results):
                self.completed = len(server.results)
                self.timeout.start()
            prefix = f"{self.completed + 1} / {self.total}    " if self.total > 1 else ""
            self.status.setText(prefix + AUTO_STATES.get(server.state, "正在连接浏览器扩展…"))

    def done(self, result):
        self.timer.stop()
        self.timeout.stop()
        super().done(result)


POLICIES = {"reuse": "同目标复用，其他目标新建", "skip": "已有迁移记录就跳过", "copy": "始终新建独立副本"}


class TargetDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("目标 Codex 环境")
        self.setMinimumWidth(540)
        self.home = parent.home
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(label("Codex 数据目录（CODEX_HOME）", "heading"))
        row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        row.addWidget(self.path, 1)
        row.addWidget(button("选择目录", self.choose))
        row.addWidget(button("用当前环境", lambda: self.load(None), "link"))
        layout.addLayout(row)
        layout.addWidget(label("目标服务商", "heading"))
        self.provider = QComboBox()
        self.provider.setMinimumHeight(34)
        self.provider.currentIndexChanged.connect(self.preview)
        layout.addWidget(self.provider)
        self.detail = label()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        layout.addWidget(label("重复导入", "heading"))
        self.policy = QComboBox()
        for key, text in POLICIES.items():
            self.policy.addItem(text, key)
        self.policy.setCurrentIndex(self.policy.findData(parent.policy))
        self.policy.setMinimumHeight(34)
        layout.addWidget(self.policy)
        self.isolation = QLineEdit(parent.isolation)
        self.isolation.setMaxLength(48)
        self.isolation.setPlaceholderText("可选隔离标签，如「工作」或「个人」，请勿填写密钥")
        layout.addWidget(self.isolation)
        note = label("仅本次迁移使用所选环境，不会切换登录或修改配置。不同账号建议使用独立数据目录。"
                     "CC Switch 切换后请点刷新。代理的实际上游可能变化，无法识别时请使用不同隔离标签。"
                     "标签只区分导入记录和自动工作目录，不能限制文件访问。")
        note.setWordWrap(True)
        layout.addWidget(note)
        actions = QHBoxLayout()
        actions.addWidget(button("刷新", lambda: self.load(self.home)))
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        self.apply = button("使用此环境", self.accept, "action")
        actions.addWidget(self.apply)
        layout.addLayout(actions)
        self.load(self.home, parent.override)

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "选择已配置且可信的 Codex 数据目录", self.path.text())
        if folder:
            self.load(Path(folder))

    def load(self, home, override=""):
        self.home = home
        self.path.setText(str(home or current_home()))
        self.provider.blockSignals(True)
        self.provider.clear()
        try:
            target = read_target(home)
            self.provider.addItem("跟随当前配置 · " + target.provider, "")
            for provider in target.providers:
                self.provider.addItem(provider, provider)
            self.provider.setCurrentIndex(self.provider.findData(override))
        except (ValueError, OSError) as exc:
            self.detail.setText(str(exc))
            self.apply.setEnabled(False)
            return
        finally:
            self.provider.blockSignals(False)
        self.preview()

    def preview(self):
        try:
            if self.provider.currentData() is None:
                raise ValueError("原服务商不在当前配置中，请重新选择。")
            target = read_target(self.home, self.provider.currentData())
            self.detail.setText(target.summary + "\n显示配置中的模型与接口主机，未测试凭据或网络。")
            self.apply.setEnabled(True)
        except (ValueError, OSError) as exc:
            self.detail.setText(str(exc))
            self.apply.setEnabled(False)


def resume_command(result, cwd):
    if not result.thread_id or result.error or result.skipped:
        return ""
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"
    command = "codex resume" + (f" -C {quote(cwd)}" if cwd else "")
    if not result.target:
        return f"{command} {result.thread_id}"
    target = result.target
    override = quote(f"model_provider='{target.provider}'")
    # Scope CODEX_HOME to this command, restoring the previous shell value even on failure.
    return ("& { $oldHome = $env:CODEX_HOME; try { $env:CODEX_HOME = " + quote(target.home)
            + f"; {command} -c {override} {quote(result.thread_id)}"
            + " } finally { $env:CODEX_HOME = $oldHome } }")


class Results(QDialog):
    def __init__(self, parent, results, project):
        super().__init__(parent)
        self.setWindowTitle("导入结果")
        self.resize(630, 470)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        ok = sum(not r.error and not r.skipped for r in results)
        layout.addWidget(label(f"{ok} / {len(results)} 个会话已核对，跳过 {sum(r.skipped for r in results)} 个", "heading"))
        tip = label("在对应环境中打开，或在 PowerShell 执行下方命令。续聊前请再次核对账号、密钥和 CC Switch 上游，命令仅指定数据目录和服务商 ID。")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        frame, box = panel()
        self.rows = QListWidget()
        self.info = label()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.command = QLineEdit()
        self.command.setReadOnly(True)
        self.copy = button("复制命令", self.copy_command)
        box.addWidget(self.rows)
        box.addWidget(self.info)
        bar = QHBoxLayout()
        bar.addWidget(self.command)
        bar.addWidget(self.copy)
        box.addLayout(bar)
        layout.addWidget(frame)
        layout.addWidget(button("完成", self.accept, "action"), 0, Qt.AlignRight)
        self.results = results
        self.project = project
        for r in results:
            status = "需检查" if r.error else "已跳过" if r.skipped else "已存在" if r.reused else "已导入"
            self.rows.addItem(f"{status}     {r.title}")
        self.rows.currentRowChanged.connect(self.select)
        self.rows.setCurrentRow(0)

    def select(self, row):
        result = self.results[row]
        cwd = result.cwd or self.project
        summary = result.target.summary + "\n" if result.target else ""
        self.info.setText(summary + (result.error or result.note + ("" if result.skipped else f"工作目录 · {cwd}")))
        command = resume_command(result, cwd)
        self.command.setText(command)
        self.copy.setEnabled(bool(command))
        self.copy.setText("复制命令")

    def copy_command(self):
        result = self.results[self.rows.currentRow()]
        if result.target:
            try:
                result.target.check()
            except (ValueError, OSError) as exc:
                self.info.setText(str(exc))
                self.command.clear()
                self.copy.setEnabled(False)
                return
        QApplication.clipboard().setText(self.command.text())
        self.copy.setText("已复制")


class FileDialog(QDialog):
    def __init__(self, parent, chat):
        super().__init__(parent)
        self.chat = chat
        self.setWindowTitle("会话附件")
        self.resize(640, 480)
        layout = QVBoxLayout(self)
        self.choice = QComboBox()
        self.choice.setMinimumWidth(360)
        self.choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        layout.addWidget(self.choice)
        self.image = QLabel()
        self.image.setTextFormat(Qt.PlainText)
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setWordWrap(True)
        layout.addWidget(self.image, 1)
        actions = QHBoxLayout()
        self.folder = button("打开附件目录", self.open_folder)
        self.copy = button("复制文件路径", self.copy_path)
        self.supply = button("从本机补齐", self.supply_file, "action")
        for action in (self.folder, self.copy, self.supply):
            actions.addWidget(action)
        actions.addStretch()
        actions.addWidget(button("关闭", self.accept))
        layout.addLayout(actions)
        self.choice.currentIndexChanged.connect(self.display)
        self.populate()

    def populate(self):
        self.choice.blockSignals(True)
        self.choice.clear()
        for path in self.chat.files:
            self.choice.addItem(path.name)
        for missing in self.chat.missing:
            self.choice.addItem(f"第 {missing.index + 1} 条消息 · {missing.reference()}")
        self.choice.blockSignals(False)
        self.display(self.choice.currentIndex())

    def display(self, index):
        saved = 0 <= index < len(self.chat.files)
        self.copy.setVisible(saved)
        self.folder.setVisible(saved)
        self.supply.setVisible(not saved)
        if not saved:
            self.image.setText("该附件未能下载。选择对应的本机原件后，程序会保存副本并更新原消息中的引用。")
            return
        path = self.chat.files[index]
        if path.suffix in IMAGES:
            reader = QImageReader(str(path))
            size = reader.size()
            if size.isValid():
                if size.width() > 600 or size.height() > 360:
                    reader.setScaledSize(size.scaled(600, 360, Qt.KeepAspectRatio))
                image = reader.read()
                if not image.isNull():
                    self.image.setPixmap(QPixmap.fromImage(image))
                    return
        self.image.setText(str(path) if path.is_file() else "文件已被移动或删除")

    def open_folder(self):
        path = self.chat.files[self.choice.currentIndex()]
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def copy_path(self):
        QApplication.clipboard().setText(str(self.chat.files[self.choice.currentIndex()]))

    def supply_file(self):
        pos = self.choice.currentIndex() - len(self.chat.files)
        name, _ = QFileDialog.getOpenFileName(self, "选择对应原件 · " + self.chat.missing[pos].name)
        if name:
            try:
                restore(self.chat, pos, Path(name), ATTACHMENTS / self.chat.source_account[:16])
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "无法补齐附件", str(exc))
                return
            self.populate()


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ChatGPT2Codex 0.8.0  ·  会话迁移")
        self.setWindowIcon(QIcon(artwork(True)))
        self.resize(1100, 755)
        self.setMinimumSize(880, 610)
        self.setAcceptDrops(True)
        self.job = None
        self.project = None
        self.home = None
        self.override = self.isolation = ""
        self.policy = "reuse"
        self.chats = []
        wrap = QWidget()
        self.setCentralWidget(wrap)
        page = QVBoxLayout(wrap)
        page.setContentsMargins(24, 20, 24, 20)
        page.setSpacing(16)
        header = QHBoxLayout()
        header.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(artwork(True))
        header.addWidget(logo)
        header.addWidget(label("ChatGPT2Codex", "brand"))
        self.status = label("请选择导入来源")
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(80)
        header.addWidget(self.status, 1)
        header.addWidget(button("账号历史", self.pick_browser, "action"))
        header.addWidget(button("打开 ZIP", self.pick_zip))
        header.addWidget(button("粘贴链接", self.pick_share))
        header.addWidget(button("MD / JSON", self.pick_files))
        page.addLayout(header)

        splitter = QSplitter()
        splitter.setHandleWidth(16)
        splitter.setChildrenCollapsible(False)
        left, col = panel()
        left.setMinimumWidth(276)
        title = QHBoxLayout()
        title.addWidget(label("会话列表", "heading"))
        self.count = label("0", "tag")
        title.addWidget(self.count)
        title.addStretch()
        self.select_all = button("全选", self.toggle_all, "link")
        title.addWidget(self.select_all)
        col.addLayout(title)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索标题、来源项目或消息")
        self.delay = QTimer(self, singleShot=True, interval=230)
        self.delay.timeout.connect(self.filter_rows)
        self.search.textChanged.connect(lambda: self.delay.start())
        col.addWidget(self.search)
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        self.category.setMinimumHeight(32)
        self.category.hide()
        self.category.currentIndexChanged.connect(self.filter_rows)
        col.addWidget(self.category)
        self.rows = QListWidget()
        self.rows.setMouseTracking(True)
        self.rows.setUniformItemSizes(True)
        self.rows.setItemDelegate(ChatRow(self.rows))
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows.currentItemChanged.connect(self.preview)
        self.rows.itemChanged.connect(self.refresh)
        self.no_rows = label()
        self.no_rows.setAlignment(Qt.AlignCenter)
        col.addWidget(self.no_rows, 1)
        col.addWidget(self.rows, 1)
        self.selected = label()
        col.addWidget(self.selected)
        splitter.addWidget(left)

        right, main = panel()
        self.stack = QStackedWidget()
        welcome = QWidget()
        intro = QVBoxLayout(welcome)
        intro.setSpacing(13)
        intro.addStretch()
        art = QLabel()
        art.setPixmap(artwork())
        intro.addWidget(art, 0, Qt.AlignCenter)
        intro.addWidget(label("把 ChatGPT 对话带到 Codex", "hero"), 0, Qt.AlignCenter)
        tip = label("从已登录的浏览器选择会话，或导入链接和本地文件。\n预览后即可导入，可按需指定续聊的工作目录。")
        tip.setAlignment(Qt.AlignCenter)
        tip.setWordWrap(True)
        intro.addWidget(tip)
        intro.addSpacing(7)
        intro.addWidget(button("读取账号历史（含归档和项目）", self.pick_browser, "action"), 0, Qt.AlignCenter)
        sources = QHBoxLayout()
        sources.addStretch()
        sources.addWidget(button("打开 ZIP", self.pick_zip))
        sources.addWidget(button("粘贴链接", self.pick_share))
        sources.addWidget(button("Markdown / JSON", self.pick_files))
        sources.addStretch()
        intro.addLayout(sources)
        intro.addStretch()
        self.stack.addWidget(welcome)
        viewer = QWidget()
        content = QVBoxLayout(viewer)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(10)
        self.title = label("", "heading")
        self.title.setTextFormat(Qt.PlainText)
        self.title.setWordWrap(True)
        self.title.setMaximumHeight(55)
        self.details = label()
        self.details.setWordWrap(True)
        self.text = QTextBrowser()
        self.text.setOpenLinks(False)
        content.addWidget(self.title)
        info = QHBoxLayout()
        info.addWidget(self.details, 1)
        self.open_files = button("查看／补齐附件", self.show_files, "link")
        info.addWidget(self.open_files)
        content.addLayout(info)
        content.addWidget(self.text)
        self.stack.addWidget(viewer)
        empty = label("没有匹配的会话，请更换关键词或清空搜索。")
        empty.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(empty)
        main.addWidget(self.stack)
        main.addWidget(label("仅导入当前分支。已下载的图片和文档以本地文件链接保留，请勿移动或删除原文件。"))
        splitter.addWidget(right)
        splitter.setSizes([332, 706])
        page.addWidget(splitter, 1)

        bottom, footer = panel()
        footer.setContentsMargins(18, 12, 18, 12)
        route = QHBoxLayout()
        self.source = label("来源未选择", "tag")
        route.addWidget(self.source)
        route.addWidget(label("→  Codex", "heading"))
        self.destination = label()
        self.destination.setMinimumWidth(40)
        route.addWidget(self.destination, 1)
        route.addWidget(button("刷新", self.refresh_target, "link"))
        route.addWidget(button("选择环境", self.choose_target, "link"))
        footer.addLayout(route)
        self.refresh_target()
        bar = QHBoxLayout()
        bar.setSpacing(12)
        bar.addWidget(label("工作目录（可选）", "heading"))
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        self.folder.setPlaceholderText("留空可直接导入，程序会为每条会话分配独立目录")
        bar.addWidget(self.folder, 1)
        self.clear_dir = button("清除", self.clear_folder, "link")
        bar.addWidget(self.clear_dir)
        bar.addWidget(button("选择目录", self.pick_folder))
        self.run_btn = button("导入到 Codex", self.start_import, "action")
        bar.addWidget(self.run_btn)
        footer.addLayout(bar)
        page.addWidget(bottom)
        self.refresh()

    def refresh_target(self):
        try:
            self.target = read_target(self.home, self.override, self.isolation)
            text = self.target.summary + (" · 独立目录" if self.home else "")
            self.destination.setText(text)
            self.destination.setToolTip(f"{text}\n{self.target.home}\n{POLICIES[self.policy]}")
        except (ValueError, OSError) as exc:
            self.target = None
            self.destination.setText(str(exc))
            self.destination.setToolTip(str(exc))

    def choose_target(self):
        dialog = TargetDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self.home = dialog.home
            self.override = dialog.provider.currentData()
            self.isolation = dialog.isolation.text().strip()
            self.policy = dialog.policy.currentData()
            self.refresh_target()
        dialog.deleteLater()

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self.job and urls and all(Path(url.toLocalFile()).suffix.lower() in EXTENSIONS for url in urls):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.job:
            self.load_files([Path(url.toLocalFile()) for url in event.mimeData().urls()])
            event.acceptProposedAction()

    def pick_zip(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开 ChatGPT 导出文件", "", "ZIP (*.zip)")
        if path:
            self.load_zip(Path(path))

    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择对话文件", "", "Markdown / JSON (*.md *.markdown *.json)")
        if paths:
            self.load_files([Path(path) for path in paths])

    def pick_share(self):
        dialog = ShareDialog(self)
        result = dialog.exec()
        link = dialog.link.text().strip()
        dialog.deleteLater()
        if result != QDialog.Accepted:
            return
        if PRIVATE.fullmatch(link):
            self.read_private(link)
            return
        self.status.setText("正在读取分享链接…")
        self.work(lambda _: read_share(link), self.loaded)

    def pick_browser(self):
        source = HISTORY
        try:
            while True:
                with listen(source) as server:
                    mode = "history" if source == HISTORY else "list"
                    url = f"https://chatgpt.com/#chatgpt2codex-{mode}=" + server.digest
                    if not QDesktopServices.openUrl(QUrl(url)):
                        self.failure("无法打开默认浏览器，请检查 Windows 的 HTTPS 默认应用。")
                        return
                    picker = BrowserPicker(self, server)
                    result = picker.exec()
                    chosen = picker.chosen()
                    download = picker.download
                    flags = {key: row.data(Qt.UserRole + 2) for key, row in picker.by_id.items()
                             if row.checkState() == Qt.Checked}
                    picker.deleteLater()
                if result == 3:
                    source = SIDEBAR if source == HISTORY else HISTORY
                elif result != 2:
                    break
        except OSError:
            self.failure("无法监听本机端口 49736。请检查是否已有其他窗口正在等待导入。")
            return
        if result == QDialog.Accepted and chosen:
            self.read_private(chosen[0][1], chosen, flags, structured=source == HISTORY, download=download,
                              source_account=server.source_account)

    def read_private(self, link, chosen=None, flags=None, *, structured=False, download=False, source_account=""):
        url, chat_id = private_target(link)
        remaining = [address for _, address in chosen[1:]] if chosen else None
        try:
            with listen(chat_id, remaining=remaining, structured=structured,
                        download_dir=ATTACHMENTS if download else None, source_account=source_account) as server:
                wait = BrowserWait(self, server, len(chosen) if chosen else 1)
                target = (f"https://chatgpt.com/#chatgpt2codex-batch={chat_id}." if structured
                          else url + "#chatgpt2codex=")
                if not QDesktopServices.openUrl(QUrl(target + server.digest)):
                    wait.deleteLater()
                    self.failure("无法打开默认浏览器，请检查 Windows 的 HTTPS 默认应用。")
                    return
                result = wait.exec()
                wait.deleteLater()
        except OSError:
            self.failure("无法监听本机端口 49736。请检查是否已有其他窗口正在等待导入。")
            return
        if chosen:
            chats = [chat for chat in server.results if chat]
            for chat in chats:
                chat.archived, chat.project = (flags or {}).get(chat.id, (False, ""))
            missing = [title for i, (title, _) in enumerate(chosen)
                       if i >= len(server.results) or not server.results[i]]
            if chats:
                self.loaded((chats, len(missing)), preselect=True)
                if structured:
                    self.verify_previews(len(chosen))
            if missing:
                box = QMessageBox(self)
                box.setWindowTitle("浏览器会话")
                reason = AUTO_STATES.get(server.state, "") if server.state not in ("loading", "reading") else ""
                box.setText(f"已读取 {len(chats)} 个会话，另有 {len(missing)} 个未读取。\n{reason}")
                box.setDetailedText("\n".join(missing))
                box.exec()
        elif result == QDialog.Accepted and server.chat:
            self.loaded(([server.chat], 0))
        if result == 2:
            self.status.setText("等待超时，请重试")
        self.raise_()
        self.activateWindow()

    def pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "选择续聊工作目录", str(self.project or ""))
        if folder:
            self.project = Path(folder)
            self.folder.setText(str(self.project))
            self.refresh()

    def clear_folder(self):
        self.project = None
        self.folder.clear()
        self.refresh()

    def work(self, task, finish):
        self.centralWidget().setEnabled(False)
        self.job = Job(task)
        self.job.progress.connect(self.status.setText)
        self.job.done.connect(finish)
        self.job.failed.connect(self.failure)
        self.job.finished.connect(self.reset)
        self.job.start()

    def failure(self, message):
        self.status.setText("操作未完成")
        QMessageBox.warning(self, "无法完成", message)

    def reset(self):
        self.centralWidget().setEnabled(True)
        self.job.deleteLater()
        self.job = None
        self.refresh()

    def closeEvent(self, event):
        if self.job:
            event.ignore()
            QMessageBox.information(self, "任务进行中", "正在处理，请等待任务完成后关闭。")

    def load_zip(self, path):
        self.load_files([path])

    def load_files(self, paths):
        self.status.setText("正在读取文件…")
        self.work(lambda progress: read_files(paths, progress), self.loaded)

    def loaded(self, data, preselect=False):
        self.chats, skipped = data
        source = self.chats[0].source_account if self.chats else ""
        self.source.setText("ChatGPT · " + source[:8] if source else "来源账号未知")
        self.status.setText(f"已读取 {len(self.chats)} 个会话，跳过 {skipped} 个")
        self.search.clear()
        self.category.setCurrentIndex(0)
        self.category.setVisible(any(c.archived or c.project for c in self.chats))
        self.rows.blockSignals(True)
        self.rows.clear()
        for chat in self.chats:
            item = QListWidgetItem(chat.title)
            item.setData(Qt.UserRole, chat)
            item.setCheckState(Qt.Checked if preselect else Qt.Unchecked)
            item.setToolTip(chat.title + (f"\n来源项目 · {chat.project}" if chat.project else ""))
            self.rows.addItem(item)
        self.rows.blockSignals(False)
        self.filter_rows()

    def items(self):
        return (self.rows.item(i) for i in range(self.rows.count()))

    def filter_rows(self):
        key = self.search.text().strip().casefold()
        first = None
        for item in self.items():
            chat = item.data(Qt.UserRole)
            found = matches_category(self.category.currentIndex(), chat.archived, chat.project) and (
                key in chat.title.casefold() or key in chat.project.casefold()
                or any(key in t.casefold() for _, t in chat.messages))
            item.setHidden(not found)
            if found and first is None:
                first = item
        self.rows.setCurrentItem(first)
        self.refresh()

    def toggle_all(self):
        visible = [item for item in self.items() if not item.isHidden()]
        state = Qt.Unchecked if all(i.checkState() == Qt.Checked for i in visible) else Qt.Checked
        self.rows.blockSignals(True)
        for item in visible:
            item.setCheckState(state)
        self.rows.blockSignals(False)
        self.refresh()

    def checked(self):
        return [i.data(Qt.UserRole) for i in self.items() if i.checkState() == Qt.Checked]

    def refresh(self):
        visible = [i for i in self.items() if not i.isHidden()]
        n = len(self.checked())
        self.selected.setText(f"已勾选 {n} 个会话" + ("（含隐藏项）" if any(
            i.isHidden() and i.checkState() == Qt.Checked for i in self.items()) else ""))
        self.count.setText(str(len(visible)))
        self.rows.setVisible(bool(visible))
        self.no_rows.setVisible(not visible)
        self.no_rows.setText("没有匹配的会话" if self.chats else "读取后，会话将显示在这里")
        self.select_all.setEnabled(bool(visible))
        self.select_all.setText("取消全选" if visible and all(
            i.checkState() == Qt.Checked for i in visible) else "全选")
        self.search.setEnabled(bool(self.chats))
        self.clear_dir.setVisible(self.project is not None)
        self.run_btn.setEnabled(bool(n))
        self.run_btn.setText(f"导入到 Codex ({n})" if n else "导入到 Codex")

    def show_files(self):
        item = self.rows.currentItem()
        chat = item.data(Qt.UserRole)
        previous = len(chat.missing)
        FileDialog(self, chat).exec()
        if previous != len(chat.missing):
            self.preview(item)
            self.verify_previews(self.requested)

    def preview(self, item):
        self.stack.setCurrentIndex(1 if item else 2 if self.chats else 0)
        if not item:
            return
        chat = item.data(Qt.UserRole)
        self.title.setText(chat.title)
        self.open_files.setVisible(bool(chat.files or chat.missing))
        self.details.setText("  ·  ".join(filter(None, [chat.date, f"{len(chat.messages)} 条消息",
                            "已归档" if chat.archived else "", f"来源项目 · {chat.project or '未提供'}", *chat.warnings])))
        sections = []
        for role, text in chat.messages:
            color, who = (TEAL, "你") if role == "user" else ("#515d94", "ChatGPT")
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            sections.append(f'<p style="color:{color};font-weight:600;">{who}</p>'
                            f'<p style="white-space:pre-wrap;margin-bottom:22px;">{escape(text)}</p>')
        self.text.setHtml("".join(sections))
        self.text.moveCursor(QTextCursor.Start)

    def verify_previews(self, requested):
        """Round-trip each browser conversation through the actual Qt preview."""
        self.requested = requested
        first = self.rows.currentItem()
        failed = []
        total = 0
        for item in self.items():
            chat = item.data(Qt.UserRole)
            self.rows.setCurrentItem(item)
            total += len(chat.messages)
            expected = "\n".join(("你" if role == "user" else "ChatGPT") + "\n" + text
                                 for role, text in chat.messages)
            expected = expected.replace("\r\n", "\n").replace("\r", "\n").replace("\u2029", "\n")
            actual = self.text.document().toRawText().replace("\u2029", "\n")
            if actual != expected or self.title.text() != chat.title:
                item.setCheckState(Qt.Unchecked)
                failed.append(chat.title)
        self.rows.setCurrentItem(first)
        n = self.rows.count()
        status = f"预览核对通过 {n - len(failed)} / {requested} 个会话 · 共 {total} 条消息"
        saved = sum(len(c.files) for c in self.chats)
        errors = sum(len(c.file_errors) for c in self.chats)
        if saved or errors:
            status += f" · 本地文件 {saved} 个 · 未下载 {errors} 项"
        skipped = sum(c.files_skipped for c in self.chats)
        if skipped:
            status += f" · {skipped} 个会话未读取附件"
        self.status.setText(status)
        if failed:
            QMessageBox.warning(self, "预览不一致", f"已取消勾选 {len(failed)} 条预览不一致的会话，请核对正文。")

    def start_import(self):
        chats = self.checked()
        project = self.project
        self.refresh_target()
        destination, policy = self.target, self.policy
        if not destination:
            QMessageBox.warning(self, "目标不可用", self.destination.text())
            return
        if any(not path.is_file() for chat in chats for path in chat.files):
            QMessageBox.warning(self, "找不到本地附件", "已保存的附件被移动或删除，请恢复文件或重新读取后再导入。")
            return
        check = QMessageBox(self)
        check.setWindowTitle("确认导入")
        check.setTextFormat(Qt.PlainText)
        target = (f"续聊工作目录\n{project}" if project else
                  f"每条会话将使用独立工作目录，位于\n{ATTACHMENTS.parent / 'workspaces'}")
        check.setText(f"将 {len(chats)} 个会话导入 Codex？\n{self.source.text()} → {destination.summary}\n"
                      f"数据目录 · {destination.home}\n{POLICIES[policy]} · 隔离标签 {self.isolation or '未指定'}\n{target}")
        missing = sum(len(chat.missing) for chat in chats)
        notice = f"尚有 {missing} 项附件未下载，将保留缺失提示。\n" if missing else ""
        skipped = sum(chat.files_skipped for chat in chats)
        if skipped:
            notice += (f"{skipped} 个会话含非文本内容或下载链接，但未读取附件。图片可能缺失，原下载链接可能无法打开。\n"
                       "如需保留附件，请取消并在「账号历史」中选择「读取并下载附件」。\n")
        if destination.provider != "openai" or destination.endpoint != "默认接口" or destination.cc:
            notice += "续聊时，历史消息和读取的附件可能发送给第三方 API。请核实服务商及代理的实际上游。\n"
        check.setInformativeText(notice + "只写入本机会话，不自动提问。续聊会发送上下文。"
                                 "工作目录不创建侧栏项目。旧版记录缺少目标信息，默认保留原件并新建。")
        check.setDetailedText("\n".join(("【未读取附件】" if c.files_skipped else "") + c.title for c in chats))
        go = check.addButton("仍然导入" if skipped else "确认导入", QMessageBox.AcceptRole)
        cancel = check.addButton("取消", QMessageBox.RejectRole)
        check.setDefaultButton(cancel)
        check.exec()
        if check.clickedButton() != go:
            return

        def task(progress):
            results = []
            for index, chat in enumerate(chats, 1):
                progress(f"正在导入并校验 {index} / {len(chats)}")
                try:
                    results.append(import_chat(chat, project, target=destination, policy=policy))
                except Exception as exc:
                    results.append(Result(chat.title, error=str(exc)[:400]))
            return results

        self.work(task, self.report)

    def report(self, results):
        self.status.setText(f"已核对 {sum(not r.error and not r.skipped for r in results)} / {len(results)} 个会话")
        Results(self, results, self.project).exec()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    sys.exit(app.exec())
