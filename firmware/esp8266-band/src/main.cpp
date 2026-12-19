// Smart band sensors and telemetry on a USB-powered ESP8266.
//
// Power every module from 3V3. The ESP8266 pins are not 5 V tolerant.
// SDA and SCL are shared by the MAX30102, MPU6050 and SSD1306.
// The DS18B20 data line needs a 4.7 kOhm pull-up to 3V3.

#include <Arduino.h>
#include <DallasTemperature.h>
#include <ESP8266HTTPClient.h>
#include <ESP8266WiFi.h>
#include <MAX30105.h>
#include <OneWire.h>
#include <U8x8lib.h>
#include <Wire.h>

#include "band_report.h"

#if !__has_include("secrets.h")
#error "Copy include/config.example.h to include/secrets.h and fill it in"
#endif
#include "secrets.h"

static_assert(validToken(LMS_BAND_TOKEN), "LMS_BAND_TOKEN is missing or invalid");
static_assert(validHardwareAnimalId(ANIMAL_ID), "ANIMAL_ID is invalid");
static_assert(validLaptopUrl(LMS_LAPTOP_URL), "LMS_LAPTOP_URL is invalid");

constexpr uint8_t SDA_PIN = 4;       // D2
constexpr uint8_t SCL_PIN = 5;       // D1
constexpr uint8_t ONE_WIRE_PIN = 14; // D5
constexpr uint32_t I2C_HZ = 100000;

constexpr uint8_t MPU_ADDRESS = 0x68;
constexpr uint8_t PULSE_ADDRESS = 0x57;
constexpr uint8_t OLED_ADDRESS = 0x3C;
constexpr float MPU_COUNTS_PER_G = 8192.0f; // at +/-4 g

constexpr uint32_t SAMPLE_PERIOD_MS = 20;
constexpr uint32_t REPORT_PERIOD_MS = 2000;
constexpr uint32_t PULSE_STALL_MS = 1000;
constexpr uint32_t PULSE_WINDOW_MS = 6000;
constexpr float MOVEMENT_LIMIT_G = 0.3f; // starting point, not calibrated
// Applies to connecting and again to the response. Together they must stay
// below the 1.28 s that the pulse FIFO can hold.
constexpr uint16_t HTTP_TIMEOUT_MS = 500;

MAX30105 pulse; // This driver also covers the MAX30102.
OneWire oneWire(ONE_WIRE_PIN);
DallasTemperature contactProbe(&oneWire);
U8X8_SSD1306_128X64_NONAME_HW_I2C oled(U8X8_PIN_NONE);

bool pulseReady = false;
bool motionReady = false;
bool probeReady = false;
bool oledReady = false;

PulseWindow pulseWindow;
uint32_t lastPulseSampleMs = 0;
uint32_t lastMovementMs = 0;
bool movementSeen = false;
float activitySum = 0;
uint32_t activityCount = 0;

bool i2cResponds(uint8_t address) {
  Wire.beginTransmission(address);
  return Wire.endTransmission() == 0;
}

bool mpuWrite(uint8_t reg, uint8_t value) {
  Wire.beginTransmission(MPU_ADDRESS);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool readRegisters(uint8_t address, uint8_t reg, uint8_t *data, uint8_t length) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(address, length) != length) return false;
  for (uint8_t i = 0; i < length; i++) data[i] = Wire.read();
  return true;
}

bool beginPulse() {
  // begin() also checks the part ID, which rejects a MAX30100.
  if (!i2cResponds(PULSE_ADDRESS) || !pulse.begin(Wire, I2C_HZ)) return false;
  // LED level 0x1F, red and IR, 411 us, 4096 nA. Averaging 16 samples at
  // 400 Hz gives 25 Hz, so the 32-sample FIFO covers 1.28 s.
  pulse.setup(0x1F, 16, 2, 400, 411, 4096);
  pulseWindow.clear();
  lastPulseSampleMs = millis();
  return true;
}

bool beginMotion() {
  uint8_t identity;
  // Wake on the gyro clock, filter to 21 Hz for 50 Hz sampling, select +/-4 g.
  if (!readRegisters(MPU_ADDRESS, 0x75, &identity, 1) || !mpuWrite(0x6B, 0x01) ||
      !mpuWrite(0x1A, 0x04) || !mpuWrite(0x1C, 0x08)) {
    return false;
  }
  Serial.printf("Motion sensor identity 0x%02X (MPU6050 is 0x68)\n", identity);
  return true;
}

