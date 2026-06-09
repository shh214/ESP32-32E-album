# ESP32 电子相册

面向 **ESP32-WROOM-32E** + **E32R28T** 开发板（TN TFT 2.8" ILI9341V，240×320，4-Line SPI）。按 **BOOT** 键切换下一张；自动切换间隔可在照片管理程序「设置」中配置（默认 60 秒）。

## 目录结构

```
sketch_jun4a/
├── sketch_jun4a.ino      # 主程序（照片在板载 Flash）
├── sketch_jun4a_sd/      # TF 卡版固件（照片在板载 TF 卡槽）
│   ├── sketch_jun4a_sd.ino
│   └── tft_setup.h
├── tft_setup.h           # 屏幕配置
├── data/
│   ├── photos/           # 照片工作目录
│   └── config.json       # 切换间隔（烧录到 Flash）
└── tools/
    ├── photo_manager.py   # 照片管理图形界面（推荐）
    ├── build_app.sh       # 打包为 .app / .exe
    ├── prepare_photos.py  # 照片缩放处理
    └── upload_littlefs.sh # 上传到开发板
```

---

## 照片管理

照片存放在 `data/photos/`，经处理后上传至 ESP32。**只改照片时无需重新上传固件**，只需处理图片并烧录 LittleFS。

### 前置准备（首次使用）

```bash
cd "/Users/shh/Downloads/库/sketch_jun4a"
python3 -m pip install Pillow   # 若未安装
```

### 图形界面（推荐）

用桌面程序完成选图、处理、烧录，无需记命令。

**启动：**

```bash
cd "/Users/shh/Downloads/库/sketch_jun4a"
python3 tools/photo_manager.py
```

**按钮与命令行对照：**

| 界面按钮 | 等价操作 |
|----------|----------|
| 添加照片 | 复制到 `data/photos/` → `prepare_photos.py data/photos` |
| 删除选中 | 删除所选 `photo_*.jpg` |
| 清空全部 | `rm data/photos/photo_*.jpg` 等 |
| 重新处理 | `prepare_photos.py data/photos --model 62520093` |
| **写入 TF 卡** | 将处理后照片复制到 TF 卡 `photos/` 目录 |
| **烧录间隔设置** | `./tools/upload_littlefs.sh`（仅同步 `config.json`） |

**设置项：** 物料码、竖屏、**TF 卡路径**、串口、分区方案、**自动切换间隔**、照片/间隔变更后是否自动同步。

| 配置 | 保存位置 | 说明 |
|------|----------|------|
| 界面设置 | `tools/.photo_manager.json` | 物料码、TF 卡路径、串口等 |
| 照片 | TF 卡 `/photos/` | 读卡器插入电脑后点「写入 TF 卡」 |
| 切换间隔 | `data/config.json` | 点「烧录间隔设置」写入开发板 Flash |

**TF 卡版流程：** 添加/处理照片 → **写入 TF 卡** → 插回开发板 RST；改间隔 → **烧录间隔设置**。

> 烧录前请关闭串口监视器。

**打包为独立应用（无需安装 Python）：**

依赖（`build_app.sh` 会自动安装，也可手动）：

```bash
python3 -m pip install -r tools/requirements.txt
```

构建：

```bash
cd "/Users/shh/Downloads/库/sketch_jun4a"
./tools/build_app.sh
```

| 平台 | 产物路径 |
|------|----------|
| macOS | `dist/ESP32电子相册.app` |
| Windows（在 Windows 上打包） | `dist/ESP32PhotoAlbum.exe` |

配置文件：`tools/ESP32PhotoAlbum.spec`（PyInstaller）。`build/`、`dist/` 为构建产物，已列入 `.gitignore`。

打包后，照片保存在 **应用旁边的** `data/photos/`，配置为 `photo_manager_config.json`。烧录功能仍需本机已安装 Arduino ESP32 开发板支持（macOS 版完整可用；Windows 版暂不支持烧录）。

---

### 增加新照片

在保留原有照片的基础上追加新图。

**步骤：**

1. 将新照片复制到 `data/photos/`（jpg、png、heic 等均可）
2. 批量处理（会按文件名排序，重新编号为 `photo_001.jpg` …）：

   ```bash
   cd "/Users/shh/Downloads/库/sketch_jun4a"
   python3 tools/prepare_photos.py data/photos --model 62520093
   ```

3. 关闭串口监视器，上传到开发板：

   ```bash
   ./tools/upload_littlefs.sh
   ```

4. 按 **RST** 复位

**从其他文件夹导入（不修改原文件夹里的图片）：**

```bash
python3 tools/prepare_photos.py ~/Pictures/新照片1.jpg ~/Pictures/新照片2.png --model 62520093
```

新图会追加生成到 `data/photos/`，再执行 `./tools/upload_littlefs.sh` 即可。

---

### 全部删除照片

清空开发板上的相册，屏幕将显示「No photos」。

**步骤：**

1. 删除本地照片文件：

   ```bash
   cd "/Users/shh/Downloads/库/sketch_jun4a"
   rm -f data/photos/photo_*.jpg data/photos/*.jpeg data/photos/*.png
   ```

