#pragma once
#include <Arduino.h>
#include <SPI.h>

class PanelDisplay {
 public:
  void begin() {
    for (int pin : {cs, dc, reset, backlight}) pinMode(pin, OUTPUT);
    digitalWrite(cs, HIGH);
    digitalWrite(backlight, LOW);
    digitalWrite(reset, HIGH);
    delay(5);
    digitalWrite(reset, LOW);
    delay(20);
    digitalWrite(reset, HIGH);
    delay(150);
    SPI.begin(36, -1, 35, cs);
    command(0x01);
    delay(150);
    command(0x11);
    delay(120);
    const uint8_t format = 0x05;
    command(0x3a, &format, 1);
    fill(132, 162, 0, darkBackground);
    command(0x29);
    command(0x01);
    delay(150);
    command(0x11);
    delay(255);
    static const uint8_t frameRate[] = {0x01, 0x2c, 0x2d};
    static const uint8_t partialRate[] = {0x01, 0x2c, 0x2d, 0x01, 0x2c, 0x2d};
    static const uint8_t inversion[] = {0x07};
    static const uint8_t power1[] = {0xa2, 0x02, 0x84};
    static const uint8_t power2[] = {0xc5};
    static const uint8_t power3[] = {0x0a, 0x00};
    static const uint8_t power4[] = {0x8a, 0x2a};
    static const uint8_t power5[] = {0x8a, 0xee};
    static const uint8_t vcom[] = {0x0e};
    static const uint8_t positive[] = {0x02,0x1c,0x07,0x12,0x37,0x32,0x29,0x2d,0x29,0x25,0x2b,0x39,0,1,3,0x10};
    static const uint8_t negative[] = {0x03,0x1d,0x07,0x06,0x2e,0x2c,0x29,0x2d,0x2e,0x2e,0x37,0x3f,0,0,2,0x10};
    command(0xb1, frameRate, sizeof(frameRate));
    command(0xb2, frameRate, sizeof(frameRate));
    command(0xb3, partialRate, sizeof(partialRate));
    command(0xb4, inversion, sizeof(inversion));
    command(0xc0, power1, sizeof(power1));
    command(0xc1, power2, sizeof(power2));
    command(0xc2, power3, sizeof(power3));
    command(0xc3, power4, sizeof(power4));
    command(0xc4, power5, sizeof(power5));
    command(0xc5, vcom, sizeof(vcom));
    const uint8_t runtimeFormat = 0x55;
    command(0x3a, &runtimeFormat, 1);
    command(0xe0, positive, sizeof(positive));
    command(0xe1, negative, sizeof(negative));
    const uint8_t rotation = 0xb8;
    command(0x36, &rotation, 1);
    command(0x20);  // Disable display inversion for dark RGB565 backgrounds.
    command(0x13);
    delay(10);
    fill(width, height, 24, darkBackground);
    command(0x29);
    ledcSetup(7, 44100, 9);
    ledcAttachPin(backlight, 7);
    ledcWrite(7, darkBacklightDuty);
  }

  void line(size_t slot, uint8_t y, const char *text, uint16_t color = 0xffff) {
    if (slot >= 5 || y + 8 > height) return;
    char next[27]{};
    snprintf(next, sizeof(next), "%s", text);
    if (drawn_[slot] && !strcmp(next, current_[slot]) && colors_[slot] == color) return;
    memcpy(current_[slot], next, sizeof(next));
    drawn_[slot] = true;
    colors_[slot] = color;
    for (uint8_t row = 0; row < 8; ++row) paint(y + row, next, color, row);
  }

  void drawRGB(const uint8_t *rgb) {
    const uint8_t columns[]{0, 0, 0, width - 1};
    const uint8_t rows[]{0, 24, 0, 24 + height - 1};
    command(0x2a, columns, sizeof(columns));
    command(0x2b, rows, sizeof(rows));
    SPI.beginTransaction(SPISettings(80000000, MSBFIRST, SPI_MODE0));
    digitalWrite(cs, LOW);
    digitalWrite(dc, LOW);
    SPI.transfer(0x2c);
    digitalWrite(dc, HIGH);
    uint8_t pixels[2 * width];
    for (unsigned y = 0; y < height; ++y) {
      for (unsigned x = 0; x < width; ++x) {
        uint16_t color = ((rgb[0] & 0xf8u) << 8) | ((rgb[1] & 0xfcu) << 3) | (rgb[2] >> 3);
        rgb += 3;
        pixels[2*x] = color >> 8;
        pixels[2*x+1] = color & 255;
      }
      SPI.writeBytes(pixels, sizeof(pixels));
    }
    digitalWrite(cs, HIGH);
    SPI.endTransaction();
  }

 private:
  static constexpr uint16_t darkBackground = 0x0000;
  static constexpr uint16_t darkBacklightDuty = 128;  // 9-bit backlight PWM
  static constexpr uint8_t width = 160, height = 80;
  static constexpr int cs = 33, dc = 34, reset = 37, backlight = 38;
  char current_[5][27]{};
  uint16_t colors_[5]{};
  bool drawn_[5]{};

