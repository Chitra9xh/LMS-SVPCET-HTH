# Smart band firmware

ESP8266 firmware for `band-01`. It reads the band sensors and posts one
authenticated report to the laptop every 2 seconds, as defined in the
[API contract](../../docs/API_CONTRACT.md).

## Wiring

The band runs on USB power. Power every module from the board's 3V3 pin.
The ESP8266 pins are not 5 V tolerant.

| Part | Connection |
| --- | --- |
| MAX30102 pulse sensor | SDA to D2 (GPIO4), SCL to D1 (GPIO5) |
| MPU6050 motion sensor | Same I2C pins, AD0 low for address `0x68` |
| SSD1306 128 × 64 OLED | Same I2C pins, address `0x3C` |
| DS18B20 contact probe | Data to D5 (GPIO14), 4.7 kΩ pull-up to 3V3 |

The band keeps running without a missing sensor and reports its values as `null`.

## Configure

Copy `include/config.example.h` to `include/secrets.h` and set the Wi-Fi
credentials, laptop address, band token and animal ID. Git ignores
`secrets.h`. The compiled firmware contains these values, so do not share it.

- Use the laptop's IP address on the same 2.4 GHz network.
- `LMS_BAND_TOKEN` must match the value set on the laptop.
- Flask must listen on the local network, and the laptop firewall must allow
  the port.

Invalid tokens, animal IDs and addresses stop the build.

## Build and upload

Run these commands from the repository root:

```sh
pio run -d firmware/esp8266-band
pio run -d firmware/esp8266-band -t upload
pio device monitor -b 115200
```

Uploading replaces the firmware on the board. The serial output shows sensor
changes, readings and the latest telemetry result. A result of 200 means the
laptop accepted the report. Other positive values are HTTP errors and negative
values are connection errors.

## Measurements

| Field | Method |
| --- | --- |
| Heart rate | Repeat interval of the infrared signal over 6 s at 25 Hz, 41 to 188 beats/min |
| SpO2 | Red to infrared ratio, using a curve fitted to people |
| Contact temperature | DS18B20 reading at the probe, not core temperature |
| Activity | Mean of `abs(magnitude - 1 g)`, sampled at up to 50 Hz since the previous report |
| Signal quality | `good`, `poor`, or `null` until a full pulse window exists |

Heart rate and SpO2 are experimental and not for medical use. The contact,
movement and quality limits are uncalibrated starting points. Pulse values are
`null` when quality is poor or unknown.

## Connection loss

Wi-Fi reconnects automatically. A failed report is dropped, and the next one
uses fresh measurements. The pulse sensor buffers samples during a request.
Motion sampling pauses for up to about 1 second if the laptop does not respond.

## References

- [ESP8266 Arduino core](https://arduino-esp8266.readthedocs.io/en/latest/)
- [PlatformIO ESP8266 platform](https://docs.platformio.org/en/latest/platforms/espressif8266.html)
- [SparkFun MAX3010x library](https://github.com/sparkfun/SparkFun_MAX3010x_Sensor_Library),
  including Maxim's MAXREFDES117 SpO2 curve
- [DallasTemperature](https://github.com/milesburton/Arduino-Temperature-Control-Library)
  and [OneWire](https://github.com/PaulStoffregen/OneWire)
- [U8g2](https://github.com/olikraus/u8g2)
