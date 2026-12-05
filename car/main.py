# Voice Car: code for the PicoBricks robot car (MicroPython, Raspberry Pi Pico).
#
# Talks to the phone app over the HC-05 Bluetooth module, one line of text per command.
# Plain words (forward, backward, left, right, stop) also work, so other apps still drive it.
#
# Needs PicoBricks' own picobricks.py on the Pico next to this file.
# Pins: HC-05 on UART0 (GP0 TX, GP1 RX; PicoBricks' example says GP8/GP9), motor driver
# and OLED on I2C0 (GP4 SDA, GP5 SCL), RGB LED GP6, buzzer GP20, ultrasonic TRIG GP15 /
# ECHO GP14. IR remote off (its receiver shares GP0 with the HC-05).

import time
import random
from machine import Pin, I2C, PWM, UART, time_pulse_us
from picobricks import SSD1306_I2C, WS2812, NEC_16, IR_RX, MotorDriver

VERSION = "1"

# ---------------- tuning ----------------
GUARD_CM = 15          # stop when driving forward this close to something
WANDER_CM = 25         # wander mode turns away at this distance
FOLLOW_NEAR = 14       # follow mode backs off closer than this
FOLLOW_FAR = 28        # and drives on further than this
FOLLOW_LOST = 90       # nothing in front: wait
DEADMAN_MS = 2500      # the app pings every second; stop if it goes quiet
# Tested on the car 2026-12-04: at PWM 51 (MicroBlocks' "speed 20", the user's IR car)
# stop worked every time; at higher power the motor driver chip froze with the wheels
# running until the battery was switched off.
# Speed test 2026-12-05 on a USB power bank, wheels in the air, 5 forward/stop presses
# per step: PWM 89 stopped every time, PWM 102 froze the chip. So 100% here = PWM 89.
# Raise MAX_PWM only after fixing the electrical noise (e.g. capacitors on the motors).
MAX_PWM = 89
TURN_PWM = 200

# ---------------- hardware ----------------
# 100 kHz, not 400: the motor driver kept missing messages (ETIMEDOUT) at 400 kHz with the
# motors running, and while it misses them it keeps running the last command.
I2C_FREQ = 100000


def make_i2c():
    # A full screen is ~1 KB, about 90 ms at 100 kHz: longer than the default 50 ms
    # limit, which made every screen update fail (no eyes). Allow 200 ms.
    return I2C(0, scl=Pin(5), sda=Pin(4), freq=I2C_FREQ, timeout=200000)


i2c = make_i2c()
motor = MotorDriver(i2c)
try:
    oled = SSD1306_I2C(128, 64, i2c, addr=0x3C)
    screen_error = None
except Exception as e:
    oled = None
    screen_error = e
rgb = WS2812(num_leds=1, pin_num=6, brightness=0.4)
buzzer = PWM(Pin(20))
buzzer.duty_u16(0)
trig = Pin(15, Pin.OUT)
echo = Pin(14, Pin.IN)
# This board's WIRELESS slot is on UART0: GP0 (to HC-05) and GP1 (from HC-05), found by
# testing on the car 2026-12-04. PicoBricks' example code says GP8/GP9, which is wrong here.
bt = UART(0, baudrate=9600, tx=Pin(0), rx=Pin(1))

# ---------------- state ----------------
speed = 100            # percent of MAX_PWM
move = "stop"          # what the wheels are doing
mode = "manual"        # manual, wander, follow
guard = True
dist = 999
pinged = False         # the Voice Car app is connected and pinging
last_rx = time.ticks_ms()


def now():
    return time.ticks_ms()


def since(t):
    return time.ticks_diff(time.ticks_ms(), t)


def log(*a):
    # Goes to the USB console only (seen when plugged into the Mac).
    try:
        print("%7d" % (time.ticks_ms() % 10000000), *a)
    except Exception:
        pass


