import os
import stat
import sys
from pathlib import Path


def _unhide_macos_qt_plugins() -> None:
    """Clear macOS hidden flags on Qt plugins (platform + multimedia)."""
    if sys.platform != "darwin":
        return
    try:
        lib_dir = Path(__file__).resolve().parent / ".venv" / "lib"
        for plugins_dir in lib_dir.glob("python*/site-packages/PySide6/Qt/plugins"):
            for dylib in plugins_dir.rglob("*.dylib"):
                try:
                    flags = os.stat(dylib).st_flags
                    if flags & stat.UF_HIDDEN:
                        os.chflags(dylib, flags & ~stat.UF_HIDDEN)
                except Exception:
                    continue
    except Exception:
        pass


_unhide_macos_qt_plugins()

from travel_diary.app import main


if __name__ == "__main__":
    main()