2. 上传空的 `data` 目录：

   ```bash
   ./tools/upload_littlefs.sh
   ```

3. 按 **RST** 复位

> `data/photos/` 文件夹本身可保留，只要里面没有 jpg 即可。

---

### 替换全部照片

用一套全新照片替换当前相册。

**步骤：**

1. 清空旧照片：

   ```bash
   cd "/Users/shh/Downloads/库/sketch_jun4a"
   rm -f data/photos/photo_*.jpg data/photos/*.jpeg data/photos/*.png
   ```

2. 将新照片全部复制到 `data/photos/`

3. 批量处理：

   ```bash
   python3 tools/prepare_photos.py data/photos --model 62520093
   ```

4. 上传到开发板：

   ```bash
   ./tools/upload_littlefs.sh
   ```

5. 按 **RST** 复位

**或一步从其他目录导入并替换：**

```bash
cd "/Users/shh/Downloads/库/sketch_jun4a"
rm -f data/photos/photo_*.jpg
python3 tools/prepare_photos.py ~/Pictures/整套新照片/*.jpg --model 62520093
./tools/upload_littlefs.sh
```

---

### 照片操作速查

| 操作 | 改固件？ | 命令概要 |
|------|----------|----------|
| 增加新照片 | 否 | 图形界面「添加照片」或：放入 `data/photos/` → `prepare_photos.py` → `upload_littlefs.sh` |
| 全部删除 | 否 | 图形界面「清空全部」或：删除 `data/photos/*.jpg` → `upload_littlefs.sh` |
| 替换全部 | 否 | 清空 → 放入新图 → `prepare_photos.py` → `upload_littlefs.sh` |

### 照片相关说明

| 项目 | 说明 |
|------|------|
| 输出尺寸 | 320×240 横屏（`--model 62520093`） |
| 播放顺序 | 按 `photo_001`、`photo_002` … 文件名排序循环 |
| 切换方式 | 按 BOOT 下一张；间隔见 `data/config.json` 中 `auto_interval_sec`（默认 60 秒，0 = 关闭自动切换） |
| 存储容量 | 默认分区约 1.5MB，建议几十张以内；照片多可选 **No OTA (2MB APP/2MB SPIFFS)** 分区 |
| 处理脚本行为 | 等比缩放 + 居中裁剪填满屏幕；处理 `data/photos/` 时会覆盖原图 |

---

## 上传 LittleFS 到开发板

关闭串口监视器后执行：

```bash
cd "/Users/shh/Downloads/库/sketch_jun4a"
./tools/upload_littlefs.sh
```

串口不是默认设备时：

```bash
PORT=/dev/cu.usbserial-130 ./tools/upload_littlefs.sh
```

分区选 **No OTA (2MB APP/2MB SPIFFS)** 时：

```bash
OFFSET=0x210000 SIZE=0x1E0000 ./tools/upload_littlefs.sh
```

