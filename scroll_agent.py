#!/usr/bin/env python3
"""
Universal autoscroll PC agent  (smooth high-resolution version)
=============================================================
Holds a "velocity" and continuously scrolls the focused window at
that speed. On Windows it injects tiny high-resolution wheel deltas
at 120 Hz, so motion is smooth (not stepped like clicking the
scrollbar arrows).

Drive it two ways:
  1. The watch (later): connects over WebSocket, sends velocity.
  2. Keyboard TEST MODE (now): arrow keys as a stand-in throttle.

-------------------------------------------------------------
SETUP:   pip install websockets pynput

RUN:
    Test mode:    python scroll_agent.py test
    Normal mode:  python scroll_agent.py

TEST KEYS (focus a long webpage/PDF first):
    Up    -> faster downward scroll
    Down  -> slower / reverse (upward)
    Space -> stop
    Esc   -> stop AND quit

Velocity = "notches per second".  + = down, - = up.
=============================================================
"""

import asyncio
import json
import platform
import sys
import time

IS_WINDOWS = platform.system() == "Windows"

# Flip to +1 if the page scrolls the WRONG way on your machine.
SCROLL_SIGN = -1
MAX_VELOCITY = 40.0          # notches/sec safety clamp
WHEEL_DELTA = 25         # one physical notch == 120 high-res units

velocity = 0.0
_accum = 0.0


def set_velocity(v: float) -> None:
    global velocity
    velocity = max(-MAX_VELOCITY, min(MAX_VELOCITY, v))


# ---- Scroll injection primitive -----------------------------------------
if IS_WINDOWS:
    import ctypes

    PUL = ctypes.POINTER(ctypes.c_ulong)

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long),
                    ("dy", ctypes.c_long),
                    ("mouseData", ctypes.c_uint32),
                    ("dwFlags", ctypes.c_uint32),
                    ("time", ctypes.c_uint32),
                    ("dwExtraInfo", PUL)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]

    MOUSEEVENTF_WHEEL = 0x0800
    _SendInput = ctypes.windll.user32.SendInput

    def send_wheel_units(units: int) -> None:
        """Send a raw (possibly small) high-resolution wheel delta."""
        extra = ctypes.c_ulong(0)
        mi = MOUSEINPUT(0, 0, ctypes.c_uint32(units & 0xFFFFFFFF),
                        MOUSEEVENTF_WHEEL, 0, ctypes.cast(ctypes.pointer(extra), PUL))
        inp = INPUT(0, _INPUTUNION(mi=mi))
        _SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
else:
    # macOS / Linux fallback: whole-notch scrolling (coarser).
    # Tell me your OS and I'll swap in native smooth scrolling.
    from pynput.mouse import Controller as _Mouse
    _mouse = _Mouse()

    def send_wheel_units(units: int) -> None:
        notches = units // WHEEL_DELTA
        if notches:
            _mouse.scroll(0, notches)


# ---- Continuous scroll loop ---------------------------------------------
async def scroller() -> None:
    global _accum
    last = time.perf_counter()
    while True:
        now = time.perf_counter()
        dt = now - last
        last = now

        if velocity != 0.0:
            # units/sec = sign * notches/sec * 120  -> many tiny deltas = smooth
            units_per_sec = SCROLL_SIGN * velocity * WHEEL_DELTA
            _accum += units_per_sec * dt
            send = int(_accum)
            if send != 0:
                _accum -= send
                send_wheel_units(send)
        else:
            _accum = 0.0

        await asyncio.sleep(1 / 120)


# ---- Watch input (WebSocket) --------------------------------------------
async def ws_handler(websocket) -> None:
    print("Watch connected.")
    try:
        async for message in websocket:
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                continue
            if "velocity" in data:
                set_velocity(float(data["velocity"]))
            elif data.get("cmd") == "stop":
                set_velocity(0.0)
    finally:
        set_velocity(0.0)
        print("Watch disconnected.")


# ---- Keyboard test throttle ---------------------------------------------
def start_keyboard_test(loop, stop_event) -> None:
    from pynput import keyboard

    STEP = 1.0  # notches/sec per arrow press (fine control)

    def on_press(key):
        if key == keyboard.Key.up:
            set_velocity(velocity + STEP)
            print(f"velocity = {velocity:+.1f} notches/s")
        elif key == keyboard.Key.down:
            set_velocity(velocity - STEP)
            print(f"velocity = {velocity:+.1f} notches/s")
        elif key == keyboard.Key.space:
            set_velocity(0.0)
            print("STOP")
        elif key == keyboard.Key.esc:
            set_velocity(0.0)            # <-- actually stop the motion
            print("Quitting.")
            loop.call_soon_threadsafe(stop_event.set)
            return False                 # stop the listener

    keyboard.Listener(on_press=on_press).start()
    print("TEST MODE: focus a long page, then Up/Down to throttle, "
          "Space to stop, Esc to quit.")


# ---- Entry point ---------------------------------------------------------
async def main() -> None:
    test_mode = len(sys.argv) > 1 and sys.argv[1].lower() == "test"
    loop = asyncio.get_running_loop()
    asyncio.create_task(scroller())

    if test_mode:
        stop_event = asyncio.Event()
        start_keyboard_test(loop, stop_event)
        await stop_event.wait()         # Esc lets us fall through and exit
    else:
        import websockets
        host, port = "0.0.0.0", 8765
        async with websockets.serve(ws_handler, host, port):
            print(f"Listening for the watch on ws://{host}:{port}")
            print("(Get your PC's LAN IP via `ipconfig`/`ifconfig` "
                  "for the watch to connect to.)")
            await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
