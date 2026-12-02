from collections import OrderedDict
from itertools import count
from pathlib import Path
from threading import Event
from weakref import ref

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRunnable, QSize, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid

from .crypto import decrypt_attachment_bytes, is_encrypted_file


_SIZE = QSize(320, 180)
_CACHE_LIMIT = 64


def _decode_thumbnail(path: Path, passphrases: tuple[str, ...]) -> QImage:
    if is_encrypted_file(path):
        buffer = QBuffer()
        buffer.setData(decrypt_attachment_bytes(path, passphrases))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer)
    else:
        reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and (size.width() > _SIZE.width() or size.height() > _SIZE.height()):
        reader.setScaledSize(size.scaled(_SIZE, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.width() > _SIZE.width() or image.height() > _SIZE.height():
        image = image.scaled(_SIZE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return image


class _ThumbnailResult(QObject):
    ready = Signal(int, QImage)


class _ThumbnailJob(QRunnable):
    def __init__(self, ticket: int, path: Path, passphrases: tuple[str, ...], cancelled: Event):
        super().__init__()
        self.result = _ThumbnailResult()
        self._ticket = ticket
        self._path = path
        self._passphrases = passphrases
        self._cancelled = cancelled

    def run(self) -> None:
        if self._cancelled.is_set():
            return
        try:
            image = _decode_thumbnail(self._path, self._passphrases)
        except Exception:
            image = QImage()
        if not self._cancelled.is_set():
            self.result.ready.emit(self._ticket, image)


class ThumbnailLoader(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._tickets = count(1)
        self._pending = {}
        self._cache = OrderedDict()
        self._passphrases: tuple[str, ...] = ()

    def set_passphrases(self, passphrases) -> None:
        new = tuple(dict.fromkeys(filter(None, passphrases)))
        if new == self._passphrases:
            return
        pending_labels = [(key[0], label_ref) for key, label_ref, _ in self._pending.values()]
        self.clear()
        self._passphrases = new
        for path, label_ref in pending_labels:
            label = label_ref()
            if label is not None and isValid(label):
                self.load(path, label)

    def load(self, file_path: str, label: QLabel) -> None:
        label.setText("正在加载图片…")
        path = Path(file_path)
        try:
            info = path.stat()
        except OSError:
            self._show_image(label, QImage())
            return
        key = (file_path, info.st_mtime_ns, info.st_size)
        if key in self._cache:
            self._cache.move_to_end(key)
            self._show_image(label, self._cache[key])
            return

        ticket = next(self._tickets)
        cancelled = Event()
        self._pending[ticket] = (key, ref(label), cancelled)
        label.destroyed.connect(lambda *_: self._cancel(ticket))
        job = _ThumbnailJob(ticket, path, self._passphrases, cancelled)
        job.result.ready.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self._pool.start(job)

    def _cancel(self, ticket: int) -> None:
        pending = self._pending.pop(ticket, None)
        if pending is not None:
            pending[2].set()

    @Slot(int, QImage)
    def _finish(self, ticket: int, image: QImage) -> None:
        pending = self._pending.pop(ticket, None)
        if pending is None:
            return
        key, label_ref, _ = pending
        label = label_ref()
        if label is None or not isValid(label):
            return
        if not image.isNull():
            self._cache[key] = image
            self._cache.move_to_end(key)
            if len(self._cache) > _CACHE_LIMIT:
                self._cache.popitem(last=False)
        self._show_image(label, image)

    @staticmethod
    def _show_image(label: QLabel, image: QImage) -> None:
        if image.isNull():
            label.setText("图片预览失败")
        else:
            label.setPixmap(QPixmap.fromImage(image))

    def clear(self) -> None:
        for _, _, cancelled in self._pending.values():
            cancelled.set()
        self._pending.clear()
        self._cache.clear()
        self._pool.clear()
