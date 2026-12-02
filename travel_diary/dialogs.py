import sys
from typing import Callable, Optional

import threading

from PySide6.QtCore import QDate, Qt, QTimer
from PySide6.QtGui import QIcon, QTextDocument
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QButtonGroup,
    QCheckBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import biometric
from .ai_dialog import AiResultDialog
from .ai_diary import DAILY_SUMMARY, JOURNEY_REVIEW, read_day
from .ai_setup import AiAvailability, AiSetupPanel
from .constants import APP_TITLE
from .storage import Database
from .thumbnails import ThumbnailLoader
from .widgets import AttachmentItemWidget


def _md_to_html(text: str) -> str:
    doc = QTextDocument()
    doc.setMarkdown(
        text.replace('\u2029', '\n')
        .replace('\u2028', '\n')
        .replace('\r\n', '\n')
        .replace('\r', '\n')
    )
    return doc.toHtml()


class _ResetPasswordDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("重置密码")
        self.setFixedSize(300, 180)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(8)
        layout.addWidget(QLabel("请设置新密码（至少 4 位）："))
        self._pwd = QLineEdit()
        self._pwd.setEchoMode(QLineEdit.EchoMode.Password)
        self._pwd.setPlaceholderText("新密码")
        layout.addWidget(self._pwd)
        self._confirm = QLineEdit()
        self._confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self._confirm.setPlaceholderText("确认密码")
        layout.addWidget(self._confirm)
        btn_row = QHBoxLayout()
        ok_btn = QPushButton("确定")
        ok_btn.clicked.connect(self._try_accept)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(ok_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)
        self._pwd.returnPressed.connect(self._confirm.setFocus)
        self._confirm.returnPressed.connect(self._try_accept)
        self._pwd.setFocus()

    def _try_accept(self):
        pwd = self._pwd.text().strip()
        if len(pwd) < 4:
            QMessageBox.warning(self, "密码", "密码长度至少为 4 位。")
            return
        if pwd != self._confirm.text():
            QMessageBox.critical(self, "密码", "两次输入不一致。")
            return
        self.accept()

    def password(self) -> str:
        return self._pwd.text().strip()


