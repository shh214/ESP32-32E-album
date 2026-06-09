/*
 * ESP32 电子相册（TF 卡版）
 *
 * 屏幕：TN TFT 2.8" ILI9341V，4-Line SPI，240×320（HSPI，见 tft_setup.h）
 * 照片：板载 TF 卡槽，FAT32，目录 /photos/photo_001.jpg …
 * 配置：板载 Flash LittleFS，/config.json（切换间隔，由照片管理程序烧录）
 *
 * E32R28T 板载 TF 卡引脚（VSPI，与屏幕 HSPI 独立）：
 *   CS=5, SCK=18, MOSI=23, MISO=19
 *
 * E32R28T 板载 RGB 电量指示（共阳极，低电平亮）：
 *   R=22, G=16, B=17；电池电压 ADC=34（2:1 分压）
 * 低电量：红闪（插拔均显示）；中高电量：按住 BOOT 时绿/黄常亮
 *
 * BOOT：短按切换下一张；长按 3 秒整机休眠（关屏 + deep sleep），再长按 3 秒恢复
 */

#include <TFT_eSPI.h>
#include <TJpg_Decoder.h>
#include <LittleFS.h>
#include <SD.h>
#include <SPI.h>
#include <vector>
#include "esp_sleep.h"

// E32R28T 板载 TF 卡（VSPI）
static const int SD_CS   = 5;
static const int SD_SCK  = 18;
static const int SD_MOSI = 23;
static const int SD_MISO = 19;
static const uint32_t SD_SPI_FREQ = 10000000UL;

static const uint8_t NEXT_BTN_PIN = 0;
static const unsigned long BOOT_LONG_PRESS_MS = 3000UL;
static const unsigned long DEFAULT_AUTO_INTERVAL_MS = 60000UL;
static const char *PHOTOS_DIR = "/photos";
static const char *CONFIG_PATH = "/config.json";

// E32R28T 板载 RGB（共阳极）与电池 ADC
static const uint8_t LED_R_PIN = 22;
static const uint8_t LED_G_PIN = 16;
static const uint8_t LED_B_PIN = 17;
static const uint8_t BAT_ADC_PIN = 34;
static const float BATT_DIVIDER = 2.0f;
static const int BATT_ADC_SAMPLES = 16;
static const unsigned long BATT_UPDATE_MS = 15000UL;
static const unsigned long BATT_BLINK_MS = 500UL;
static const float BATT_FULL_ON = 4.10f;
static const float BATT_FULL_OFF = 4.05f;
static const float BATT_LOW_ON = 3.50f;
static const float BATT_LOW_OFF = 3.55f;
static const uint32_t SLEEP_MAGIC = 0xE32A5D00UL;

RTC_DATA_ATTR static uint32_t sleepMagic = 0;
RTC_DATA_ATTR static size_t rtcCurrentIndex = 0;

enum BatteryLevel { BATT_FULL, BATT_MED, BATT_LOW };

static BatteryLevel batteryLevel = BATT_MED;
static unsigned long batteryCheckedAt = 0;
static unsigned long ledBlinkAt = 0;
static bool ledBlinkOn = false;

SPIClass sdSPI(VSPI);
TFT_eSPI tft = TFT_eSPI();

std::vector<String> photoFiles;
size_t currentIndex = 0;
unsigned long photoShownAt = 0;
unsigned long autoIntervalMs = DEFAULT_AUTO_INTERVAL_MS;
bool sdReady = false;
bool displaySleeping = false;
bool bootHeld = false;
bool bootLongPressHandled = false;
unsigned long bootPressStartAt = 0;

