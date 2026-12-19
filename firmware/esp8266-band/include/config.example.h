// Copy this file to secrets.h and fill in local values. Git ignores secrets.h.

#pragma once

constexpr char WIFI_SSID[] = "your-network";
constexpr char WIFI_PASSWORD[] = "your-password";

// Laptop address on the local network, without a trailing slash.
constexpr char LMS_LAPTOP_URL[] = "http://192.168.1.10:5000";

// Same value as LMS_BAND_TOKEN on the laptop. Use 32 to 128 letters, digits,
// hyphens or underscores. The empty value stops the build until it is set.
constexpr char LMS_BAND_TOKEN[] = "";

// Animal wearing the band.
constexpr char ANIMAL_ID[] = "cow-01";