**其他方式（可选）：** 安装 [arduino-esp32fs-plugin](https://github.com/lorol/arduino-esp32fs-plugin/releases) 后，Arduino IDE 菜单 **工具 → ESP32 Sketch Data Upload**。

---

## TF 卡版固件（`sketch_jun4a_sd`）

使用 **板载 micro TF 卡槽** 存照片，切换间隔仍通过 LittleFS 烧录 `config.json`。适合照片数量较多、不想占用 Flash 空间的场景。

> TF 卡即 microSD 卡，与 SD 卡协议相同；固件使用 Arduino `SD` 库驱动。

### 硬件与存储分工

| 项目 | 说明 |
|------|------|
| 固件 | 打开 `sketch_jun4a_sd/`，上传 `sketch_jun4a_sd.ino` |
| TF 卡 | FAT32，根目录建 `photos/`，放入 `photo_001.jpg` … |
| 切换间隔 | 照片管理程序「烧录间隔设置」→ 写入开发板 Flash 的 `config.json` |
| TF 引脚 | CS=5, SCK=18, MOSI=23, MISO=19（E32R28T 板载，VSPI） |
| Flash | 仅存 `config.json`（`auto_interval_sec`），**不存照片** |

照片用读卡器拷入 TF 卡的 `photos/` 目录；**不必**把照片烧进 Flash。屏幕库与 `tft_setup.h` 配置同 Flash 版。

### 首次使用流程

1. **准备 TF 卡**：格式化为 FAT32，在根目录创建 `photos/` 文件夹。
2. **处理并写入照片**：在照片管理程序中添加/处理照片后，点「**写入 TF 卡**」（或手动将 `data/photos/photo_*.jpg` 复制到 TF 卡 `photos/`）。
3. **烧录固件**：Arduino IDE 打开 `sketch_jun4a_sd/`，选择 **ESP32 Dev Module**，上传固件。
4. **烧录切换间隔**（可选）：照片管理程序 →「烧录间隔设置」，将 `data/config.json` 写入 Flash。
5. **插卡上电**：插入 TF 卡，按 **RST** 复位；上电后会短暂显示红/绿/蓝测试色，随后开始轮播。

### 日常使用

| 操作 | 方法 |
|------|------|
| 下一张 | **短按 BOOT**（GPIO 0） |
| 自动切换 | 按 `config.json` 中 `auto_interval_sec` 间隔轮播（默认 60 秒；`0` = 仅手动切换） |
| 查看电量 | **按住 BOOT** 时，板载 RGB 灯显示电量（绿=满、黄=中；低电量时红灯闪烁，无需按键） |
| 更换照片 | 读卡器更新 TF 卡 `photos/` 后插回，按 **RST** |
| 修改间隔 | 照片管理程序「烧录间隔设置」，再按 **RST** |

播放顺序按文件名排序（`photo_001`、`photo_002` …）循环。TF 卡版与 Flash 版共用 `prepare_photos.py` 输出规格（320×240 横屏 JPG）。

### 休眠与低功耗

TF 版支持**整机休眠**：关背光、关闭 TF 卡与外设后进入 ESP32 **Deep Sleep**，显著降低待机功耗。

| 操作 | 方法 |
|------|------|
| 进入休眠 | 正常运行时 **长按 BOOT 3 秒** → 屏幕变黑、背光关闭，随后 MCU 进入 Deep Sleep |
| 唤醒 | **按下 BOOT**（短按即可唤醒芯片）→ 屏幕仍保持黑屏；再 **长按 BOOT 3 秒** 恢复背光并显示当前照片 |
| 休眠中切换照片 | 不支持；须先按上述步骤完全唤醒 |

说明：

- 进入休眠前固件会等待 BOOT 松开，避免按键仍按下时立刻被唤醒。
- 唤醒后芯片会复位并重新初始化屏幕、TF 卡与 LittleFS，**当前照片序号会保留**（保存在 RTC 内存）。
- 休眠期间不自动切换照片、不刷新电量 LED（低功耗状态）。
- 从 Deep Sleep 唤醒时会跳过红/绿/蓝开机动画，直接保持黑屏直至长按恢复显示。

### 照片要求

**TF 卡照片须先用 `prepare_photos.py` 或照片管理程序处理**（320×240 标准 JPG）。勿直接拷贝手机原图；macOS 拷贝时可能产生 `._` 隐藏文件，可忽略或删除。

### 常见状态提示

| 屏幕显示 | 含义 |
|----------|------|
| `TF failed` / `Insert FAT32 TF` | TF 卡未识别或格式不对 |
| `No photos` / `TF /photos/` | 卡已挂载但 `photos/` 无有效 JPG |
| `LittleFS failed` | Flash 分区异常（间隔配置无法读取，自动切换用默认值） |
| `Decode error` | 该 JPG 损坏或尺寸/格式不符 |

---

## 首次烧录（固件 + 照片）

1. 安装库：**TFT_eSPI**、**TJpg_Decoder**（Bodmer）
2. 配置 TFT_eSPI 库 `User_Setup.h`（ILI9341_2、HSPI 引脚，见下方硬件说明）
3. Arduino IDE 选择 **ESP32 Dev Module**，上传 `sketch_jun4a.ino`
4. 按「照片管理」流程处理并上传 `data` 目录
5. 按 **RST** 复位

### Arduino IDE 推荐设置

| 菜单项 | 推荐值 |
|--------|--------|
| 开发板 | ESP32 Dev Module |
| Upload Speed | 115200（失败时）或 921600 |
| Flash Size | 4MB (32Mb) |
| Partition Scheme | Default 4MB with spiffs，或 No OTA（照片多） |

---

## 所需库

| 搜索词 | 库名 | 作者 |
|--------|------|------|
| `TFT_eSPI` | TFT_eSPI | Bodmer |
| `TJpg` | TJpg_Decoder | Bodmer |

搜不到时从 GitHub 下载 ZIP，**项目 → 添加库 → 添加 .ZIP 库** 安装。

ESP32 板卡包地址：`https://espressif.github.io/arduino-esp32/package_esp32_index.json`

---

## 硬件与屏幕配置

- 屏幕：TN TFT 2.8" ILI9341V，240×320，4-Line SPI
- 物料码：62520093
- SPI 引脚：MOSI=13, MISO=12, SCLK=14, CS=15, DC=2, BL=21
- 须启用 **USE_HSPI_PORT**（在 TFT_eSPI 库 `User_Setup.h` 中配置）

---

## 常见问题

### 显示「No photos」/「未找到照片」

确认 `data/photos/` 有 jpg，并已执行 `./tools/upload_littlefs.sh`。

### 上传 LittleFS 失败 `port busy`

关闭串口监视器，再执行上传脚本。

### 屏幕白屏

检查 TFT_eSPI 库 `User_Setup.h`：ILI9341_2_DRIVER、HSPI 引脚、USE_HSPI_PORT。

### 照片颜色异常（负片）

确认代码中未调用 `tft.invertDisplay(true)`。

### 横竖屏

修改 `initDisplay()` 中 `tft.setRotation(1)`；竖屏时照片处理加 `--portrait`。