long parseJsonIntField(const String &content, const char *fieldName) {
  String key = String("\"") + fieldName + "\"";
  int keyPos = content.indexOf(key);
  if (keyPos < 0) {
    keyPos = content.indexOf(fieldName);
  }
  if (keyPos < 0) {
    return -1;
  }

  int colonPos = content.indexOf(':', keyPos);
  if (colonPos < 0) {
    return -1;
  }

  long value = 0;
  bool foundDigit = false;
  for (size_t i = colonPos + 1; i < content.length(); ++i) {
    char c = content.charAt(i);
    if (c >= '0' && c <= '9') {
      value = value * 10 + (c - '0');
      foundDigit = true;
    } else if (foundDigit) {
      break;
    }
  }

  return foundDigit ? value : -1;
}

void loadSettings() {
  if (!LittleFS.exists(CONFIG_PATH)) {
    Serial.printf("Settings: default interval %lu ms\n", autoIntervalMs);
    return;
  }

  File file = LittleFS.open(CONFIG_PATH, "r");
  if (!file) {
    Serial.println("Settings: failed to open config.json");
    return;
  }

  String content = file.readString();
  file.close();

  long intervalSec = parseJsonIntField(content, "auto_interval_sec");
  if (intervalSec < 0) {
    Serial.println("Settings: auto_interval_sec missing, using default");
    return;
  }

  if (intervalSec == 0) {
    autoIntervalMs = 0;
    Serial.println("Settings: auto switch disabled");
    return;
  }

  if (intervalSec > 3600) {
    intervalSec = 3600;
  }

  autoIntervalMs = (unsigned long)intervalSec * 1000UL;
  Serial.printf("Settings: auto interval %ld s\n", intervalSec);
}

bool initSDCard() {
  pinMode(SD_CS, OUTPUT);
  digitalWrite(SD_CS, HIGH);

  sdSPI.begin(SD_SCK, SD_MISO, SD_MOSI, SD_CS);

  if (!SD.begin(SD_CS, sdSPI, SD_SPI_FREQ)) {
    Serial.println("TF card mount failed");
    return false;
  }

  uint8_t cardType = SD.cardType();
  if (cardType == CARD_NONE) {
    Serial.println("No TF card attached");
    return false;
  }

  Serial.print("TF card type: ");
  switch (cardType) {
    case CARD_MMC: Serial.println("MMC"); break;
    case CARD_SD: Serial.println("SDSC"); break;
    case CARD_SDHC: Serial.println("SDHC"); break;
    default: Serial.println("UNKNOWN"); break;
  }

  uint64_t cardSize = SD.cardSize() / (1024ULL * 1024ULL);
  Serial.printf("TF size: %llu MB\n", cardSize);
  return true;
}

bool jpgRenderCallback(int16_t x, int16_t y, uint16_t w, uint16_t h, uint16_t *bitmap) {
  if (y >= tft.height()) {
    return false;
  }
  tft.pushImage(x, y, w, h, bitmap);
  return true;
}

bool isJpegName(const String &name) {
  return name.endsWith(".jpg") || name.endsWith(".JPG") ||
         name.endsWith(".jpeg") || name.endsWith(".JPEG");
}

String fileBaseName(const String &path) {
  int slash = path.lastIndexOf('/');
  if (slash < 0) {
    return path;
  }
  return path.substring(slash + 1);
}

bool shouldIncludePhoto(const String &name) {
  String base = fileBaseName(name);
  if (base.length() == 0) {
    return false;
  }
  if (base.charAt(0) == '.') {
    return false;
  }
  return isJpegName(base);
}

String normalizePhotoPath(const String &name) {
  if (name.startsWith("/")) {
    return name;
  }
  if (name.startsWith("photos/")) {
    return "/" + name;
  }
  return String(PHOTOS_DIR) + "/" + name;
}

const char *jpgErrorText(uint8_t code) {
  switch (code) {
    case JDR_OK: return "OK";
    case JDR_INTR: return "Interrupted";
    case JDR_INP: return "Input";
    case JDR_MEM1: return "Memory";
    case JDR_MEM2: return "Memory";
    case JDR_PAR: return "Parameter";
    case JDR_FMT1: return "Format";
    case JDR_FMT2: return "Format";
    case JDR_FMT3: return "Format";
    default: return "Unknown";
  }
}

