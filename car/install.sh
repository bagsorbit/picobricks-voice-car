#!/bin/bash
# Puts the Voice Car code on the car's Raspberry Pi Pico.
# Plug the Pico into the Mac with a USB cable first (the car's batteries can stay off).
set -e
cd "$(dirname "$0")"
VENV=../.venv
if [ ! -x "$VENV/bin/mpremote" ]; then
  echo "Setting up the Pico tool (first time only)..."
  python3 -m venv "$VENV" && "$VENV/bin/pip" install -q mpremote
fi
MP="$VENV/bin/mpremote"

# Only ever talk to a Raspberry Pi Pico (USB maker id 2e8a), never other USB devices.
PORT=$("$MP" devs | awk '/ 2e8a:/ {print $1; exit}')
if [ -z "$PORT" ]; then
  echo "No Raspberry Pi Pico found. Check the USB cable (some cables only charge)."
  exit 1
fi
echo "Found the Pico on $PORT"

if ! "$MP" connect "$PORT" exec "import sys; print(sys.implementation.name)" 2>/dev/null | grep -q micropython; then
  echo "This Pico isn't running MicroPython (it may have MicroBlocks on it). See README: 'If the Pico runs MicroBlocks'."
  exit 1
fi

mkdir -p backups
STAMP=$(date +%Y%m%d-%H%M%S)
FILES=$("$MP" connect "$PORT" fs ls :)
for f in main.py picobricks.py; do
  if echo "$FILES" | grep -q " $f\$"; then
    "$MP" connect "$PORT" fs cp ":$f" "backups/$STAMP-$f" >/dev/null
    echo "Saved the car's old $f to car/backups/$STAMP-$f"
  fi
done

# PicoBricks' own library (motor driver, screen, lights, IR), straight from their GitHub.
TMP=$(mktemp -d)
curl -fsSL -o "$TMP/picobricks.py" \
  "https://raw.githubusercontent.com/Robotistan/PicoBricks/main/Software/Pre-Installed%20Code/picobricks.py"
"$MP" connect "$PORT" fs cp "$TMP/picobricks.py" :picobricks.py >/dev/null
rm -rf "$TMP"

"$MP" connect "$PORT" fs cp main.py :main.py >/dev/null
"$MP" connect "$PORT" reset
echo "Done. The car should beep and show 'Voice Car ready'."