  static uint8_t column(char c, size_t x) {
    static const uint8_t font[36][5] = {
      {0x3e,0x51,0x49,0x45,0x3e},{0x00,0x42,0x7f,0x40,0x00},{0x42,0x61,0x51,0x49,0x46},
      {0x21,0x41,0x45,0x4b,0x31},{0x18,0x14,0x12,0x7f,0x10},{0x27,0x45,0x45,0x45,0x39},
      {0x3c,0x4a,0x49,0x49,0x30},{0x01,0x71,0x09,0x05,0x03},{0x36,0x49,0x49,0x49,0x36},
      {0x06,0x49,0x49,0x29,0x1e},{0x7e,0x11,0x11,0x11,0x7e},{0x7f,0x49,0x49,0x49,0x36},
      {0x3e,0x41,0x41,0x41,0x22},{0x7f,0x41,0x41,0x22,0x1c},{0x7f,0x49,0x49,0x49,0x41},
      {0x7f,0x09,0x09,0x09,0x01},{0x3e,0x41,0x49,0x49,0x7a},{0x7f,0x08,0x08,0x08,0x7f},
      {0x00,0x41,0x7f,0x41,0x00},{0x20,0x40,0x41,0x3f,0x01},{0x7f,0x08,0x14,0x22,0x41},
      {0x7f,0x40,0x40,0x40,0x40},{0x7f,0x02,0x0c,0x02,0x7f},{0x7f,0x04,0x08,0x10,0x7f},
      {0x3e,0x41,0x41,0x41,0x3e},{0x7f,0x09,0x09,0x09,0x06},{0x3e,0x41,0x51,0x21,0x5e},
      {0x7f,0x09,0x19,0x29,0x46},{0x46,0x49,0x49,0x49,0x31},{0x01,0x01,0x7f,0x01,0x01},
      {0x3f,0x40,0x40,0x40,0x3f},{0x1f,0x20,0x40,0x20,0x1f},{0x3f,0x40,0x38,0x40,0x3f},
      {0x63,0x14,0x08,0x14,0x63},{0x07,0x08,0x70,0x08,0x07},{0x61,0x51,0x49,0x45,0x43},
    };
    if (c >= 'a' && c <= 'z') c -= 'a' - 'A';
    if (c >= '0' && c <= '9') return font[c - '0'][x];
    if (c >= 'A' && c <= 'Z') return font[10 + c - 'A'][x];
    if (c == '-') return 0x08;
    if (c == '_') return 0x40;
    if (c == ':' && x == 2) return 0x24;
    if (c == '.' && x == 2) return 0x40;
    return 0;
  }

  static void command(uint8_t op, const uint8_t *data = nullptr, size_t size = 0) {
    SPI.beginTransaction(SPISettings(80000000, MSBFIRST, SPI_MODE0));
    digitalWrite(cs, LOW);
    digitalWrite(dc, LOW);
    SPI.transfer(op);
    digitalWrite(dc, HIGH);
    if (size) SPI.writeBytes(data, size);
    digitalWrite(cs, HIGH);
    SPI.endTransaction();
  }

  static void fill(uint8_t columns, uint8_t rows, uint8_t offset, uint16_t color) {
    const uint8_t colLimits[4] = {0, 0, 0, uint8_t(columns - 1)};
    const uint8_t rowLimits[4] = {0, offset, 0, uint8_t(offset + rows - 1)};
    command(0x2a, colLimits, sizeof(colLimits));
    command(0x2b, rowLimits, sizeof(rowLimits));
    static_assert(darkBackground == 0, "Blank pixels must match the dark background");
    uint8_t pixels[2 * width]{};
    for (size_t col = 0; col < columns; ++col) {
      pixels[2 * col] = color >> 8;
      pixels[2 * col + 1] = color & 255;
    }
    SPI.beginTransaction(SPISettings(80000000, MSBFIRST, SPI_MODE0));
    digitalWrite(cs, LOW);
    digitalWrite(dc, LOW);
    SPI.transfer(0x2c);
    digitalWrite(dc, HIGH);
    for (size_t row = 0; row < rows; ++row) SPI.writeBytes(pixels, 2 * columns);
    digitalWrite(cs, HIGH);
    SPI.endTransaction();
  }

  static void paint(uint8_t y, const char *text, uint16_t color, uint8_t fontRow = 7) {
    const uint8_t cols[4] = {0, 0, 0, width - 1};
    const uint8_t addressedRow = y + 24;
    const uint8_t rows[4] = {0, addressedRow, 0, addressedRow};
    static_assert(darkBackground == 0, "Blank pixels must match the dark background");
    uint8_t pixels[2 * width]{};
    for (size_t i = 0; text[i] && i < width / 6; ++i) {
      for (size_t x = 0; x < 5; ++x) {
        if (column(text[i], x) & (1u << fontRow)) {
          pixels[2 * (i * 6 + x)] = color >> 8;
          pixels[2 * (i * 6 + x) + 1] = color & 255;
        }
      }
    }
    command(0x2a, cols, sizeof(cols));
    command(0x2b, rows, sizeof(rows));
    command(0x2c, pixels, sizeof(pixels));
  }
};