class LoginDialog(QDialog):
    def __init__(self, db: Database, app_icon: Optional[QIcon] = None, parent=None):
        super().__init__(parent)
        self.db = db
        self.is_first_launch = not self.db.has_password()
        self._handling_action = False
        self._auth_thread: threading.Thread | None = None
        self._auth_poll_timer: QTimer | None = None
        self.setWindowTitle(f"{APP_TITLE} - 验证")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        if app_icon is not None and not app_icon.isNull():
            self.setWindowIcon(app_icon)
        show_forgot = not self.is_first_launch and biometric.is_supported()
        self.setFixedSize(360, 265 if show_forgot else 220)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)

        title = QLabel("旅行日记")
        title.setStyleSheet("font-size: 22px; font-weight: 600;")
        layout.addWidget(title)

        password_label = QLabel("密码")
        layout.addWidget(password_label)

        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.returnPressed.connect(self.handle_action)
        layout.addWidget(self.password_input)

        self.info_label = QLabel()
        self.info_label.setStyleSheet("color: #6e7781;")
        layout.addWidget(self.info_label)

        self.action_btn = QPushButton()
        self.action_btn.clicked.connect(self.handle_action)
        self.action_btn.setAutoDefault(False)
        self.action_btn.setDefault(False)
        layout.addWidget(self.action_btn)

        if not self.is_first_launch and biometric.is_supported():
            self.forgot_btn = QPushButton("忘记密码")
            self.forgot_btn.setFlat(True)
            self.forgot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.forgot_btn.setStyleSheet("color: #0969da; border: none; padding: 0;")
            self.forgot_btn.setAutoDefault(False)
            self.forgot_btn.setDefault(False)
            self.forgot_btn.clicked.connect(self._on_forgot_password)
            layout.addWidget(self.forgot_btn, alignment=Qt.AlignmentFlag.AlignLeft)

        layout.addStretch(1)

        if self.is_first_launch:
            self.info_label.setText("首次启动：请先设置密码。")
            self.action_btn.setText("设置密码")
        else:
            self.info_label.setText("请输入密码以验证身份。")
            self.action_btn.setText("验证")

        self.password_input.setFocus()

    def handle_action(self):
        if self._handling_action:
            return
        self._handling_action = True
        pwd = self.password_input.text().strip()
        try:
            if self.is_first_launch:
                self._set_password(pwd)
            else:
                self._login(pwd)
        finally:
            self._handling_action = False

    def _set_password(self, pwd: str):
        if len(pwd) < 4:
            QMessageBox.warning(self, "密码", "密码长度至少为 4 位。")
            return

        confirm, ok = QInputDialog.getText(
            self,
            "确认密码",
            "请再次输入密码：",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return

        if pwd != confirm:
            QMessageBox.critical(self, "密码", "两次输入的密码不一致。")
            return

        self.db.set_password(pwd)
        QMessageBox.information(self, "密码", "密码设置成功。")
        self.accept()

    def _login(self, pwd: str):
        if self.db.verify_password(pwd):
            self.accept()
            return
        QMessageBox.critical(self, "验证失败", "密码错误。")
        self.password_input.setFocus()
        self.password_input.selectAll()

    def _on_forgot_password(self):
        self.forgot_btn.setEnabled(False)
        self.forgot_btn.setText("验证中，请在弹出窗口操作…")
        self._auth_result_holder: list = [None]

        def run_auth():
            self._auth_result_holder[0] = biometric.request_auth("请验证身份以重置旅行日记密码")

        self._auth_thread = threading.Thread(target=run_auth, daemon=True)
        self._auth_thread.start()

        self._auth_poll_timer = QTimer(self)
        self._auth_poll_timer.setInterval(200)
        self._auth_poll_timer.timeout.connect(self._poll_auth_result)
        self._auth_poll_timer.start()

    def _poll_auth_result(self):
        if self._auth_thread.is_alive():
            return
        self._auth_poll_timer.stop()
        self._auth_poll_timer = None
        verified = bool(self._auth_result_holder[0])
        print(f"[biometric] auth result: {verified!r}, raw={self._auth_result_holder[0]!r}")
        self._on_auth_result(verified)

    def _on_auth_result(self, verified: bool):
        if not verified:
            self.forgot_btn.setEnabled(True)
            self.forgot_btn.setText("忘记密码")
            QMessageBox.warning(self, "验证失败", "身份验证未通过，无法重置密码。")
            return

        dlg = _ResetPasswordDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            self.forgot_btn.setEnabled(True)
            self.forgot_btn.setText("忘记密码")
            return

        self.db.set_password(dlg.password())
        self.accept()


class TaskManagerDialog(QDialog):
    def __init__(self, db: Database, app_icon: Optional[QIcon] = None, parent=None):
        super().__init__(parent)
        self.db = db
        self.task_rows = []
        self.setWindowTitle("管理任务")
        if app_icon is not None and not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.resize(560, 460)
        self._build_ui()
        self.reload()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top_row = QHBoxLayout()
        self.new_task_input = QLineEdit()
        self.new_task_input.setPlaceholderText("输入新任务名称")
        self.new_task_input.returnPressed.connect(self.add_task)
        top_row.addWidget(self.new_task_input)

        add_btn = QPushButton("添加任务")
        add_btn.clicked.connect(self.add_task)
        top_row.addWidget(add_btn)
        layout.addLayout(top_row)

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)

        action_row = QHBoxLayout()
        rename_btn = QPushButton("重命名")
        rename_btn.clicked.connect(self.rename_task)
        delete_btn = QPushButton("删除")
        delete_btn.clicked.connect(self.delete_task)
        up_btn = QPushButton("上移")
        up_btn.clicked.connect(lambda: self.move_task(-1))
        down_btn = QPushButton("下移")
        down_btn.clicked.connect(lambda: self.move_task(1))

        for btn in [rename_btn, delete_btn, up_btn, down_btn]:
            action_row.addWidget(btn)
        action_row.addStretch(1)

        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        action_row.addWidget(close_btn)
        layout.addLayout(action_row)

    def reload(self):
        self.task_rows = list(self.db.get_tasks())
        self.list_widget.clear()
        for row in self.task_rows:
            self.list_widget.addItem(row["title"])

    def get_selected_task(self):
        idx = self.list_widget.currentRow()
        if idx < 0:
            QMessageBox.warning(self, "任务", "请先选择一个任务。")
            return None
        return self.task_rows[idx]

    def add_task(self):
        title = self.new_task_input.text().strip()
        if not title:
            return
        self.db.add_task(title)
        self.new_task_input.clear()
        self.reload()

    def rename_task(self):
        row = self.get_selected_task()
        if not row:
            return

        new_name, ok = QInputDialog.getText(self, "重命名任务", "新的任务名称：", text=row["title"])
        if not ok or not new_name.strip():
            return

        self.db.rename_task(row["id"], new_name)
        self.reload()

    def delete_task(self):
        row = self.get_selected_task()
        if not row:
            return

        ret = QMessageBox.question(self, "删除任务", f"确认删除任务：\n{row['title']}？")
        if ret != QMessageBox.StandardButton.Yes:
            return

        self.db.delete_task(row["id"])
        self.reload()

    def move_task(self, direction: int):
        row = self.get_selected_task()
        if not row:
            return

        self.db.move_task(row["id"], direction)
        self.reload()


