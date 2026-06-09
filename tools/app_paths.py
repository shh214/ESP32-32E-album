"""应用路径：兼容源码运行与 PyInstaller 打包后运行。"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


def get_bundle_dir() -> Path:
    if is_frozen():
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def get_tools_dir() -> Path:
    if is_frozen():
        return get_bundle_dir() / "tools"
    return Path(__file__).resolve().parent


def get_project_root() -> Path:
    if is_frozen():
        exe = Path(sys.executable).resolve()
        if sys.platform == "darwin" and exe.parent.name == "MacOS":
            return exe.parent.parent.parent.parent
        return exe.parent
    return Path(__file__).resolve().parent.parent


def get_photos_dir() -> Path:
    return get_project_root() / "data" / "photos"


def get_config_path() -> Path:
    if is_frozen():
        return get_project_root() / "photo_manager_config.json"
    return get_tools_dir() / ".photo_manager.json"


def get_upload_script() -> Path:
    return get_tools_dir() / "upload_littlefs.sh"


def get_device_config_path() -> Path:
    return get_project_root() / "data" / "config.json"
