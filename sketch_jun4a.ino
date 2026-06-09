/*
 * ESP32 电子相册
 *
 * 屏幕：TN TFT 2.8" ILI9341V，4-Line SPI，240×320
 * 配置：tft_setup.h
 */

#include <TFT_eSPI.h>
#include <TJpg_Decoder.h>
#include <LittleFS.h>
#include <vector>

static const uint8_t NEXT_BTN_PIN = 0;
static const unsigned long DEFAULT_AUTO_INTERVAL_MS = 60000UL;
static const char *PHOTOS_DIR = "/photos";
static const char *CONFIG_PATH = "/config.json";

TFT_eSPI tft = TFT_eSPI();

std::vector<String> photoFiles;
size_t currentIndex = 0;
unsigned long photoShownAt = 0;
unsigned long autoIntervalMs = DEFAULT_AUTO_INTERVAL_MS;
bool bootWasPressed = false;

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

bool jpgRenderCallback(int16_t x, int16_t y, uint16_t w, uint16_t h, uint16_t *bitmap) {
  if (y >= tft.height()) {
    return false;
  }
  tft.pushImage(x, y, w, h, bitmap);
  return true;
}

void scanPhotoFiles() {
  photoFiles.clear();

  if (!LittleFS.exists(PHOTOS_DIR)) {
    return;
  }

  File dir = LittleFS.open(PHOTOS_DIR);
  if (!dir || !dir.isDirectory()) {
    return;
  }

  File entry = dir.openNextFile();
  while (entry) {
    if (!entry.isDirectory()) {
      String name = entry.name();
      if (name.endsWith(".jpg") || name.endsWith(".JPG") ||
          name.endsWith(".jpeg") || name.endsWith(".JPEG")) {
        if (name.startsWith("/")) {
          photoFiles.push_back(name);
        } else {
          photoFiles.push_back(String(PHOTOS_DIR) + "/" + name);
        }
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
  if (photoFiles.empty()) {
    showStatus("No photos", "Upload LittleFS");
    photoShownAt = millis();
    return;
  }

  if (currentIndex >= photoFiles.size()) {
    currentIndex = 0;
  }

  const String &path = photoFiles[currentIndex];
  tft.fillScreen(TFT_BLACK);

  uint8_t result = TJpgDec.drawFsJpg(0, 0, path.c_str(), LittleFS);
  if (result != JDR_OK) {
    showStatus("Decode error", path.c_str());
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

bool bootButtonPressed() {
  bool pressed = (digitalRead(NEXT_BTN_PIN) == LOW);
  if (pressed && !bootWasPressed) {
    bootWasPressed = true;
    return true;
  }
  if (!pressed) {
    bootWasPressed = false;
  }
  return false;
}

void initDisplay() {
  Serial.println("Screen: TN TFT 2.8\" ILI9341V HSPI");

  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, LOW);

  delay(100);
  tft.init();
  tft.setRotation(1);

  digitalWrite(TFT_BL, HIGH);

  Serial.printf("Display: %dx%d\n", tft.width(), tft.height());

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
  Serial.println("=== ESP32 Photo Album ===");

  pinMode(NEXT_BTN_PIN, INPUT_PULLUP);

  initDisplay();
  showStatus("Loading...", nullptr);

  if (!LittleFS.begin(true)) {
    Serial.println("LittleFS mount failed");
    showStatus("LittleFS failed", "Upload data folder");
    return;
  }

  loadSettings();

  TJpgDec.setJpgScale(1);
  TJpgDec.setSwapBytes(true);
  TJpgDec.setCallback(jpgRenderCallback);

  scanPhotoFiles();
  Serial.printf("Found %u photos\n", (unsigned)photoFiles.size());
  showCurrentPhoto();
}

void loop() {
  if (bootButtonPressed()) {
    nextPhoto();
    return;
  }

  if (autoIntervalMs > 0 && !photoFiles.empty() &&
      (millis() - photoShownAt >= autoIntervalMs)) {
    nextPhoto();
  }
}