void scanPhotoFiles() {
  photoFiles.clear();

  if (!sdReady || !SD.exists(PHOTOS_DIR)) {
    return;
  }

  File dir = SD.open(PHOTOS_DIR);
  if (!dir || !dir.isDirectory()) {
    return;
  }

  File entry = dir.openNextFile();
  while (entry) {
    if (!entry.isDirectory()) {
      String name = entry.name();
      if (shouldIncludePhoto(name)) {
        String path = normalizePhotoPath(name);
        photoFiles.push_back(path);
        Serial.printf("  photo: %s\n", path.c_str());
      }
    }
    entry.close();
    entry = dir.openNextFile();
  }
  dir.close();

  for (size_t i = 0; i + 1 < photoFiles.size(); ++i) {
    for (size_t j = i + 1; j < photoFiles.size(); ++j) {
      if (photoFiles[j] < photoFiles[i]) {
        String tmp = photoFiles[i];
        photoFiles[i] = photoFiles[j];
        photoFiles[j] = tmp;
      }
    }
  }
}

void showStatus(const char *line1, const char *line2 = nullptr) {
  tft.fillScreen(TFT_BLACK);
  tft.setTextColor(TFT_WHITE, TFT_BLACK);
  tft.setTextDatum(MC_DATUM);
  tft.drawString(line1, tft.width() / 2, tft.height() / 2 - 12, 2);
  if (line2) {
    tft.drawString(line2, tft.width() / 2, tft.height() / 2 + 16, 2);
  }
}

void showCurrentPhoto() {
  if (!sdReady) {
    showStatus("TF failed", "Check TF card");
    photoShownAt = millis();
    return;
  }

  if (photoFiles.empty()) {
    showStatus("No photos", "TF /photos/");
    photoShownAt = millis();
    return;
  }

  if (currentIndex >= photoFiles.size()) {
    currentIndex = 0;
  }

  const String &path = photoFiles[currentIndex];
  tft.fillScreen(TFT_BLACK);

  if (!SD.exists(path.c_str())) {
    Serial.printf("Missing file: %s\n", path.c_str());
    showStatus("File missing", fileBaseName(path).c_str());
    photoShownAt = millis();
    return;
  }

  File probe = SD.open(path.c_str(), FILE_READ);
  if (probe) {
    Serial.printf("Decode %s (%u bytes)\n", path.c_str(), (unsigned)probe.size());
    probe.close();
  }

  uint8_t result = TJpgDec.drawSdJpg(0, 0, path);
  if (result != JDR_OK) {
    Serial.printf("Decode failed %s: %s (%u)\n", path.c_str(), jpgErrorText(result), result);
    String errLine = String(jpgErrorText(result)) + " " + fileBaseName(path);
    if (errLine.length() > 28) {
      errLine = errLine.substring(0, 28);
    }
    showStatus("Decode error", errLine.c_str());
  }

  photoShownAt = millis();
}

void nextPhoto() {
  if (photoFiles.empty()) {
    return;
  }
  currentIndex = (currentIndex + 1) % photoFiles.size();
  showCurrentPhoto();
}

void waitBootRelease() {
  while (digitalRead(NEXT_BTN_PIN) == LOW) {
    delay(10);
  }
  delay(50);
}

void enterSystemSleep() {
  displaySleeping = true;
  tft.fillScreen(TFT_BLACK);
  digitalWrite(TFT_BL, LOW);
  Serial.println("System sleep: display off, entering deep sleep");
  Serial.flush();

  rtcCurrentIndex = currentIndex;
  sleepMagic = SLEEP_MAGIC;

  setRgbLed(false, false, false);

  if (sdReady) {
    SD.end();
    sdReady = false;
  }

  waitBootRelease();

  esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL);
  esp_sleep_enable_ext0_wakeup((gpio_num_t)NEXT_BTN_PIN, 0);
  esp_deep_sleep_start();
}

