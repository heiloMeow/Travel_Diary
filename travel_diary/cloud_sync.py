from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG

from PySide6.QtCore import QObject, QTimer, Signal

from .runtime import read_cloud_archive_dir
from .storage import Database


SNAPSHOT_NAME = "travel_diary.sync.db"


@dataclass(frozen=True)
class CloudSnapshot:
    path: Path
    modified_ns: int

    @classmethod
    def read(cls, path: Path) -> "CloudSnapshot | None":
        try:
            info = path.stat()
        except OSError:
            return None
        if S_ISREG(info.st_mode):
            return cls(path, info.st_mtime_ns)
        return None


class CloudSync(QObject):
    auto_uploaded = Signal()

    def __init__(self, db: Database, resolve_key: Callable[[str], str], parent=None):
        super().__init__(parent)
        self._db = db
        self._resolve_key = resolve_key
        self._seen = self.current_snapshot()
        self._upload_pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60_000)
        self._timer.timeout.connect(self.flush_pending_upload)

    @staticmethod
    def snapshot_path() -> Path | None:
        folder = read_cloud_archive_dir()
        return folder / SNAPSHOT_NAME if folder is not None else None

    def current_snapshot(self) -> CloudSnapshot | None:
        path = self.snapshot_path()
        return CloudSnapshot.read(path) if path is not None else None

    def updated_snapshot(self) -> CloudSnapshot | None:
        snapshot = self.current_snapshot()
        if snapshot is None:
            return None
        if self._seen is None or snapshot.path != self._seen.path or snapshot.modified_ns > self._seen.modified_ns:
            return snapshot
        return None

    def mark_seen(self, snapshot: CloudSnapshot) -> None:
        self._seen = snapshot

    def schedule_upload(self) -> None:
        if self.snapshot_path() is not None:
            self._upload_pending = True
            self._timer.start()

    def upload(self, path: Path) -> None:
        self._db.backup_to(path, self._resolve_key(""))
        self._seen = CloudSnapshot.read(path)
        self._upload_pending = False
        self._timer.stop()

    def flush_pending_upload(self) -> None:
        self._timer.stop()
        if not self._upload_pending:
            return
        path = self.snapshot_path()
        if path is None:
            return
        try:
            self.upload(path)
        except Exception:
            return
        self.auto_uploaded.emit()

    def restore(self, snapshot: CloudSnapshot, key_override: str = "") -> None:
        self._db.restore_from(snapshot.path, self._resolve_key(key_override))
        self.mark_seen(snapshot)
        self._upload_pending = False
        self._timer.stop()