// A power dip returns the sensor to sleep while it still answers on I2C.
bool motionAwake() {
  uint8_t power;
  return readRegisters(MPU_ADDRESS, 0x6B, &power, 1) && power == 0x01;
}

bool beginProbe() {
  contactProbe.begin();
  if (contactProbe.getDS18Count() == 0) return false;
  contactProbe.setWaitForConversion(false);
  contactProbe.requestTemperatures();
  return true;
}

bool beginOled() {
  if (!i2cResponds(OLED_ADDRESS)) return false;
  oled.setBusClock(I2C_HZ);
  oled.begin();
  oled.setFont(u8x8_font_chroma48medium8_r);
  return true;
}

// Drop a failed sensor, retry a missing one and report each change.
void updateSensor(const char *name, bool &ready, bool healthy, bool (*begin)()) {
  const bool before = ready;
  ready = ready ? healthy : begin();
  if (ready != before) {
    Serial.printf("%s %s\n", name, ready ? "ready" : "lost");
  }
}

void checkSensors() {
  updateSensor("MAX30102", pulseReady,
               millis() - lastPulseSampleMs < PULSE_STALL_MS, beginPulse);
  updateSensor("MPU6050", motionReady, motionAwake(), beginMotion);
  updateSensor("DS18B20", probeReady, oneWire.reset(), beginProbe);
  updateSensor("OLED", oledReady, i2cResponds(OLED_ADDRESS), beginOled);
}

// Move waiting samples from the sensor's FIFO into the analysis window.
void samplePulse() {
  if (!pulseReady) return;
  uint8_t fifo[3]; // write pointer, lost-sample count, read pointer
  if (!readRegisters(PULSE_ADDRESS, 0x04, fifo, sizeof(fifo))) return;
  if (fifo[1] > 0) {
    // Samples were lost, so the timing in the window is broken.
    pulse.clearFIFO();
    pulseWindow.clear();
    lastPulseSampleMs = millis();
    return;
  }
  uint8_t waiting = (fifo[0] - fifo[2]) & 31;
  while (waiting > 0) {
    uint8_t raw[16 * 6];
    const uint8_t samples = min<uint8_t>(waiting, 16);
    if (!readRegisters(PULSE_ADDRESS, 0x07, raw, samples * 6)) {
      pulseWindow.clear();
      return;
    }
    for (const uint8_t *value = raw; value < raw + samples * 6; value += 6) {
      const uint32_t red = (value[0] & 3) << 16 | value[1] << 8 | value[2];
      const uint32_t infrared = (value[3] & 3) << 16 | value[4] << 8 | value[5];
      pulseWindow.add(red, infrared);
    }
    waiting -= samples;
    lastPulseSampleMs = millis();
  }
}

// Acceleration magnitude in g, or NAN if the read fails.
float readAccelerationG() {
  uint8_t raw[6];
  if (!motionReady || !readRegisters(MPU_ADDRESS, 0x3B, raw, sizeof(raw))) {
    return NAN;
  }
  float sum = 0;
  for (uint8_t axis = 0; axis < 3; axis++) {
    const int16_t counts = (raw[2 * axis] << 8) | raw[2 * axis + 1];
    const float g = counts / MPU_COUNTS_PER_G;
    sum += g * g;
  }
  // A sleeping sensor reads exactly zero on every axis.
  return sum > 0 ? sqrtf(sum) : NAN;
}

void sampleMotion() {
  const float accelerationG = readAccelerationG();
  if (isnan(accelerationG)) return;
  const float movementG = fabsf(accelerationG - 1.0f);
  activitySum += movementG;
  activityCount++;
  if (movementG > MOVEMENT_LIMIT_G) {
    lastMovementMs = millis();
    movementSeen = true;
  }
}

// Contact temperature from the previous conversion, or NAN if unavailable.
float readContactTempC() {
  if (!probeReady) return NAN;
  const float celsius = contactProbe.getTempCByIndex(0);
  contactProbe.requestTemperatures();
  // Error codes lie below the -55 C sensor limit. 85 C is the power-on value.
  if (celsius < -55.0f || celsius == 85.0f) return NAN;
  return celsius;
}

