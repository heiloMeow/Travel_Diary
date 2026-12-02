import sys

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from .dialogs import LoginDialog
from .main_window import DiaryMainWindow
from .runtime import LOCK_PATH, DB_PATH, acquire_single_instance_lock, load_app_icon, suppress_qt_image_warnings
from .storage import Database
from .style import build_light_palette, build_stylesheet


def main():
    suppress_qt_image_warnings()
    app = QApplication(sys.argv)

    if not acquire_single_instance_lock(LOCK_PATH):
        QMessageBox.warning(None, "已在运行", "程序已经在运行中，请勿重复启动。")
        sys.exit(1)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setPalette(build_light_palette())
    app.setStyleSheet(build_stylesheet())
    app_icon = load_app_icon()
    if app_icon is not None:
        app.setWindowIcon(app_icon)

    try:
        db = Database(DB_PATH)
    except Exception as exc:
        QMessageBox.critical(None, "数据库初始化失败", f"无法打开数据库：{exc}")
        sys.exit(1)

    login = LoginDialog(db, app_icon)
    if login.exec() != QDialog.DialogCode.Accepted:
        sys.exit(0)

    window = DiaryMainWindow(db, app_icon)
    window.show()
    sys.exit(app.exec())
