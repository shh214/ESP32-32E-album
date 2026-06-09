#!/bin/bash
# 将照片管理程序打包为独立应用
#
# macOS  → dist/ESP32电子相册.app
# Windows（在 Windows 上运行本脚本）→ dist/ESP32PhotoAlbum.exe
#
# 用法:
#   ./tools/build_app.sh

set -e

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

echo ">>> 安装打包依赖…"
python3 -m pip install --upgrade pyinstaller pillow

echo ">>> 开始打包…"
python3 -m PyInstaller tools/ESP32PhotoAlbum.spec --noconfirm --clean

echo ""
if [[ "$(uname -s)" == "Darwin" ]]; then
  APP="dist/ESP32电子相册.app"
  echo "完成！应用位置: $PROJECT_DIR/$APP"
  echo ""
  echo "使用说明:"
  echo "  1. 将 $APP 拖到「应用程序」或任意文件夹"
  echo "  2. 首次打开若被拦截：系统设置 → 隐私与安全性 → 仍要打开"
  echo "  3. 照片与配置保存在 .app 同级目录:"
  echo "       data/photos/          — 相册图片"
  echo "       photo_manager_config.json — 设置"
  echo "  4. 烧录仍需本机已安装 Arduino ESP32 开发板支持"
else
  echo "完成！应用位置: $PROJECT_DIR/dist/ESP32PhotoAlbum.exe"
  echo ""
  echo "注意: Windows 版暂不支持「烧录到开发板」（需 bash 脚本）。"
  echo "      照片添加/删除/处理功能可正常使用。"
fi
