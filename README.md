# Ambilight AI

A DIY, AI-assisted Ambilight for Windows. A Python script captures your screen, uses a small neural network (MobileNetV3-Small) to work out which parts of the image matter most, and streams the resulting colors over USB serial to an **ESP32** driving a **WS2812B** LED strip. It also reacts to **system audio**, so the lights pulse with loudness and flash on sudden sounds (explosions, gunshots, drops).

## Features

- **Screen capture at up to 60 FPS** using `mss`, downscaled to 320x180 for speed
- **AI saliency weighting**: MobileNetV3-Small feature maps decide which regions drive the LED colors, so bright, busy, or interesting areas count more than flat backgrounds. Runs in a background thread (15 FPS) so it never slows down the main loop
- **Saturation boost** for vivid colors
- **Fast attack, slow release smoothing** for responsive but flicker-free lighting
- **Mouse cursor tracking**: the cursor is drawn into the frame and weighted, so LEDs near it react
- **Audio reactivity** via WASAPI loopback: loudness envelope sets brightness, sudden spikes add a brightness and white flash
- **Live preview window** showing the captured frame and the LED colors around it
- **Binary serial protocol at 921600 baud**, with frame dropping so the host never blocks
- **Auto-detects the ESP32 serial port** (CP210x, CH340, FTDI, etc.)
- LEDs are turned off cleanly on exit

## How it works

```
Screen -> mss grab -> resize 320x180 -> (+ cursor)
                                   |
                                   +--> MobileNetV3 saliency (background thread, 15 FPS)
                                   |
          zone weighting (saliency x saturation) per LED zone
                                   |
          saturation boost -> attack/release smoothing
                                   |
          audio modulation (loudness + flash)
                                   |
          serial frame -> ESP32 -> FastLED -> WS2812B strip
```

Each LED is assigned a rectangular zone along the edge of the screen. The color for a zone is a weighted average of its pixels, where the weight is `(0.15 + saliency^AI_STRENGTH) * (0.4 + saturation) + cursor bonus`.

## Hardware

| Part | Notes |
|------|-------|
| ESP32 dev board | Any board with a USB-serial chip (CP210x / CH340 / FTDI) |
| WS2812B strip | Configured for 30 LEDs |
| 5V power supply | Size it for your strip (about 60 mA per LED at full white) |
| Optional but recommended | 330 ohm resistor on the data line, 1000 uF capacitor across 5V/GND, 3.3V to 5V level shifter |

### Wiring

| Strip | ESP32 / supply |
|-------|----------------|
| DIN | GPIO 25 (via 330 ohm resistor) |
| 5V | 5V supply |
| GND | Supply GND **and** ESP32 GND (common ground is required) |

### Default layout (22 screen LEDs + 8 unused)

```
        top: 7
   +------------------+
   |                  |
 L |                  | R
 e |                  | i
 f |                  | g
 t |                  | h
 4 |                  | t
   |                  | 4
   +------------------+
       bottom: 7
```

The strip runs clockwise: **top (left to right) -> right (top to bottom) -> bottom (right to left) -> left (bottom to top)**. LEDs beyond the screen count (`STRIP_LEDS - sum(LED_COUNTS)`) are sent as black.

## Firmware (ESP32)

1. Install the ESP32 board package and the **FastLED** library in the Arduino IDE.
2. Open the firmware sketch and check the settings:
   ```cpp
   #define NUM_LEDS    30      // must equal STRIP_LEDS in the Python script
   #define DATA_PIN    25
   #define COLOR_ORDER GRB
   #define CHIPSET     WS2812B
   ```
3. Upload it. On boot the strip flashes red, green, blue, then goes dark. That confirms the wiring and color order.

### Serial protocol

One frame per update:

| Bytes | Content |
|-------|---------|
| 1 | `0xFF` (header 1) |
| 1 | `0xA5` (header 2) |
| 3 x N | R, G, B for each LED (N = `STRIP_LEDS`) |

For 30 LEDs that is 92 bytes per frame. The firmware resynchronizes on the header if bytes are lost, and only the newest frame is shown.

## Installation (host)

Requires **Windows 10/11** (it uses the Windows API for DPI awareness, cursor position, timer resolution and WASAPI loopback audio) and **Python 3.9+**.

```bash
pip install numpy opencv-python mss pyserial torch torchvision PyAudioWPatch
```

- `PyAudioWPatch` is optional. Without it, the script prints a message and runs with audio disabled.
- On first run, torchvision downloads the MobileNetV3-Small weights (internet needed once).
- A CUDA GPU is used automatically if available, but the CPU is fine for a 224x224 model at 15 FPS.

## Usage

1. Plug in the ESP32.
2. Run the script:
   ```bash
   python ambilight.py
   ```
3. Press **q** in the preview window or **Ctrl+C** to quit. The LEDs turn off on exit.

Expected startup output:

