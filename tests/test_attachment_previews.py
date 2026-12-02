import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLabel

from travel_diary.crypto import encrypt_file
from travel_diary.thumbnails import ThumbnailLoader


class ThumbnailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.loader = ThumbnailLoader()
        self.addCleanup(self.loader._pool.waitForDone)
        self.addCleanup(self.loader.clear)
        self.source = self.root / "photo.png"
        image = QImage(640, 480, QImage.Format.Format_RGB32)
        image.fill(0xFF344A5C)
        self.assertTrue(image.save(str(self.source)))

    def _wait_for_result(self, label: QLabel):
        deadline = time.monotonic() + 3
        while label.text() == "正在加载图片…" and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertNotEqual(label.text(), "正在加载图片…", "Thumbnail delivery timed out")

    def test_encrypted_preview_decodes_in_background_and_reuses_cache(self):
        encrypted = self.root / "photo.png.enc"
        encrypt_file(self.source, encrypted, "correct-key")
        self.loader.set_passphrases(("prior-key", "correct-key"))
        label = QLabel()
        self.loader.load(str(encrypted), label)
        self.assertEqual(label.text(), "正在加载图片…")
        self._wait_for_result(label)
        self.assertEqual((label.pixmap().width(), label.pixmap().height()), (240, 180))

        cached = QLabel()
        self.loader.load(str(encrypted), cached)
        self.assertFalse(cached.pixmap().isNull())

    def test_destroyed_image_label_drops_pending_result(self):
        started = Event()
        release = Event()
        label = QLabel()

        def slow_decode(_path, _keys):
            started.set()
            release.wait(3)
            return QImage(40, 30, QImage.Format.Format_RGB32)

        with patch("travel_diary.thumbnails._decode_thumbnail", side_effect=slow_decode):
            try:
                self.loader.load(str(self.source), label)
                self.assertTrue(started.wait(2))
                label.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.assertFalse(self.loader._pending)
            finally:
                release.set()
            self.assertTrue(self.loader._pool.waitForDone(3000))
            self.app.processEvents()
        self.assertFalse(self.loader._cache)

        replacement = QLabel()
        self.loader.load(str(self.source), replacement)
        self._wait_for_result(replacement)
        self.assertFalse(replacement.pixmap().isNull())

    def test_missing_image_shows_failure(self):
        label = QLabel()
        self.loader.load(str(self.root / "missing.png"), label)
        self.assertEqual(label.text(), "图片预览失败")
