#!/usr/bin/env python3
"""
将照片缩放为屏幕尺寸 JPG，输出到 data/photos/。

用法:
  python3 tools/prepare_photos.py data/photos
  python3 tools/prepare_photos.py data/photos --model 62520097
  python3 tools/prepare_photos.py 照片1.jpg --model 62520093
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:
    print("请先安装 Pillow: python3 -m pip install Pillow")
    sys.exit(1)

# 物料码 → 横屏输出尺寸（与 tft_setup.h 中 BOARD_MODEL 对应）
MODEL_SIZES = {
    62520093: (320, 240),   # 2.8" ILI9341V
    62520094: (320, 240),
    62520095: (320, 240),   # 3.2" ST7789P3
    62520096: (320, 240),
    62520097: (480, 320),   # 3.5" ST7796U
    62520098: (480, 320),
}

def get_output_dir() -> Path:
    try:
        from app_paths import get_photos_dir

        return get_photos_dir()
    except ImportError:
        return Path(__file__).resolve().parent.parent / "data" / "photos"


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = get_output_dir()
QUALITY = 85
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".heif", ".tif", ".tiff"}
PROCESSED_PATTERN = "photo_*.jpg"


def get_screen_size(model: int, portrait: bool = False) -> tuple[int, int]:
    """返回指定物料码的屏幕输出尺寸（宽, 高）。"""
    screen_w, screen_h = MODEL_SIZES[model]
    if portrait:
        screen_w, screen_h = screen_h, screen_w
    return screen_w, screen_h


def list_photos(photos_dir: Path | None = None) -> list[Path]:
    """列出已处理的相册 JPG，按文件名排序。"""
    directory = photos_dir or OUTPUT_DIR
    if not directory.is_dir():
        return []
    files = sorted(directory.glob(PROCESSED_PATTERN), key=lambda p: p.name.lower())
    return files


def load_image(src: Path) -> Image.Image:
    """打开图片并应用 EXIF 方向，避免手机照片上下颠倒。"""
    with Image.open(src) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def fit_and_crop(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """等比缩放并居中裁剪，填满屏幕。"""
    src_w, src_h = img.size
    scale = max(target_w / src_w, target_h / src_h)
    new_w = int(src_w * scale)
    new_h = int(src_h * scale)
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return resized.crop((left, top, left + target_w, top + target_h))


def collect_images(path: Path) -> list[Path]:
    if path.is_file():
        return [path] if path.suffix.lower() in IMAGE_EXTS else []

    if not path.is_dir():
        return []

    files = [p for p in path.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    return sorted(files, key=lambda p: p.name.lower())


def process_images(sources: list[Path], output_dir: Path, screen_w: int, screen_h: int) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    count = 0

    for i, src in enumerate(sources, start=1):
        try:
            img = load_image(src)
        except Exception as exc:
            print(f"跳过（无法打开）: {src.name}  ({exc})")
            continue

        out = fit_and_crop(img, screen_w, screen_h)
        dst = output_dir / f"photo_{i:03d}.jpg"
        out.save(dst, "JPEG", quality=QUALITY, optimize=True)
        print(f"已生成: {dst.name}  ←  {src.name}")
        count += 1

    return count


def batch_process_folder(input_dir: Path, output_dir: Path, screen_w: int, screen_h: int) -> int:
    sources = collect_images(input_dir)
    if not sources:
        print(f"未找到图片: {input_dir}")
        print(f"支持格式: {', '.join(sorted(IMAGE_EXTS))}")
        return 0

    input_resolved = input_dir.resolve()
    output_resolved = output_dir.resolve()

    # 输入输出同一目录时，先写到临时目录再替换，避免覆盖原文件
    if input_resolved == output_resolved:
        with tempfile.TemporaryDirectory(prefix="esp32_photos_") as tmp:
            tmp_dir = Path(tmp)
            count = process_images(sources, tmp_dir, screen_w, screen_h)
            if count == 0:
                return 0

            for old in output_resolved.iterdir():
                if old.is_file() and old.suffix.lower() in IMAGE_EXTS:
                    old.unlink()

            for f in sorted(tmp_dir.glob("*.jpg")):
                shutil.move(str(f), output_resolved / f.name)
        return count

    return process_images(sources, output_dir, screen_w, screen_h)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="批量缩放照片为 ESP32 屏幕尺寸")
    parser.add_argument(
        "paths",
        nargs="+",
        help="图片文件或文件夹路径，例如 data/photos",
    )
    parser.add_argument(
        "--model",
        type=int,
        default=62520093,
        choices=sorted(MODEL_SIZES.keys()),
        help="物料码，须与 tft_setup.h 中 BOARD_MODEL 一致（默认 62520093）",
    )
    parser.add_argument(
        "--portrait",
        action="store_true",
        help="竖屏（宽高对调）",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    screen_w, screen_h = get_screen_size(args.model, args.portrait)

    print(f"物料码: {args.model}  输出: {screen_w}×{screen_h}（{'竖屏' if args.portrait else '横屏'}）")

    paths = [Path(p).expanduser() for p in args.paths]

    # 单个目录参数 → 批量处理该文件夹
    if len(paths) == 1 and paths[0].is_dir():
        count = batch_process_folder(paths[0], OUTPUT_DIR, screen_w, screen_h)
    else:
        sources = []
        for path in paths:
            sources.extend(collect_images(path))
        sources = sorted(set(sources), key=lambda p: str(p).lower())
        count = process_images(sources, OUTPUT_DIR, screen_w, screen_h)

    if count == 0:
        sys.exit(1)

    print(f"\n完成，共处理 {count} 张。请将 {OUTPUT_DIR.parent} 目录通过 LittleFS 上传到 ESP32。")


if __name__ == "__main__":
    main()