```
[INFO] Screen LEDs = 22 | Strip LEDs = 30 | Unused (black) = 8
[INFO] Running AI Inference on: cpu
[SUCCESS] Connected to ESP32 on COM5 @ 921600 baud
[AUDIO] Listening to: Speakers (Realtek Audio)
[RUNNING] Press 'q' in the preview window (or Ctrl+C).
```

The **white dot** in the preview marks LED #0, which helps you check the strip direction and start position.

## Configuration

All settings are constants at the top of the script.

### Strip and layout

| Setting | Default | Description |
|---------|---------|-------------|
| `PORT_SERIE` | `None` | Set e.g. `"COM5"` to skip auto-detection |
| `BAUD_RATE` | `921600` | Must match `Serial.begin()` in the firmware |
| `LED_COUNTS` | 7 / 4 / 7 / 4 | LEDs per side (top, right, bottom, left) |
| `STRIP_LEDS` | `30` | Total LEDs on the strip (must match firmware `NUM_LEDS`) |
| `REVERSE` | `False` | Flip the strip direction |
| `START_OFFSET` | `0` | Rotate where the strip starts (in LEDs) |

### Look and feel

| Setting | Default | Description |
|---------|---------|-------------|
| `BLEED_DEPTH` | `0.15` | How far into the screen each zone samples (fraction of the smaller dimension) |
| `SATURATION` | `1.6` | Color saturation multiplier |
| `ATTACK` | `0.85` | How fast LEDs brighten/change toward new colors (0 to 1) |
| `RELEASE` | `0.35` | How fast LEDs fade back (lower = smoother) |
| `AI_STRENGTH` | `2.0` | How strongly saliency affects color weighting |
| `BRIGHTNESS` | `1.0` | Global brightness multiplier |

### Performance

| Setting | Default | Description |
|---------|---------|-------------|
| `TARGET_FPS` | `60` | Frame cap |
| `AI_FPS` | `15` | Saliency update rate |
| `WORK_SIZE` | `(320, 180)` | Processing resolution |
| `SHOW_PREVIEW` | `True` | Disable for slightly lower CPU use |
| `PREVIEW_EVERY_N` | `3` | Draw the preview every N frames |

### Cursor

| Setting | Default | Description |
|---------|---------|-------------|
| `INCLUDE_CURSOR` | `True` | Include the mouse cursor in the analysis |
| `CURSOR_SIZE` | `14` | Cursor size in work-resolution pixels |
| `CURSOR_WEIGHT` | `1.5` | How strongly the cursor pulls LED colors |

### Audio

| Setting | Default | Description |
|---------|---------|-------------|
| `AUDIO_ENABLED` | `True` | Toggle audio reactivity |
| `AUDIO_MIN_BRIGHTNESS` | `0.55` | Brightness floor during silence |
| `AUDIO_SUDDEN_RATIO` | `2.2` | How much louder than the recent average counts as a sudden sound |
| `AUDIO_FLASH_DECAY` | `0.12` | Seconds for a flash to fade |
| `FLASH_BOOST` | `0.5` | Extra brightness on a flash |
| `FLASH_WHITE` | `0.25` | Amount of white mixed in on a flash |

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `No serial port found` | Check the USB cable (it must carry data), install the CP210x/CH340 driver, or set `PORT_SERIE` manually |
| `STRIP_LEDS is smaller than the screen LEDs` | Increase `STRIP_LEDS` or reduce `LED_COUNTS` |
| LEDs light up in the wrong order or location | Use `REVERSE` and `START_OFFSET`; watch the white dot in the preview |
| Wrong colors (e.g. red and green swapped) | Change `COLOR_ORDER` in the firmware (`GRB`, `RGB`, `BRG`) |
| Nothing lights up but the connection succeeds | Check common ground, 5V power, and that `DATA_PIN` matches your wiring |
| Random flicker or glitching | Add the 330 ohm resistor and capacitor, use a level shifter, shorten the data wire |
| Rear LEDs stay dark or flicker | Make sure firmware `NUM_LEDS` equals `STRIP_LEDS` |
| Audio disabled | Install `PyAudioWPatch`; it needs a WASAPI-capable output device |
| Laggy response | Lower `WORK_SIZE`, disable the preview, or raise `TARGET_FPS` only if your CPU keeps up |
| Capturing the wrong monitor | The script uses monitor 1 (`sct.monitors[1]`); change the index in the main loop |

## Project structure

```
ambilight_ai/
├── ambilight.py          # Host script (capture, AI, audio, serial)
└── firmware/
    └── firmware.ino      # ESP32 FastLED receiver
```

## Notes and limitations

- Windows only (WASAPI loopback, `ctypes.windll`).
- Protected (DRM) video content may capture as black on some setups.
- Only the primary monitor is captured.
- Make sure your power supply can handle the strip. At full white, 30 LEDs can draw about 1.8 A.

## Credits

- [FastLED](https://github.com/FastLED/FastLED)
- [MobileNetV3](https://arxiv.org/abs/1905.02244) via torchvision
- [mss](https://github.com/BoboTiG/python-mss), [OpenCV](https://opencv.org/), [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch)

## License

Add your preferred license here (e.g. MIT).
