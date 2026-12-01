import ctypes
import math
import sys
import threading
import time
from ctypes import wintypes

import cv2
import mss
import numpy as np
import serial
import serial.tools.list_ports
import torch
import torchvision.models as models
import torchvision.transforms as transforms

#WINDOWS: real pixels
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
try:
    ctypes.windll.winmm.timeBeginPeriod(1)
except Exception:
    pass


PORT_SERIE = None            
BAUD_RATE = 921600           

# Strip layout
LED_COUNTS = {"top": 7, "right": 4, "bottom": 7, "left": 4}   
STRIP_LEDS = 30             
REVERSE = False
START_OFFSET = 0

# Look & feel
BLEED_DEPTH = 0.15
SATURATION = 1.6
ATTACK = 0.85                
RELEASE = 0.35        
AI_STRENGTH = 2.0
BRIGHTNESS = 1.0
WORK_SIZE = (320, 180)

# Speed 
TARGET_FPS = 60              # frame cap (try 90 if your PC is fast)
AI_FPS = 15                 
SHOW_PREVIEW = True          
PREVIEW_EVERY_N = 3         

# Cursor 
INCLUDE_CURSOR = True
CURSOR_SIZE = 14
CURSOR_WEIGHT = 1.5

#Audio 
AUDIO_ENABLED = True
AUDIO_MIN_BRIGHTNESS = 0.55  
AUDIO_SUDDEN_RATIO = 2.2     
AUDIO_FLASH_DECAY = 0.12     # seconds for a flash to fade out
FLASH_BOOST = 0.5            # extra brightness on a sudden sound
FLASH_WHITE = 0.25           
# ==============================================================

HEADER_1 = 0xFF
HEADER_2 = 0xA5
ESP32_KEYWORDS = ("CP210", "CH340", "CH341", "USB-SERIAL", "USB SERIAL", "SILICON LABS", "FTDI", "ESP32")

SIDE_ORDER = ("top", "right", "bottom", "left")
NUM_LEDS = sum(LED_COUNTS[s] for s in SIDE_ORDER)
if STRIP_LEDS < NUM_LEDS:
    print(f"[ERROR] STRIP_LEDS ({STRIP_LEDS}) is smaller than the screen LEDs ({NUM_LEDS}).")
    sys.exit(1)
EXTRA_LEDS = STRIP_LEDS - NUM_LEDS
print(f"[INFO] Screen LEDs = {NUM_LEDS} | Strip LEDs = {STRIP_LEDS} | Unused (black) = {EXTRA_LEDS}")
print(f"[INFO] Firmware must have NUM_LEDS = {STRIP_LEDS} and Serial.begin({BAUD_RATE})")


# AUDIO 
class AudioReactor:
    """Listens to system audio. level = loudness (0..1), flash = sudden-sound impulse (0..1)."""

    def __init__(self):
        self.level = 0.0
        self.flash = 0.0
        self.ok = False
        self._avg = 0.01
        self._peak = 0.05
        self._last = time.perf_counter()
        self._p = None
        self._stream = None

    def start(self):
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            print("[AUDIO] PyAudioWPatch not installed -> audio disabled. Run: pip install PyAudioWPatch")
            return
        try:
            p = pyaudio.PyAudio()
            dev = p.get_default_wasapi_loopback()
            self._stream = p.open(
                format=pyaudio.paInt16,
                channels=int(dev["maxInputChannels"]),
                rate=int(dev["defaultSampleRate"]),
                input=True,
                input_device_index=dev["index"],
                frames_per_buffer=512,                 
                stream_callback=self._callback,
            )
            self._p = p
            self.ok = True
            print(f"[AUDIO] Listening to: {dev['name']}")
        except Exception as e:
            print(f"[AUDIO] Could not start loopback capture ({e}) -> audio disabled.")

    def _callback(self, in_data, frame_count, time_info, status):
        import pyaudiowpatch as pyaudio
        x = np.frombuffer(in_data, dtype=np.int16).astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
        now = time.perf_counter()
        dt = max(1e-3, now - self._last)
        self._last = now

        # Sudden sound
        base = max(self._avg, 0.01)
        if rms > 0.03 and rms > AUDIO_SUDDEN_RATIO * base:
            strength = min(1.0, (rms / base - AUDIO_SUDDEN_RATIO) / AUDIO_SUDDEN_RATIO + 0.4)
            self.flash = max(self.flash, strength)
        self.flash *= math.exp(-dt / AUDIO_FLASH_DECAY)


        self._avg += (rms - self._avg) * min(1.0, dt / 0.8)
        self._peak = max(rms, self._peak * math.exp(-dt / 6.0))
        norm = min(1.0, rms / max(self._peak, 0.05))

        # Loudness envelope: fast up, slower down
        tau = 0.05 if norm > self.level else 0.25
        self.level += (norm - self.level) * min(1.0, dt / tau)
        return (None, pyaudio.paContinue)

    def stop(self):
        try:
            if self._stream:
                self._stream.stop_stream()
                self._stream.close()
            if self._p:
                self._p.terminate()
        except Exception:
            pass