void wakeDisplay() {
  displaySleeping = false;
  digitalWrite(TFT_BL, HIGH);
  showCurrentPhoto();
  Serial.println("Display wake");
}

void handleBootButton() {
  bool pressed = (digitalRead(NEXT_BTN_PIN) == LOW);
  unsigned long now = millis();

  if (pressed) {
    if (!bootHeld) {
      bootHeld = true;
      bootPressStartAt = now;
      bootLongPressHandled = false;
      return;
    }

    if (!bootLongPressHandled && (now - bootPressStartAt >= BOOT_LONG_PRESS_MS)) {
      bootLongPressHandled = true;
      if (displaySleeping) {
        wakeDisplay();
      } else {
        enterSystemSleep();
      }
    }
    return;
  }

  if (bootHeld && !bootLongPressHandled && !displaySleeping) {
    nextPhoto();
  }

  bootHeld = false;
  bootLongPressHandled = false;
}

void setRgbLed(bool r, bool g, bool b) {
  digitalWrite(LED_R_PIN, r ? LOW : HIGH);
  digitalWrite(LED_G_PIN, g ? LOW : HIGH);
  digitalWrite(LED_B_PIN, b ? LOW : HIGH);
}

const char *batteryLevelLabel() {
  switch (batteryLevel) {
    case BATT_FULL: return "full";
    case BATT_MED: return "medium";
    case BATT_LOW: return "low";
    default: return "?";
  }
}

void applyBatteryLevelColor() {
  switch (batteryLevel) {
    case BATT_FULL:
      setRgbLed(false, true, false);
      break;
    case BATT_MED:
      setRgbLed(true, true, false);
      break;
    case BATT_LOW:
      setRgbLed(true, false, false);
      break;
  }
}

void applyBatteryLed(bool bootHeld) {
  if (batteryLevel == BATT_LOW) {
    setRgbLed(ledBlinkOn, false, false);
    return;
  }

  if (bootHeld) {
    applyBatteryLevelColor();
    return;
  }

  setRgbLed(false, false, false);
}

float readBatteryVoltageSamples(int samples) {
  uint32_t sum = 0;
  for (int i = 0; i < samples; ++i) {
    sum += analogReadMilliVolts(BAT_ADC_PIN);
    delay(2);
  }
  return (sum / (float)samples) * BATT_DIVIDER / 1000.0f;
}

float readBatteryVoltage() {
  return readBatteryVoltageSamples(BATT_ADC_SAMPLES);
}

void updateBatteryLevel(float volts) {
  switch (batteryLevel) {
    case BATT_FULL:
      if (volts < BATT_FULL_OFF) {
        batteryLevel = (volts < BATT_LOW_ON) ? BATT_LOW : BATT_MED;
      }
      break;
    case BATT_MED:
      if (volts >= BATT_FULL_ON) {
        batteryLevel = BATT_FULL;
      } else if (volts < BATT_LOW_ON) {
        batteryLevel = BATT_LOW;
      }
      break;
    case BATT_LOW:
      if (volts >= BATT_LOW_OFF) {
        batteryLevel = (volts >= BATT_FULL_ON) ? BATT_FULL : BATT_MED;
      }
      break;
  }
}

BatteryLevel batteryLevelFromVoltage(float volts) {
  if (volts >= BATT_FULL_ON) {
    return BATT_FULL;
  }
  if (volts >= BATT_LOW_ON) {
    return BATT_MED;
  }
  return BATT_LOW;
}

void initBatteryLed() {
  pinMode(LED_R_PIN, OUTPUT);
  pinMode(LED_G_PIN, OUTPUT);
  pinMode(LED_B_PIN, OUTPUT);
  pinMode(BAT_ADC_PIN, INPUT);
  setRgbLed(false, false, false);

  float volts = readBatteryVoltage();
  batteryLevel = batteryLevelFromVoltage(volts);
  ledBlinkOn = (batteryLevel == BATT_LOW);

  batteryCheckedAt = millis();
  ledBlinkAt = batteryCheckedAt;
  applyBatteryLed(false);
  Serial.printf("Battery: %.2f V (%s)\n", volts, batteryLevelLabel());
}

