import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QLoggingCategory
from PySide6.QtGui import QIcon

from .constants import ICON_CANDIDATE_NAMES

_lock_fh = None


def acquire_single_instance_lock(lock_path: Path) -> bool:
    global _lock_fh
    try:
        _lock_fh = open(lock_path, "w", encoding="utf-8")
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(_lock_fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(_lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        if _lock_fh:
            _lock_fh.close()
            _lock_fh = None
        return False


def suppress_qt_image_warnings():
    rule = "qt.gui.imageio.warning=false"
    current = os.environ.get("QT_LOGGING_RULES", "")
    if rule not in current:
        os.environ["QT_LOGGING_RULES"] = f"{current};{rule}" if current else rule
    QLoggingCategory.setFilterRules(os.environ["QT_LOGGING_RULES"])


def get_default_app_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # On Mac, exe is at AppName.app/Contents/MacOS/; go up to the folder containing .app
        if sys.platform == "darwin":
            candidate = exe_dir.parent.parent.parent
        else:
            candidate = exe_dir
        try:
            test_file = candidate / ".write_test.tmp"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink(missing_ok=True)
            return candidate
        except Exception:
            fallback = Path.home() / "TravelDiaryData"
            fallback.mkdir(parents=True, exist_ok=True)
            return fallback
    return Path(__file__).resolve().parent.parent


def get_local_runtime_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        candidate = root / "TravelDiary"
    elif sys.platform == "darwin":
        candidate = Path.home() / "Library" / "Application Support" / "TravelDiary"
    else:
        root = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
        candidate = root / "travel-diary"
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    except Exception:
        fallback = get_default_app_base_dir()
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _read_json_dict(path: Path) -> dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _write_json_dict(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


LEGACY_CONFIG_PATH = get_default_app_base_dir() / "config.json"
CONFIG_PATH = get_local_runtime_dir() / "config.json"


def read_local_settings() -> dict[str, Any]:
    data = _read_json_dict(CONFIG_PATH)
    if data:
        return data
    legacy = _read_json_dict(LEGACY_CONFIG_PATH)
    if legacy:
        return legacy
    return {}


def write_local_settings(data: dict[str, Any]) -> None:
    _write_json_dict(CONFIG_PATH, data)


def get_local_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    data = read_local_settings()
    value = data.get(key, default)
    if value is None:
        return None
    return str(value)


def set_local_setting(key: str, value: Optional[str]) -> None:
    data = read_local_settings()
    if value is None or value == "":
        data.pop(key, None)
    else:
        data[key] = value
    write_local_settings(data)


def read_custom_db_dir() -> Optional[Path]:
    data = read_local_settings()
    raw = str(data.get("custom_db_dir", "")).strip()
    if raw:
        p = Path(raw)
        if p.is_dir():
            return p
    return None


def get_app_base_dir() -> Path:
    custom = read_custom_db_dir()
    if custom is not None:
        return custom
    return get_default_app_base_dir()


def read_cloud_archive_dir() -> Optional[Path]:
    data = read_local_settings()
    raw = str(data.get("cloud_archive_dir", "")).strip()
    if raw:
        p = Path(raw)
        if p.is_dir():
            return p
    return None


def write_cloud_archive_dir(path: Optional[str]) -> None:
    data = read_local_settings()
    if path:
        data["cloud_archive_dir"] = path
    else:
        data.pop("cloud_archive_dir", None)
    write_local_settings(data)


def get_resource_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
    return Path(__file__).resolve().parent.parent


def get_icon_search_dirs():
    dirs = [get_app_base_dir() / "image"]
    bundled_dir = get_resource_base_dir() / "image"
    if bundled_dir not in dirs:
        dirs.append(bundled_dir)
    return dirs


def find_app_icon_path() -> Optional[Path]:
    for base_dir in get_icon_search_dirs():
        for filename in ICON_CANDIDATE_NAMES:
            icon_path = base_dir / filename
            if icon_path.exists() and icon_path.is_file():
                return icon_path
    return None


def load_app_icon() -> Optional[QIcon]:
    icon_path = find_app_icon_path()
    if icon_path is None:
        return None
    icon = QIcon(str(icon_path))
    if icon.isNull():
        return None
    return icon


DB_PATH = get_default_app_base_dir() / "travel_diary.db"
# Local fallback path for attachments (single-machine mode, or before user
# configures cloud_archive_dir). Kept as a module constant only because the
# legacy → cloud one-shot migration needs to know it. Production code should
# call get_attachments_dir() instead, which honors the cloud setting.
ATTACHMENTS_DIR = get_default_app_base_dir() / "attachments"
LOCK_PATH = get_local_runtime_dir() / "travel_diary.lock"


def get_attachments_dir() -> Path:
    """Resolve the effective directory for attachment files.

    If the user has configured a cloud archive directory (e.g. a folder synced
    by Baidu/OneDrive/Dropbox), attachments live under
    `<cloud_archive_dir>/attachments` so the cloud client itself handles
    cross-device sync. Otherwise, fall back to the local app base dir.
    """
    cloud_dir = read_cloud_archive_dir()
    if cloud_dir is not None:
        return cloud_dir / "attachments"
    return ATTACHMENTS_DIR
