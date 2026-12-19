// Experimental pulse processing for red and infrared samples at 25 Hz.
//
// The limits below are starting points. They have not been calibrated on
// animals, and the results are not medical measurements.

#pragma once

#include <math.h>
#include <stdint.h>

struct PulseReading {
  const char *quality = nullptr; // "good", "poor" or null when unknown
  float heartRateBpm = NAN;
  float spo2Pct = NAN;
};

class PulseWindow {
public:
  void clear() { count = next = 0; }

  void add(uint32_t redSample, uint32_t infraredSample) {
    red[next] = redSample;
    infrared[next] = infraredSample;
    next = (next + 1) % SIZE;
    if (count < SIZE) count++;
  }

  // Pass moved = true if the band moved during the window. Regular movement
  // can look like a pulse.
  PulseReading analyse(bool moved) {
    PulseReading result;
    if (count < SIZE) return result;
    result.quality = "poor";
    if (moved) return result;

    float redLevel, infraredLevel;
    if (!extractPulse(red, redWave, redLevel) ||
        !extractPulse(infrared, infraredWave, infraredLevel) ||
        infraredLevel < CONTACT_LEVEL) {
      return result;
    }

    // Both channels must see the same pulse.
    const float redEnergy = product(redWave, redWave, 0);
    const float infraredEnergy = product(infraredWave, infraredWave, 0);
    if (redEnergy <= 0 || infraredEnergy <= 0 ||
        product(redWave, infraredWave, 0) <
            MIN_CHANNEL_MATCH * sqrtf(redEnergy * infraredEnergy)) {
      return result;
    }

    // Find how far the waveform must shift to match itself.
    float match[MAX_LAG + 2];
    for (int lag = MIN_LAG - 1; lag <= MAX_LAG + 1; lag++) {
      match[lag] = similarity(lag);
    }
    float best = 0;
    for (int lag = MIN_LAG; lag <= MAX_LAG; lag++) {
      if (isPeak(match, lag) && match[lag] > best) best = match[lag];
    }
    if (best < MIN_REPEAT_MATCH) return result;

    // Later peaks cover several beats, so use the first strong one.
    int lag = MIN_LAG;
    while (!isPeak(match, lag) || match[lag] < 0.9f * best) lag++;
    const float before = match[lag - 1];
    const float after = match[lag + 1];
    const float offset =
        0.5f * (before - after) / (before - 2 * match[lag] + after);

    result.quality = "good";
    result.heartRateBpm = 60.0f * SAMPLE_HZ / (lag + offset);

    // Ratio curve from Maxim's MAXREFDES117 reference code, fitted to people.
    const float ratio = sqrtf(redEnergy / infraredEnergy) * infraredLevel / redLevel;
    if (ratio >= MIN_RATIO && ratio <= MAX_RATIO) {
      result.spo2Pct = -45.060f * ratio * ratio + 30.354f * ratio + 94.845f;
    }
    return result;
  }

private:
  static constexpr int SAMPLE_HZ = 25;
  static constexpr int SIZE = 6 * SAMPLE_HZ;
  static constexpr int HALF_BASELINE = SAMPLE_HZ / 2;
  static constexpr int WAVE_SIZE = SIZE - 2 * HALF_BASELINE;
  static constexpr int MIN_LAG = 8;  // 188 beats/min
  static constexpr int MAX_LAG = 37; // 41 beats/min
  static constexpr float CONTACT_LEVEL = 50000;
  static constexpr uint32_t SATURATED = 262000; // 18-bit converter limit
  static constexpr float MIN_CHANNEL_MATCH = 0.8f;
  static constexpr float MIN_REPEAT_MATCH = 0.7f;
  // The curve folds back below 0.34, so lower ratios are ambiguous.
  static constexpr float MIN_RATIO = 0.34f;
  static constexpr float MAX_RATIO = 1.3f;

  uint32_t red[SIZE];
  uint32_t infrared[SIZE];
  float redWave[WAVE_SIZE];
  float infraredWave[WAVE_SIZE];
  int count = 0;
  int next = 0;

  // Subtract a one-second moving average, oldest sample first.
  bool extractPulse(const uint32_t *samples, float *wave, float &level) const {
    uint32_t total = 0;
    uint32_t sum = 0;
    for (int i = 0; i < SIZE; i++) {
      const uint32_t value = samples[(next + i) % SIZE];
      if (value == 0 || value >= SATURATED) return false;
      total += value;
      sum += value;
      if (i >= 2 * HALF_BASELINE + 1) {
        sum -= samples[(next + i - 2 * HALF_BASELINE - 1) % SIZE];
      }
      if (i >= 2 * HALF_BASELINE) {
        wave[i - 2 * HALF_BASELINE] =
            (float)samples[(next + i - HALF_BASELINE) % SIZE] -
            (float)sum / (2 * HALF_BASELINE + 1);
      }
    }
    level = (float)total / SIZE;
    return true;
  }

  static float product(const float *a, const float *b, int lag) {
    float sum = 0;
    for (int i = 0; i + lag < WAVE_SIZE; i++) sum += a[i] * b[i + lag];
    return sum;
  }

  // Correlation of the infrared waveform with itself, shifted by lag.
  float similarity(int lag) const {
    float cross = 0, early = 0, late = 0;
    for (int i = 0; i + lag < WAVE_SIZE; i++) {
      const float a = infraredWave[i];
      const float b = infraredWave[i + lag];
      cross += a * b;
      early += a * a;
      late += b * b;
    }
    return early > 0 && late > 0 ? cross / sqrtf(early * late) : 0;
  }

  static bool isPeak(const float *match, int lag) {
    return match[lag] > match[lag - 1] && match[lag] >= match[lag + 1];
  }
};