# CURSOR (Windows API) 
class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE),
                ("ptScreenPos", wintypes.POINT)]


def get_cursor():
    try:
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if ctypes.windll.user32.GetCursorInfo(ctypes.byref(ci)) and (ci.flags & 1):
            return ci.ptScreenPos.x, ci.ptScreenPos.y
    except Exception:
        pass
    return None


ARROW = np.array([(0, 0), (0, 16), (4, 12), (7, 19), (10, 18), (7, 11), (12, 11)], np.float32) / 19.0


def draw_cursor(frame, mask, pos, monitor):
    if pos is None:
        return
    w, h = WORK_SIZE
    cx = (pos[0] - monitor["left"]) * w / monitor["width"]
    cy = (pos[1] - monitor["top"]) * h / monitor["height"]
    if not (0 <= cx < w and 0 <= cy < h):
        return
    pts = np.round(ARROW * CURSOR_SIZE + (cx, cy)).astype(np.int32)
    cv2.fillPoly(frame, [pts], (255, 255, 255))
    cv2.polylines(frame, [pts], True, (0, 0, 0), 1)
    cv2.fillPoly(mask, [pts], 1.0)


# LAYOUT
def layout_sequence():
    seq = []
    for side in SIDE_ORDER:
        n = LED_COUNTS[side]
        seq += [(side, i, n) for i in range(n)]
    if REVERSE:
        seq.reverse()
    if START_OFFSET:
        k = START_OFFSET % len(seq)
        seq = seq[k:] + seq[:k]
    return seq


def side_box(side, i, n, w, h, d):
    if side == "top":
        x0, x1 = int(w * i / n), int(w * (i + 1) / n)
        return (x0, max(x1, x0 + 1), 0, d)
    if side == "right":
        y0, y1 = int(h * i / n), int(h * (i + 1) / n)
        return (w - d, w, y0, max(y1, y0 + 1))
    if side == "bottom":
        x1, x0 = int(w * (1 - i / n)), int(w * (1 - (i + 1) / n))
        return (x0, max(x1, x0 + 1), h - d, h)
    y1, y0 = int(h * (1 - i / n)), int(h * (1 - (i + 1) / n))
    return (0, d, y0, max(y1, y0 + 1))


SEQ = layout_sequence()


def build_zones(w, h):
    d = max(2, int(BLEED_DEPTH * min(w, h)))
    return [side_box(s, i, n, w, h, d) for s, i, n in SEQ]


def find_serial_port():
    ports = list(serial.tools.list_ports.comports())
    for p in ports:
        desc = f"{p.description} {p.manufacturer or ''}".upper()
        if any(k in desc for k in ESP32_KEYWORDS):
            return p.device
    if len(ports) == 1:
        return ports[0].device
    return None


