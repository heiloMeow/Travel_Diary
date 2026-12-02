import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from travel_diary import runtime
from travel_diary.cloud_sync import SNAPSHOT_NAME
from travel_diary.main_window import DiaryMainWindow
from travel_diary.storage import Database


class CloudRestoreUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_manual_restore_failure_leaves_editing_and_retry_available(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.multiple(runtime, CONFIG_PATH=root / "config.json", LEGACY_CONFIG_PATH=root / "legacy.json"):
                with closing(Database(root / "local.db")) as local, closing(Database(root / "source.db")) as source:
                    day = local.get_current_date()
                    local.save_daily_goal(day, "Local goal")
                    source.save_daily_goal(day, "Restored goal")
                    source.backup_to(root / SNAPSHOT_NAME, "old-cloud-key")
                    runtime.write_cloud_archive_dir(str(root))
                    window = DiaryMainWindow(local)
                    try:
                        self._restore_and_check(window, root, day)
                    finally:
                        window._detach_app_hooks()
                        window.deleteLater()
                        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _restore_and_check(self, window, root, day):
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), patch.object(
            QMessageBox, "warning",
        ) as warning:
            window.tomorrow_goal_save_timer.start(10_000)
            window._cloud_sync.schedule_upload()
            window.manual_restore_cloud_archive(str(root), "wrong-key")
            warning.assert_called_once()
            self.assertTrue(window.tomorrow_goal_save_timer.isActive())
            self.assertEqual(window.db.get_daily_goal(day), "Local goal")
            self.assertTrue(window.db.save_daily_goal(day, "Edit after failure"))

            warning.reset_mock()
            window.manual_restore_cloud_archive(str(root), "old-cloud-key")
            warning.assert_not_called()
            self.assertFalse(window.tomorrow_goal_save_timer.isActive())
            self.assertEqual(window.db.get_daily_goal(day), "Restored goal")
            self.assertIn("Restored goal", window.today_goal_text.toPlainText())
            with patch.object(window.db, "backup_to") as upload:
                window._cloud_sync.flush_pending_upload()
                upload.assert_not_called()
