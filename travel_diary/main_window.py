import datetime
import os
import tempfile
from pathlib import Path
import sys
from typing import Optional

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, Property, QPropertyAnimation, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QColor, QFont, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QSizePolicy,
    QSystemTrayIcon,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from .ai_client import MODEL_SETTING, configured_model
from .ai_dialog import AiResultDialog
from .ai_diary import TOMORROW_PLAN, read_day
from .ai_setup import AiAvailability
from .cloud_sync import SNAPSHOT_NAME, CloudSnapshot, CloudSync
from .constants import APP_TITLE, DEFAULT_MAIN_TIP_TEXT
from .dialogs import AppSettingsDialog, CountdownEditDialog, HistoryDialog, LoginDialog, PomodoroSettingsDialog, TaskManagerDialog
from .crypto import DecryptedTempCache, is_encrypted_file
from .runtime import get_local_setting, read_cloud_archive_dir, set_local_setting, write_cloud_archive_dir
from .storage import Database
from .thumbnails import ThumbnailLoader
from .widgets import AttachmentItemWidget, DoubleClickLabel, FormattedTaskTextEdit, PasteImagePayload, TaskTextEdit, format_countdown_seconds
from shiboken6 import isValid as shiboken_is_valid


class RotatingArrowWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._angle = 0.0
        self.setFixedSize(16, 16)
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def _get_angle(self): return self._angle
    def _set_angle(self, v):
        self._angle = v
        self.update()
    angle = Property(float, _get_angle, _set_angle)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        painter.translate(cx, cy)
        painter.rotate(self._angle)
        painter.translate(-cx, -cy)
        pen = QPen(QColor("#334155"), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(3.0, 5.5)
        path.lineTo(cx, 10.5)
        path.lineTo(13.0, 5.5)
        painter.drawPath(path)


class TodayGoalToggleButton(QFrame):
    clicked = Signal()

    def __init__(self, title: str = "今日目标", parent=None):
        super().__init__(parent)
        self.setObjectName("TodayGoalToggleBtn")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(4)
        text_lbl = QLabel(title)
        text_lbl.setObjectName("TodayGoalToggleBtnText")
        text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.arrow = RotatingArrowWidget()
        h.addWidget(text_lbl)
        h.addStretch(1)
        h.addWidget(self.arrow)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class PomodoroFloatingWindow(QWidget):
    closed = Signal()
    play_pause_clicked = Signal()
    reset_clicked = Signal()

    def __init__(self, app_icon: Optional[QIcon] = None, parent=None):
        super().__init__(parent)
        self.setObjectName("PomodoroFloatWindow")
        self.setWindowTitle("会悬浮的魔法番茄钟")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        if app_icon is not None and not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.resize(260, 170)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        title = QLabel("魔女の番茄钟")
        title.setObjectName("SidebarTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(title)

        self.time_label = QLabel("00:00:00")
        self.time_label.setObjectName("PomodoroFloatTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.time_label)

        self.phase_label = QLabel("")
        self.phase_label.setObjectName("PomodoroMetaLabel")
        self.phase_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.phase_label)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)
        self.play_pause_btn = QPushButton("▶")
        self.play_pause_btn.setObjectName("PomodoroIconBtn")
        self.play_pause_btn.setToolTip("开始")
        self.reset_btn = QPushButton("↺")
        self.reset_btn.setObjectName("PomodoroIconBtn")
        self.reset_btn.setToolTip("重置")
        self.play_pause_btn.clicked.connect(self.play_pause_clicked)
        self.reset_btn.clicked.connect(self.reset_clicked)
        btn_row.addWidget(self.play_pause_btn)
        btn_row.addWidget(self.reset_btn)
        root.addLayout(btn_row)

    def update_display(self, time_text: str, phase_text: str, running: bool):
        self.time_label.setText(time_text)
        self.phase_label.setText(phase_text)
        if running:
            self.play_pause_btn.setText("⏸")
            self.play_pause_btn.setToolTip("暂停")
        else:
            self.play_pause_btn.setText("▶")
            self.play_pause_btn.setToolTip("开始")

    def closeEvent(self, event: QCloseEvent):
        super().closeEvent(event)
        self.closed.emit()


class DiaryMainWindow(QMainWindow):
    def __init__(self, db: Database, app_icon: Optional[QIcon] = None):
        super().__init__()
        self.db = db
        self.app_icon = app_icon
        self._ai_availability = AiAvailability(self)
        try:
            DecryptedTempCache.cleanup_stale_dirs()
        except Exception:
            pass
        self.main_tip_text = self.load_main_tip_text()
        self.motto_text = self.db.get_setting("daily_motto") or ""
        self.background_image_path = self.load_background_image_path()
        self.background_solid_color = self.load_background_solid_color()
        self.cloud_archive_key = self.load_cloud_archive_key()
        self._thumbnail_loader = ThumbnailLoader(self)
        self._apply_attachment_passphrase()
        self.content_splitter_ratio = self.load_content_splitter_ratio()
        self.sidebar_splitter_ratio = self.load_sidebar_splitter_ratio()
        self.left_sidebar_splitter_ratio = self.load_left_sidebar_splitter_ratio()
        self.countdown_width = self.load_countdown_width()
        self.pomodoro_total_minutes = self.load_pomodoro_total_minutes()
        self.pomodoro_work_minutes = self.load_pomodoro_work_minutes()
        self.pomodoro_break_minutes = self.load_pomodoro_break_minutes()
        self.pomodoro_ring_path = self.load_pomodoro_ring_path()
        self.pomodoro_volume = self.load_pomodoro_volume()
        self.auto_lock_minutes = self.load_auto_lock_minutes()
        self.close_to_tray = self.load_close_to_tray()
        self.current_date = self.db.get_current_date()
        self.entry_widgets = {}
        self.progress_attachment_panels = {}
        self.title_widgets = {}
        self.task_title_cache = {}
        self.save_timers = {}
        self.title_save_timers = {}
        self.tip_save_timer = QTimer(self)
        self.tip_save_timer.setSingleShot(True)
        self.tip_save_timer.timeout.connect(self.save_main_tip_text)
        self.motto_save_timer = QTimer(self)
        self.motto_save_timer.setSingleShot(True)
        self.motto_save_timer.timeout.connect(self.save_motto)
        self.splitter_save_timer = QTimer(self)
        self.splitter_save_timer.setSingleShot(True)
        self.splitter_save_timer.timeout.connect(self.save_content_splitter_ratio)
        self.tomorrow_goal_save_timer = QTimer(self)
        self.tomorrow_goal_save_timer.setSingleShot(True)
        self.tomorrow_goal_save_timer.timeout.connect(self.save_tomorrow_goal)
        self.pomodoro_timer = QTimer(self)
        self.pomodoro_timer.setInterval(1000)
        self.pomodoro_timer.timeout.connect(self.on_pomodoro_tick)
        self.pomodoro_total_remaining_seconds = self.pomodoro_total_minutes * 60
        self.pomodoro_phase_remaining_seconds = self.pomodoro_total_remaining_seconds
        self.pomodoro_current_phase = "work"
        self.pomodoro_completed_work_sessions = 0
        self.pomodoro_running = False
        self._pomodoro_alert_prompt_active = False
        self._auto_lock_pending_after_prompt = False
        self._locked_while_hidden = False
        self._lock_dialog: Optional[LoginDialog] = None
        self.pomodoro_player = QMediaPlayer(self)
        self.pomodoro_audio_output = QAudioOutput(self)
        self.pomodoro_audio_output.setVolume(self.pomodoro_volume / 100.0)
        self.pomodoro_player.setAudioOutput(self.pomodoro_audio_output)
        self.pomodoro_player.playbackStateChanged.connect(self._on_preview_playback_state_changed)
        self.pomodoro_float_window: Optional[PomodoroFloatingWindow] = None
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(1000)
        self.clock_timer.timeout.connect(self.update_datetime_display)
        self.day_check_timer = QTimer(self)
        self.db_watch_timer = QTimer(self)
        self.tray_icon: Optional[QSystemTrayIcon] = None
        self.tray_menu: Optional[QMenu] = None
        self._allow_real_close = False
        self._tray_hide_tip_shown = False
        self._db_check_pending = False
        self._last_active_task_edit: Optional[TaskTextEdit] = None
        self._app_obj: Optional[QApplication] = None
        self._cloud_sync = CloudSync(self.db, self._effective_cloud_snapshot_key, self)
        self._cloud_sync.auto_uploaded.connect(lambda: self.statusBar().showMessage("云存档已自动同步", 2000))
        self.auto_lock_timer = QTimer(self)
        self.auto_lock_timer.setSingleShot(True)
        self.auto_lock_timer.timeout.connect(self._on_auto_lock_timeout)
        

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(APP_TITLE)
        if self.app_icon is not None and not self.app_icon.isNull():
            self.setWindowIcon(self.app_icon)
        self.resize(1000, 680)
        self.setMinimumSize(820, 460)
        self._build_ui()
        self.apply_background_image()
        self.render_tasks()
        self.update_datetime_display()
        self.clock_timer.start()
        self.setup_auto_day_refresh()
        self.setup_external_db_watch()
        self.setup_system_tray()
        QTimer.singleShot(0, self._check_initial_cloud_restore)
        app = QApplication.instance()
        if app is not None:
            self._app_obj = app
            app.applicationStateChanged.connect(self.on_app_state_changed)
            app.installEventFilter(self)
        QTimer.singleShot(0, self._refresh_auto_lock_timer)

    def eventFilter(self, watched, event) -> bool:
        if self._allow_real_close:
            return False
        try:
            if watched is None or event is None:
                return False
            if not shiboken_is_valid(watched):
                return False
            if not shiboken_is_valid(event):
                return False
            etype = event.type()
        except RuntimeError:
            return False

        active_edit = self._find_task_edit_ancestor(watched)
        if active_edit is not None and etype in (
            QEvent.Type.FocusIn,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.KeyPress,
        ):
            self._last_active_task_edit = active_edit
        if etype in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.KeyPress,
            QEvent.Type.Wheel,
            QEvent.Type.TouchBegin,
        ):
            self._refresh_auto_lock_timer()

        if sys.platform == "darwin" and not self._allow_real_close and self.close_to_tray:
            if etype == QEvent.Type.ApplicationActivate and (not self.isVisible() or self.isMinimized()):
                QTimer.singleShot(0, self.restore_from_tray)
        try:
            return super().eventFilter(watched, event)
        except RuntimeError:
            return False

    def _detach_app_hooks(self):
        app = self._app_obj
        if app is None:
            return
        try:
            app.removeEventFilter(self)
        except RuntimeError:
            pass
        try:
            app.applicationStateChanged.disconnect(self.on_app_state_changed)
        except (TypeError, RuntimeError):
            pass
        self._app_obj = None

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("MainRoot")
        self.root_widget = root
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        header_panel = QFrame()
        header_panel.setObjectName("HeaderPanel")
        header_panel_layout = QVBoxLayout(header_panel)
        header_panel_layout.setContentsMargins(10, 10, 10, 10)
        header_panel_layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.date_label = QLabel(self.current_date)
        self.date_label.setObjectName("DateBadge")
        header.addWidget(self.date_label)
        header.addStretch(1)

        manage_btn = QPushButton("管理任务")
        manage_btn.clicked.connect(self.open_task_manager)
        history_btn = QPushButton("旅程回忆")
        history_btn.clicked.connect(self.open_history)
        sync_btn = QPushButton("⟳")
        sync_btn.setObjectName("PomodoroIconBtn")
        sync_btn.setToolTip("上传快照到云存档路径")
        sync_btn.clicked.connect(self.force_sync_main_db)
        app_settings_btn = QPushButton("⚙")
        app_settings_btn.setObjectName("PomodoroIconBtn")
        app_settings_btn.setToolTip("应用设置")
        app_settings_btn.clicked.connect(self.open_app_settings)

        for btn in [sync_btn, manage_btn, history_btn, app_settings_btn]:
            header.addWidget(btn)

        header_panel_layout.addLayout(header)

        outer.addWidget(header_panel)

        self.tip_edit = TaskTextEdit()
        self.tip_edit.setObjectName("MainTipEdit")
        self.tip_edit.setPlaceholderText("可编辑提示语")
        self.tip_edit.setToolTip("可直接编辑这行提示语，输入会自动保存。")
        self.tip_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.tip_edit.setMarkdownText(self.main_tip_text)
        self.tip_edit.textChanged.connect(self.schedule_tip_save)
        self.tip_edit.focus_lost.connect(self.save_main_tip_text)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.viewport().setObjectName("TaskViewport")

        self.task_container = QWidget()
        self.task_container.setObjectName("TaskContainer")
        self.task_layout = QVBoxLayout(self.task_container)
        self.task_layout.setContentsMargins(0, 0, 0, 0)
        self.task_layout.setSpacing(10)
        self.task_layout.addStretch(1)

        self.scroll_area.setWidget(self.task_container)

        self.today_goal_text = TaskTextEdit()
        self.today_goal_text.setObjectName("TodayGoalText")
        self.today_goal_text.setReadOnly(True)
        self.today_goal_text.setPlaceholderText("（暂无）")
        self.today_goal_text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        center_wrapper = QWidget()
        center_wrapper.setObjectName("TaskContainer")
        center_wrapper_layout = QVBoxLayout(center_wrapper)
        center_wrapper_layout.setContentsMargins(0, 0, 0, 0)
        center_wrapper_layout.setSpacing(0)

        center_header = QWidget()
        center_header.setObjectName("TaskContainer")
        center_header_layout = QVBoxLayout(center_header)
        center_header_layout.setContentsMargins(12, 16, 12, 16)
        center_header_layout.setSpacing(10)

        center_title_lbl = QLabel("旅行日记")
        center_title_lbl.setObjectName("SidebarTitle")
        center_header_layout.addWidget(center_title_lbl)

        self.motto_label = DoubleClickLabel()
        self.motto_label.setObjectName("MottoLabel")
        self.motto_label.setWordWrap(True)
        self.motto_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.motto_label.setToolTip("双击可编辑")
        self.motto_label.double_clicked.connect(self.start_edit_motto)

        self.motto_edit = TaskTextEdit()
        self.motto_edit.setObjectName("MottoEdit")
        self.motto_edit.setPlaceholderText("这位不输给色彩斑斓的鲜花，美得如花般绽放的人是谁呢？ ——没错，就是我")
        self.motto_edit.enable_auto_height(min_height=self.motto_edit.single_line_height())
        self.motto_edit.textChanged.connect(self.schedule_motto_save)
        self.motto_edit.focus_lost.connect(self.finish_edit_motto)
        self.motto_edit.hide()

        self._refresh_motto_label()
        center_header_layout.addWidget(self.motto_label)
        center_header_layout.addWidget(self.motto_edit)

        center_wrapper_layout.addWidget(center_header)
        center_wrapper_layout.addWidget(self.scroll_area, 1)

        sidebar = QFrame()
        sidebar.setObjectName("RightSidebar")
        sidebar.setMinimumWidth(220)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(8, 8, 8, 8)
        sidebar_layout.setSpacing(8)

        tip_panel = QFrame()
        tip_panel.setObjectName("SidebarSection")
        tip_layout = QVBoxLayout(tip_panel)
        tip_layout.setContentsMargins(10, 10, 10, 10)
        tip_layout.setSpacing(6)

        tip_header = QHBoxLayout()
        tip_header.setContentsMargins(0, 0, 0, 0)
        tip_header.setSpacing(4)
        sidebar_title = QLabel("日志")
        sidebar_title.setObjectName("SidebarTitle")
        tip_header.addWidget(sidebar_title)
        tip_header.addStretch(1)
        tip_heading_btn, tip_bold_btn, tip_italic_btn, tip_strike_btn, tip_list_btn = self._make_format_buttons(self.tip_edit)
        tip_header.addWidget(tip_heading_btn)
        tip_header.addWidget(tip_bold_btn)
        tip_header.addWidget(tip_italic_btn)
        tip_header.addWidget(tip_strike_btn)
        tip_header.addWidget(tip_list_btn)
        tip_layout.addLayout(tip_header)
        tip_layout.addWidget(self.tip_edit, 1)

        pomodoro_panel = QFrame()
        pomodoro_panel.setObjectName("PomodoroPanel")
        pomodoro_layout = QVBoxLayout(pomodoro_panel)
        pomodoro_layout.setContentsMargins(10, 10, 10, 10)
        pomodoro_layout.setSpacing(8)

        pomodoro_head = QHBoxLayout()
        pomodoro_head.setContentsMargins(0, 0, 0, 0)
        pomodoro_head.setSpacing(6)
        pomodoro_title = QLabel("魔女の番茄钟")
        pomodoro_title.setObjectName("SidebarTitle")
        pomodoro_head.addWidget(pomodoro_title)
        pomodoro_head.addStretch(1)
        self.pomodoro_float_btn = QPushButton("↗")
        self.pomodoro_float_btn.setObjectName("PomodoroFloatToggle")
        icon_font = QFont(self.pomodoro_float_btn.font())
        icon_font.setPointSize(13)
        icon_font.setBold(True)
        self.pomodoro_float_btn.setFont(icon_font)
        self.pomodoro_float_btn.setFixedSize(30, 30)
        self.pomodoro_float_btn.setToolTip("打开悬浮窗")
        self.pomodoro_float_btn.setCheckable(True)
        self.pomodoro_float_btn.clicked.connect(self.toggle_pomodoro_float_window)
        pomodoro_head.addWidget(self.pomodoro_float_btn)
        pomodoro_layout.addLayout(pomodoro_head)

        self.pomodoro_stage_label = QLabel("")
        self.pomodoro_stage_label.setObjectName("PomodoroMetaLabel")
        self.pomodoro_stage_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pomodoro_layout.addWidget(self.pomodoro_stage_label)

        self.pomodoro_time_label = QLabel("00:00:00")
        self.pomodoro_time_label.setObjectName("PomodoroTimeLabel")
        self.pomodoro_time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pomodoro_layout.addWidget(self.pomodoro_time_label)

        self.pomodoro_phase_label = QLabel("")
        self.pomodoro_phase_label.setObjectName("PomodoroMetaLabel")
        self.pomodoro_phase_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pomodoro_layout.addWidget(self.pomodoro_phase_label)

        self.pomodoro_rule_label = QLabel("")
        self.pomodoro_rule_label.setObjectName("PomodoroMetaLabel")
        self.pomodoro_rule_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pomodoro_layout.addWidget(self.pomodoro_rule_label)

        duration_row = QHBoxLayout()
        duration_row.setContentsMargins(0, 0, 0, 0)
        duration_row.setSpacing(6)
        duration_row.addWidget(QLabel("总时长(分钟)"))
        self.pomodoro_spin = QSpinBox()
        self.pomodoro_spin.setRange(1, 720)
        self.pomodoro_spin.setValue(self.pomodoro_total_minutes)
        self.pomodoro_spin.valueChanged.connect(self.on_pomodoro_total_minutes_changed)
        duration_row.addWidget(self.pomodoro_spin, 1)
        pomodoro_layout.addLayout(duration_row)

        button_row = QHBoxLayout()
        button_row.setContentsMargins(0, 0, 0, 0)
        button_row.setSpacing(6)
        self.pomodoro_play_pause_btn = QPushButton("▶")
        self.pomodoro_play_pause_btn.setObjectName("PomodoroIconBtn")
        self.pomodoro_play_pause_btn.setToolTip("开始")
        self.pomodoro_play_pause_btn.clicked.connect(self.toggle_pomodoro)
        self.pomodoro_reset_btn = QPushButton("↺")
        self.pomodoro_reset_btn.setObjectName("PomodoroIconBtn")
        self.pomodoro_reset_btn.setToolTip("重置")
        self.pomodoro_reset_btn.clicked.connect(self.reset_pomodoro)
        self.pomodoro_settings_btn = QPushButton("⚙")
        self.pomodoro_settings_btn.setObjectName("PomodoroIconBtn")
        self.pomodoro_settings_btn.setToolTip("设置")
        self.pomodoro_settings_btn.clicked.connect(self.open_pomodoro_settings)
        button_row.addWidget(self.pomodoro_play_pause_btn)
        button_row.addWidget(self.pomodoro_reset_btn)
        button_row.addWidget(self.pomodoro_settings_btn)
        pomodoro_layout.addLayout(button_row)

        ring_title = QLabel("铃声")
        ring_title.setObjectName("PomodoroMetaLabel")
        pomodoro_layout.addWidget(ring_title)

        self.pomodoro_ring_label = QLabel("")
        self.pomodoro_ring_label.setObjectName("PomodoroRingPath")
        self.pomodoro_ring_label.setWordWrap(True)
        pomodoro_layout.addWidget(self.pomodoro_ring_label)

        ring_btn_row = QHBoxLayout()
        ring_btn_row.setContentsMargins(0, 0, 0, 0)
        ring_btn_row.setSpacing(6)
        choose_ring_btn = QPushButton("选择铃声")
        choose_ring_btn.clicked.connect(self.choose_pomodoro_ring)
        self.preview_ring_btn = QPushButton("▶")
        self.preview_ring_btn.setObjectName("PomodoroIconBtn")
        self.preview_ring_btn.setToolTip("试听")
        self.preview_ring_btn.clicked.connect(self.preview_pomodoro_ring)
        ring_btn_row.addWidget(choose_ring_btn)
        ring_btn_row.addWidget(self.preview_ring_btn)
        pomodoro_layout.addLayout(ring_btn_row)

        volume_row = QHBoxLayout()
        volume_row.setContentsMargins(0, 0, 0, 0)
        volume_row.setSpacing(6)
        volume_row.addWidget(QLabel("音量"))
        self.pomodoro_volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.pomodoro_volume_slider.setRange(0, 100)
        self.pomodoro_volume_slider.setValue(self.pomodoro_volume)
        self.pomodoro_volume_slider.valueChanged.connect(self.on_pomodoro_volume_changed)
        self.pomodoro_volume_value_label = QLabel(f"{self.pomodoro_volume}%")
        self.pomodoro_volume_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.pomodoro_volume_value_label.setMinimumWidth(44)
        volume_row.addWidget(self.pomodoro_volume_slider, 1)
        volume_row.addWidget(self.pomodoro_volume_value_label)
        pomodoro_layout.addLayout(volume_row)
        pomodoro_layout.addStretch(1)

        pomodoro_scroll = QScrollArea()
        pomodoro_scroll.setObjectName("SidebarInnerScroll")
        pomodoro_scroll.setWidgetResizable(True)
        pomodoro_scroll.setFrameShape(QFrame.Shape.NoFrame)
        pomodoro_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        pomodoro_scroll.viewport().setObjectName("SidebarInnerViewport")
        pomodoro_scroll.setWidget(pomodoro_panel)

        self.sidebar_splitter = QSplitter(Qt.Orientation.Vertical)
        self.sidebar_splitter.setObjectName("RightSidebarSplitter")
        self.sidebar_splitter.setChildrenCollapsible(False)
        self.sidebar_splitter.addWidget(tip_panel)
        self.sidebar_splitter.addWidget(pomodoro_scroll)
        self.sidebar_splitter.setStretchFactor(0, 1)
        self.sidebar_splitter.setStretchFactor(1, 1)
        self.sidebar_splitter.splitterMoved.connect(self.schedule_splitter_ratio_save)
        sidebar_layout.addWidget(self.sidebar_splitter, 1)
        self.reset_pomodoro_state()
        self.update_pomodoro_rule_label()
        self.update_pomodoro_time_label()
        self.update_pomodoro_phase_label()
        self.update_pomodoro_ring_label()
        self.set_pomodoro_running_ui(False)

        # Left sidebar — two modules stacked vertically (mirrors right sidebar)
        countdown_panel = QFrame()
        countdown_panel.setObjectName("LeftSidebar")
        countdown_panel.setMinimumWidth(150)
        cd_layout = QVBoxLayout(countdown_panel)
        cd_layout.setContentsMargins(8, 8, 8, 8)
        cd_layout.setSpacing(8)

        # Module 1: 日期倒计时
        countdown_section = QFrame()
        countdown_section.setObjectName("SidebarSection")
        countdown_section_layout = QVBoxLayout(countdown_section)
        countdown_section_layout.setContentsMargins(10, 10, 10, 10)
        countdown_section_layout.setSpacing(6)

        cd_header = QHBoxLayout()
        cd_header.setContentsMargins(0, 0, 0, 0)
        cd_header.setSpacing(4)
        cd_title = QLabel("日期倒计时")
        cd_title.setObjectName("SidebarTitle")
        cd_header.addWidget(cd_title)
        cd_header.addStretch(1)
        cd_add_btn = QPushButton("+")
        cd_add_btn.setObjectName("PomodoroIconBtn")
        cd_add_btn.setToolTip("添加倒计时")
        cd_add_btn.setFixedSize(28, 28)
        cd_add_btn.setStyleSheet("font-size: 24px; font-weight: 700;")
        cd_add_btn.clicked.connect(self._open_add_countdown)
        cd_header.addWidget(cd_add_btn)
        countdown_section_layout.addLayout(cd_header)

        cd_scroll = QScrollArea()
        cd_scroll.setObjectName("CountdownScrollArea")
        cd_scroll.setWidgetResizable(True)
        cd_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        cd_scroll.viewport().setObjectName("CountdownViewport")
        self.countdown_items_widget = QWidget()
        self.countdown_items_widget.setObjectName("CountdownItemsContainer")
        self.countdown_items_layout = QVBoxLayout(self.countdown_items_widget)
        self.countdown_items_layout.setContentsMargins(0, 0, 0, 0)
        self.countdown_items_layout.setSpacing(6)
        self.countdown_items_layout.addStretch(1)
        cd_scroll.setWidget(self.countdown_items_widget)
        countdown_section_layout.addWidget(cd_scroll, 1)

        # Module 2: 今日目标
        goals_section = QFrame()
        goals_section.setObjectName("SidebarSection")
        goals_section_layout = QVBoxLayout(goals_section)
        goals_section_layout.setContentsMargins(10, 10, 10, 10)
        goals_section_layout.setSpacing(6)

        today_header_row = QHBoxLayout()
        today_header_row.setContentsMargins(0, 0, 0, 0)
        today_header_row.setSpacing(4)
        today_title_lbl = QLabel("今日目标")
        today_title_lbl.setObjectName("SidebarTitle")
        today_header_row.addWidget(today_title_lbl)
        today_header_row.addStretch(1)
        goals_section_layout.addLayout(today_header_row)
        goals_section_layout.addWidget(self.today_goal_text, 1)

        self.left_sidebar_splitter = QSplitter(Qt.Orientation.Vertical)
        self.left_sidebar_splitter.setObjectName("LeftSidebarSplitter")
        self.left_sidebar_splitter.setChildrenCollapsible(False)
        self.left_sidebar_splitter.addWidget(goals_section)
        self.left_sidebar_splitter.addWidget(countdown_section)
        self.left_sidebar_splitter.setStretchFactor(0, 2)
        self.left_sidebar_splitter.setStretchFactor(1, 3)
        self.left_sidebar_splitter.splitterMoved.connect(self.schedule_splitter_ratio_save)

        self.today_goal_toggle_btn = TodayGoalToggleButton("设定明日目标")
        self.today_goal_toggle_btn.clicked.connect(self._toggle_today_panel)
        cd_layout.addWidget(self.today_goal_toggle_btn)
        cd_layout.addWidget(self.left_sidebar_splitter, 1)

        self.countdown_panel = countdown_panel
        self.today_panel = QFrame(countdown_panel)
        self.today_panel.setObjectName("TodayDropdownPanel")
        today_panel_layout = QVBoxLayout(self.today_panel)
        today_panel_layout.setContentsMargins(10, 10, 10, 10)
        today_panel_layout.setSpacing(6)
        today_panel_title_lbl = QLabel("明日目标")
        today_panel_title_lbl.setObjectName("SidebarTitle")
        today_panel_layout.addWidget(today_panel_title_lbl)
        self.generate_tomorrow_btn = QPushButton("生成明日计划")
        self.generate_tomorrow_btn.clicked.connect(self._generate_tomorrow_plan)
        today_panel_layout.addWidget(self.generate_tomorrow_btn)
        self.tomorrow_goal_edit = TaskTextEdit()
        self.tomorrow_goal_edit.setObjectName("TomorrowGoalEdit")
        self.tomorrow_goal_edit.setPlaceholderText("输入明日目标...")
        self.tomorrow_goal_edit.document().setIndentWidth(16)
        self.tomorrow_goal_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.tomorrow_goal_edit.textChanged.connect(self.schedule_tomorrow_goal_save)
        self.tomorrow_goal_edit.focus_lost.connect(self.save_tomorrow_goal)

        tmr_h, tmr_b, tmr_i, tmr_s, tmr_l = self._make_format_buttons(self.tomorrow_goal_edit)
        tomorrow_fmt_row = QHBoxLayout()
        tomorrow_fmt_row.setContentsMargins(0, 0, 0, 0)
        tomorrow_fmt_row.setSpacing(4)
        tomorrow_fmt_row.addWidget(tmr_h)
        tomorrow_fmt_row.addWidget(tmr_b)
        tomorrow_fmt_row.addWidget(tmr_i)
        tomorrow_fmt_row.addWidget(tmr_s)
        tomorrow_fmt_row.addWidget(tmr_l)
        tomorrow_fmt_row.addStretch(1)
        today_panel_layout.addLayout(tomorrow_fmt_row)
        today_panel_layout.addWidget(self.tomorrow_goal_edit, 1)
        self.today_panel.hide()
        self._today_panel_open = False
        self._hide_today_panel_on_finish = False

        self._panel_anim = QPropertyAnimation(self.today_panel, b"geometry")
        self._panel_anim.setDuration(220)
        self._panel_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._panel_anim.finished.connect(self._on_today_panel_anim_finished)

        self._arrow_anim = QPropertyAnimation(self.today_goal_toggle_btn.arrow, b"angle")
        self._arrow_anim.setDuration(220)
        self._arrow_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.content_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.content_splitter.setObjectName("MainContentSplitter")
        self.content_splitter.setChildrenCollapsible(False)
        self.content_splitter.addWidget(countdown_panel)
        self.content_splitter.addWidget(center_wrapper)
        self.content_splitter.addWidget(sidebar)
        self.content_splitter.setStretchFactor(0, 1)
        self.content_splitter.setStretchFactor(1, 4)
        self.content_splitter.setStretchFactor(2, 1)
        self.content_splitter.splitterMoved.connect(self.schedule_splitter_ratio_save)
        body_panel = QFrame()
        body_panel.setObjectName("BodyPanel")
        body_layout = QVBoxLayout(body_panel)
        body_layout.setContentsMargins(8, 8, 8, 8)
        body_layout.setSpacing(0)
        body_layout.addWidget(self.content_splitter)
        outer.addWidget(body_panel, 1)

        QTimer.singleShot(0, self.apply_content_splitter_ratio)
        self.render_countdowns()
        self.refresh_goals_display()

        self.statusBar().setAutoFillBackground(False)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage("就绪")

    def clear_task_layout(self):
        while self.task_layout.count() > 0:
            item = self.task_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def update_datetime_display(self):
        self.date_label.setText(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def _load_local_pref(self, key: str) -> Optional[str]:
        saved = get_local_setting(key)
        if saved is not None:
            return saved
        legacy = self.db.get_setting(key)
        if legacy is not None:
            set_local_setting(key, legacy)
        return legacy

    def _save_local_pref(self, key: str, value: Optional[str]) -> None:
        set_local_setting(key, value)

    
    def load_main_tip_text(self) -> str:
        saved = self.db.get_setting("main_tip_text")
        if saved is None:
            return DEFAULT_MAIN_TIP_TEXT
        return saved

    def load_background_image_path(self) -> str:
        saved = self._load_local_pref("background_image_path")
        if not saved:
            return ""
        if Path(saved).exists():
            return saved
        self._save_local_pref("background_image_path", "")
        return ""

    def load_background_solid_color(self) -> str:
        saved = (self._load_local_pref("background_solid_color") or "").strip()
        if not saved:
            return ""
        color = QColor(saved)
        if color.isValid():
            return color.name(QColor.NameFormat.HexRgb)
        self._save_local_pref("background_solid_color", "")
        return ""

    def load_cloud_archive_key(self) -> str:
        return (self._load_local_pref("cloud_archive_key") or "").strip()

    def load_content_splitter_ratio(self) -> float:
        saved = self._load_local_pref("content_splitter_ratio")
        try:
            ratio = float(saved) if saved is not None else 0.74
        except (TypeError, ValueError):
            ratio = 0.74
        return min(0.85, max(0.15, ratio))

    def load_sidebar_splitter_ratio(self) -> float:
        saved = self._load_local_pref("sidebar_splitter_ratio")
        try:
            ratio = float(saved) if saved is not None else 0.5
        except (TypeError, ValueError):
            ratio = 0.5
        return min(0.8, max(0.2, ratio))

    def load_left_sidebar_splitter_ratio(self) -> float:
        saved = self._load_local_pref("left_sidebar_splitter_ratio")
        try:
            ratio = float(saved) if saved is not None else 0.6
        except (TypeError, ValueError):
            ratio = 0.6
        return min(0.85, max(0.15, ratio))

    def load_countdown_width(self) -> int:
        saved = self._load_local_pref("countdown_width")
        try:
            return max(150, min(400, int(saved))) if saved is not None else 180
        except (TypeError, ValueError):
            return 180

    def load_pomodoro_total_minutes(self) -> int:
        saved = self._load_local_pref("pomodoro_total_minutes")
        if saved is None:
            # Backward compatibility with old single-duration key.
            saved = self._load_local_pref("pomodoro_minutes")
        try:
            minutes = int(saved) if saved is not None else 25
        except (TypeError, ValueError):
            minutes = 25
        return min(720, max(1, minutes))

    def load_pomodoro_work_minutes(self) -> int:
        saved = self._load_local_pref("pomodoro_work_minutes")
        try:
            minutes = int(saved) if saved is not None else 25
        except (TypeError, ValueError):
            minutes = 25
        return min(180, max(1, minutes))

    def load_pomodoro_break_minutes(self) -> int:
        saved = self._load_local_pref("pomodoro_break_minutes")
        try:
            minutes = int(saved) if saved is not None else 5
        except (TypeError, ValueError):
            minutes = 5
        return min(120, max(1, minutes))

    def load_close_to_tray(self) -> bool:
        saved = self._load_local_pref("close_to_tray")
        if saved is None:
            return True
        return saved.lower() != "false"

    def load_pomodoro_ring_path(self) -> str:
        saved = self._load_local_pref("pomodoro_ring_path")
        if not saved:
            return ""
        if Path(saved).exists():
            return saved
        self._save_local_pref("pomodoro_ring_path", "")
        return ""

    def load_pomodoro_volume(self) -> int:
        saved = self._load_local_pref("pomodoro_volume")
        try:
            volume = int(saved) if saved is not None else 85
        except (TypeError, ValueError):
            volume = 85
        return min(100, max(0, volume))

    def load_auto_lock_minutes(self) -> int:
        saved = self._load_local_pref("auto_lock_minutes")
        try:
            minutes = int(saved) if saved is not None else 0
        except (TypeError, ValueError):
            minutes = 0
        return min(240, max(0, minutes))

    def apply_content_splitter_ratio(self):
        if not hasattr(self, "content_splitter"):
            return
        total = max(self.content_splitter.width(), self.width() - 24, 1)
        cd_width = max(150, self.countdown_width)
        remaining = max(1, total - cd_width)
        center = int(remaining * self.content_splitter_ratio)
        right = remaining - center
        if center < 320:
            center = 320
            right = max(220, remaining - center)
        if right < 220:
            right = 220
            center = max(320, remaining - right)
        self.content_splitter.setSizes([cd_width, center, right])
        self.apply_sidebar_splitter_ratio()
        self.apply_left_sidebar_splitter_ratio()

    def apply_sidebar_splitter_ratio(self):
        if not hasattr(self, "sidebar_splitter"):
            return
        current_sizes = self.sidebar_splitter.sizes()
        total = sum(current_sizes)
        if total <= 0:
            total = max(self.height() - 180, 1)
        top = int(total * self.sidebar_splitter_ratio)
        bottom = total - top
        min_top = 120
        min_bottom = 220
        if top < min_top:
            top = min_top
            bottom = max(min_bottom, total - top)
        if bottom < min_bottom:
            bottom = min_bottom
            top = max(min_top, total - bottom)
        self.sidebar_splitter.setSizes([top, bottom])

    def apply_left_sidebar_splitter_ratio(self):
        if not hasattr(self, "left_sidebar_splitter"):
            return
        current_sizes = self.left_sidebar_splitter.sizes()
        total = sum(current_sizes)
        if total <= 0:
            total = max(self.height() - 180, 1)
        top = int(total * self.left_sidebar_splitter_ratio)
        bottom = total - top
        min_top = 80
        min_bottom = 120
        if top < min_top:
            top = min_top
            bottom = max(min_bottom, total - top)
        if bottom < min_bottom:
            bottom = min_bottom
            top = max(min_top, total - bottom)
        self.left_sidebar_splitter.setSizes([top, bottom])

    def schedule_splitter_ratio_save(self, *_):
        self.splitter_save_timer.start(300)

    def save_content_splitter_ratio(self):
        if not hasattr(self, "content_splitter"):
            return
        sizes = self.content_splitter.sizes()
        if len(sizes) != 3:
            return
        cd_width, center, right = sizes
        if cd_width != self.countdown_width and cd_width >= 150:
            self.countdown_width = cd_width
            self._save_local_pref("countdown_width", str(cd_width))
        total_cr = center + right
        if total_cr > 0:
            ratio = min(0.85, max(0.15, center / total_cr))
            if abs(ratio - self.content_splitter_ratio) >= 0.001:
                self.content_splitter_ratio = ratio
                self._save_local_pref("content_splitter_ratio", f"{ratio:.6f}")

        if not hasattr(self, "sidebar_splitter"):
            return
        sidebar_sizes = self.sidebar_splitter.sizes()
        if len(sidebar_sizes) != 2:
            return
        top, bottom = sidebar_sizes
        total_tb = top + bottom
        if total_tb <= 0:
            return
        sidebar_ratio = min(0.8, max(0.2, top / total_tb))
        if abs(sidebar_ratio - self.sidebar_splitter_ratio) >= 0.001:
            self.sidebar_splitter_ratio = sidebar_ratio
            self._save_local_pref("sidebar_splitter_ratio", f"{sidebar_ratio:.6f}")

        if not hasattr(self, "left_sidebar_splitter"):
            return
        ls_sizes = self.left_sidebar_splitter.sizes()
        if len(ls_sizes) == 2:
            ls_top, ls_bottom = ls_sizes
            ls_total = ls_top + ls_bottom
            if ls_total > 0:
                ls_ratio = min(0.85, max(0.15, ls_top / ls_total))
                if abs(ls_ratio - self.left_sidebar_splitter_ratio) >= 0.001:
                    self.left_sidebar_splitter_ratio = ls_ratio
                    self._save_local_pref("left_sidebar_splitter_ratio", f"{ls_ratio:.6f}")


    def _can_use_auto_lock(self) -> bool:
        return self.auto_lock_minutes > 0 and self.db.has_password()

    def _refresh_auto_lock_timer(self):
        if not self._can_use_auto_lock() or self._allow_real_close:
            self.auto_lock_timer.stop()
            return
        if self._locked_while_hidden:
            return
        self.auto_lock_timer.start(self.auto_lock_minutes * 60 * 1000)

    def _on_auto_lock_timeout(self):
        if not self._can_use_auto_lock() or self._allow_real_close:
            return
        if self._pomodoro_alert_prompt_active:
            self._auto_lock_pending_after_prompt = True
            return
        if not self.isVisible() or self.isMinimized():
            self._locked_while_hidden = True
            self.auto_lock_timer.stop()
            return
        self.lock_app()

    def _pomodoro_alert_parent(self):
        if self._lock_dialog is not None and self._lock_dialog.isVisible():
            return self._lock_dialog
        return self

    def _show_pomodoro_alert(self, message: str):
        self.play_pomodoro_ring()
        self._pomodoro_alert_prompt_active = True
        try:
            QMessageBox.information(self._pomodoro_alert_parent(), "番茄钟", message)
        finally:
            self._pomodoro_alert_prompt_active = False
            self.pomodoro_player.stop()
            if self._auto_lock_pending_after_prompt:
                self._auto_lock_pending_after_prompt = False
                self.lock_app()
            else:
                self._refresh_auto_lock_timer()

    def ensure_pomodoro_float_window(self):
        if self.pomodoro_float_window is not None:
            return self.pomodoro_float_window
        # Keep the float window as an independent top-level window so it won't minimize with the main window.
        self.pomodoro_float_window = PomodoroFloatingWindow(self.app_icon, None)
        self.pomodoro_float_window.play_pause_clicked.connect(self.toggle_pomodoro)
        self.pomodoro_float_window.reset_clicked.connect(self.reset_pomodoro)
        self.pomodoro_float_window.closed.connect(self.on_pomodoro_float_window_closed)
        self.sync_pomodoro_float_window()
        return self.pomodoro_float_window

    def toggle_pomodoro_float_window(self, checked: bool):
        if checked:
            float_win = self.ensure_pomodoro_float_window()
            float_win.show()
            float_win.raise_()
            float_win.activateWindow()
            self.pomodoro_float_btn.setToolTip("关闭悬浮窗")
            return
        if self.pomodoro_float_window is not None:
            self.pomodoro_float_window.hide()
        self.pomodoro_float_btn.setToolTip("打开悬浮窗")

    def on_pomodoro_float_window_closed(self):
        self.pomodoro_float_btn.blockSignals(True)
        self.pomodoro_float_btn.setChecked(False)
        self.pomodoro_float_btn.blockSignals(False)
        self.pomodoro_float_btn.setToolTip("打开悬浮窗")

    def pomodoro_phase_text(self) -> str:
        if self.pomodoro_total_remaining_seconds <= 0:
            return "当前阶段：已完成"
        phase_name = "工作" if self.pomodoro_current_phase == "work" else "休息"
        return f"当前阶段：{phase_name}"

    def pomodoro_total_remaining_text(self) -> str:
        return f"总剩余：{format_countdown_seconds(self.pomodoro_total_remaining_seconds)}"

    def sync_pomodoro_float_window(self):
        if self.pomodoro_float_window is None:
            return
        phase_left = min(
            max(0, self.pomodoro_phase_remaining_seconds),
            max(0, self.pomodoro_total_remaining_seconds),
        )
        self.pomodoro_float_window.update_display(
            format_countdown_seconds(phase_left),
            f"{self.pomodoro_phase_text()}  ·  {self.pomodoro_total_remaining_text()}",
            self.pomodoro_running,
        )

    def update_pomodoro_time_label(self):
        phase_left = min(
            max(0, self.pomodoro_phase_remaining_seconds),
            max(0, self.pomodoro_total_remaining_seconds),
        )
        self.pomodoro_time_label.setText(format_countdown_seconds(phase_left))
        self.sync_pomodoro_float_window()

    def update_pomodoro_phase_label(self):
        self.pomodoro_stage_label.setText(self.pomodoro_phase_text())
        self.pomodoro_phase_label.setText(self.pomodoro_total_remaining_text())
        self.sync_pomodoro_float_window()

    def update_pomodoro_rule_label(self):
        self.pomodoro_rule_label.setText(
            f"工作 {self.pomodoro_work_minutes} 分钟 / 休息 {self.pomodoro_break_minutes} 分钟"
        )

    def update_pomodoro_ring_label(self):
        if self.pomodoro_ring_path:
            self.pomodoro_ring_label.setText(Path(self.pomodoro_ring_path).name)
            self.pomodoro_ring_label.setToolTip(self.pomodoro_ring_path)
        else:
            self.pomodoro_ring_label.setText("未设置（到点时仅弹窗提醒）")
            self.pomodoro_ring_label.setToolTip("")

    def reset_pomodoro_state(self):
        self.pomodoro_total_remaining_seconds = self.pomodoro_total_minutes * 60
        self.pomodoro_current_phase = "work"
        self.pomodoro_completed_work_sessions = 0
        self.pomodoro_phase_remaining_seconds = min(
            self.pomodoro_work_minutes * 60,
            self.pomodoro_total_remaining_seconds,
        )
        self.update_pomodoro_time_label()
        self.update_pomodoro_phase_label()

    def set_pomodoro_running_ui(self, running: bool):
        self.pomodoro_running = running
        if running:
            self.pomodoro_play_pause_btn.setText("⏸")
            self.pomodoro_play_pause_btn.setToolTip("暂停")
        else:
            self.pomodoro_play_pause_btn.setText("▶")
            self.pomodoro_play_pause_btn.setToolTip("开始")
        self.pomodoro_spin.setEnabled(not running)
        self.pomodoro_settings_btn.setEnabled(not running)
        self.sync_pomodoro_float_window()

    def toggle_pomodoro(self):
        if self.pomodoro_running:
            self.pause_pomodoro()
        else:
            self.start_pomodoro()

    def render_countdowns(self):
        while self.countdown_items_layout.count() > 0:
            item = self.countdown_items_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        today = datetime.date.today()
        for row in self.db.get_countdowns():
            row_id = row["id"]
            name = row["name"]
            target_date_str = row["target_date"]
            try:
                delta = (datetime.date.fromisoformat(target_date_str) - today).days
                if delta > 0:
                    days_text = f"还有 {delta} 天"
                    color = "#0969da"
                elif delta == 0:
                    days_text = "就是今天！"
                    color = "#1a7f37"
                else:
                    days_text = f"已过 {-delta} 天"
                    color = "#57606a"
            except ValueError:
                days_text = "日期无效"
                color = "#cf222e"

            card = QFrame()
            card.setObjectName("CountdownCard")
            card_vbox = QVBoxLayout(card)
            card_vbox.setContentsMargins(8, 6, 8, 6)
            card_vbox.setSpacing(2)

            top_row = QHBoxLayout()
            top_row.setContentsMargins(0, 0, 0, 0)
            top_row.setSpacing(3)
            name_lbl = QLabel(name)
            name_lbl.setObjectName("CountdownName")
            top_row.addWidget(name_lbl, 1)

            edit_btn = QPushButton("✏")
            edit_btn.setObjectName("CountdownSmallBtn")
            edit_btn.setFixedSize(24, 24)
            edit_btn.setToolTip("编辑")
            edit_btn.clicked.connect(
                lambda _=False, rid=row_id, n=name, d=target_date_str: self._open_edit_countdown(rid, n, d)
            )
            del_btn = QPushButton("✕")
            del_btn.setObjectName("CountdownSmallBtn")
            del_btn.setFixedSize(24, 24)
            del_btn.setToolTip("删除")
            del_btn.clicked.connect(
                lambda _=False, rid=row_id, n=name: self._delete_countdown(rid, n)
            )
            top_row.addWidget(edit_btn)
            top_row.addWidget(del_btn)
            card_vbox.addLayout(top_row)

            days_lbl = QLabel(days_text)
            days_lbl.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 600;")
            card_vbox.addWidget(days_lbl)

            self.countdown_items_layout.addWidget(card)

        self.countdown_items_layout.addStretch(1)

    def _open_add_countdown(self):
        dlg = CountdownEditDialog(app_icon=self.app_icon, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name, date_str = dlg.get_values()
        self.db.add_countdown(name, date_str)
        self.render_countdowns()
        self._schedule_auto_sync()

    def _open_edit_countdown(self, countdown_id: int, name: str, target_date: str):
        dlg = CountdownEditDialog(name, target_date, self.app_icon, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_name, new_date = dlg.get_values()
        self.db.update_countdown(countdown_id, new_name, new_date)
        self.render_countdowns()
        self._schedule_auto_sync()

    def _delete_countdown(self, countdown_id: int, name: str):
        reply = QMessageBox.question(
            self, "确认删除", f"确定要删除「{name}」吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.db.delete_countdown(countdown_id)
        self.render_countdowns()
        self._schedule_auto_sync()

    def open_app_settings(self):
        cloud_dir = read_cloud_archive_dir()
        cloud_str = str(cloud_dir) if cloud_dir else ""
        dlg = AppSettingsDialog(
            db=self.db,
            close_to_tray=self.close_to_tray,
            cloud_archive_dir=cloud_str,
            cloud_archive_key=self.cloud_archive_key,
            auto_lock_minutes=self.auto_lock_minutes,
            background_image_path=self.background_image_path,
            background_solid_color=self.background_solid_color,
            app_icon=self.app_icon,
            parent=self,
            on_lock_requested=self.lock_app,
            on_manual_cloud_restore=self.manual_restore_cloud_archive,
            on_choose_background=self.choose_background_image,
            on_choose_solid_background=self.choose_solid_background_color,
            on_clear_background=self.clear_background_image,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            dlg.deleteLater()
            return
        self.close_to_tray = dlg.close_to_tray()
        self._save_local_pref("close_to_tray", "true" if self.close_to_tray else "false")
        self.auto_lock_minutes = dlg.get_auto_lock_minutes()
        self._save_local_pref("auto_lock_minutes", str(self.auto_lock_minutes))
        self._refresh_auto_lock_timer()
        if self.auto_lock_minutes > 0 and not self.db.has_password():
            self.statusBar().showMessage("未设置密码，自动锁定暂不生效。", 2500)
        new_cloud_str = dlg.get_cloud_archive_dir()
        if new_cloud_str != cloud_str:
            write_cloud_archive_dir(new_cloud_str if new_cloud_str else None)
            self.statusBar().showMessage("云存档路径已更新", 2000)
        new_cloud_key = dlg.get_cloud_archive_key()
        if new_cloud_key != self.cloud_archive_key:
            self.cloud_archive_key = new_cloud_key
            self._save_local_pref("cloud_archive_key", new_cloud_key)
            self.statusBar().showMessage("云同步密钥已更新", 2000)
            self._apply_attachment_passphrase()
        selected_model = dlg.get_ai_model()
        if selected_model != configured_model():
            self._save_local_pref(MODEL_SETTING, selected_model)
        dlg.deleteLater()

    def _effective_cloud_snapshot_key(self, override_key: Optional[str] = None) -> str:
        key = (override_key or self.cloud_archive_key or "").strip()
        if key:
            return key
        return self.db.get_encryption_key()

    def lock_app(self):
        if not self.db.has_password():
            QMessageBox.information(self, "锁定", "尚未设置密码，无法锁定。")
            return
        self._locked_while_hidden = False
        self._auto_lock_pending_after_prompt = False
        self.auto_lock_timer.stop()
        for availability in self.findChildren(AiAvailability):
            availability.cancel()
        for dialog in self.findChildren(AiResultDialog):
            if dialog.isVisible():
                dialog.reject()
        self.hide()
        dlg = LoginDialog(self.db, self.app_icon)
        self._lock_dialog = dlg
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self.show()
                self.activateWindow()
                self.raise_()
                self._refresh_auto_lock_timer()
            else:
                QApplication.instance().quit()
        finally:
            self._lock_dialog = None

    def on_pomodoro_total_minutes_changed(self, minutes: int):
        self.pomodoro_total_minutes = int(minutes)
        self._save_local_pref("pomodoro_total_minutes", str(self.pomodoro_total_minutes))
        if not self.pomodoro_running:
            self.reset_pomodoro_state()

    def on_pomodoro_volume_changed(self, value: int):
        volume = min(100, max(0, int(value)))
        self.pomodoro_audio_output.setVolume(volume / 100.0)
        if hasattr(self, "pomodoro_volume_value_label"):
            self.pomodoro_volume_value_label.setText(f"{volume}%")
        if volume == self.pomodoro_volume:
            return
        self.pomodoro_volume = volume
        self._save_local_pref("pomodoro_volume", str(volume))

    def open_pomodoro_settings(self):
        if self.pomodoro_running:
            QMessageBox.information(self, "番茄钟", "运行中请先暂停，再修改工作/休息设置。")
            return
        dlg = PomodoroSettingsDialog(
            self.pomodoro_work_minutes,
            self.pomodoro_break_minutes,
            self.app_icon,
            self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        work, brk = dlg.values()
        self.pomodoro_work_minutes = work
        self.pomodoro_break_minutes = brk
        self._save_local_pref("pomodoro_work_minutes", str(work))
        self._save_local_pref("pomodoro_break_minutes", str(brk))
        self.reset_pomodoro_state()
        self.update_pomodoro_rule_label()
        self.statusBar().showMessage("番茄钟设置已保存", 1500)

    def _move_to_next_phase(self, notify: bool = False):
        prev_phase = self.pomodoro_current_phase
        if self.pomodoro_current_phase == "work":
            self.pomodoro_completed_work_sessions += 1
            self.pomodoro_current_phase = "break"
            next_len = self.pomodoro_break_minutes * 60
            if self.pomodoro_completed_work_sessions % 4 == 0:
                next_len *= 4
        else:
            self.pomodoro_current_phase = "work"
            next_len = self.pomodoro_work_minutes * 60
        self.pomodoro_phase_remaining_seconds = min(next_len, self.pomodoro_total_remaining_seconds)
        self.update_pomodoro_phase_label()
        self.update_pomodoro_time_label()
        if not notify:
            return
        was_running = self.pomodoro_running and self.pomodoro_timer.isActive()
        if was_running:
            self.pomodoro_timer.stop()
        ended_name = "工作" if prev_phase == "work" else "休息"
        current_name = "工作" if self.pomodoro_current_phase == "work" else "休息"
        self._show_pomodoro_alert(f"{ended_name}阶段结束，开始{current_name}阶段。")
        if was_running and self.pomodoro_running and self.pomodoro_total_remaining_seconds > 0:
            self.pomodoro_timer.start()

    def start_pomodoro(self):
        if self.pomodoro_total_remaining_seconds <= 0:
            self.reset_pomodoro_state()
        if self.pomodoro_phase_remaining_seconds <= 0 and self.pomodoro_total_remaining_seconds > 0:
            self._move_to_next_phase(notify=False)
        self.pomodoro_player.stop()
        self.pomodoro_timer.start()
        self.set_pomodoro_running_ui(True)
        self.statusBar().showMessage("番茄钟已开始", 1200)

    def pause_pomodoro(self):
        if not self.pomodoro_running:
            return
        self.pomodoro_timer.stop()
        self.set_pomodoro_running_ui(False)
        self.statusBar().showMessage("番茄钟已暂停", 1200)

    def reset_pomodoro(self):
        self.pomodoro_timer.stop()
        self.set_pomodoro_running_ui(False)
        self.reset_pomodoro_state()
        self.statusBar().showMessage("番茄钟已重置", 1200)

    def on_pomodoro_tick(self):
        if self.pomodoro_total_remaining_seconds <= 0:
            self.finish_pomodoro()
            return
        self.pomodoro_total_remaining_seconds -= 1
        if self.pomodoro_phase_remaining_seconds > 0:
            self.pomodoro_phase_remaining_seconds -= 1
        self.update_pomodoro_time_label()
        self.update_pomodoro_phase_label()
        if self.pomodoro_total_remaining_seconds <= 0:
            self.finish_pomodoro()
            return
        if self.pomodoro_phase_remaining_seconds <= 0:
            self._move_to_next_phase(notify=True)

    def finish_pomodoro(self):
        self.pomodoro_timer.stop()
        self.set_pomodoro_running_ui(False)
        self.pomodoro_total_remaining_seconds = 0
        self.pomodoro_phase_remaining_seconds = 0
        self.update_pomodoro_time_label()
        self.update_pomodoro_phase_label()
        self._show_pomodoro_alert("总时长结束，本轮番茄钟完成。")
        self.statusBar().showMessage("番茄钟已完成", 2500)

    def choose_pomodoro_ring(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择番茄钟铃声",
            "",
            "音频文件 (*.mp3 *.wav *.flac *.aac *.m4a *.ogg *.wma);;所有文件 (*)",
        )
        if not file_path:
            return
        self.pomodoro_ring_path = file_path
        self._save_local_pref("pomodoro_ring_path", file_path)
        self.update_pomodoro_ring_label()
        self.statusBar().showMessage("番茄钟铃声已设置", 1500)

    def play_pomodoro_ring(self):
        if not self.pomodoro_ring_path or not Path(self.pomodoro_ring_path).exists():
            return
        self.pomodoro_player.stop()
        self.pomodoro_player.setSource(QUrl.fromLocalFile(self.pomodoro_ring_path))
        self.pomodoro_player.play()

    def preview_pomodoro_ring(self):
        if not self.pomodoro_ring_path or not Path(self.pomodoro_ring_path).exists():
            QMessageBox.information(self, "番茄钟", "请先选择一个可用的铃声文件。")
            return
        if self.pomodoro_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.pomodoro_player.pause()
        else:
            self.play_pomodoro_ring()

    def _on_preview_playback_state_changed(self, state):
        if not hasattr(self, "preview_ring_btn"):
            return
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.preview_ring_btn.setText("⏸")
            self.preview_ring_btn.setToolTip("暂停试听")
        else:
            self.preview_ring_btn.setText("▶")
            self.preview_ring_btn.setToolTip("试听")

    def apply_background_image(self):
        if not hasattr(self, "root_widget"):
            return
        if self.background_image_path and Path(self.background_image_path).exists():
            bg_path = Path(self.background_image_path).resolve().as_posix()
            self.root_widget.setStyleSheet(
                f"#MainRoot {{ background-color: #f6f8fa; border-image: url(\"{bg_path}\") 0 0 0 0 stretch stretch; }}"
            )
            return
        if self.background_solid_color:
            self.root_widget.setStyleSheet(f"#MainRoot {{ background: {self.background_solid_color}; }}")
            return
        self.root_widget.setStyleSheet("#MainRoot { background: rgba(246, 248, 250, 210); }")

    def choose_background_image(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择背景图片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp *.gif);;所有文件 (*)",
        )
        if not file_path:
            return False
        self.background_image_path = file_path
        self.background_solid_color = ""
        self._save_local_pref("background_image_path", file_path)
        self._save_local_pref("background_solid_color", "")
        self.apply_background_image()
        self.statusBar().showMessage("背景图片已设置", 1500)
        return True

    def choose_solid_background_color(self):
        initial = QColor(self.background_solid_color) if self.background_solid_color else QColor("#f6f8fa")
        color = QColorDialog.getColor(initial, self, "选择纯色背景")
        if not color.isValid():
            return False
        color_hex = color.name(QColor.NameFormat.HexRgb)
        self.background_solid_color = color_hex
        self.background_image_path = ""
        self._save_local_pref("background_solid_color", color_hex)
        self._save_local_pref("background_image_path", "")
        self.apply_background_image()
        self.statusBar().showMessage("纯色背景已设置", 1500)
        return True

    def clear_background_image(self):
        if not self.background_image_path and not self.background_solid_color:
            return False
        self.background_image_path = ""
        self.background_solid_color = ""
        self._save_local_pref("background_image_path", "")
        self._save_local_pref("background_solid_color", "")
        self.apply_background_image()
        self.statusBar().showMessage("背景已清除", 1500)
        return True

    def schedule_tip_save(self):
        self.tip_save_timer.start(500)

    def save_main_tip_text(self):
        if self._allow_real_close:
            return
        text = self.tip_edit.toMarkdownText()
        if text == self.main_tip_text:
            return
        self.main_tip_text = text
        self.db.set_setting("main_tip_text", text)
        self.statusBar().showMessage("提示语已保存", 1500)
        self._schedule_auto_sync()

    def _find_task_edit_ancestor(self, widget):
        current = widget
        while current is not None:
            try:
                if not shiboken_is_valid(current):
                    return None
                if isinstance(current, TaskTextEdit):
                    return current
                parent_widget = getattr(current, "parentWidget", None)
                current = parent_widget() if callable(parent_widget) else None
            except RuntimeError:
                return None
        return None

    def _resolve_focus_task_edit(self):
        focus_widget = QApplication.focusWidget()
        resolved = self._find_task_edit_ancestor(focus_widget)
        if resolved is not None:
            self._last_active_task_edit = resolved
            return resolved
        return self._last_active_task_edit

    def _resolve_group_task_edit(self, edit):
        if isinstance(edit, TaskTextEdit):
            return edit
        inner = getattr(edit, "_edit", None)
        if isinstance(inner, TaskTextEdit):
            return inner
        return None

    def _trigger_format_action(self, group_edit, action_name: str):
        focused_edit = self._resolve_focus_task_edit()
        group_task_edit = self._resolve_group_task_edit(group_edit)
        # Strict mode: only apply when cursor focus is inside this exact button group's editor.
        if focused_edit is None or group_task_edit is None or focused_edit is not group_task_edit:
            return
        action = getattr(group_edit, action_name, None)
        if callable(action):
            action()

    def _make_format_buttons(self, edit):
        heading_btn = QPushButton("H")
        heading_btn.setObjectName("FormatBtn")
        heading_btn.setFixedSize(22, 22)
        heading_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        heading_btn.setToolTip("标题")
        hf = heading_btn.font()
        hf.setBold(True)
        heading_btn.setFont(hf)
        heading_btn.clicked.connect(
            lambda _=False, e=edit: self._trigger_format_action(e, "toggle_heading")
        )
        bold_btn = QPushButton("B")
        bold_btn.setObjectName("FormatBtn")
        bold_btn.setFixedSize(22, 22)
        bold_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        bold_btn.setToolTip("加粗 (Ctrl+B)")
        bf = bold_btn.font()
        bf.setBold(True)
        bold_btn.setFont(bf)
        bold_btn.clicked.connect(
            lambda _=False, e=edit: self._trigger_format_action(e, "toggle_bold")
        )
        italic_btn = QPushButton("I")
        italic_btn.setObjectName("FormatBtn")
        italic_btn.setFixedSize(22, 22)
        italic_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        italic_btn.setToolTip("斜体 (Ctrl+I)")
        itf = italic_btn.font()
        itf.setItalic(True)
        italic_btn.setFont(itf)
        italic_btn.clicked.connect(
            lambda _=False, e=edit: self._trigger_format_action(e, "toggle_italic")
        )
        strike_btn = QPushButton("M")
        strike_btn.setObjectName("FormatBtn")
        strike_btn.setFixedSize(22, 22)
        strike_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        strike_btn.setToolTip("删除线")
        sf = strike_btn.font()
        sf.setStrikeOut(True)
        strike_btn.setFont(sf)
        strike_btn.clicked.connect(
            lambda _=False, e=edit: self._trigger_format_action(e, "toggle_strikethrough")
        )
        list_btn = QPushButton("•")
        list_btn.setObjectName("FormatBtn")
        list_btn.setFixedSize(22, 22)
        list_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        list_btn.setToolTip("无序列表")
        list_btn.clicked.connect(
            lambda _=False, e=edit: self._trigger_format_action(e, "toggle_list")
        )
        return heading_btn, bold_btn, italic_btn, strike_btn, list_btn

    def render_tasks(self):
        self.clear_task_layout()
        self.entry_widgets.clear()
        self.progress_attachment_panels.clear()
        self.title_widgets.clear()
        self.task_title_cache.clear()
        self.save_timers.clear()
        self.title_save_timers.clear()

        tasks = self.db.get_tasks()
        if not tasks:
            empty_label = QLabel("暂无任务。点击“管理任务”可添加。")
            empty_label.setStyleSheet("padding: 8px 0; color: #57606a;")
            self.task_layout.addWidget(empty_label)
            self.task_layout.addStretch(1)
            return

        for row in tasks:
            task_id = row["id"]
            task_title = row["title"]

            card = QFrame()
            card.setObjectName("TaskCard")
            card.setFrameShape(QFrame.Shape.StyledPanel)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 10, 12, 10)
            card_layout.setSpacing(8)

            title_label = DoubleClickLabel(task_title)
            title_label.setObjectName("CardTitleLabel")
            title_label.setWordWrap(True)
            title_label.setToolTip("双击可编辑标题")
            title_label.setCursor(Qt.CursorShape.PointingHandCursor)
            title_label.double_clicked.connect(lambda tid=task_id: self.start_edit_task_title(tid))
            card_layout.addWidget(title_label)

            title_edit = TaskTextEdit()
            title_edit.setObjectName("CardTitleEdit")
            title_edit.setPlaceholderText("任务标题（支持多行）")
            title_edit.enable_auto_height(min_height=title_edit.single_line_height())
            title_edit.setPlainText(task_title)
            title_edit.textChanged.connect(lambda tid=task_id: self.schedule_title_save(tid))
            title_edit.focus_lost.connect(lambda tid=task_id: self.save_task_title(tid, finalize=True))
            title_edit.hide()
            self.title_widgets[task_id] = {
                "label": title_label,
                "edit": title_edit,
            }
            self.task_title_cache[task_id] = task_title
            card_layout.addWidget(title_edit)

            progress_text, notes_text = self.db.get_entry_parts(self.current_date, task_id)

            progress_edit = FormattedTaskTextEdit()
            progress_edit.setPlaceholderText("输入今日进展...")
            progress_edit.enable_auto_height(min_height=72)
            progress_edit.setPlainText(progress_text)
            progress_edit.textChanged.connect(lambda tid=task_id: self.schedule_save(tid, "progress"))
            progress_edit.focus_lost.connect(lambda tid=task_id: self.save_task(tid, "progress"))
            progress_edit.enable_image_paste()
            progress_edit.image_pasted.connect(
                lambda payload, tid=task_id: self.paste_image_from_clipboard(tid, payload)
            )

            progress_head = QHBoxLayout()
            progress_head.setContentsMargins(0, 0, 0, 0)
            progress_head.setSpacing(8)
            progress_label = QLabel("进展")
            progress_label.setObjectName("SectionTitleLabel")
            progress_head.addWidget(progress_label)
            progress_head.addStretch(1)
            p_heading_btn, p_bold_btn, p_italic_btn, p_strike_btn, p_list_btn = self._make_format_buttons(progress_edit)
            progress_head.addWidget(p_heading_btn)
            progress_head.addWidget(p_bold_btn)
            progress_head.addWidget(p_italic_btn)
            progress_head.addWidget(p_strike_btn)
            progress_head.addWidget(p_list_btn)
            add_attachment_btn = QPushButton("插入文件")
            add_attachment_btn.setToolTip("可插入 MP3、图片或其他文件")
            add_attachment_btn.clicked.connect(lambda _=None, tid=task_id: self.add_progress_attachment(tid))
            progress_head.addWidget(add_attachment_btn)
            card_layout.addLayout(progress_head)
            card_layout.addWidget(progress_edit)

            attachment_panel = QFrame()
            attachment_panel.setObjectName("ProgressAttachmentPanel")
            panel_layout = QGridLayout(attachment_panel)
            panel_layout.setContentsMargins(6, 6, 6, 6)
            panel_layout.setHorizontalSpacing(8)
            panel_layout.setVerticalSpacing(8)
            self.progress_attachment_panels[task_id] = attachment_panel
            card_layout.addWidget(attachment_panel)
            self.refresh_progress_attachment_panel(task_id)

            notes_edit = FormattedTaskTextEdit()
            notes_edit.setPlaceholderText("输入思考或备注...")
            notes_edit.enable_auto_height(min_height=72)
            notes_edit.setPlainText(notes_text)
            notes_edit.textChanged.connect(lambda tid=task_id: self.schedule_save(tid, "notes"))
            notes_edit.focus_lost.connect(lambda tid=task_id: self.save_task(tid, "notes"))

            notes_head = QHBoxLayout()
            notes_head.setContentsMargins(0, 0, 0, 0)
            notes_head.setSpacing(8)
            notes_label = QLabel("思考/备注")
            notes_label.setObjectName("SectionTitleLabel")
            notes_head.addWidget(notes_label)
            notes_head.addStretch(1)
            n_heading_btn, n_bold_btn, n_italic_btn, n_strike_btn, n_list_btn = self._make_format_buttons(notes_edit)
            notes_head.addWidget(n_heading_btn)
            notes_head.addWidget(n_bold_btn)
            notes_head.addWidget(n_italic_btn)
            notes_head.addWidget(n_strike_btn)
            notes_head.addWidget(n_list_btn)
            card_layout.addLayout(notes_head)
            card_layout.addWidget(notes_edit)

            self.entry_widgets[task_id] = {
                "progress": progress_edit,
                "notes": notes_edit,
            }
            self.task_layout.addWidget(card)

        self.task_layout.addStretch(1)

    def schedule_title_save(self, task_id: int):
        timer = self.title_save_timers.get(task_id)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda tid=task_id: self.save_task_title(tid, finalize=False))
            self.title_save_timers[task_id] = timer
        timer.start(450)
        self.statusBar().showMessage("正在自动保存...", 800)

    def start_edit_task_title(self, task_id: int):
        title_parts = self.title_widgets.get(task_id)
        if not title_parts:
            return
        label = title_parts["label"]
        edit = title_parts["edit"]
        edit.setPlainText(self.task_title_cache.get(task_id, label.text()))
        label.hide()
        edit.show()
        edit.setFocus()

    def save_task_title(self, task_id: int, finalize: bool = False):
        title_parts = self.title_widgets.get(task_id)
        if not title_parts:
            return
        label = title_parts["label"]
        widget = title_parts["edit"]

        new_title = widget.toPlainText().strip()
        old_title = self.task_title_cache.get(task_id, "")

        if not new_title:
            # Allow temporary empty title during editing.
            if finalize:
                widget.blockSignals(True)
                widget.setPlainText(old_title)
                widget.blockSignals(False)
                widget.adjust_height_to_content()
                widget.hide()
                label.show()
            return

        if new_title == old_title:
            if finalize:
                widget.hide()
                label.show()
            return

        self.db.rename_task(task_id, new_title)
        self.task_title_cache[task_id] = new_title
        label.setText(new_title)
        if finalize:
            widget.hide()
            label.show()
        self.statusBar().showMessage("任务标题已保存", 1000)
        self._schedule_auto_sync()

    def schedule_save(self, task_id: int, section: str):
        key = (task_id, section)
        timer = self.save_timers.get(key)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda tid=task_id, sec=section: self.save_task(tid, sec))
            self.save_timers[key] = timer
        timer.start(450)
        self.statusBar().showMessage("正在自动保存...", 800)

    def save_task(self, task_id: int, section: Optional[str] = None):
        if self._allow_real_close:
            return
        widgets = self.entry_widgets.get(task_id)
        if widgets is None:
            return

        if section:
            progress = widgets["progress"].toPlainText()
            notes = widgets["notes"].toPlainText()
            if self.db.save_entry_parts(self.current_date, task_id, progress, notes):
                self.statusBar().showMessage("已保存", 1000)
                self._schedule_auto_sync()
            return

        progress = widgets["progress"].toPlainText()
        notes = widgets["notes"].toPlainText()
        if self.db.save_entry_parts(self.current_date, task_id, progress, notes):
            self.statusBar().showMessage("已保存", 1000)
            self._schedule_auto_sync()

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            child_widget = item.widget()
            child_layout = item.layout()
            if child_widget is not None:
                child_widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)

    def _attachment_columns(self, count: int) -> int:
        if count <= 1:
            return 1
        if count <= 4:
            return 2
        return 3

    def _apply_attachment_passphrase(self) -> None:
        """Push the effective cloud snapshot key into the Database as the
        attachment passphrase, and (re)build the decrypted-temp cache with the
        right fallback chain so previously-encrypted files (under the local DB
        key) still open during the migration window."""
        attachment_passphrase = self._effective_cloud_snapshot_key()
        self.db.set_attachment_passphrase(attachment_passphrase)
        fallback = tuple(dict.fromkeys((attachment_passphrase, self.db.get_encryption_key())))
        self._thumbnail_loader.set_passphrases(fallback)
        if getattr(self, "_dec_cache", None) is None:
            self._dec_cache = DecryptedTempCache(fallback)
        else:
            self._dec_cache.set_passphrases(fallback)

    def _resolve_attachment_for_view(self, encrypted_path: str, display_name: str) -> str:
        path = Path(encrypted_path)
        if not path.exists():
            return encrypted_path
        if not is_encrypted_file(path):
            return encrypted_path
        try:
            return str(self._dec_cache.get_or_decrypt(path, display_name))
        except Exception:
            return encrypted_path

    def refresh_progress_attachment_panel(self, task_id: int):
        panel = self.progress_attachment_panels.get(task_id)
        if panel is None:
            return
        layout = panel.layout()
        self._clear_layout(layout)

        rows = self.db.get_attachments(self.current_date, task_id, "progress")
        if not rows:
            empty = QLabel("暂无附件")
            empty.setStyleSheet("font-size: 12px; color: #8c959f;")
            layout.addWidget(empty, 0, 0)
            return

        columns = self._attachment_columns(len(rows))
        for c in range(columns):
            layout.setColumnStretch(c, 1)

        for idx, row in enumerate(rows):
            attachment_id = int(row["id"])
            widget = AttachmentItemWidget(
                file_path=row["file_path"],
                display_name=row["display_name"],
                on_delete=lambda aid=attachment_id, tid=task_id: self.delete_progress_attachment_by_id(tid, aid),
                parent=panel,
                path_resolver=self._resolve_attachment_for_view,
                thumbnail_loader=self._thumbnail_loader,
            )
            r = idx // columns
            c = idx % columns
            layout.addWidget(widget, r, c)

    def add_progress_attachment(self, task_id: int):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择要插入到“进展”的文件",
            "",
            "媒体文件 (*.mp3 *.wav *.flac *.aac *.m4a *.ogg *.png *.jpg *.jpeg *.gif *.bmp *.webp);;所有文件 (*)",
        )
        if not files:
            return

        saved_count = 0
        for file_path in files:
            if self.db.add_attachment(self.current_date, task_id, "progress", file_path):
                saved_count += 1

        self.refresh_progress_attachment_panel(task_id)
        self.statusBar().showMessage(f"已添加 {saved_count} 个附件", 2000)
        if saved_count:
            self._schedule_auto_sync()

    def paste_image_from_clipboard(self, task_id: int, payload: PasteImagePayload):
        if payload.source_path:
            ok = self.db.add_attachment(self.current_date, task_id, "progress", payload.source_path)
            if ok:
                self.refresh_progress_attachment_panel(task_id)
                self.statusBar().showMessage(f"已粘贴图片：{payload.display_name}", 2000)
                self._schedule_auto_sync()
            else:
                self.statusBar().showMessage("粘贴图片失败", 2000)
            return

        if payload.image is None or payload.image.isNull():
            return

        desired_name = f"screenshot_{datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')}.png"
        tmp_path = str(Path(tempfile.gettempdir()) / desired_name)
        if not payload.image.save(tmp_path, "PNG"):
            self.statusBar().showMessage("粘贴图片失败", 2000)
            return

        try:
            ok = self.db.add_attachment(self.current_date, task_id, "progress", tmp_path)
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

        if ok:
            self.refresh_progress_attachment_panel(task_id)
            self.statusBar().showMessage("已粘贴截图", 2000)
            self._schedule_auto_sync()
        else:
            self.statusBar().showMessage("粘贴图片失败", 2000)

    def delete_progress_attachment_by_id(self, task_id: int, attachment_id: int):
        self.db.delete_attachment(attachment_id)
        self.refresh_progress_attachment_panel(task_id)
        self.statusBar().showMessage("附件已删除", 1500)
        self._schedule_auto_sync()

    def _get_tomorrow_date(self) -> str:
        today = datetime.date.fromisoformat(self.current_date)
        return (today + datetime.timedelta(days=1)).isoformat()

    def refresh_goals_display(self):
        today_goal = self.db.get_daily_goal(self.current_date)
        self.today_goal_text.setMarkdownText(today_goal)
        tomorrow_date = self._get_tomorrow_date()
        tomorrow_goal = self.db.get_daily_goal(tomorrow_date)
        self.tomorrow_goal_edit.blockSignals(True)
        self.tomorrow_goal_edit.setMarkdownText(tomorrow_goal)
        self.tomorrow_goal_edit.blockSignals(False)

    def schedule_tomorrow_goal_save(self):
        self.tomorrow_goal_save_timer.start(500)

    def save_tomorrow_goal(self):
        if self._allow_real_close:
            return
        tomorrow_date = self._get_tomorrow_date()
        goal = self.tomorrow_goal_edit.toMarkdownText()
        if self.db.save_daily_goal(tomorrow_date, goal):
            self.statusBar().showMessage("明日目标已保存", 1000)
            self._schedule_auto_sync()

    def _generate_tomorrow_plan(self):
        self._ai_availability.check(self._open_tomorrow_plan)

    def _open_tomorrow_plan(self, model: str):
        self._save_current_entries()
        today = self.current_date
        tomorrow = self._get_tomorrow_date()
        context = read_day(self.db, today)
        if not context:
            context = "当前任务\n" + "\n".join(task["title"] for task in self.db.get_tasks())
        records = [(today, context)]
        previous_goal = self.tomorrow_goal_edit.toMarkdownText().strip()
        plan_context = f"计划日期 {tomorrow}"
        if previous_goal:
            plan_context += f"\n已有明日目标\n{previous_goal}"
        records.append((tomorrow, plan_context))
        scope = f"接受后写入 {tomorrow} 的目标"
        dialog = AiResultDialog(self, "生成明日计划", scope, TOMORROW_PLAN, records, 650, allow_accept=True, model=model)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            goal = dialog.result_text()
            if goal:
                self.tomorrow_goal_save_timer.stop()
                changed = self.db.save_daily_goal(tomorrow, goal)
                self.refresh_goals_display()
                if changed:
                    self.statusBar().showMessage("明日目标已保存", 1500)
                    self._schedule_auto_sync()
        finally:
            dialog.deleteLater()

    def _toggle_today_panel(self):
        if self._today_panel_open:
            self._close_today_panel()
        else:
            self._open_today_panel()

    def _open_today_panel(self):
        self._today_panel_open = True
        self._hide_today_panel_on_finish = False
        self._position_today_panel()
        target = self.today_panel.geometry()
        start = QRect(target.x(), target.y(), target.width(), 0)
        self._panel_anim.stop()
        self._panel_anim.setStartValue(start)
        self._panel_anim.setEndValue(target)
        self.today_panel.show()
        self.today_panel.raise_()
        self._panel_anim.start()
        self._arrow_anim.stop()
        self._arrow_anim.setStartValue(self.today_goal_toggle_btn.arrow.angle)
        self._arrow_anim.setEndValue(180.0)
        self._arrow_anim.start()

    def _close_today_panel(self):
        self._today_panel_open = False
        self._hide_today_panel_on_finish = True
        current = self.today_panel.geometry()
        end = QRect(current.x(), current.y(), current.width(), 0)
        self._panel_anim.stop()
        self._panel_anim.setStartValue(current)
        self._panel_anim.setEndValue(end)
        self._panel_anim.start()
        self._arrow_anim.stop()
        self._arrow_anim.setStartValue(self.today_goal_toggle_btn.arrow.angle)
        self._arrow_anim.setEndValue(0.0)
        self._arrow_anim.start()

    def _on_today_panel_anim_finished(self):
        if self._hide_today_panel_on_finish:
            self.today_panel.hide()

    def _position_today_panel(self):
        btn = self.today_goal_toggle_btn
        parent = self.countdown_panel
        pos = btn.mapTo(parent, QPoint(0, btn.height() + 4))
        w = parent.width()
        h = parent.height() - pos.y() - 4
        self.today_panel.setGeometry(0, pos.y(), w, max(h, 80))

    def _refresh_motto_label(self):
        if self.motto_text:
            self.motto_label.setText(self.motto_text)
            self.motto_label.setStyleSheet("color: #57606a;")
        else:
            self.motto_label.setText("这位不输给色彩斑斓的鲜花，美得如花般绽放的人是谁呢？ ——没错，就是我")
            self.motto_label.setStyleSheet("color: #b0b8c4;")

    def start_edit_motto(self):
        self.motto_edit.setPlainText(self.motto_text)
        self.motto_label.hide()
        self.motto_edit.show()
        self.motto_edit.setFocus()

    def finish_edit_motto(self):
        if not self.motto_edit.isVisible():
            return
        self.save_motto()
        self.motto_edit.hide()
        self.motto_label.show()
        self._refresh_motto_label()

    def schedule_motto_save(self):
        self.motto_save_timer.start(500)

    def save_motto(self):
        if self._allow_real_close:
            return
        text = self.motto_edit.toPlainText().strip()
        if text == self.motto_text:
            return
        self.motto_text = text
        self.db.set_setting("daily_motto", text)
        self._schedule_auto_sync()

    def save_all(self):
        self.save_content_splitter_ratio()
        self.save_main_tip_text()
        self.save_motto()
        self.save_tomorrow_goal()
        self._save_current_entries()

    def _save_current_entries(self):
        for task_id in list(self.title_widgets.keys()):
            self.save_task_title(task_id, finalize=True)
        for task_id in list(self.entry_widgets.keys()):
            self.save_task(task_id)

    def refresh_day(self, manual: bool = False):
        self.db.ensure_day_rollover()
        new_date = self.db.get_current_date()
        if new_date == self.current_date:
            if manual:
                self.statusBar().showMessage("当前已是最新日期。", 1500)
            return

        self.save_all()
        old_date = self.current_date
        self.current_date = new_date
        self.update_datetime_display()
        self.render_tasks()
        self.render_countdowns()
        self.refresh_goals_display()

        if manual:
            QMessageBox.information(self, "新的一天", f"日记日期已从 {old_date} 切换到 {self.current_date}。")
        else:
            self.statusBar().showMessage(f"已自动切换到新日期：{self.current_date}", 4000)

    def setup_auto_day_refresh(self):
        self.day_check_timer.setInterval(60 * 1000)
        self.day_check_timer.timeout.connect(self.refresh_day)
        self.day_check_timer.start()

    def setup_external_db_watch(self):
        self.db_watch_timer.setInterval(15 * 1000)
        self.db_watch_timer.timeout.connect(self._check_db_external_change)
        self.db_watch_timer.start()

    def _check_initial_cloud_restore(self):
        snapshot = self._cloud_sync.current_snapshot()
        if snapshot is None:
            return
        if self.db.get_all_dates():
            return
        reply = QMessageBox.question(
            self,
            "检测到云存档",
            "本地数据库为空，检测到云存档有数据。\n\n是否从云存档恢复？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._reload_from_snapshot(snapshot)

    def open_task_manager(self):
        self.save_all()
        dlg = TaskManagerDialog(self.db, self.app_icon, self)
        dlg.exec()
        self.render_tasks()
        self._schedule_auto_sync()

    def open_history(self):
        self.save_all()
        dlg = HistoryDialog(
            self.db, self.app_icon, self,
            path_resolver=self._resolve_attachment_for_view,
            thumbnail_loader=self._thumbnail_loader,
        )
        dlg.exec()
        dlg.deleteLater()

    def manual_restore_cloud_archive(self, cloud_dir_str: str, cloud_key_str: str = "") -> None:
        cloud_dir_str = cloud_dir_str.strip()
        if not cloud_dir_str:
            QMessageBox.information(self, "云存档", "请先在应用设置中配置云存档路径。")
            return

        cloud_dir = Path(cloud_dir_str).expanduser()
        if not cloud_dir.exists() or not cloud_dir.is_dir():
            QMessageBox.warning(self, "云存档", f"云存档目录不存在：{cloud_dir}")
            return

        snapshot_path = cloud_dir / SNAPSHOT_NAME
        snapshot = CloudSnapshot.read(snapshot_path)
        if snapshot is None:
            QMessageBox.warning(self, "云存档", f"未找到云存档文件：{snapshot_path}")
            return

        reply = QMessageBox.question(
            self,
            "确认覆盖",
            "将使用云存档覆盖当前本地数据库并立即重载。\n（未保存的内容将丢失）\n\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._reload_from_snapshot(snapshot, cloud_key_str)

    def force_sync_main_db(self):
        snapshot_path = self._cloud_sync.snapshot_path()
        if snapshot_path is None:
            QMessageBox.information(self, "云存档", "请先在应用设置中配置云存档路径。")
            return
        self.save_all()
        try:
            self._cloud_sync.upload(snapshot_path)
            self.statusBar().showMessage(f"已上传至云存档：{snapshot_path}", 4000)
        except Exception as exc:
            QMessageBox.warning(self, "上传失败", f"上传到云存档失败：{exc}")

    def _schedule_auto_sync(self):
        self._cloud_sync.schedule_upload()

    def _reload_from_snapshot(self, snapshot: CloudSnapshot, cloud_key_str: str = "") -> None:
        try:
            self._cloud_sync.restore(snapshot, cloud_key_str)
        except Exception as exc:
            QMessageBox.warning(self, "下载失败", f"从云存档恢复失败：{exc}")
            return
        for timer in self.save_timers.values():
            timer.stop()
        for timer in self.title_save_timers.values():
            timer.stop()
        self.tip_save_timer.stop()
        self.motto_save_timer.stop()
        self.tomorrow_goal_save_timer.stop()
        self.current_date = self.db.get_current_date()
        self.main_tip_text = self.load_main_tip_text()
        self.tip_edit.blockSignals(True)
        self.tip_edit.setMarkdownText(self.main_tip_text)
        self.tip_edit.blockSignals(False)
        self.motto_text = self.db.get_setting("daily_motto") or ""
        self.motto_edit.blockSignals(True)
        self.motto_edit.setPlainText(self.motto_text)
        self.motto_edit.blockSignals(False)
        self._refresh_motto_label()
        self.render_tasks()
        self.render_countdowns()
        self.refresh_goals_display()
        self.statusBar().showMessage("已从云存档快照更新本地数据库。", 3000)

    def setup_system_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray_menu = QMenu()
        show_action = QAction("显示主窗口", self)
        show_action.triggered.connect(self.restore_from_tray)
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.quit_app)
        self.tray_menu.addAction(show_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(quit_action)

        self.tray_icon = QSystemTrayIcon(self)
        tray_icon = self.app_icon
        if tray_icon is None or tray_icon.isNull():
            tray_icon = self.windowIcon()
        if tray_icon is None or tray_icon.isNull():
            tray_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        if tray_icon is not None and not tray_icon.isNull():
            self.tray_icon.setIcon(tray_icon)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.setToolTip(APP_TITLE)
        self.tray_icon.activated.connect(self.on_tray_activated)
        self.tray_icon.show()

    def on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.restore_from_tray()

    def restore_from_tray(self):
        if self._locked_while_hidden:
            self._locked_while_hidden = False
            self.lock_app()
            return
        if not self.isVisible():
            self.show()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def on_app_state_changed(self, state: Qt.ApplicationState):
        if state == Qt.ApplicationState.ApplicationActive:
            self._refresh_auto_lock_timer()
        if sys.platform != "darwin":
            return
        if self._allow_real_close or not self.close_to_tray:
            return
        if state == Qt.ApplicationState.ApplicationActive and (not self.isVisible() or self.isMinimized()):
            QTimer.singleShot(0, self.restore_from_tray)

    def _should_hide_on_close(self) -> bool:
        if self._allow_real_close or not self.close_to_tray:
            return False
        if sys.platform == "darwin":
            return True
        return self.tray_icon is not None and self.tray_icon.isVisible()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized():
            if self._locked_while_hidden:
                self._locked_while_hidden = False
                QTimer.singleShot(0, self.lock_app)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._check_db_external_change()

    def _check_db_external_change(self) -> None:
        if not self.isVisible() or not self.isActiveWindow():
            return
        if self._db_check_pending:
            return

        snapshot = self._cloud_sync.updated_snapshot()
        if snapshot is None:
            return

        self._db_check_pending = True
        try:
            reply = QMessageBox.question(
                self,
                "检测到云存档更新",
                "检测到云存档有新版本。\n\n"
                "是否用云存档覆盖本地数据库并重新加载？\n（未保存的内容将丢失）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
        finally:
            self._db_check_pending = False
        if reply == QMessageBox.StandardButton.Yes:
            self._reload_from_snapshot(snapshot)
        else:
            self._cloud_sync.mark_seen(snapshot)

    def quit_app(self):
        self._allow_real_close = True
        self.close()
        QApplication.quit()

    def closeEvent(self, event: QCloseEvent):
        if self._should_hide_on_close():
            event.ignore()
            if sys.platform == "darwin":
                self.hide()
                if (
                    self.tray_icon is not None
                    and self.tray_icon.isVisible()
                    and not self._tray_hide_tip_shown
                ):
                    self._tray_hide_tip_shown = True
                    self.tray_icon.showMessage(
                        APP_TITLE,
                        "程序已隐藏到菜单栏，点击菜单栏图标或程序坞恢复，右键可退出。",
                        QSystemTrayIcon.MessageIcon.Information,
                        2500,
                    )
                return
            self.hide()
            if self.tray_icon is not None and self.tray_icon.isVisible() and not self._tray_hide_tip_shown:
                self._tray_hide_tip_shown = True
                self.tray_icon.showMessage(
                    APP_TITLE,
                    "程序已最小化到托盘，双击图标恢复，右键可退出。",
                    QSystemTrayIcon.MessageIcon.Information,
                    2500,
                )
            return
        self._allow_real_close = True
        self._detach_app_hooks()
        self._ai_availability.cancel()
        self.clock_timer.stop()
        self.pomodoro_timer.stop()
        self.day_check_timer.stop()
        self.db_watch_timer.stop()
        self.auto_lock_timer.stop()
        self.pomodoro_player.stop()
        if self.pomodoro_float_window is not None:
            self.pomodoro_float_window.close()
        self.save_all()
        self._cloud_sync.flush_pending_upload()
        self.db.close()
        self._thumbnail_loader.clear()
        try:
            self._dec_cache.cleanup()
        except Exception:
            pass
        if self.tray_icon is not None:
            self.tray_icon.hide()
        super().closeEvent(event)
        QApplication.quit()