# AI MODEL 
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
print(f"[INFO] Running AI Inference on: {device}")
weights = models.MobileNet_V3_Small_Weights.DEFAULT
ai_model = models.mobilenet_v3_small(weights=weights).to(device).eval()
feature_extractor = ai_model.features

ai_transform = transforms.Compose([
    transforms.ToPILImage(),
    transforms.Resize((224, 224)),
    transforms.ToTensor(),
    transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
])


def compute_saliency(frame_rgb_small):
    h, w = frame_rgb_small.shape[:2]
    x = ai_transform(frame_rgb_small).unsqueeze(0).to(device)
    with torch.no_grad():
        feats = feature_extractor(x)
        sal = feats.abs().mean(dim=1)[0].cpu().numpy()
    sal = cv2.resize(sal, (w, h), interpolation=cv2.INTER_CUBIC)
    sal -= sal.min()
    sal /= (sal.max() + 1e-6)
    return sal.astype(np.float32)


class SaliencyWorker(threading.Thread):
    """Computes saliency in the background so the main loop never waits for the AI."""

    def __init__(self):
        super().__init__(daemon=True)
        self.saliency = np.ones((WORK_SIZE[1], WORK_SIZE[0]), np.float32)
        self._frame = None
        self._event = threading.Event()
        self._running = True

    def submit(self, frame):
        self._frame = frame.copy()
        self._event.set()

    def stop(self):
        self._running = False
        self._event.set()

    def run(self):
        period = 1.0 / AI_FPS
        while self._running:
            self._event.wait()
            self._event.clear()
            if not self._running or self._frame is None:
                break
            t0 = time.perf_counter()
            try:
                self.saliency = compute_saliency(self._frame)
            except Exception as e:
                print(f"[AI] error: {e}")
            left = period - (time.perf_counter() - t0)
            if left > 0:
                time.sleep(left)


def boost_saturation(rgb_row, factor):
    hsv = cv2.cvtColor(rgb_row, cv2.COLOR_RGB2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * factor, 0, 255)
    return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)


def zone_colors(frame, saliency, cursor_mask, zones):
    hsv_s = cv2.cvtColor(frame, cv2.COLOR_RGB2HSV)[:, :, 1].astype(np.float32) / 255.0
    weights_map = (0.15 + saliency ** AI_STRENGTH) * (0.4 + hsv_s) + CURSOR_WEIGHT * cursor_mask
    f32 = frame.astype(np.float32)
    out = np.zeros((1, len(zones), 3), np.uint8)
    for i, (x0, x1, y0, y1) in enumerate(zones):
        wgt = weights_map[y0:y1, x0:x1][..., None]
        px = f32[y0:y1, x0:x1]
        out[0, i] = np.clip((px * wgt).sum((0, 1)) / (wgt.sum() + 1e-6), 0, 255)
    return out


def draw_preview(frame, leds):
    pw, ph, m = 640, 360, 24
    canvas = np.zeros((ph + 2 * m, pw + 2 * m, 3), np.uint8)
    canvas[m:m + ph, m:m + pw] = cv2.resize(frame, (pw, ph))
    for k, ((side, i, n), color) in enumerate(zip(SEQ, leds[0])):
        c = (int(color[2]), int(color[1]), int(color[0]))
        x0, x1, y0, y1 = side_box(side, i, n, pw, ph, m)
        if side == "top":
            r = (m + x0, 0, m + x1, m - 2)
        elif side == "right":
            r = (m + pw + 2, m + y0, pw + 2 * m, m + y1)
        elif side == "bottom":
            r = (m + x0, m + ph + 2, m + x1, ph + 2 * m)
        else:
            r = (0, m + y0, m - 2, m + y1)
        cv2.rectangle(canvas, (r[0], r[1]), (r[2], r[3]), c, -1)
        if k == 0:
            cv2.circle(canvas, ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2), 3, (255, 255, 255), -1)
    return canvas


