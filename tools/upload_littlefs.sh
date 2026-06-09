#!/bin/bash
# 无需 Arduino 插件，将 data/ 目录烧录到 ESP32 LittleFS 分区
#
# 用法:
#   ./tools/upload_littlefs.sh
#   PORT=/dev/cu.usbserial-130 ./tools/upload_littlefs.sh
#
# 分区偏移（须与 Arduino IDE → Partition Scheme 一致）:
#   Default 4MB with spiffs  → OFFSET=0x290000 SIZE=0x160000（默认）
#   No OTA (2MB APP/2MB SPIFFS) → OFFSET=0x210000 SIZE=0x1E0000

set -e

SKETCH_DIR="${SKETCH_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
DATA_DIR="$SKETCH_DIR/data"
IMAGE="/tmp/esp32_littlefs_$$.bin"

if [[ -z "${PORT:-}" ]]; then
  for candidate in /dev/cu.usbserial* /dev/cu.usbmodem* /dev/cu.SLAB* /dev/cu.wchusbserial*; do
    if [[ -e "$candidate" ]]; then
      PORT="$candidate"
      break
    fi
  done
fi
PORT="${PORT:-/dev/cu.usbserial-130}"
BAUD="${BAUD:-115200}"
OFFSET="${OFFSET:-0x290000}"
SIZE="${SIZE:-0x160000}"

MKLITTLEFS="$HOME/Library/Arduino15/packages/esp32/tools/mklittlefs/4.0.2-db0513a/mklittlefs"
ESPTOOL="$HOME/Library/Arduino15/packages/esp32/tools/esptool_py/5.2.0/esptool"

if [[ ! -d "$DATA_DIR" ]]; then
  echo "错误: 找不到 $DATA_DIR"
  exit 1
fi

if [[ ! -f "$MKLITTLEFS" ]]; then
  echo "错误: 找不到 mklittlefs，请确认已安装 ESP32 开发板支持"
  exit 1
fi

if [[ ! -e "$PORT" ]]; then
  echo "错误: 串口 $PORT 不存在"
  echo "可用串口:"
  ls /dev/cu.usb* 2>/dev/null || echo "  （无）"
  exit 1
fi

echo "数据目录: $DATA_DIR"
echo "串口:     $PORT"
echo "偏移:     $OFFSET  大小: $SIZE"
echo ""

FILE_COUNT=$(find "$DATA_DIR" -type f ! -name '.DS_Store' 2>/dev/null | wc -l | tr -d ' ')
echo ">>> [1/3] 统计文件... 共 ${FILE_COUNT} 个"
echo ""

echo ">>> [2/3] 打包 LittleFS 镜像..."
"$MKLITTLEFS" -c "$DATA_DIR" -s "$SIZE" -p 256 -b 4096 "$IMAGE"
IMAGE_SIZE=$(ls -lh "$IMAGE" | awk '{print $5}')
echo ">>> 打包完成，镜像大小: ${IMAGE_SIZE}"
echo ""

echo ">>> [3/3] 烧录到 ESP32（请稍候，下方显示进度）..."
"$ESPTOOL" --chip esp32 --port "$PORT" --baud "$BAUD" write_flash "$OFFSET" "$IMAGE"

rm -f "$IMAGE"
echo ""
echo "完成！"
