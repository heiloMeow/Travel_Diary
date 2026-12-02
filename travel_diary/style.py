import sys
from pathlib import Path

from PySide6.QtGui import QColor, QPalette

from .runtime import get_resource_base_dir


def _find_spin_icon(name: str) -> str:
    candidates = [
        get_resource_base_dir() / "image" / name,
        Path(__file__).resolve().parent.parent / "image" / name,
        Path(__file__).resolve().parent / "assets" / "icons" / name,
    ]
    for path in candidates:
        if path.exists() and path.is_file():
            return path.resolve().as_posix()
    return ""


def build_stylesheet() -> str:
    spin_up_icon = _find_spin_icon("spin_up.svg")
    spin_down_icon = _find_spin_icon("spin_down.svg")
    if spin_up_icon and spin_down_icon:
        spin_arrow_rules = f"""
    QSpinBox::up-arrow {{
        image: url("{spin_up_icon}");
        width: 10px;
        height: 10px;
    }}
    QSpinBox::down-arrow {{
        image: url("{spin_down_icon}");
        width: 10px;
        height: 10px;
    }}
    """
    else:
        # Fallback to native arrows when icon files are missing (e.g. mispacked exe).
        spin_arrow_rules = """
    QSpinBox::up-arrow, QSpinBox::down-arrow {
        width: 10px;
        height: 10px;
    }
    """
    if sys.platform == "darwin":
        base_font_stack = '"PingFang SC", "Hiragino Sans GB", "Helvetica Neue", sans-serif'
        symbol_font_stack = '"PingFang SC", "Hiragino Sans GB", "Helvetica Neue", sans-serif'
    elif sys.platform == "win32":
        base_font_stack = '"Microsoft YaHei", "Segoe UI", sans-serif'
        symbol_font_stack = '"Segoe UI Symbol", "Segoe UI", "Microsoft YaHei", sans-serif'
    else:
        base_font_stack = '"Noto Sans CJK SC", "Noto Sans", "DejaVu Sans", sans-serif'
        symbol_font_stack = '"Noto Sans", "DejaVu Sans", sans-serif'

    stylesheet = """
    QWidget {
        font-family: __BASE_FONT_STACK__;
        font-size: 13px;
        color: #1f2328;
        background: #f6f8fa;
    }
    QMainWindow {
        background: transparent;
    }
    QLabel {
        color: #1f2328;
        background: transparent;
    }
    QToolTip {
        color: #ffffff;
        background: rgba(15, 23, 42, 238);
        border: 1px solid rgba(148, 163, 184, 180);
        padding: 4px 6px;
    }
    QFrame#HeaderPanel {
        background: rgba(248, 250, 252, 228);
        border: 1px solid rgba(216, 222, 228, 220);
        border-radius: 10px;
    }
    QFrame#BodyPanel {
        background: qlineargradient(
            x1:0, y1:0, x2:1, y2:1,
            stop:0 rgba(248, 250, 252, 220),
            stop:1 rgba(248, 250, 252, 198)
        );
        border: 1px solid rgba(216, 222, 228, 210);
        border-radius: 10px;
    }
    QFrame#RightSidebar, QFrame#LeftSidebar {
        background: transparent;
        border: none;
        border-radius: 0px;
    }
    QFrame#SidebarSection, QFrame#PomodoroPanel {
        background: rgba(255, 255, 255, 95);
        border: 1px solid rgba(216, 222, 228, 115);
        border-radius: 8px;
    }
    QLabel#SidebarTitle {
        font-size: 17px;
        font-weight: 700;
        color: #334155;
    }

    QFrame#TodayGoalToggleBtn {
        background: rgba(255, 255, 255, 80);
        border: 1px solid rgba(216, 222, 228, 160);
        border-radius: 6px;
    }
    QFrame#TodayGoalToggleBtn:hover {
        background: rgba(243, 244, 246, 200);
    }
    QLabel#TodayGoalToggleBtnText {
        font-size: 13px;
        font-weight: 600;
        color: #334155;
        background: transparent;
    }
    QFrame#TodayDropdownPanel {
        background: rgba(255, 255, 255, 230);
        border: 1px solid rgba(186, 212, 248, 200);
        border-radius: 10px;
    }
    QPushButton#PomodoroFloatToggle {
        padding: 0px;
        min-width: 30px;
        min-height: 30px;
    }
    QPushButton#PomodoroFloatToggle:checked {
        background: #dbeafe;
        border-color: #60a5fa;
    }
    QPushButton#PomodoroIconBtn {
        font-size: 20px;
        padding: 1px 2px;
        min-width: 36px;
        min-height: 30px;
    }
    QLabel#PomodoroTimeLabel {
        font-size: 34px;
        font-weight: 700;
        color: #0f172a;
        background: rgba(248, 250, 252, 95);
        border: 1px solid rgba(208, 215, 222, 110);
        border-radius: 8px;
        padding: 8px 0;
    }
    QWidget#PomodoroFloatWindow {
        background: rgba(248, 250, 252, 240);
        border: 1px solid #d8dee4;
        border-radius: 10px;
    }
    QLabel#PomodoroFloatTime {
        font-size: 30px;
        font-weight: 700;
        color: #0f172a;
        background: rgba(255, 255, 255, 160);
        border: 1px solid rgba(208, 215, 222, 160);
        border-radius: 8px;
        padding: 6px 0;
    }
    QLabel#PomodoroMetaLabel {
        font-size: 12px;
        color: #57606a;
        font-weight: 600;
    }
    QLabel#PomodoroRingPath {
        font-size: 12px;
        color: #334155;
        background: rgba(248, 250, 252, 80);
        border: 1px dashed rgba(208, 215, 222, 120);
        border-radius: 6px;
        padding: 6px 8px;
    }
    QLabel#DateBadge {
        font-size: 24px;
        font-weight: 700;
        color: #0f172a;
        background: rgba(255, 255, 255, 170);
        border: 1px solid rgba(208, 215, 222, 180);
        border-radius: 8px;
        padding: 4px 12px;
    }
    QPushButton {
        padding: 6px 12px;
        color: #1f2328;
        background: rgba(255, 255, 255, 170);
        border: 1px solid rgba(208, 215, 222, 180);
        border-radius: 6px;
    }
    QPushButton:hover {
        background: rgba(243, 244, 246, 200);
    }
    QPushButton:pressed {
        background: rgba(234, 238, 242, 220);
    }
    QTextEdit#MainTipEdit {
        color: #57606a;
        background: rgba(255, 255, 255, 50);
        border: 1px dashed rgba(208, 215, 222, 180);
        border-radius: 6px;
        padding: 6px 8px;
    }
    QTextEdit#MainTipEdit:focus {
        color: #1f2328;
        border: 1px solid #0969da;
        background: rgba(255, 255, 255, 80);
    }
    QTextEdit#CardTitleEdit {
        color: #0f172a;
        background: rgba(255, 255, 255, 50);
        border: 1px solid rgba(208, 215, 222, 180);
        border-radius: 6px;
        font-size: 15px;
        font-weight: 600;
        padding: 1px 8px;
    }
    QTextEdit#CardTitleEdit:focus {
        border: 1px solid #2563eb;
        background: rgba(248, 251, 255, 80);
    }
    QLabel#CardTitleLabel {
        color: #0f172a;
        background: transparent;
        border: none;
        font-size: 17px;
        font-weight: 700;
        padding: 2px 0px;
        margin-left: -4px;
    }
    QLabel#SectionTitleLabel {
        font-size: 14px;
        font-weight: 700;
        color: #334155;
    }
    QFrame#ProgressAttachmentPanel {
        background: rgba(251, 253, 255, 140);
        border: 1px dashed rgba(208, 215, 222, 160);
        border-radius: 6px;
        padding: 4px;
    }
    QFrame#AttachmentItem {
        background: rgba(255, 255, 255, 160);
        border: 1px solid rgba(216, 222, 228, 160);
        border-radius: 6px;
    }
    QLabel#AttachmentImagePreview {
        background: #f8fafc;
        border: 1px solid #e5e7eb;
        border-radius: 4px;
        font-size: 12px;
    }
    QWidget#TaskViewport {
        background: transparent;
    }
    QWidget#TaskContainer {
        background: transparent;
    }
    QScrollArea {
        border: none;
        background: transparent;
    }
    QScrollArea#CountdownScrollArea {
        border: none;
        background: transparent;
    }
    QWidget#CountdownViewport, QWidget#CountdownItemsContainer {
        background: transparent;
    }
    QAbstractScrollArea::corner {
        background: transparent;
        border: none;
    }
    QSplitter#MainContentSplitter {
        background: transparent;
    }
    QSplitter#MainContentSplitter::handle:horizontal {
        width: 10px;
        margin: 6px 1px;
        border-radius: 5px;
        background: qlineargradient(
            x1:0, y1:0, x2:1, y2:0,
            stop:0 rgba(148, 163, 184, 42),
            stop:0.5 rgba(148, 163, 184, 118),
            stop:1 rgba(148, 163, 184, 42)
        );
        border: 1px solid rgba(148, 163, 184, 92);
    }
    QSplitter#MainContentSplitter::handle:horizontal:hover {
        background: qlineargradient(
            x1:0, y1:0, x2:1, y2:0,
            stop:0 rgba(251, 146, 60, 58),
            stop:0.5 rgba(251, 146, 60, 128),
            stop:1 rgba(251, 146, 60, 58)
        );
        border: 1px solid rgba(249, 115, 22, 118);
    }
    QSplitter#RightSidebarSplitter, QSplitter#LeftSidebarSplitter {
        background: transparent;
    }
    QSplitter#RightSidebarSplitter::handle:vertical,
    QSplitter#LeftSidebarSplitter::handle:vertical {
        height: 8px;
        margin: 0px;
        border: none;
        background: transparent;
    }
    QSplitter#RightSidebarSplitter::handle:vertical:hover,
    QSplitter#LeftSidebarSplitter::handle:vertical:hover {
        border: none;
        background: transparent;
    }
    QScrollArea#SidebarInnerScroll {
        background: transparent;
        border: none;
    }
    QWidget#SidebarInnerViewport {
        background: transparent;
    }
    QScrollBar:vertical {
        width: 11px;
        margin: 3px 0 3px 0;
        background: transparent;
    }
    QScrollBar::handle:vertical {
        min-height: 36px;
        border-radius: 5px;
        background: rgba(100, 116, 139, 118);
        border: 1px solid rgba(148, 163, 184, 115);
    }
    QScrollBar::handle:vertical:hover {
        background: rgba(251, 146, 60, 110);
        border: 1px solid rgba(249, 115, 22, 95);
    }
    QScrollBar::handle:vertical:pressed {
        background: rgba(249, 115, 22, 145);
        border: 1px solid rgba(234, 88, 12, 125);
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
        background: transparent;
        border: none;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: transparent;
    }
    QScrollBar:horizontal {
        height: 11px;
        margin: 0 3px 0 3px;
        background: transparent;
    }
    QScrollBar::handle:horizontal {
        min-width: 36px;
        border-radius: 5px;
        background: rgba(100, 116, 139, 118);
        border: 1px solid rgba(148, 163, 184, 115);
    }
    QScrollBar::handle:horizontal:hover {
        background: rgba(251, 146, 60, 110);
        border: 1px solid rgba(249, 115, 22, 95);
    }
    QScrollBar::handle:horizontal:pressed {
        background: rgba(249, 115, 22, 145);
        border: 1px solid rgba(234, 88, 12, 125);
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0px;
        background: transparent;
        border: none;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: transparent;
    }
    QLineEdit, QTextEdit, QListWidget {
        border: 1px solid rgba(208, 215, 222, 125);
        border-radius: 6px;
        background: rgba(255, 255, 255, 30);
        color: #1f2328;
        selection-background-color: #0969da;
        selection-color: #ffffff;
    }
    QSpinBox {
        border: 1px solid rgba(208, 215, 222, 125);
        border-radius: 6px;
        background: rgba(255, 255, 255, 55);
        color: #1f2328;
        padding: 4px 6px;
        padding-right: 24px;
    }
    QSpinBox::up-button, QSpinBox::down-button {
        width: 18px;
        background: rgba(255, 255, 255, 120);
        border-left: 1px solid rgba(208, 215, 222, 130);
    }
    QSpinBox::up-button {
        subcontrol-origin: border;
        subcontrol-position: top right;
        border-top-right-radius: 6px;
        border-bottom: 1px solid rgba(208, 215, 222, 130);
    }
    QSpinBox::down-button {
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        border-bottom-right-radius: 6px;
    }
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {
        background: rgba(250, 204, 21, 96);
    }
    QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {
        background: rgba(245, 158, 11, 130);
    }
__SPIN_ARROW_RULES__
    QListWidget::item {
        color: #1f2328;
    }
    QListWidget::item:selected {
        background: #dbeafe;
        color: #0f172a;
    }
    QTextEdit {
        padding: 6px;
    }
    QTextEdit#TodayGoalText {
        color: #57606a;
        border: none;
        background: transparent;
        padding: 0px;
    }
    QTextEdit#TodayGoalText::viewport {
        background: transparent;
    }
    QLabel#MottoLabel {
        font-family: "FangSong", "仿宋", "STFangsong", serif;
        font-size: 17px;
    }
    QPushButton#FormatBtn {
        font-size: 12px;
        padding: 0px;
        border: 1px solid rgba(208, 215, 222, 180);
        border-radius: 4px;
        background: rgba(255, 255, 255, 60);
        min-width: 22px;
        max-width: 22px;
        min-height: 22px;
        max-height: 22px;
    }
    QPushButton#FormatBtn:hover {
        background: rgba(208, 215, 222, 140);
    }
    QPushButton#FormatBtn:pressed {
        background: rgba(208, 215, 222, 220);
    }
    QFrame#TaskCard {
        border: 1px solid rgba(216, 222, 228, 115);
        border-radius: 10px;
        background: rgba(248, 250, 252, 92);
    }
    QFrame#CountdownCard {
        background: rgba(255, 255, 255, 92);
        border: 1px solid rgba(216, 222, 228, 115);
        border-radius: 8px;
    }
    QLabel#CountdownName {
        font-size: 13px;
        font-weight: 700;
        color: #1f2328;
    }
    QPushButton#CountdownSmallBtn {
        font-size: 14px;
        font-family: __SYMBOL_FONT_STACK__;
        padding: 0px;
        min-width: 24px;
        min-height: 24px;
        border-radius: 4px;
        color: #57606a;
        background: transparent;
        border: 1px solid transparent;
    }
    QPushButton#CountdownSmallBtn:hover {
        background: #f3f4f6;
        border-color: #d0d7de;
        color: #1f2328;
    }
    QStatusBar {
        color: #1f2328;
        background: #f6f8fa;
        border-top: 1px solid #d0d7de;
    }
    QStatusBar::item {
        border: none;
        background: transparent;
    }
    QStatusBar QLabel {
        background: transparent;
    }
    QStatusBar QSizeGrip {
        width: 0px;
        height: 0px;
        image: none;
        background: transparent;
    }
    """
    return (
        stylesheet
        .replace("__SPIN_ARROW_RULES__", spin_arrow_rules)
        .replace("__BASE_FONT_STACK__", base_font_stack)
        .replace("__SYMBOL_FONT_STACK__", symbol_font_stack)
    )


def build_light_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#f6f8fa"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#1f2328"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#f3f4f6"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#1f2328"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#1f2328"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#1f2328"))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#0969da"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#6e7781"))

    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#8c959f"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#8c959f"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#8c959f"))
    return palette