#SERIAL
port = PORT_SERIE or find_serial_port()
if port is None:
    print("[ERROR] No serial port found. Available:", [p.device for p in serial.tools.list_ports.comports()])
    sys.exit(1)
try:
    arduino = serial.Serial(port, BAUD_RATE, timeout=1, write_timeout=0.1)
    time.sleep(2)
    print(f"[SUCCESS] Connected to ESP32 on {port} @ {BAUD_RATE} baud")
except Exception as e:
    print(f"[ERROR] Cannot connect to {port}: {e}")
    sys.exit(1)

BLACK_PAD = bytes(3 * EXTRA_LEDS)

# START WORKERS
audio = AudioReactor()
if AUDIO_ENABLED:
    audio.start()
ai_worker = SaliencyWorker()
ai_worker.start()

# MAIN LOOP
try:
    with mss.mss() as sct:
        monitor = sct.monitors[1]
        zones = build_zones(*WORK_SIZE)
        smoothed = None
        frame_count = 0
        frame_dt = 1.0 / TARGET_FPS
        next_t = time.perf_counter()
        print("[RUNNING] Press 'q' in the preview window to quit (or Ctrl+C).")

        while True:
            shot = np.array(sct.grab(monitor))
            full_rgb = cv2.cvtColor(shot, cv2.COLOR_BGRA2RGB)
            small = cv2.resize(full_rgb, WORK_SIZE, interpolation=cv2.INTER_AREA)

            cursor_mask = np.zeros((WORK_SIZE[1], WORK_SIZE[0]), np.float32)
            if INCLUDE_CURSOR:
                draw_cursor(small, cursor_mask, get_cursor(), monitor)

            ai_worker.submit(small)                      # non-blocking
            saliency = ai_worker.saliency                # latest available result

            colors = zone_colors(small, saliency, cursor_mask, zones)
            colors = boost_saturation(colors, SATURATION).astype(np.float32)

            # Fast attack, slower release
            if smoothed is None:
                smoothed = colors
            else:
                a = np.where(colors > smoothed, ATTACK, RELEASE)
                smoothed = smoothed + (colors - smoothed) * a

            # Audio modulation (applied after smoothing so flashes are instant)
            out = smoothed * BRIGHTNESS
            if audio.ok:
                out = out * (AUDIO_MIN_BRIGHTNESS + (1.0 - AUDIO_MIN_BRIGHTNESS) * audio.level)
                f = audio.flash
                if f > 0.01:
                    out = out * (1.0 + f * FLASH_BOOST)
                    out = out + (255.0 - np.minimum(out, 255.0)) * f * FLASH_WHITE
            leds = np.clip(out, 0, 255).astype(np.uint8)

            payload = bytearray([HEADER_1, HEADER_2])
            payload.extend(leds[0].flatten().tobytes())
            payload.extend(BLACK_PAD)
            try:
                arduino.write(payload)
            except serial.SerialTimeoutException:
                pass                                     # skip this frame, never block
            except serial.SerialException as e:
                print(f"[ERROR] Serial connection lost: {e}")
                break

            frame_count += 1
            if SHOW_PREVIEW and frame_count % PREVIEW_EVERY_N == 0:
                cv2.imshow("Ambilight Local Engine",
                           cv2.cvtColor(draw_preview(small, leds), cv2.COLOR_RGB2BGR))
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

            # Frame pacing
            next_t += frame_dt
            wait = next_t - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            else:
                next_t = time.perf_counter()
except KeyboardInterrupt:
    pass
finally:
    ai_worker.stop()
    audio.stop()
    cv2.destroyAllWindows()
    try:
        arduino.write(bytearray([HEADER_1, HEADER_2]) + bytes(3 * STRIP_LEDS))   # LEDs off
    except Exception:
        pass
    arduino.close()
    try:
        ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        pass