class HistoryDialog(QDialog):
    def __init__(
        self,
        db: Database,
        app_icon: Optional[QIcon] = None,
        parent=None,
        path_resolver: Optional[Callable[[str, str], str]] = None,
        *,
        thumbnail_loader: ThumbnailLoader | None = None,
    ):
        super().__init__(parent)
        self.db = db
        self.dates = []
        self._path_resolver = path_resolver
        self._ai_availability = AiAvailability(self)
        self.finished.connect(self._ai_availability.cancel)
        self._thumbnail_loader = thumbnail_loader if thumbnail_loader is not None else ThumbnailLoader(self)
        if thumbnail_loader is None:
            self._thumbnail_loader.set_passphrases((db.get_attachment_passphrase(), db.get_encryption_key()))
        self.setWindowTitle("旅程回忆")
        if app_icon is not None and not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.resize(900, 540)
        self._build_ui()
        self.load_dates()

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        left = QVBoxLayout()
        left.addWidget(QLabel("日期"))
        self.date_list = QListWidget()
        self.date_list.currentRowChanged.connect(self.show_selected_date)
        left.addWidget(self.date_list, 1)
        self.journey_review_btn = QPushButton("总结旅程")
        self.journey_review_btn.clicked.connect(self._summarize_journey)
        left.addWidget(self.journey_review_btn)

        right = QVBoxLayout()
        detail_header = QHBoxLayout()
        detail_header.addWidget(QLabel("灰之魔女的足迹"), 1)
        self.daily_summary_btn = QPushButton("总结今日")
        self.daily_summary_btn.clicked.connect(self._summarize_selected_date)
        detail_header.addWidget(self.daily_summary_btn)
        right.addLayout(detail_header)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_container = QWidget()
        self.detail_layout = QVBoxLayout(self.detail_container)
        self.detail_layout.setContentsMargins(0, 0, 0, 0)
        self.detail_layout.setSpacing(10)
        self.detail_layout.addStretch(1)
        self.detail_scroll.setWidget(self.detail_container)
        right.addWidget(self.detail_scroll, 1)

        left_widget = QWidget()
        left_widget.setLayout(left)
        left_widget.setMinimumWidth(220)

        right_widget = QWidget()
        right_widget.setLayout(right)

        layout.addWidget(left_widget)
        layout.addWidget(right_widget, 1)

    def load_dates(self):
        self.dates = self.db.get_all_dates()
        self.date_list.clear()
        self.date_list.addItems(self.dates)
        self.journey_review_btn.setEnabled(bool(self.dates))
        if self.dates:
            self.date_list.setCurrentRow(0)
        else:
            self.show_selected_date(-1)

    def _summarize_selected_date(self):
        selected = self.date_list.currentItem()
        if selected is None:
            return
        date = selected.text()
        self._ai_availability.check(lambda model: self._open_daily_summary(date, model))

    def _open_daily_summary(self, date: str, model: str):
        dialog = AiResultDialog(self, "总结今日", date, DAILY_SUMMARY, [(date, read_day(self.db, date))], 720, model=model)
        dialog.exec()
        dialog.deleteLater()

    def _summarize_journey(self):
        self._ai_availability.check(self._open_journey_review)

    def _open_journey_review(self, model: str):
        records = [(date, read_day(self.db, date)) for date in reversed(self.dates)]
        if not records:
            return
        dialog = AiResultDialog(self, "旅程回顾", None, JOURNEY_REVIEW, records, 1100, model=model)
        dialog.exec()
        dialog.deleteLater()

    def show_selected_date(self, index: int):
        has_selection = 0 <= index < len(self.dates)
        self.daily_summary_btn.setEnabled(has_selection)
        if not has_selection:
            self._clear_layout(self.detail_layout)
            self.detail_layout.addStretch(1)
            return

        selected_date = self.dates[index]
        rows = self.db.get_entries_for_date(selected_date)
        self._clear_layout(self.detail_layout)

        date_title = QLabel(f"日期：{selected_date}")
        date_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.detail_layout.addWidget(date_title)

        goal = self.db.get_daily_goal(selected_date)
        if goal:
            goal_frame = QFrame()
            goal_frame.setObjectName("TaskCard")
            goal_frame.setFrameShape(QFrame.Shape.StyledPanel)
            goal_layout = QVBoxLayout(goal_frame)
            goal_layout.setContentsMargins(10, 10, 10, 10)
            goal_layout.setSpacing(4)
            goal_title_lbl = QLabel("今日目标")
            goal_title_lbl.setStyleSheet("font-size: 13px; font-weight: 600; color: #57606a;")
            goal_layout.addWidget(goal_title_lbl)
            goal_text_lbl = QLabel(goal)
            goal_text_lbl.setWordWrap(True)
            goal_text_lbl.setStyleSheet(
                "background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; padding: 6px;"
            )
            goal_layout.addWidget(goal_text_lbl)
            self.detail_layout.addWidget(goal_frame)

        if not rows:
            empty = QLabel("这一天暂无日记内容。")
            empty.setStyleSheet("color: #57606a;")
            self.detail_layout.addWidget(empty)
            self.detail_layout.addStretch(1)
            return

        for row in rows:
            progress = (row["progress_content"] or "").strip()
            notes = (row["notes_content"] or "").strip()
            if not progress and not notes:
                progress = (row["content"] or "").strip()
            attachments = self.db.get_attachments(selected_date, row["task_id"], "progress")

            card = QFrame()
            card.setObjectName("TaskCard")
            card.setFrameShape(QFrame.Shape.StyledPanel)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 10, 10, 10)
            card_layout.setSpacing(8)

            task_title = QLabel(f"任务：{row['title']}")
            task_title.setStyleSheet("font-size: 14px; font-weight: 600;")
            card_layout.addWidget(task_title)

            progress_title = QLabel("进展")
            progress_title.setStyleSheet("font-size: 12px; color: #57606a;")
            card_layout.addWidget(progress_title)

            progress_text = QLabel(_md_to_html(progress) if progress else "（空）")
            progress_text.setWordWrap(True)
            progress_text.setTextFormat(Qt.TextFormat.RichText)
            progress_text.setStyleSheet("background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; padding: 6px;")
            card_layout.addWidget(progress_text)

            if attachments:
                attach_title = QLabel("进展附件")
                attach_title.setStyleSheet("font-size: 12px; color: #57606a;")
                card_layout.addWidget(attach_title)

                attachment_panel = QFrame()
                attachment_panel.setObjectName("ProgressAttachmentPanel")
                panel_layout = QGridLayout(attachment_panel)
                panel_layout.setContentsMargins(6, 6, 6, 6)
                panel_layout.setHorizontalSpacing(8)
                panel_layout.setVerticalSpacing(8)

                columns = 1 if len(attachments) <= 1 else (2 if len(attachments) <= 4 else 3)
                for c in range(columns):
                    panel_layout.setColumnStretch(c, 1)

                for idx, att in enumerate(attachments):
                    widget = AttachmentItemWidget(
                        file_path=att["file_path"],
                        display_name=att["display_name"],
                        on_delete=None,
                        allow_delete=False,
                        parent=attachment_panel,
                        path_resolver=self._path_resolver,
                        thumbnail_loader=self._thumbnail_loader,
                    )
                    panel_layout.addWidget(widget, idx // columns, idx % columns)
                card_layout.addWidget(attachment_panel)

            notes_title = QLabel("思考/备注")
            notes_title.setStyleSheet("font-size: 12px; color: #57606a;")
            card_layout.addWidget(notes_title)

            notes_text = QLabel(_md_to_html(notes) if notes else "（空）")
            notes_text.setWordWrap(True)
            notes_text.setTextFormat(Qt.TextFormat.RichText)
            notes_text.setStyleSheet("background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; padding: 6px;")
            card_layout.addWidget(notes_text)

            self.detail_layout.addWidget(card)

        self.detail_layout.addStretch(1)

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            child_widget = item.widget()
            child_layout = item.layout()
            if child_widget is not None:
                child_widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)