def send(line):
    try:
        bt.write(line + "\n")
    except Exception:
        pass


# ---------------- motors ----------------
def pwm_for(pct):
    if pct <= 0:
        return 0
    return int(MAX_PWM * min(pct, 100) / 100)


# Soft start and soft stop. On the car (2026-12-04) the Bluetooth link dropped at "stop"
# and the wheels kept turning: an instant full-to-zero stop kicks a voltage spike back
# into the supply. Motors now ramp up over RAMP_MS and down over STOP_MS, and the
# command is re-sent every REFRESH_MS in case the motor driver missed or lost one.
RAMP_MS = 300
STOP_MS = 120
REFRESH_MS = 1000       # re-send the command once a second, not four times
STEP_MS = 60            # ramp in a few steps: every message is a chance for the driver to miss one


class Motors:
    target = [(0, 0), (0, 0)]      # (pwm, direction) for motor 1 and 2
    now_pwm = [0, 0]
    now_dir = [0, 0]
    last = 0
    written = 0
    errors = 0

    def set(self, m1, m2):
        self.target = [m1, m2]
        log("motors ->", m1, m2)

    def write(self):
        self.written = now()
        for i in (0, 1):
            for attempt in range(3):
                pwm = self.now_pwm[i]
                # Stop exactly as PicoBricks does: speed 0 with direction 0. "Speed 0,
                # direction 1" left the wheels running on the car (2026-12-04).
                d = self.now_dir[i] if pwm > 0 else 0
                try:
                    motor.dc(i + 1, pwm, d)
                    break
                except OSError as e:
                    self.errors += 1
                    log("motor driver write failed:", e, "try", attempt + 1)
                    recover_bus()
            time.sleep_ms(2)   # give the driver's own chip a moment between the two motors

    def tick(self):
        if since(self.last) < STEP_MS:
            return
        self.last = now()
        step = max(1, 255 * STEP_MS // RAMP_MS)
        down = max(1, 255 * STEP_MS // STOP_MS)
        changed = False
        for i in (0, 1):
            pwm, d = self.target[i]
            if d != self.now_dir[i] and self.now_pwm[i] > 0:
                pwm = 0                      # slow to a stop before reversing
            elif d != self.now_dir[i]:
                self.now_dir[i] = d
                changed = True
            cur = self.now_pwm[i]
            if cur < pwm:
                cur = min(pwm, cur + step)
            elif cur > pwm:
                cur = max(pwm, cur - down)
            if cur != self.now_pwm[i]:
                self.now_pwm[i] = cur
                changed = True
        if changed or since(self.written) >= REFRESH_MS:
            self.write()


motors = Motors()


def recover_bus():
    # If a chip on the bus got stuck mid-message it can hold the data line low.
    # Clock it free, then start the bus again.
    global i2c
    try:
        scl = Pin(5, Pin.OUT, value=1)
        Pin(4, Pin.IN, Pin.PULL_UP)
        for _ in range(9):
            scl.value(0); time.sleep_us(10); scl.value(1); time.sleep_us(10)
        i2c = make_i2c()
        motor.i2c = i2c
        if oled is not None:
            oled.i2c = i2c
    except Exception as e:
        log("bus recovery failed:", e)
    time.sleep_ms(3)


def set_wheels(cmd):
    s = pwm_for(speed)
    t = s                  # turning slower than this barely moves on the safe power
    # Motors are mounted mirror-image: forward runs motor 1 one way and motor 2 the
    # other (matches the user's working MicroBlocks IR car: 2 = M1 back, M2 fwd).
    if cmd == "forward":
        motors.set((s, 1), (s, 0))
    elif cmd == "backward":
        motors.set((s, 0), (s, 1))
    elif cmd == "right":
        motors.set((t, 0), (t, 0))
    elif cmd == "left":
        motors.set((t, 1), (t, 1))
    else:
        motors.set((0, 0), (0, 0))


def drive(cmd):
    global move
    if cmd == move:
        return
    move = cmd
    set_wheels(cmd)
    auto_lights()
    screen.dirty = True
    send("MOVE " + cmd)


def set_speed(pct):
    global speed
    speed = max(50, min(100, int(pct)))   # below half of the safe power the wheels don't turn
    set_wheels(move)
    screen.dirty = True
    send("SPEED %d" % speed)


def set_mode(m):
    global mode
    mode = m
    wander.state = "fwd"
    if m == "manual":
        drive("stop")
    screen.dirty = True
    send("MODE " + m)


# ---------------- sound (plays in the background) ----------------
SOUNDS = {
    "beep":  [(1000, 120)],
    "horn":  [(440, 180), (0, 60), (440, 380)],
    "siren": [(700, 260), (950, 260)] * 4,
    "tune":  [(392, 140), (523, 140), (659, 140), (784, 280), (0, 80), (659, 140), (784, 500)],
    "sad":   [(440, 260), (392, 260), (330, 600)],
    "happy": [(523, 100), (659, 100), (784, 100), (1047, 220)],
    "alert": [(1400, 90), (0, 60), (1400, 90), (0, 60), (1400, 90)],
    "hello": [(784, 90), (1047, 160)],
}


class Sound:
    queue = []
    until = 0

    def play(self, name):
        if name in SOUNDS:
            self.queue = list(SOUNDS[name])
            self.until = now()

    def tick(self):
        if time.ticks_diff(now(), self.until) < 0:
            return
        if not self.queue:
            buzzer.duty_u16(0)
            return
        f, ms = self.queue.pop(0)
        if f:
            buzzer.freq(f)
            buzzer.duty_u16(32768)   # half duty = loudest for the buzzer (PicoBricks' 2000 is very quiet)
        else:
            buzzer.duty_u16(0)
        self.until = time.ticks_add(now(), ms)


sound = Sound()


# ---------------- lights ----------------
COLOURS = {
    "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255), "yellow": (255, 200, 0),
    "orange": (255, 90, 0), "purple": (150, 0, 255), "pink": (255, 40, 120),
    "white": (255, 255, 255), "cyan": (0, 255, 255), "off": (0, 0, 0),
}
MOVE_COLOURS = {"forward": "green", "backward": "red", "right": "blue", "left": "yellow", "stop": "off"}


class Lights:
    style = "auto"      # auto (by direction), fixed, party
    colour = (0, 0, 0)
    hue = 0
    last = 0

    def set(self, c):
        if c != self.colour:
            self.colour = c
            rgb.pixels_fill(c)
            rgb.pixels_show()

    def tick(self):
        if self.style == "party" and since(self.last) >= 40:
            self.last = now()
            self.hue = (self.hue + 6) % 256
            self.set(rgb.wheel(self.hue))


lights = Lights()


def auto_lights():
    if lights.style == "auto":
        lights.set(COLOURS[MOVE_COLOURS.get(move, "off")])


def set_lights(word):
    if word == "party":
        lights.style = "party"
    elif word == "auto":
        lights.style = "auto"
        auto_lights()
    elif word in COLOURS:
        lights.style = "fixed"
        lights.set(COLOURS[word])
    send("LIGHTS " + word)


# ---------------- screen: eyes, messages, status ----------------
HEART = ["01100110", "11111111", "11111111", "11111111", "01111110", "00111100", "00011000"]
FACES = ("happy", "sad", "angry", "sleepy", "surprised", "love", "normal")


class Screen:
    dirty = True
    face = "happy"
    face_until = 0       # a chosen face holds for a while, then back to happy
    message = None
    message_until = 0
    blink_at = 0
    blinking = False
    last_draw = 0
    shown_dist = 999

    def set_face(self, f, ms=6000):
        self.face = f
        self.face_until = time.ticks_add(now(), ms)
        self.dirty = True

    def say(self, text):
        self.message = text[:96]
        ms = max(4000, min(12000, len(text) * 250))
        self.message_until = time.ticks_add(now(), ms)
        self.dirty = True

    def tick(self):
        if oled is None:
            return
        t = now()
        if self.message and time.ticks_diff(t, self.message_until) >= 0:
            self.message = None
            self.dirty = True
        if self.face != "happy" and time.ticks_diff(t, self.face_until) >= 0:
            self.face = "happy"
            self.dirty = True
        # blink every few seconds when idle
        if not self.blinking and time.ticks_diff(t, self.blink_at) >= 0:
            self.blinking = True
            self.blink_at = time.ticks_add(t, 140)
            self.dirty = True
        elif self.blinking and time.ticks_diff(t, self.blink_at) >= 0:
            self.blinking = False
            self.blink_at = time.ticks_add(t, 2500 + random.getrandbits(12))
            self.dirty = True
        if abs(dist - self.shown_dist) >= 2 and since(self.last_draw) > 1000:
            self.dirty = True
        # The screen shares the motor driver's bus: redraw less often while driving.
        gap = 150 if move == "stop" else 400
        if self.dirty and since(self.last_draw) >= gap:
            self.draw()

    def draw(self):
        self.dirty = False
        self.last_draw = now()
        self.shown_dist = dist
        o = oled
        o.fill(0)
        if self.message:
            words, line, y = self.message.split(), "", 0
            for w in words:
                if len(line) + len(w) + (1 if line else 0) > 16:
                    o.text(line, 0, y); y += 10; line = w
                else:
                    line = (line + " " + w) if line else w
            if line:
                o.text(line, 0, y)
        else:
            self.eyes()
        status = "%d%%" % speed
        if mode != "manual":
            status += " " + mode.upper()
        status += " " + ("--" if dist >= 999 else "%dcm" % dist)
        o.text(status[:16], 0, 56)
        try:
            o.show()
        except OSError:
            pass

    def eyes(self):
        o = oled
        lx = {"left": -10, "right": 10}.get(move, 0)
        ly = 5 if move == "backward" else 0
        face = "sleepy" if self.blinking else self.face
        for side, cx in ((-1, 38), (1, 90)):
            x, y, w, h = cx - 14 + lx, 10 + ly, 28, 30
            if face == "love":
                for r, row in enumerate(HEART):
                    for c, bit in enumerate(row):
                        if bit == "1":
                            o.fill_rect(cx - 12 + lx + c * 3, 14 + ly + r * 3, 3, 3, 1)
                continue
            if face == "sleepy":
                o.fill_rect(x, y + 20, w, 5, 1)
                continue
            if face == "surprised":
                o.rect(x - 3, y - 3, w + 6, h + 6, 1)
                o.fill_rect(cx - 6 + lx, y + 9, 12, 12, 1)
                continue
            o.fill_rect(x, y, w, h, 1)
            round_corners(o, x, y, w, h, 6)
            if face == "happy":
                # an arch: round top, hollow underneath
                round_corners(o, x, y, w, h, 12, bottom=False)
                o.fill_rect(x, y + 20, w, h - 20, 0)
                o.fill_rect(x + 7, y + 12, w - 14, 8, 0)
                round_corners(o, x + 7, y + 12, w - 14, 16, 4, bottom=False, colour=1)
            elif face in ("sad", "angry"):
                outer = face == "sad"
                for r in range(14):
                    cut = 14 - r
                    left_side = (side < 0) == outer
                    o.hline(x if left_side else x + w - cut, y + r, cut, 0)


def round_corners(o, x, y, w, h, r, bottom=True, colour=0):
    # Paint over the corners with a curve of radius r (colour 0 rounds a filled shape;
    # colour 1 rounds a hole's top corners back in).
    for i in range(r):
        d = r - i
        cut = r - int((r * r - d * d) ** 0.5 + 0.5)
        if cut <= 0:
            continue
        if colour:
            o.fill_rect(x, y + i, cut, 1, 1)
            o.fill_rect(x + w - cut, y + i, cut, 1, 1)
            continue
        o.hline(x, y + i, cut, 0)
        o.hline(x + w - cut, y + i, cut, 0)
        if bottom:
            o.hline(x, y + h - 1 - i, cut, 0)
            o.hline(x + w - cut, y + h - 1 - i, cut, 0)


screen = Screen()


# ---------------- distance sensor ----------------
def measure():
    trig.low(); time.sleep_us(2)
    trig.high(); time.sleep_us(10)
    trig.low()
    try:
        d = time_pulse_us(echo, 1, 25000)
    except OSError:
        return 999
    if d <= 0:
        return 999
    cm = int(d * 0.0343 / 2)
    return cm if 2 <= cm < 400 else 999


# ---------------- self-driving modes ----------------
class Wander:
    state = "fwd"
    until = 0

    def tick(self):
        t = now()
        if self.state == "fwd":
            if dist < WANDER_CM:
                self.state, self.until = "back", time.ticks_add(t, 400)
                drive("backward")
                screen.set_face("surprised", 1200)
            else:
                drive("forward")
        elif time.ticks_diff(t, self.until) >= 0:
            if self.state == "back":
                self.state = "turn"
                self.until = time.ticks_add(t, 300 + random.getrandbits(9))
                drive("left" if random.getrandbits(1) else "right")
            else:
                self.state = "fwd"


wander = Wander()


def follow_tick():
    if dist >= FOLLOW_LOST:
        drive("stop")
    elif dist > FOLLOW_FAR:
        drive("forward")
    elif dist < FOLLOW_NEAR:
        drive("backward")
    else:
        drive("stop")


# ---------------- commands ----------------
def direction_in(text):
    # Same word matching as PicoBricks' own voice car code, so their app still works.
    if text in ("f", "b", "l", "r", "s"):
        return {"f": "forward", "b": "backward", "l": "left", "r": "right", "s": "stop"}[text]
    found = None
    for w in text.split():
        if "ileri" in w or "forward" in w:
            found = "forward"
        elif "geri" in w or "backward" in w or ("back" in w and "play" not in w):
            found = "backward"
        elif "sag" in w or "right" in w:
            found = "right"
        elif "sol" in w or "left" in w:
            found = "left"
        elif "dur" in w or "stop" in w:
            found = "stop"
    return found


def handle(line):
    global pinged, last_rx, guard
    raw = line.strip()
    text = raw.lower()
    if not text:
        return
    last_rx = now()
    if text == "ping":
        pinged = True
        return
    log("got:", text)
    words = text.split()
    first, rest = words[0], words[1:]
    arg = rest[0] if rest else ""

    if first == "hello":
        pinged = True
        send("HELLO voicecar %s up=%d" % (VERSION, time.ticks_ms() // 1000))
        send("SPEED %d" % speed)
        send("MODE " + mode)
        sound.play("hello")
        screen.set_face("love", 2500)
    elif first == "say":
        screen.say(raw[4:])
    elif first == "speed" and arg:
        try:
            set_speed(int(float(arg)))
        except ValueError:
            pass
    elif first == "faster":
        set_speed(speed + 10)
    elif first == "slower":
        set_speed(speed - 10)
    elif first == "lights" and arg:
        set_lights(arg)
    elif first == "sound" and arg:
        sound.play(arg)
    elif first == "face" and arg in FACES:
        screen.set_face(arg)
    elif first == "mode" and arg in ("manual", "wander", "follow"):
        set_mode(arg)
    elif first == "guard" and arg in ("on", "off"):
        guard = arg == "on"
        send("GUARD " + arg)
    else:
        d = direction_in(text)
        if d:
            if mode != "manual":
                set_mode("manual")
            drive(d)


# ---------------- IR remote (same keys as PicoBricks' example, plus extras) ----------------
ir_code = None


def on_ir(data, addr, ctrl):
    global ir_code
    if data > 0:
        ir_code = data


# The IR receiver is also on GP0, which the Bluetooth module uses on this board,
# so the IR remote is switched off. Set IR_PIN to a free pin if the receiver is moved.
IR_PIN = None
if IR_PIN is not None:
    try:
        NEC_16(Pin(IR_PIN, Pin.IN), on_ir)
    except Exception:
        pass

IR_KEYS = {
    IR_RX.number_2: "forward", IR_RX.number_up: "forward",
    IR_RX.number_8: "backward", IR_RX.number_down: "backward",
    IR_RX.number_4: "left", IR_RX.number_left: "left",
    IR_RX.number_6: "right", IR_RX.number_right: "right",
    IR_RX.number_5: "stop", IR_RX.number_ok: "stop", IR_RX.number_0: "stop",
    IR_RX.number_1: "sound horn", IR_RX.number_3: "lights party",
    IR_RX.number_7: "mode wander", IR_RX.number_9: "mode follow",
    IR_RX.number_star: "slower", IR_RX.number_sharp: "faster",
}


# ---------------- main loop ----------------
def step(state={"buf": "", "dist_at": 0, "sent_dist": -1, "sent_at": 0}):
    global dist, ir_code, pinged
    # Bluetooth lines
    while bt.any():
        b = bt.read(1)
        if not b:
            break
        c = chr(b[0])
        if c in "\r\n":
            handle(state["buf"])
            state["buf"] = ""
        elif 32 <= b[0] < 127:
            state["buf"] += c
            if len(state["buf"]) > 120:
                state["buf"] = ""
    # IR remote
    if ir_code is not None:
        code, ir_code = ir_code, None
        if code in IR_KEYS:
            pinged = False   # the remote is in charge, so no phone pings to expect
            handle(IR_KEYS[code])
    # distance
    if since(state["dist_at"]) >= 60:
        state["dist_at"] = now()
        dist = measure()
        if pinged and (abs(dist - state["sent_dist"]) >= 2 or since(state["sent_at"]) > 1000) and since(state["sent_at"]) >= 200:
            send("DIST %d" % dist)
            state["sent_dist"], state["sent_at"] = dist, now()
    # self-driving and safety
    if mode == "wander":
        wander.tick()
    elif mode == "follow":
        follow_tick()
    elif guard and move == "forward" and dist < GUARD_CM:
        drive("stop")
        sound.play("alert")
        screen.set_face("surprised", 2000)
        send("EVENT obstacle %d" % dist)
    if pinged and move != "stop" and since(last_rx) > DEADMAN_MS:
        set_mode("manual")
        drive("stop")
        sound.play("sad")
        screen.set_face("sad", 3000)
        send("EVENT link-lost")
        log("phone went quiet: stopped")
    motors.tick()
    if since(state.get("beat", 0)) >= 5000:
        state["beat"] = now()
        log("alive: move", move, "pwm", motors.now_pwm, "dist", dist, "driver errors", motors.errors)
    sound.tick()
    lights.tick()
    screen.tick()


def run():
    log("boot: Voice Car", VERSION)
    if screen_error is not None:
        log("screen not working:", screen_error)
    drive("stop")
    set_wheels("stop")
    motors.now_pwm = [0, 0]
    motors.write()          # the motor driver may still be running from before a restart
    lights.set((0, 0, 0))
    sound.play("happy")
    screen.say("Voice Car ready")
    send("HELLO voicecar %s up=%d" % (VERSION, time.ticks_ms() // 1000))
    try:
        while True:
            try:
                step()
            except Exception as e:
                print("error:", e)
            time.sleep_ms(5)
    finally:
        set_wheels("stop")
        motors.now_pwm = [0, 0]
        motors.write()
        buzzer.duty_u16(0)


if __name__ == "__main__":
    run()
