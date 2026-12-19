// Band telemetry body defined in docs/API_CONTRACT.md.

#pragma once

#include <math.h>
#include <stddef.h>
#include <stdio.h>

#include "pulse_window.h"

// NAN and a null quality mean unavailable.
struct Readings {
  PulseReading pulse;
  float contactTempC = NAN;
  float activityG = NAN;
};

struct JsonNumber {
  char text[16] = "null";
  JsonNumber(float value, int decimals) {
    if (isfinite(value)) snprintf(text, sizeof(text), "%.*f", decimals, value);
  }
};

// Returns false if the body does not fit.
inline bool formatReport(char *body, size_t size, const char *animalId,
                         const Readings &readings) {
  const char *quality = readings.pulse.quality;
  const char *quote = quality ? "\"" : "";
  const int length = snprintf(
      body, size,
      "{\"device_id\":\"band-01\",\"animal_id\":\"%s\",\"source\":\"hardware\","
      "\"heart_rate_bpm\":%s,\"spo2_pct\":%s,\"contact_temp_c\":%s,"
      "\"activity\":%s,\"signal_quality\":%s%s%s}",
      animalId, JsonNumber(readings.pulse.heartRateBpm, 0).text,
      JsonNumber(readings.pulse.spo2Pct, 0).text,
      JsonNumber(readings.contactTempC, 2).text,
      JsonNumber(readings.activityG, 4).text, quote, quality ? quality : "null",
      quote);
  return length > 0 && (size_t)length < size;
}

// Configuration checks, evaluated by the compiler.
constexpr bool isIdCharacter(char c) {
  return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-';
}

constexpr size_t textLength(const char *text) {
  size_t length = 0;
  while (text[length]) length++;
  return length;
}

constexpr bool startsWith(const char *text, const char *prefix) {
  while (*prefix) {
    if (*text++ != *prefix++) return false;
  }
  return true;
}

constexpr bool validToken(const char *token) {
  for (const char *c = token; *c; c++) {
    if (!isIdCharacter(*c) && !(*c >= 'A' && *c <= 'Z') && *c != '_') return false;
  }
  return textLength(token) >= 32 && textLength(token) <= 128;
}

constexpr bool validHardwareAnimalId(const char *id) {
  if (!(id[0] >= 'a' && id[0] <= 'z') || startsWith(id, "sim-")) return false;
  for (const char *c = id; *c; c++) {
    if (!isIdCharacter(*c)) return false;
  }
  return textLength(id) <= 32;
}

constexpr bool validLaptopUrl(const char *url) {
  const size_t length = textLength(url);
  return startsWith(url, "http://") && length > 7 && url[length - 1] != '/';
}
