# Voice Car

Drive a PicoBricks robot car with your voice from an Android phone. No app store install: it's a web page that runs in Chrome and talks to the car's HC-05 Bluetooth module directly.

**Open it:** https://bagsorbit.github.io/picobricks-voice-car/

Not made by or connected with Robotistan / PicoBricks.

## What you need

- A PicoBricks car with the HC-05 Bluetooth module in its WIRELESS slot (the kit's voice-controlled car project).
- An Android phone with Chrome 138 or newer. Chrome added Bluetooth serial on Android in mid-2025. iPhones can't do this.

## Driving it

1. Switch the car on. In Android **Settings → Bluetooth**, pair with **HC-05** (PIN **1234**, or **0000**).
2. Open the page in Chrome and tap **Connect car**, then pick HC-05.
3. Tap **Tap to talk** and say *forward*, *left*, *right*, *back*, *stop*.

Tip: in Chrome's ⋮ menu choose **Add to home screen**, so it opens like an app.

Things to say (the page's *What to say* section has the full list):

| Say | Does |
|---|---|
| forward · back · left · right · stop | drive |
| forward 3 seconds · a bit left | timed moves and nudges |
| spin · turn around · wiggle · dance · square | tricks |
| record … done · replay | record a route and play it back |
| faster · slower · half speed · speed 40 | speed |
| horn · beep · siren · play a tune | sounds |
| lights red · party · lights off | the RGB light |
| happy · sad · angry · sleepy · surprised · love | the car's face |
| say hello everyone | shows the words on the car's screen |
| wander · follow me · manual | self-driving |

There's also an arrow pad, tilt steering (tip the phone), a distance readout, and settings for turn time and a safety stop.

## Car code

The driving words work with PicoBricks' own voice car code. Everything else (speed, sounds, lights, faces, messages, distance readout, wander and follow modes) needs the **Voice Car code** in `car/main.py`. It also:

- stops when driving forward towards something closer than 15 cm (can be switched off)
- stops if the phone goes quiet for 2.5 seconds, for example if Bluetooth drops
- still understands PicoBricks' own app
- the IR remote is off: on the tested board its receiver shares pin GP0 with the Bluetooth module (set `IR_PIN` in `car/main.py` if yours is elsewhere)

The page notices which code the car has and only shows the extra controls when it's there.

### Putting it on the car (Mac)

Plug the car's Pico into the Mac with USB and run:

```
car/install.sh
```

It saves the car's old `main.py` and `picobricks.py` to `car/backups/`, fetches PicoBricks' library from [their GitHub](https://github.com/Robotistan/PicoBricks), and copies `main.py` over.

### If the Pico runs MicroBlocks

MicroBlocks replaces MicroPython, so MicroPython has to go back on first: hold the white BOOTSEL button on the Pico while plugging it in, then copy the MicroPython file for your board (Pico or Pico W, from [micropython.org](https://micropython.org/download/)) onto the RPI-RP2 drive that appears. Then run `car/install.sh`. MicroBlocks can be put back the same way later.

## Pins

HC-05 on UART0 (GP0 TX, GP1 RX, 9600 baud; found by testing, PicoBricks' example code says GP8/GP9) · motor driver and OLED on I2C0 (GP4 SDA, GP5 SCL; driver 0x22, OLED 0x3C) · RGB LED GP6 · buzzer GP20 · ultrasonic TRIG GP15, ECHO GP14 · IR receiver GP0 (shared with the HC-05, so unused).

## How the phone talks to the car

One line of text per command at 9600 baud. Phone to car: `forward` `backward` `left` `right` `stop`, plus `hello`, `ping`, `speed N`, `faster`, `slower`, `lights COLOUR|party|auto|off`, `sound horn|beep|siren|tune`, `face NAME`, `say TEXT`, `mode manual|wander|follow`, `guard on|off`. Car to phone: `HELLO voicecar 1`, `DIST cm`, `MOVE dir`, `SPEED N`, `MODE m`, `EVENT obstacle cm`, `EVENT link-lost`.