// Collect the measurements made since the previous call.
Readings takeReadings() {
  Readings readings;
  if (movementSeen && millis() - lastMovementMs > PULSE_WINDOW_MS) {
    movementSeen = false;
  }
  if (pulseReady && millis() - lastPulseSampleMs < PULSE_STALL_MS) {
    readings.pulse = pulseWindow.analyse(movementSeen);
  }
  readings.contactTempC = readContactTempC();
  if (activityCount > 0) readings.activityG = activitySum / activityCount;
  activitySum = 0;
  activityCount = 0;
  return readings;
}

void showRow(uint8_t row, const char *name, float value, uint8_t decimals) {
  char text[9] = "--";
  if (!isnan(value)) snprintf(text, sizeof(text), "%.*f", decimals, value);
  oled.setCursor(0, row);
  oled.printf("%-8s%-8s", name, text);
}

// Send one report. A failed report is dropped, never sent again.
bool sendReport(const Readings &readings) {
  static int lastResult = 0;
  int result = HTTPC_ERROR_NOT_CONNECTED;
  if (WiFi.status() == WL_CONNECTED) {
    char body[256];
    if (!formatReport(body, sizeof(body), ANIMAL_ID, readings)) return false;
    WiFiClient client;
    HTTPClient http;
    http.setReuse(false);
    http.setTimeout(HTTP_TIMEOUT_MS);
    http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
    if (http.begin(client, String(LMS_LAPTOP_URL) + "/api/telemetry/band")) {
      http.addHeader("Content-Type", "application/json");
      http.addHeader("Authorization", String("LMS ") + LMS_BAND_TOKEN);
      result = http.POST((const uint8_t *)body, strlen(body));
      http.end();
    }
  }
  // Positive results are HTTP status codes, negative ones connection errors.
  if (result != lastResult) Serial.printf("Telemetry result %d\n", result);
  lastResult = result;
  return result == HTTP_CODE_OK;
}

void showReadings(const Readings &readings, bool sent) {
  const char *quality = readings.pulse.quality ? readings.pulse.quality : "unknown";
  Serial.printf("bpm=%.0f spo2=%.0f quality=%s contact_c=%.2f activity_g=%.4f\n",
                readings.pulse.heartRateBpm, readings.pulse.spo2Pct, quality,
                readings.contactTempC, readings.activityG);
  if (!oledReady) return;
  showRow(0, "BPM", readings.pulse.heartRateBpm, 0);
  showRow(1, "SpO2 %", readings.pulse.spo2Pct, 0);
  showRow(3, "Skin C", readings.contactTempC, 1);
  showRow(4, "Move g", readings.activityG, 3);
  oled.setCursor(0, 6);
  oled.printf("%-8s%-8s", "Signal", quality);
  oled.setCursor(0, 7);
  oled.printf("%-8s%-8s", "Laptop", sent ? "ok" : "offline");
}

void setup() {
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(I2C_HZ);
  Serial.println("\nSmart band starting");
  checkSensors();
  if (!pulseReady) Serial.println("MAX30102 missing");
  if (!motionReady) Serial.println("MPU6050 missing");
  if (!probeReady) Serial.println("DS18B20 missing");
  if (!oledReady) Serial.println("OLED missing");

  WiFi.persistent(false); // Keep credentials out of the flash settings area.
  WiFi.mode(WIFI_STA);
  WiFi.setSleepMode(WIFI_NONE_SLEEP);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD); // Reconnects by itself after a loss.
}

void loop() {
  static uint32_t lastSample = 0;
  static uint32_t lastReport = 0;
  if (millis() - lastSample >= SAMPLE_PERIOD_MS) {
    lastSample = millis();
    samplePulse();
    sampleMotion();
  }
  if (millis() - lastReport < REPORT_PERIOD_MS) return;
  lastReport = millis();
  // Read before checking, so a restarted probe has time to convert.
  const Readings readings = takeReadings();
  const bool sent = sendReport(readings);
  samplePulse();
  checkSensors();
  showReadings(readings, sent);
}