void tickBatteryLed() {
  unsigned long now = millis();
  bool bootHeld = (digitalRead(NEXT_BTN_PIN) == LOW);

  if (batteryLevel == BATT_LOW) {
    if (now - ledBlinkAt >= BATT_BLINK_MS) {
      ledBlinkAt = now;
      ledBlinkOn = !ledBlinkOn;
    }
  } else {
    ledBlinkOn = false;
  }

  applyBatteryLed(bootHeld);

  if (now - batteryCheckedAt < BATT_UPDATE_MS) {
    return;
  }
  batteryCheckedAt = now;

  float volts = readBatteryVoltage();
  updateBatteryLevel(volts);
  if (batteryLevel == BATT_LOW) {
    ledBlinkOn = true;
  }
  applyBatteryLed(bootHeld);
  Serial.printf("Battery: %.2f V (%s)\n", volts, batteryLevelLabel());
}

void initDisplay(bool skipTest = false) {
  Serial.println("Screen: TN TFT 2.8\" ILI9341V HSPI");

  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, LOW);

  delay(100);
  tft.init();
  tft.setRotation(1);

  Serial.printf("Display: %dx%d\n", tft.width(), tft.height());

  if (skipTest) {
    tft.fillScreen(TFT_BLACK);
    Serial.println("Display init (sleep resume)");
    return;
  }

  digitalWrite(TFT_BL, HIGH);

  tft.fillScreen(TFT_RED);
  delay(400);
  tft.fillScreen(TFT_GREEN);
  delay(400);
  tft.fillScreen(TFT_BLUE);
  delay(400);
  tft.fillScreen(TFT_BLACK);

  Serial.println("Display test done");
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println();
  Serial.println("=== ESP32 Photo Album (TF) ===");

  pinMode(NEXT_BTN_PIN, INPUT_PULLUP);

  bool resumeFromSleep = false;
  esp_sleep_wakeup_cause_t wakeCause = esp_sleep_get_wakeup_cause();
  if (wakeCause == ESP_SLEEP_WAKEUP_EXT0 && sleepMagic == SLEEP_MAGIC) {
    resumeFromSleep = true;
    displaySleeping = true;
    currentIndex = rtcCurrentIndex;
    sleepMagic = 0;
    Serial.printf("Woke from deep sleep, photo index %u\n", (unsigned)currentIndex);
  } else {
    sleepMagic = 0;
  }

  initDisplay(resumeFromSleep);
  initBatteryLed();
  if (!resumeFromSleep) {
    showStatus("Loading...", nullptr);
  }

  if (!LittleFS.begin(true)) {
    Serial.println("LittleFS mount failed");
    showStatus("LittleFS failed", "Flash config.json");
    return;
  }

  loadSettings();

  sdReady = initSDCard();
  if (!sdReady) {
    showStatus("TF failed", "Insert FAT32 TF");
    return;
  }

  TJpgDec.setJpgScale(1);
  TJpgDec.setSwapBytes(true);
  TJpgDec.setCallback(jpgRenderCallback);

  scanPhotoFiles();
  Serial.printf("Found %u photos on TF card\n", (unsigned)photoFiles.size());

  if (resumeFromSleep) {
    tft.fillScreen(TFT_BLACK);
    if (digitalRead(NEXT_BTN_PIN) == LOW) {
      bootHeld = true;
      bootPressStartAt = millis();
    }
    Serial.println("Display sleep (long press BOOT 3s to wake)");
  } else {
    showCurrentPhoto();
  }
}

void loop() {
  tickBatteryLed();
  handleBootButton();

  if (displaySleeping) {
    return;
  }

  if (autoIntervalMs > 0 && !photoFiles.empty() &&
      (millis() - photoShownAt >= autoIntervalMs)) {
    nextPhoto();
  }
}
