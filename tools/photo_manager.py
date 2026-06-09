#!/usr/bin/env python3
"""
ESP32 电子相册 — 照片管理图形界面。

用法:
  python3 tools/photo_manager.py
"""

from __future__ import annotations

import glob
import json
import os
import re
import select
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))

from app_paths import (  # noqa: E402
    get_config_path,
    get_device_config_path,
    get_photos_dir,
    get_project_root,
    get_upload_script,
    is_frozen,
)

PROJECT_ROOT = get_project_root()

try:
    from PIL import Image, ImageTk
except ImportError:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(
        "缺少依赖",
        "请先安装 Pillow:\n\npython3 -m pip install Pillow",
    )
    sys.exit(1)

from prepare_photos import (  # noqa: E402
    IMAGE_EXTS,
    batch_process_folder,
    get_screen_size,
    list_photos,
)

CONFIG_PATH = get_config_path()
UPLOAD_SCRIPT = get_upload_script()

PARTITION_PRESETS = {
    "default": {"offset": "0x290000", "size": "0x160000", "label": "Default 4MB with spiffs"},
    "no_ota": {"offset": "0x210000", "size": "0x1E0000", "label": "No OTA (2MB APP/2MB SPIFFS)"},
}

DEFAULT_CONFIG = {
    "model": 62520093,
    "portrait": False,
    "port": "",
    "partition": "default",
    "baud": "115200",
    "auto_flash_after_delete": False,
    "auto_sync_tf_after_change": False,
    "auto_interval_sec": 60,
    "tf_card_path": "",
}

TF_PHOTOS_DIRNAME = "photos"

INTERVAL_PRESETS = ["0", "30", "60", "120", "300", "600"]
MAX_AUTO_INTERVAL_SEC = 3600
ANSI_ESCAPE_RE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")
PROGRESS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")

THUMB_SIZE = (120, 90)
GRID_COLUMNS = 4


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            merged = {**DEFAULT_CONFIG, **data}
            if merged.get("partition") not in PARTITION_PRESETS:
                merged["partition"] = "default"
            merged["port"] = resolve_serial_port(str(merged.get("port", "")))
            return merged
        except (json.JSONDecodeError, OSError):
            pass
    config = dict(DEFAULT_CONFIG)
    config["port"] = resolve_serial_port("")
    return config


def save_config(config: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def write_device_config(auto_interval_sec: int) -> Path:
    """写入 data/config.json，供 ESP32 固件读取。"""
    path = get_device_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"auto_interval_sec": auto_interval_sec}
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def format_interval_text(seconds: int) -> str:
    if seconds <= 0:
        return "关闭"
    return f"{seconds}秒"


