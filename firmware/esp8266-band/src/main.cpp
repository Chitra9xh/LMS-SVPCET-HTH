// Smart band sensors on a USB-powered ESP8266.
//
// Power every module from 3V3. The ESP8266 pins are not 5 V tolerant.
// SDA and SCL are shared by the MAX30102, MPU6050 and SSD1306.
// The DS18B20 data line needs a 4.7 kOhm pull-up to 3V3.

#include <Arduino.h>
#include <DallasTemperature.h>
#include <MAX30105.h>
#include <OneWire.h>
#include <U8x8lib.h>
#include <Wire.h>

constexpr uint8_t SDA_PIN = 4;       // D2
constexpr uint8_t SCL_PIN = 5;       // D1
constexpr uint8_t ONE_WIRE_PIN = 14; // D5
constexpr uint32_t I2C_HZ = 100000;

constexpr uint8_t MPU_ADDRESS = 0x68;
constexpr uint8_t PULSE_ADDRESS = 0x57;
constexpr uint8_t OLED_ADDRESS = 0x3C;
constexpr float MPU_COUNTS_PER_G = 8192.0f; // at +/-4 g

constexpr uint32_t DIAGNOSTIC_PERIOD_MS = 2000;

MAX30105 pulse; // This driver also covers the MAX30102.
OneWire oneWire(ONE_WIRE_PIN);
DallasTemperature contactProbe(&oneWire);
U8X8_SSD1306_128X64_NONAME_HW_I2C oled(U8X8_PIN_NONE);

bool pulseReady = false;
bool motionReady = false;
bool probeReady = false;
bool oledReady = false;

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

bool mpuRead(uint8_t reg, uint8_t *data, uint8_t length) {
  Wire.beginTransmission(MPU_ADDRESS);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(MPU_ADDRESS, length) != length) return false;
  for (uint8_t i = 0; i < length; i++) data[i] = Wire.read();
  return true;
}

bool beginPulse() {
  // begin() also checks the part ID, which rejects a MAX30100.
  if (!i2cResponds(PULSE_ADDRESS) || !pulse.begin(Wire, I2C_HZ)) return false;
  // LED level 0x1F, 4-sample average, red and IR, 400 Hz, 411 us, 4096 nA.
  pulse.setup(0x1F, 4, 2, 400, 411, 4096);
  return true;
}

bool beginMotion() {
  uint8_t identity;
  // Wake on the gyro clock, then select +/-4 g.
  if (!mpuRead(0x75, &identity, 1) || !mpuWrite(0x6B, 0x01) ||
      !mpuWrite(0x1C, 0x08)) {
    return false;
  }
  Serial.printf("Motion sensor identity 0x%02X (MPU6050 is 0x68)\n", identity);
  return true;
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

// Retry a missing sensor and report every change of state.
void updateSensor(const char *name, bool &ready, bool responds, bool (*begin)()) {
  const bool before = ready;
  ready = responds && (ready || begin());
  if (ready != before) {
    Serial.printf("%s %s\n", name, ready ? "ready" : "lost");
  }
}

void checkSensors() {
  updateSensor("MAX30102", pulseReady, i2cResponds(PULSE_ADDRESS), beginPulse);
  updateSensor("MPU6050", motionReady, i2cResponds(MPU_ADDRESS), beginMotion);
  updateSensor("DS18B20", probeReady, oneWire.reset(), beginProbe);
  updateSensor("OLED", oledReady, i2cResponds(OLED_ADDRESS), beginOled);
}

// Acceleration magnitude in g, or NAN if the read fails.
float readAccelerationG() {
  uint8_t raw[6];
  if (!motionReady || !mpuRead(0x3B, raw, sizeof(raw))) return NAN;
  float sum = 0;
  for (uint8_t axis = 0; axis < 3; axis++) {
    const int16_t counts = (raw[2 * axis] << 8) | raw[2 * axis + 1];
    const float g = counts / MPU_COUNTS_PER_G;
    sum += g * g;
  }
  return sqrtf(sum);
}

// Contact temperature from the previous conversion, or NAN if unavailable.
float readContactTempC() {
  if (!probeReady) return NAN;
  const float celsius = contactProbe.getTempCByIndex(0);
  contactProbe.requestTemperatures();
  // 85 C is the probe's power-on value, not a measurement.
  if (celsius == DEVICE_DISCONNECTED_C || celsius == 85.0f) return NAN;
  return celsius;
}

void showDiagnostics() {
  uint32_t infrared = 0;
  uint32_t red = 0;
  if (pulseReady) {
    pulse.check();
    while (pulse.available()) {
      infrared = pulse.getFIFOIR();
      red = pulse.getFIFORed();
      pulse.nextSample();
    }
  }
  const float accelerationG = readAccelerationG();
  const float contactTempC = readContactTempC();

  Serial.printf("ir=%u red=%u accel_g=%.3f contact_c=%.2f\n", infrared, red,
                accelerationG, contactTempC);
  if (!oledReady) return;
  const bool ready[] = {pulseReady, motionReady, probeReady};
  const char *names[] = {"Pulse", "Motion", "Contact"};
  for (uint8_t row = 0; row < 3; row++) {
    oled.setCursor(0, 2 * row);
    oled.printf("%-8s%-7s", names[row], ready[row] ? "ready" : "missing");
  }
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
}

void loop() {
  static uint32_t lastDiagnostic = 0;
  if (millis() - lastDiagnostic < DIAGNOSTIC_PERIOD_MS) return;
  lastDiagnostic = millis();
  checkSensors();
  showDiagnostics();
}