class PomodoroSettingsDialog(QDialog):
    def __init__(self, work_minutes: int, break_minutes: int, app_icon: Optional[QIcon] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("番茄钟设置")
        if app_icon is not None and not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setFixedWidth(320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        info = QLabel("每完成 4 轮工作后，第 4 次休息自动延长为 4 倍。")
        info.setWordWrap(True)
        info.setStyleSheet("color: #57606a;")
        layout.addWidget(info)

        work_row = QHBoxLayout()
        work_row.setContentsMargins(0, 0, 0, 0)
        work_row.setSpacing(8)
        work_row.addWidget(QLabel("工作时间(分钟)"))
        self.work_spin = QSpinBox()
        self.work_spin.setRange(1, 180)
        self.work_spin.setValue(max(1, int(work_minutes)))
        work_row.addWidget(self.work_spin, 1)
        layout.addLayout(work_row)

        break_row = QHBoxLayout()
        break_row.setContentsMargins(0, 0, 0, 0)
        break_row.setSpacing(8)
        break_row.addWidget(QLabel("休息时间(分钟)"))
        self.break_spin = QSpinBox()
        self.break_spin.setRange(1, 120)
        self.break_spin.setValue(max(1, int(break_minutes)))
        break_row.addWidget(self.break_spin, 1)
        layout.addLayout(break_row)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存")
        save_btn.clicked.connect(self.accept)
        actions.addWidget(cancel_btn)
        actions.addWidget(save_btn)
        layout.addLayout(actions)

    def values(self) -> tuple[int, int]:
        return int(self.work_spin.value()), int(self.break_spin.value())


class _ChangePasswordDialog(QDialog):
    def __init__(self, db: Database, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("修改密码")
        self.setFixedSize(300, 235)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(8)

        layout.addWidget(QLabel("当前密码："))
        self._old = QLineEdit()
        self._old.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self._old)

        layout.addWidget(QLabel("新密码（至少 4 位）："))
        self._new = QLineEdit()
        self._new.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self._new)

        layout.addWidget(QLabel("确认新密码："))
        self._confirm = QLineEdit()
        self._confirm.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self._confirm)

        btn_row = QHBoxLayout()
        ok_btn = QPushButton("确定")
        ok_btn.clicked.connect(self._try_accept)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(ok_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

        self._confirm.returnPressed.connect(self._try_accept)
        self._old.setFocus()

    def _try_accept(self):
        if not self.db.verify_password(self._old.text()):
            QMessageBox.critical(self, "密码错误", "当前密码不正确。")
            self._old.clear()
            self._old.setFocus()
            return
        new_pwd = self._new.text().strip()
        if len(new_pwd) < 4:
            QMessageBox.warning(self, "密码", "新密码至少 4 位。")
            return
        if new_pwd != self._confirm.text():
            QMessageBox.critical(self, "密码", "两次输入不一致。")
            return
        self.db.set_password(new_pwd)
        self.accept()


class AppSettingsDialog(QDialog):
    def __init__(
        self,
        db: Database,
        close_to_tray: bool,
        cloud_archive_dir: str = "",
        cloud_archive_key: str = "",
        auto_lock_minutes: int = 0,
        background_image_path: str = "",
        background_solid_color: str = "",
        app_icon: Optional[QIcon] = None,
        parent=None,
        on_lock_requested: Optional[Callable[[], None]] = None,
        on_manual_cloud_restore: Optional[Callable[[str, str], None]] = None,
        on_choose_background: Optional[Callable[[], bool]] = None,
        on_choose_solid_background: Optional[Callable[[], bool]] = None,
        on_clear_background: Optional[Callable[[], bool]] = None,
    ):
        super().__init__(parent)
        self._db = db
        self._on_lock_requested = on_lock_requested
        self._on_manual_cloud_restore = on_manual_cloud_restore
        self._on_choose_background = on_choose_background
        self._on_choose_solid_background = on_choose_solid_background
        self._on_clear_background = on_clear_background
        self._background_image_path = background_image_path.strip()
        self._background_solid_color = background_solid_color.strip()
        self.setWindowTitle("应用设置")
        if app_icon is not None and not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setFixedWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form = QWidget()
        scroll.setWidget(form)
        root.addWidget(scroll, 1)
        layout = QVBoxLayout(form)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        close_label = QLabel("关闭窗口行为")
        close_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(close_label)

        self._btn_group = QButtonGroup(self)
        tray_label = "缩小到系统托盘（可从托盘恢复）"
        if sys.platform == "darwin":
            tray_label = "隐藏到菜单栏（可从菜单栏图标或程序坞恢复）"
        self.tray_radio = QRadioButton(tray_label)
        self.quit_radio = QRadioButton("直接退出程序")
        self._btn_group.addButton(self.tray_radio)
        self._btn_group.addButton(self.quit_radio)
        self.tray_radio.setChecked(close_to_tray)
        self.quit_radio.setChecked(not close_to_tray)
        layout.addWidget(self.tray_radio)
        layout.addWidget(self.quit_radio)

        layout.addSpacing(4)

        cloud_label = QLabel("云存档路径")
        cloud_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(cloud_label)

        hint = QLabel("选择云存储（如网盘）中的文件夹，用于跨设备同步。点击 ⟳ 按钮可上传快照到此目录。")
        hint.setStyleSheet("color: gray; font-size: 11px;")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        cloud_row = QHBoxLayout()
        cloud_row.setSpacing(6)
        self._cloud_dir_edit = QLineEdit(cloud_archive_dir)
        self._cloud_dir_edit.setPlaceholderText("留空则不启用云同步")
        browse_btn = QPushButton("浏览…")
        browse_btn.setFixedWidth(64)
        browse_btn.clicked.connect(self._browse_cloud_dir)
        cloud_row.addWidget(self._cloud_dir_edit)
        cloud_row.addWidget(browse_btn)
        layout.addLayout(cloud_row)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        key_label = QLabel("同步密钥")
        key_label.setFixedWidth(64)
        self._cloud_key_edit = QLineEdit(cloud_archive_key)
        self._cloud_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._cloud_key_edit.setPlaceholderText("跨设备请填写一致密钥；留空则回退本机密钥")
        key_row.addWidget(key_label)
        key_row.addWidget(self._cloud_key_edit, 1)
        layout.addLayout(key_row)

        cloud_action_row = QHBoxLayout()
        cloud_action_row.setContentsMargins(0, 0, 0, 0)
        cloud_action_row.setSpacing(6)
        restore_btn = QPushButton("手动加载云存档覆盖本地")
        restore_btn.clicked.connect(self._manual_restore_cloud_archive)
        cloud_action_row.addWidget(restore_btn)
        cloud_action_row.addStretch(1)
        layout.addLayout(cloud_action_row)

        layout.addSpacing(4)
        self._ai_setup = AiSetupPanel(self)
        self.finished.connect(self._ai_setup.cancel)
        layout.addWidget(self._ai_setup)

        layout.addSpacing(4)

        appearance_label = QLabel("外观")
        appearance_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(appearance_label)

        self._background_status_label = QLabel()
        self._background_status_label.setStyleSheet("color: gray; font-size: 11px;")
        self._background_status_label.setWordWrap(True)
        layout.addWidget(self._background_status_label)

        bg_row = QHBoxLayout()
        bg_row.setContentsMargins(0, 0, 0, 0)
        bg_row.setSpacing(6)
        choose_bg_btn = QPushButton("更换背景图片…")
        choose_bg_btn.clicked.connect(self._choose_background)
        choose_bg_btn.setEnabled(self._on_choose_background is not None)
        choose_color_btn = QPushButton("更换纯色背景…")
        choose_color_btn.clicked.connect(self._choose_solid_background)
        choose_color_btn.setEnabled(self._on_choose_solid_background is not None)
        self._clear_bg_btn = QPushButton("清除背景")
        self._clear_bg_btn.clicked.connect(self._clear_background)
        bg_row.addWidget(choose_bg_btn)
        bg_row.addWidget(choose_color_btn)
        bg_row.addWidget(self._clear_bg_btn)
        bg_row.addStretch(1)
        layout.addLayout(bg_row)
        self._refresh_background_status()

        layout.addSpacing(4)

        sec_label = QLabel("安全")
        sec_label.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(sec_label)

        sec_row = QHBoxLayout()
        change_pwd_btn = QPushButton("修改密码…")
        change_pwd_btn.clicked.connect(self._open_change_password)
        lock_now_btn = QPushButton("立即锁定")
        lock_now_btn.clicked.connect(self._lock_now)
        sec_row.addWidget(change_pwd_btn)
        sec_row.addWidget(lock_now_btn)
        sec_row.addStretch(1)
        layout.addLayout(sec_row)

        enabled_auto_lock = int(auto_lock_minutes) > 0
        self._auto_lock_enable_check = QCheckBox("启用自动锁定")
        self._auto_lock_enable_check.setChecked(enabled_auto_lock)
        self._auto_lock_enable_check.toggled.connect(self._on_auto_lock_toggled)
        layout.addWidget(self._auto_lock_enable_check)

        self._auto_lock_row_widget = QWidget()
        lock_row = QHBoxLayout(self._auto_lock_row_widget)
        lock_row.setContentsMargins(0, 0, 0, 0)
        lock_row.setSpacing(6)
        self._auto_lock_label = QLabel("自动锁定（分钟）")
        lock_row.addWidget(self._auto_lock_label)
        self._auto_lock_spin = QSpinBox()
        self._auto_lock_spin.setRange(1, 240)
        self._auto_lock_spin.setSuffix(" 分钟")
        default_minutes = max(1, min(240, int(auto_lock_minutes))) if enabled_auto_lock else 15
        self._auto_lock_spin.setValue(default_minutes)
        lock_row.addWidget(self._auto_lock_spin, 1)
        layout.addWidget(self._auto_lock_row_widget)
        self._on_auto_lock_toggled(enabled_auto_lock)

        lock_hint = QLabel("启用后，空闲达到设定时长会自动锁定。")
        lock_hint.setStyleSheet("color: gray; font-size: 11px;")
        lock_hint.setWordWrap(True)
        layout.addWidget(lock_hint)

        layout.addStretch(1)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("确定")
        ok_btn.clicked.connect(self.accept)
        actions.addWidget(cancel_btn)
        actions.addWidget(ok_btn)
        root.addLayout(actions)
        preferred_height = form.sizeHint().height() + actions.sizeHint().height() + 48
        self.resize(480, min(preferred_height, self.screen().availableGeometry().height() - 48))

    def get_ai_model(self) -> str:
        return self._ai_setup.model()

    def _browse_cloud_dir(self):
        import os
        current = self._cloud_dir_edit.text().strip()
        start = current if current and os.path.isdir(current) else os.path.expanduser("~")
        folder = QFileDialog.getExistingDirectory(self, "选择云存档文件夹", start)
        if folder:
            self._cloud_dir_edit.setText(folder)

    def _open_change_password(self):
        if _ChangePasswordDialog(self._db, self).exec() == QDialog.DialogCode.Accepted:
            QMessageBox.information(self, "密码已修改", "密码修改成功。")

    def _lock_now(self):
        if self._on_lock_requested is None:
            return
        self.reject()
        self._on_lock_requested()

    def _manual_restore_cloud_archive(self):
        if self._on_manual_cloud_restore is None:
            return
        self._on_manual_cloud_restore(self.get_cloud_archive_dir(), self.get_cloud_archive_key())

    def _refresh_background_status(self):
        if self._background_image_path:
            self._background_status_label.setText("当前：已设置背景图片")
            self._clear_bg_btn.setEnabled(self._on_clear_background is not None)
        elif self._background_solid_color:
            self._background_status_label.setText(f"当前：纯色背景 {self._background_solid_color}")
            self._clear_bg_btn.setEnabled(self._on_clear_background is not None)
        else:
            self._background_status_label.setText("当前：未设置背景")
            self._clear_bg_btn.setEnabled(False)

    def _choose_background(self):
        if self._on_choose_background is None:
            return
        changed = bool(self._on_choose_background())
        if not changed:
            return
        parent = self.parent()
        if parent is not None:
            self._background_image_path = getattr(parent, "background_image_path", "") or ""
            self._background_solid_color = getattr(parent, "background_solid_color", "") or ""
        self._refresh_background_status()

    def _choose_solid_background(self):
        if self._on_choose_solid_background is None:
            return
        changed = bool(self._on_choose_solid_background())
        if not changed:
            return
        parent = self.parent()
        if parent is not None:
            self._background_image_path = getattr(parent, "background_image_path", "") or ""
            self._background_solid_color = getattr(parent, "background_solid_color", "") or ""
        self._refresh_background_status()

    def _clear_background(self):
        if self._on_clear_background is None:
            return
        changed = bool(self._on_clear_background())
        if not changed:
            return
        self._background_image_path = ""
        self._background_solid_color = ""
        self._refresh_background_status()

    def _on_auto_lock_toggled(self, checked: bool):
        self._auto_lock_row_widget.setEnabled(checked)
        self._auto_lock_label.setEnabled(checked)
        self._auto_lock_spin.setEnabled(checked)
        if checked:
            self._auto_lock_spin.setReadOnly(False)
            self._auto_lock_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
            self._auto_lock_spin.setStyleSheet("")
            self._auto_lock_label.setStyleSheet("")
            return
        self._auto_lock_spin.clearFocus()
        self._auto_lock_spin.setReadOnly(True)
        self._auto_lock_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._auto_lock_spin.setStyleSheet(
            "QSpinBox { color: #8c959f; background: rgba(235, 238, 242, 140); }"
        )
        self._auto_lock_label.setStyleSheet("color: #8c959f;")

    def close_to_tray(self) -> bool:
        return self.tray_radio.isChecked()

    def get_cloud_archive_dir(self) -> str:
        return self._cloud_dir_edit.text().strip()

    def get_cloud_archive_key(self) -> str:
        return self._cloud_key_edit.text().strip()

    def get_auto_lock_minutes(self) -> int:
        if not self._auto_lock_enable_check.isChecked():
            return 0
        return int(self._auto_lock_spin.value())


class CountdownEditDialog(QDialog):
    def __init__(self, name: str = "", target_date: str = "", app_icon: Optional[QIcon] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("倒计时事件")
        if app_icon is not None and not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setFixedWidth(300)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        layout.addWidget(QLabel("事件名称"))
        self._name_edit = QLineEdit(name)
        self._name_edit.setPlaceholderText("例：高考、生日、旅行出发")
        layout.addWidget(self._name_edit)

        layout.addWidget(QLabel("目标日期"))
        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        if target_date:
            self._date_edit.setDate(QDate.fromString(target_date, "yyyy-MM-dd"))
        else:
            self._date_edit.setDate(QDate.currentDate())
        layout.addWidget(self._date_edit)

        layout.addStretch(1)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("确定")
        ok_btn.clicked.connect(self._on_accept)
        actions.addWidget(cancel_btn)
        actions.addWidget(ok_btn)
        layout.addLayout(actions)

    def _on_accept(self):
        if not self._name_edit.text().strip():
            QMessageBox.warning(self, "提示", "事件名称不能为空。")
            return
        self.accept()

    def get_values(self) -> tuple[str, str]:
        return self._name_edit.text().strip(), self._date_edit.date().toString("yyyy-MM-dd")
