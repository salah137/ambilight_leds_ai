#include <FastLED.h>

#define NUM_LEDS    30      
#define DATA_PIN    25
#define COLOR_ORDER GRB
#define CHIPSET     WS2812B

CRGB leds[NUM_LEDS];

const byte HEADER_1 = 0xFF;
const byte HEADER_2 = 0xA5;
const int  FRAME_SIZE = 2 + NUM_LEDS * 3;

void setup() {
  Serial.setRxBufferSize(1024);
  Serial.begin(921600);                   

  FastLED.addLeds<CHIPSET, DATA_PIN, COLOR_ORDER>(leds, NUM_LEDS);
  FastLED.setBrightness(200);

  fill_solid(leds, NUM_LEDS, CRGB::Red);   FastLED.show(); delay(300);
  fill_solid(leds, NUM_LEDS, CRGB::Green); FastLED.show(); delay(300);
  fill_solid(leds, NUM_LEDS, CRGB::Blue);  FastLED.show(); delay(300);
  fill_solid(leds, NUM_LEDS, CRGB::Black); FastLED.show();
}

void loop() {
  bool gotFrame = false;

  
  while (Serial.available() >= FRAME_SIZE) {
    if (Serial.peek() != HEADER_1) { Serial.read(); continue; }
    Serial.read();
    if (Serial.peek() != HEADER_2) continue;
    Serial.read();
    Serial.readBytes((char*)leds, NUM_LEDS * 3);
    gotFrame = true;
  }

  if (gotFrame) FastLED.show();
}