def list_mounted_volumes() -> list[str]:
    """列出可移动磁盘挂载点（macOS /Volumes）。"""
    volumes: list[str] = []
    volumes_dir = Path("/Volumes")
    if volumes_dir.is_dir():
        for entry in sorted(volumes_dir.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                volumes.append(str(entry))
    return volumes


def get_tf_photos_dir(tf_card_path: str) -> Path:
    return Path(tf_card_path).expanduser() / TF_PHOTOS_DIRNAME


def validate_tf_card_path(tf_card_path: str) -> tuple[bool, str]:
    path = Path(tf_card_path).expanduser()
    if not tf_card_path.strip():
        return False, "请先在设置中指定 TF 卡路径。"
    if not path.exists():
        return False, f"路径不存在：{path}"
    if not path.is_dir():
        return False, f"不是文件夹：{path}"
    test_file = path / ".esp32_write_test"
    try:
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink()
    except OSError as exc:
        return False, f"无法写入 TF 卡：{exc}"
    return True, ""


def sync_photos_to_tf(
    tf_card_path: str,
    source_photos: list[Path],
    log,
) -> tuple[bool, str]:
    ok, message = validate_tf_card_path(tf_card_path)
    if not ok:
        return False, message

    target_dir = get_tf_photos_dir(tf_card_path)
    target_dir.mkdir(parents=True, exist_ok=True)

    removed = 0
    for old in target_dir.iterdir():
        if not old.is_file():
            continue
        name = old.name
        if name.startswith(".") or name.startswith("._"):
            old.unlink()
            removed += 1
            continue
        if name.lower().endswith((".jpg", ".jpeg")):
            old.unlink()
            removed += 1

    if removed:
        log(f"已清理 TF 卡旧照片 {removed} 个。")

    if not source_photos:
        log("本地无照片，TF 卡 photos/ 已清空。")
        return True, "TF 卡已清空照片目录。"

    total = len(source_photos)
    for index, src in enumerate(source_photos, start=1):
        dst = target_dir / src.name
        shutil.copy2(src, dst)
        log(f"[{index}/{total}] 已复制 {src.name} → TF 卡")

    return True, f"已写入 TF 卡 {total} 张照片。请推出磁盘后插回开发板，再按 RST。"


def list_serial_ports() -> list[str]:
    patterns = (
        "/dev/cu.usbserial*",
        "/dev/cu.usbmodem*",
        "/dev/cu.SLAB*",
        "/dev/cu.wchusbserial*",
    )
    ports: list[str] = []
    for pattern in patterns:
        ports.extend(glob.glob(pattern))
    return sorted(set(ports))


def resolve_serial_port(config_port: str) -> str:
    """若配置的串口不可用，自动选用第一个 USB 串口。"""
    port = config_port.strip()
    available = list_serial_ports()
    if port and Path(port).exists():
        return port
    if available:
        return available[0]
    return port


PORT_BLOCKER_NAMES = {
    "serial-mo": "Arduino 串口监视器",
    "Arduino": "Arduino IDE",
    "screen": "screen 终端",
    "minicom": "minicom",
}


def get_port_blocker(port: str) -> str | None:
    """若串口被占用，返回占用者描述；否则返回 None。"""
    if not port or not Path(port).exists():
        return None

    try:
        result = subprocess.run(
            ["lsof", port],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None

    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        return None

    parts = lines[1].split()
    if not parts:
        return None

    command = parts[0]
    pid = parts[1] if len(parts) > 1 else "?"
    friendly = PORT_BLOCKER_NAMES.get(command, command)
    return f"{friendly} (PID {pid})"


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text)


def run_subprocess_with_live_log(
    cmd: list[str],
    env: dict[str, str],
    cwd: Path,
    log,
) -> tuple[int, str]:
    """运行子进程并将输出实时写入日志；在 macOS/Linux 下解析 esptool 烧录进度。"""
    output_lines: list[str] = []
    last_progress: str | None = None

    def emit(line: str, *, is_progress: bool = False) -> None:
        nonlocal last_progress
        cleaned = strip_ansi(line).strip()
        if not cleaned:
            return

        if is_progress:
            match = PROGRESS_RE.search(cleaned)
            if match:
                pct = match.group(1)
                if "." in pct:
                    pct = str(int(float(pct)))
                if pct != last_progress:
                    last_progress = pct
                    msg = f"烧录进度: {pct}%"
                    output_lines.append(msg)
                    log(msg)
            return

        if "%" in cleaned and ("Writing" in cleaned or "Erase" in cleaned or "[" in cleaned):
            emit(cleaned, is_progress=True)
            return

        output_lines.append(cleaned)
        log(cleaned)

    def drain_buffer(buf: str) -> str:
        while buf:
            split_at = -1
            for sep in ("\r", "\n"):
                idx = buf.find(sep)
                if idx >= 0 and (split_at < 0 or idx < split_at):
                    split_at = idx
            if split_at < 0:
                break
            line = buf[:split_at]
            buf = buf[split_at + 1 :]
            if buf.startswith("\n"):
                buf = buf[1:]
            emit(line)
        return buf

    if sys.platform == "win32":
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            emit(line.rstrip("\r\n"))
        return proc.wait(), "\n".join(output_lines)

    import pty

    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    buf = ""
    try:
        while True:
            if proc.poll() is not None and not select.select([master_fd], [], [], 0)[0]:
                break
            ready, _, _ = select.select([master_fd], [], [], 0.2)
            if not ready:
                continue
            try:
                chunk = os.read(master_fd, 4096).decode("utf-8", errors="replace")
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            buf = drain_buffer(buf)
        if buf.strip():
            emit(buf)
    finally:
        os.close(master_fd)

    return proc.wait(), "\n".join(output_lines)


def format_port_busy_message(port: str) -> str:
    blocker = get_port_blocker(port)
    if blocker:
        return (
            f"串口 {port} 正被 {blocker} 占用。\n\n"
            "请先关闭 Arduino 串口监视器（或 Arduino IDE 中的串口工具），"
            "再点击「烧录到开发板」。"
        )
    if not Path(port).exists():
        available = list_serial_ports()
        hint = "\n".join(available) if available else "（未检测到 USB 串口，请连接开发板）"
        return (
            f"串口 {port} 不存在。\n\n"
            f"当前可用串口：\n{hint}\n\n"
            "请在「设置」中点击「刷新」并选择正确串口。"
        )
    return f"串口 {port} 无法打开，可能正被其他程序占用。\n\n请关闭串口监视器后重试。"


class PhotoManagerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("ESP32 电子相册管理")
        self.root.geometry("960x640")
        self.root.minsize(800, 520)

        self.config = load_config()
        saved_port = ""
        if CONFIG_PATH.exists():
            try:
                saved_port = str(json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("port", ""))
            except (json.JSONDecodeError, OSError):
                pass
        self.photos_dir = get_photos_dir()
        self.photos_dir.mkdir(parents=True, exist_ok=True)

        self.thumbnail_refs: list[ImageTk.PhotoImage] = []
        self.photo_paths: list[Path] = []
        self.selected_indices: set[int] = set()
        self.last_clicked_index: int | None = None
        self.busy = False
        self.pending_flash_after_delete = False
        self.pending_tf_sync = False

        write_device_config(self.config.get("auto_interval_sec", 60))

        self._build_ui()
        self.refresh_gallery()
        self._update_status_bar()

        current_port = self.config.get("port", "")
        if saved_port and saved_port != current_port and current_port:
            self.log(f"串口已自动更新：{saved_port} → {current_port}")
            save_config(self.config)
        elif not current_port:
            self.log("未检测到 USB 串口。连接开发板后在「设置」中刷新串口列表。")

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self.root, padding=(8, 8, 8, 4))
        toolbar.pack(fill=tk.X)

        self.btn_add = ttk.Button(toolbar, text="添加照片", command=self.on_add_photos)
        self.btn_add.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_delete = ttk.Button(toolbar, text="删除选中", command=self.on_delete_selected)
        self.btn_delete.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_clear = ttk.Button(toolbar, text="清空全部", command=self.on_clear_all)
        self.btn_clear.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_process = ttk.Button(toolbar, text="重新处理", command=self.on_reprocess)
        self.btn_process.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_tf_sync = ttk.Button(toolbar, text="写入 TF 卡", command=self.on_sync_tf)
        self.btn_tf_sync.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_flash = ttk.Button(toolbar, text="烧录间隔设置", command=self.on_flash)
        self.btn_flash.pack(side=tk.LEFT, padx=(0, 6))

        ttk.Button(toolbar, text="设置", command=self.open_settings).pack(side=tk.RIGHT)

        main_pane = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        main_pane.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        gallery_frame = ttk.LabelFrame(main_pane, text="照片列表", padding=4)
        main_pane.add(gallery_frame, weight=2)

        self.gallery_canvas = tk.Canvas(gallery_frame, highlightthickness=0, bg="#f5f5f5")
        gallery_scroll = ttk.Scrollbar(gallery_frame, orient=tk.VERTICAL, command=self.gallery_canvas.yview)
        self.gallery_inner = ttk.Frame(self.gallery_canvas)

        self.gallery_inner.bind(
            "<Configure>",
            lambda e: self.gallery_canvas.configure(scrollregion=self.gallery_canvas.bbox("all")),
        )
        self.gallery_window = self.gallery_canvas.create_window((0, 0), window=self.gallery_inner, anchor=tk.NW)
        self.gallery_canvas.configure(yscrollcommand=gallery_scroll.set)

        self.gallery_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        gallery_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.gallery_canvas.bind("<Configure>", self._on_gallery_resize)
        self.gallery_canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        log_frame = ttk.LabelFrame(main_pane, text="操作日志", padding=4)
        main_pane.add(log_frame, weight=1)

        self.log_text = scrolledtext.ScrolledText(log_frame, wrap=tk.WORD, state=tk.DISABLED, font=("Menlo", 11))
        self.log_text.pack(fill=tk.BOTH, expand=True)

        status_frame = ttk.Frame(self.root, padding=(8, 4, 8, 8))
        status_frame.pack(fill=tk.X)
        self.status_var = tk.StringVar()
        ttk.Label(status_frame, textvariable=self.status_var).pack(side=tk.LEFT)

        if is_frozen():
            self.log(f"数据目录: {self.photos_dir}")
        self.log("就绪。照片：处理后可「写入 TF 卡」；切换间隔：改设置后「烧录间隔设置」。")

    def _on_gallery_resize(self, event: tk.Event) -> None:
        self.gallery_canvas.itemconfig(self.gallery_window, width=event.width)

    def _on_mousewheel(self, event: tk.Event) -> None:
        if self.gallery_canvas.winfo_containing(event.x_root, event.y_root) == self.gallery_canvas:
            self.gallery_canvas.yview_scroll(int(-event.delta / 120), "units")

    def log(self, message: str) -> None:
        def append() -> None:
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, message + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)

        if threading.current_thread() is threading.main_thread():
            append()
        else:
            self.root.after(0, append)

    def _update_status_bar(self) -> None:
        count = len(self.photo_paths)
        preset = PARTITION_PRESETS[self.config["partition"]]
        extras: list[str] = []
        if self.pending_tf_sync:
            extras.append("照片待写入 TF 卡")
        if self.pending_flash_after_delete:
            extras.append("间隔待烧录")
        extra = f" | {' / '.join(extras)}" if extras else ""
        interval = int(self.config.get("auto_interval_sec", 60))
        tf_path = self.config.get("tf_card_path", "").strip()
        tf_label = Path(tf_path).name if tf_path else "未设置"
        self.status_var.set(
            f"共 {count} 张"
            f" | TF: {tf_label}"
            f" | 切换 {format_interval_text(interval)}"
            f" | 串口 {self.config['port']}"
            f" | {preset['label']}"
            f"{extra}"
        )

    def _set_busy(self, busy: bool, flash_label: str | None = None) -> None:
        self.busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for btn in (
            self.btn_add,
            self.btn_delete,
            self.btn_clear,
            self.btn_process,
            self.btn_tf_sync,
            self.btn_flash,
        ):
            btn.configure(state=state)
        if busy and flash_label:
            if flash_label.startswith("烧录"):
                self.btn_flash.configure(state=tk.DISABLED, text=flash_label)
            else:
                self.btn_tf_sync.configure(state=tk.DISABLED, text=flash_label)
        else:
            self.btn_flash.configure(text="烧录间隔设置")
            self.btn_tf_sync.configure(text="写入 TF 卡")

    def refresh_gallery(self) -> None:
        for child in self.gallery_inner.winfo_children():
            child.destroy()

        self.thumbnail_refs.clear()
        self.photo_paths = list_photos(self.photos_dir)
        self.selected_indices.clear()
        self.last_clicked_index = None

        if not self.photo_paths:
            ttk.Label(
                self.gallery_inner,
                text="暂无照片\n点击「添加照片」导入图片",
                justify=tk.CENTER,
            ).grid(row=0, column=0, padx=20, pady=40)
            self._update_status_bar()
            return

        for index, path in enumerate(self.photo_paths):
            row = index // GRID_COLUMNS
            col = index % GRID_COLUMNS
            cell = ttk.Frame(self.gallery_inner, padding=4)
            cell.grid(row=row, column=col, padx=4, pady=4, sticky=tk.N)

            try:
                img = Image.open(path)
                img.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(img)
            except OSError:
                photo = None

            border = tk.Frame(cell, highlightthickness=2, highlightbackground="#dddddd")
            border.pack()
            label = tk.Label(border, image=photo, text=path.name if photo is None else "", compound=tk.TOP)
            if photo is not None:
                label.image = photo
                self.thumbnail_refs.append(photo)
            label.pack()

            name_label = ttk.Label(cell, text=path.name, width=16, anchor=tk.CENTER)
            name_label.pack()

            for widget in (border, label, name_label, cell):
                widget.bind("<Button-1>", lambda e, i=index: self._on_photo_click(i, e))
                widget.bind("<Control-Button-1>", lambda e, i=index: self._on_photo_click(i, e))
                widget.bind("<Shift-Button-1>", lambda e, i=index: self._on_photo_click(i, e))

        self._update_status_bar()

    def _on_photo_click(self, index: int, event: tk.Event) -> None:
        if self.busy:
            return

        state = event.state
        is_shift = bool(state & 0x0001)
        is_ctrl = bool(state & 0x0004) or bool(state & 0x20000)

        if is_shift and self.last_clicked_index is not None:
            start = min(self.last_clicked_index, index)
            end = max(self.last_clicked_index, index)
            self.selected_indices = set(range(start, end + 1))
        elif is_ctrl:
            if index in self.selected_indices:
                self.selected_indices.remove(index)
            else:
                self.selected_indices.add(index)
            self.last_clicked_index = index
        else:
            self.selected_indices = {index}
            self.last_clicked_index = index

        self._refresh_selection_highlight()

    def _refresh_selection_highlight(self) -> None:
        children = list(self.gallery_inner.winfo_children())
        if not self.photo_paths:
            return

        for index in range(len(self.photo_paths)):
            cell = children[index]
            border = cell.winfo_children()[0]
            color = "#3b82f6" if index in self.selected_indices else "#dddddd"
            border.configure(highlightbackground=color)

    def _get_screen_size(self) -> tuple[int, int]:
        return get_screen_size(self.config["model"], self.config["portrait"])

    def _copy_imports_to_photos_dir(self, file_paths: list[str]) -> list[Path]:
        copied: list[Path] = []

        for src_str in file_paths:
            src = Path(src_str)
            if src.suffix.lower() not in IMAGE_EXTS:
                self.log(f"跳过不支持的格式: {src.name}")
                continue
            dst = self.photos_dir / src.name
            if dst.exists():
                stem = dst.stem
                suffix = dst.suffix
                n = 1
                while True:
                    candidate = self.photos_dir / f"{stem}_{n}{suffix}"
                    if not candidate.exists():
                        dst = candidate
                        break
                    n += 1
            shutil.copy2(src, dst)
            copied.append(dst)
            self.log(f"已复制: {src.name} → {dst.name}")

        return copied

    def _process_all_in_photos_dir(self) -> int:
        screen_w, screen_h = self._get_screen_size()
        self.log(f"开始处理照片（{screen_w}×{screen_h}）…")
        count = batch_process_folder(self.photos_dir, self.photos_dir, screen_w, screen_h)
        if count == 0:
            self.log("未找到可处理的图片。")
        else:
            self.log(f"处理完成，共 {count} 张。")

        return count

    def on_add_photos(self) -> None:
        if self.busy:
            return

        file_paths = filedialog.askopenfilenames(
            title="选择照片",
            filetypes=[
                ("图片文件", " ".join(f"*{ext}" for ext in sorted(IMAGE_EXTS))),
                ("所有文件", "*.*"),
            ],
        )
        if not file_paths:
            return

        copied = self._copy_imports_to_photos_dir(list(file_paths))
        if not copied:
            messagebox.showwarning("未添加", "没有可导入的图片文件。")
            return

        count = self._process_all_in_photos_dir()
        self.pending_tf_sync = True
        self.refresh_gallery()
        if count > 0:
            self.log("照片已添加并处理。请点击「写入 TF 卡」同步到 TF 卡。")
            self._maybe_auto_sync_tf()
        self._update_status_bar()

    def on_reprocess(self) -> None:
        if self.busy:
            return

        count = self._process_all_in_photos_dir()
        self.pending_tf_sync = True
        self.refresh_gallery()
        if count > 0:
            messagebox.showinfo("完成", f"已重新处理 {count} 张照片。\n请写入 TF 卡后插回开发板。")
            self._maybe_auto_sync_tf()
        self._update_status_bar()

    def _delete_photo_files(self, paths: list[Path]) -> None:
        for path in paths:
            if path.exists():
                path.unlink()
                self.log(f"已删除: {path.name}")

    def on_delete_selected(self) -> None:
        if self.busy:
            return
        if not self.selected_indices:
            messagebox.showinfo("提示", "请先选择要删除的照片。")
            return

        selected_paths = [self.photo_paths[i] for i in sorted(self.selected_indices)]
        names = "\n".join(p.name for p in selected_paths)
        if not messagebox.askyesno("确认删除", f"确定删除以下 {len(selected_paths)} 张照片？\n\n{names}"):
            return

        self._delete_photo_files(selected_paths)
        self.pending_tf_sync = True
        self.refresh_gallery()
        self._maybe_auto_sync_tf()

    def on_clear_all(self) -> None:
        if self.busy:
            return
        if not self.photo_paths:
            messagebox.showinfo("提示", "当前没有照片。")
            return

        if not messagebox.askyesno("确认清空", "确定删除全部照片？开发板将显示「No photos」。"):
            return

        self._delete_photo_files(self.photo_paths)
        for path in self.photos_dir.iterdir():
            if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
                path.unlink()
                self.log(f"已删除: {path.name}")

        self.pending_tf_sync = True
        self.refresh_gallery()
        self.log("已清空全部照片。")
        self._maybe_auto_sync_tf()

    def _maybe_auto_sync_tf(self) -> None:
        if self.config.get("auto_sync_tf_after_change"):
            self.on_sync_tf(skip_confirm=True)
        else:
            self.log("本地照片已变更。请点击「写入 TF 卡」同步。")
            self._update_status_bar()

    def on_sync_tf(self, skip_confirm: bool = False) -> None:
        if self.busy:
            return

        tf_path = self.config.get("tf_card_path", "").strip()
        ok, message = validate_tf_card_path(tf_path)
        if not ok:
            messagebox.showerror("TF 卡不可用", message)
            return

        photos = list_photos(self.photos_dir)
        if not skip_confirm:
            target = get_tf_photos_dir(tf_path)
            summary = f"将 {len(photos)} 张照片写入：\n{target}"
            if not photos:
                summary = f"将清空 TF 卡目录：\n{target}"
            if not messagebox.askyesno("确认写入 TF 卡", f"{summary}\n\n确认继续？"):
                return

        def task() -> tuple[bool, str]:
            self.log(f">>> 写入 TF 卡：{tf_path}")
            return sync_photos_to_tf(tf_path, photos, self.log)

        self._run_in_background(task, busy_label="写入中…", on_success_clear_tf_pending=True)

    def _maybe_auto_flash(self) -> None:
        if self.config.get("auto_flash_after_delete"):
            self.on_flash(skip_confirm=True)
        else:
            self.log("切换间隔已变更。请点击「烧录间隔设置」同步到开发板。")
            self._update_status_bar()

    def _ensure_port_available(self, port: str) -> bool:
        blocker = get_port_blocker(port)
        if blocker:
            message = format_port_busy_message(port)
            self.log(f"串口被占用: {port} ← {blocker}")
            messagebox.showerror("串口被占用", message)
            return False

        if not Path(port).exists():
            message = format_port_busy_message(port)
            self.log(f"串口不存在: {port}")
            messagebox.showerror("串口不可用", message)
            return False

        return True

    def on_flash(self, skip_confirm: bool = False) -> None:
        if self.busy:
            return

        if not UPLOAD_SCRIPT.is_file():
            messagebox.showerror("错误", f"找不到烧录脚本:\n{UPLOAD_SCRIPT}")
            return

        port = self.config["port"]
        if not self._ensure_port_available(port):
            return

        if not skip_confirm and not messagebox.askyesno(
            "确认烧录",
            f"将切换间隔（data/config.json）烧录到开发板 Flash。\n"
            f"串口 {port}\n\n"
            "照片在 TF 卡上，无需烧录照片。\n\n确认继续？",
        ):
            return

        write_device_config(int(self.config.get("auto_interval_sec", 60)))
        self._run_in_background(
            self._flash_task,
            busy_label="烧录中…",
            on_success_clear_flash_pending=True,
        )

    def _flash_task(self) -> tuple[bool, str]:
        preset = PARTITION_PRESETS[self.config["partition"]]
        env = {
            **os.environ,
            "PORT": self.config["port"],
            "OFFSET": preset["offset"],
            "SIZE": preset["size"],
            "BAUD": str(self.config["baud"]),
        }

        self.root.after(0, lambda: self.log(">>> 开始烧录 LittleFS…"))
        self.root.after(0, lambda: self.log(f"串口: {env['PORT']}  偏移: {env['OFFSET']}  大小: {env['SIZE']}"))

        env["SKETCH_DIR"] = str(PROJECT_ROOT)
        bash = shutil.which("bash") or "/bin/bash"

        try:
            returncode, output = run_subprocess_with_live_log(
                [bash, str(UPLOAD_SCRIPT)],
                env=env,
                cwd=PROJECT_ROOT,
                log=self.log,
            )
        except OSError as exc:
            return False, str(exc)

        if returncode != 0:
            port = env["PORT"]
            if "port is busy" in output.lower() or "resource busy" in output.lower():
                return False, format_port_busy_message(port)
            if "doesn't exist" in output.lower() and "could not open" in output.lower():
                return False, format_port_busy_message(port)
            return False, "烧录失败，请查看日志。"

        return True, "间隔设置已烧录完成！"

    def _run_in_background(
        self,
        func,
        busy_label: str = "处理中…",
        *,
        on_success_clear_tf_pending: bool = False,
        on_success_clear_flash_pending: bool = False,
    ) -> None:
        def worker() -> None:
            try:
                ok, msg = func()
            except Exception as exc:
                ok, msg = False, str(exc)

            def finish() -> None:
                self._set_busy(False)
                if ok:
                    if on_success_clear_tf_pending:
                        self.pending_tf_sync = False
                    if on_success_clear_flash_pending:
                        self.pending_flash_after_delete = False
                    self.log(msg)
                    messagebox.showinfo("完成", msg)
                else:
                    self.log(f"错误: {msg}")
                    messagebox.showerror("失败", msg)
                self._update_status_bar()

            self.root.after(0, finish)

        self._set_busy(True, flash_label=busy_label)
        threading.Thread(target=worker, daemon=True).start()

    def open_settings(self) -> None:
        if self.busy:
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("设置")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)

        row = 0
        ttk.Label(frame, text="物料码").grid(row=row, column=0, sticky=tk.W, pady=4)
        model_var = tk.StringVar(value=str(self.config["model"]))
        model_combo = ttk.Combobox(
            frame,
            textvariable=model_var,
            values=["62520093", "62520094", "62520095", "62520096", "62520097", "62520098"],
            state="readonly",
            width=18,
        )
        model_combo.grid(row=row, column=1, sticky=tk.W, pady=4)
        row += 1

        portrait_var = tk.BooleanVar(value=self.config["portrait"])
        ttk.Checkbutton(frame, text="竖屏（宽高对调）", variable=portrait_var).grid(
            row=row, column=0, columnspan=2, sticky=tk.W, pady=4
        )
        row += 1

        ttk.Label(frame, text="串口").grid(row=row, column=0, sticky=tk.W, pady=4)
        port_row = ttk.Frame(frame)
        port_row.grid(row=row, column=1, sticky=tk.W, pady=4)
        ports = list_serial_ports()
        port_var = tk.StringVar(value=self.config["port"])
        port_combo = ttk.Combobox(port_row, textvariable=port_var, values=ports or [self.config["port"]], width=24)
        port_combo.pack(side=tk.LEFT)

        def refresh_ports() -> None:
            found = list_serial_ports()
            port_combo.configure(values=found or [port_var.get()])
            if found and port_var.get() not in found:
                port_var.set(found[0])

        def show_port_status() -> None:
            port = port_var.get().strip()
            blocker = get_port_blocker(port)
            if blocker:
                messagebox.showwarning("串口被占用", format_port_busy_message(port), parent=dialog)
            elif not Path(port).exists():
                messagebox.showwarning("串口不可用", format_port_busy_message(port), parent=dialog)
            else:
                messagebox.showinfo("串口可用", f"{port} 当前未被占用，可以烧录。", parent=dialog)

        ttk.Button(port_row, text="刷新", command=refresh_ports, width=6).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(port_row, text="检测", command=show_port_status, width=6).pack(side=tk.LEFT, padx=(4, 0))
        row += 1

        ttk.Label(frame, text="分区方案").grid(row=row, column=0, sticky=tk.W, pady=4)
        partition_var = tk.StringVar(value=self.config["partition"])
        partition_combo = ttk.Combobox(
            frame,
            textvariable=partition_var,
            values=list(PARTITION_PRESETS.keys()),
            state="readonly",
            width=18,
        )
        partition_combo.grid(row=row, column=1, sticky=tk.W, pady=4)
        row += 1

        ttk.Label(frame, text="波特率").grid(row=row, column=0, sticky=tk.W, pady=4)
        baud_var = tk.StringVar(value=str(self.config["baud"]))
        baud_combo = ttk.Combobox(frame, textvariable=baud_var, values=["115200", "460800", "921600"], width=18)
        baud_combo.grid(row=row, column=1, sticky=tk.W, pady=4)
        row += 1

        ttk.Label(frame, text="TF 卡路径").grid(row=row, column=0, sticky=tk.W, pady=4)
        tf_row = ttk.Frame(frame)
        tf_row.grid(row=row, column=1, sticky=tk.W, pady=4)
        volumes = list_mounted_volumes()
        tf_var = tk.StringVar(value=self.config.get("tf_card_path", ""))
        tf_combo = ttk.Combobox(
            tf_row,
            textvariable=tf_var,
            values=volumes or ([tf_var.get()] if tf_var.get() else []),
            width=28,
        )
        tf_combo.pack(side=tk.LEFT)

        def browse_tf() -> None:
            selected = filedialog.askdirectory(
                title="选择 TF 卡根目录",
                initialdir=tf_var.get() or "/Volumes",
                parent=dialog,
            )
            if selected:
                tf_var.set(selected)

        def refresh_volumes() -> None:
            found = list_mounted_volumes()
            tf_combo.configure(values=found or ([tf_var.get()] if tf_var.get() else []))

        ttk.Button(tf_row, text="浏览", command=browse_tf, width=6).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(tf_row, text="刷新", command=refresh_volumes, width=6).pack(side=tk.LEFT, padx=(4, 0))
        row += 1

        ttk.Label(frame, text="自动切换间隔").grid(row=row, column=0, sticky=tk.W, pady=4)
        interval_row = ttk.Frame(frame)
        interval_row.grid(row=row, column=1, sticky=tk.W, pady=4)
        interval_var = tk.StringVar(value=str(self.config.get("auto_interval_sec", 60)))
        interval_combo = ttk.Combobox(
            interval_row,
            textvariable=interval_var,
            values=INTERVAL_PRESETS,
            width=10,
        )
        interval_combo.pack(side=tk.LEFT)
        ttk.Label(interval_row, text="秒（0 = 仅手动）").pack(side=tk.LEFT, padx=(6, 0))
        row += 1

        auto_tf_var = tk.BooleanVar(value=self.config.get("auto_sync_tf_after_change", False))
        ttk.Checkbutton(frame, text="照片变更后自动写入 TF 卡", variable=auto_tf_var).grid(
            row=row, column=0, columnspan=2, sticky=tk.W, pady=4
        )
        row += 1

        auto_flash_var = tk.BooleanVar(value=self.config.get("auto_flash_after_delete", False))
        ttk.Checkbutton(frame, text="间隔变更后自动烧录", variable=auto_flash_var).grid(
            row=row, column=0, columnspan=2, sticky=tk.W, pady=4
        )
        row += 1

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=row, column=0, columnspan=2, pady=(12, 0), sticky=tk.E)

        def on_save() -> None:
            try:
                model = int(model_var.get())
            except ValueError:
                messagebox.showerror("错误", "物料码无效。", parent=dialog)
                return

            partition = partition_var.get()
            if partition not in PARTITION_PRESETS:
                messagebox.showerror("错误", "分区方案无效。", parent=dialog)
                return

            try:
                auto_interval_sec = int(interval_var.get().strip())
            except ValueError:
                messagebox.showerror("错误", "自动切换间隔必须是整数。", parent=dialog)
                return

            if auto_interval_sec < 0 or auto_interval_sec > MAX_AUTO_INTERVAL_SEC:
                messagebox.showerror(
                    "错误",
                    f"自动切换间隔须在 0～{MAX_AUTO_INTERVAL_SEC} 秒之间。",
                    parent=dialog,
                )
                return

            tf_card_path = tf_var.get().strip()
            if tf_card_path:
                tf_ok, tf_msg = validate_tf_card_path(tf_card_path)
                if not tf_ok:
                    messagebox.showerror("TF 卡路径无效", tf_msg, parent=dialog)
                    return

            self.config = {
                "model": model,
                "portrait": portrait_var.get(),
                "port": port_var.get().strip(),
                "partition": partition,
                "baud": baud_var.get().strip(),
                "auto_flash_after_delete": auto_flash_var.get(),
                "auto_sync_tf_after_change": auto_tf_var.get(),
                "auto_interval_sec": auto_interval_sec,
                "tf_card_path": tf_card_path,
            }
            save_config(self.config)
            device_config_path = write_device_config(auto_interval_sec)
            self.pending_flash_after_delete = True
            self._update_status_bar()
            self.log(
                f"设置已保存。切换间隔 {format_interval_text(auto_interval_sec)}，"
                f"已写入 {device_config_path.name}。"
            )
            self.log("请点击「烧录间隔设置」同步到开发板。")
            if self.config.get("auto_flash_after_delete"):
                dialog.destroy()
                self._maybe_auto_flash()
                return
            dialog.destroy()

        ttk.Button(btn_row, text="取消", command=dialog.destroy).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btn_row, text="保存", command=on_save).pack(side=tk.RIGHT)

        dialog.update_idletasks()
        dialog.geometry(f"+{self.root.winfo_rootx() + 80}+{self.root.winfo_rooty() + 60}")


def main() -> None:
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "aqua" in style.theme_names():
            style.theme_use("aqua")
    except tk.TclError:
        pass

    PhotoManagerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
