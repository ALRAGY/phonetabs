"""The phone's quick settings: reading them and changing them."""

import base64
import logging
import queue
import re
import subprocess
import threading
import time

from gi.repository import GLib

from . import adb

log = logging.getLogger(__name__)

_READ = """
g() { echo "$1=$(settings get $2 $3)"; }
g wifi global wifi_on; g bluetooth global bluetooth_on; g data global mobile_data
g airplane global airplane_mode_on; g dnd global zen_mode; g rotation system accelerometer_rotation
g brightness system screen_brightness; g ringer global mode_ringer
echo "location=$(cmd location is-location-enabled)"; echo "dark=$(cmd uimode night)"
echo "volume=$(cmd media_session volume --stream 3 --get | tail -n 1)"
dumpsys battery | grep -E '^ *(level|status):'
"""
_WRITE = {
    "wifi": lambda on: f"cmd wifi set-wifi-enabled {'enabled' if on else 'disabled'}",
    "bluetooth": lambda on: f"cmd bluetooth_manager {'enable' if on else 'disable'}",
    "data": lambda on: f"cmd phone data {'enable' if on else 'disable'}",
    "airplane": lambda on: f"cmd connectivity airplane-mode {'enable' if on else 'disable'}",
    "dnd": lambda on: f"cmd notification set_dnd {'on' if on else 'off'}",
    "location": lambda on: f"cmd location set-location-enabled {'true' if on else 'false'}",
    "rotation": lambda on: f"settings put system accelerometer_rotation {int(on)}",
    "dark": lambda on: f"cmd uimode night {'yes' if on else 'no'}",
    "brightness": lambda value: f"settings put system screen_brightness {int(value)}",
    "volume": lambda value: f"cmd media_session volume --stream 3 --set {int(value)}",
}
_REFRESH_SECONDS = 3
# How long a change may take on the phone (Bluetooth starts slowly) before what
# the phone says wins over what was asked for.
_PATIENCE = 5


def parse_state(output):
    """The settings the phone reported; what it does not have is left out."""
    values = dict(line.strip().split("=", 1) for line in output.splitlines() if "=" in line)
    state = {}
    for key in ("wifi", "bluetooth", "data", "airplane", "rotation", "dnd"):
        if values.get(key, "").isdigit():
            state[key] = values[key] != "0"
    for key in ("brightness", "ringer"):
        if values.get(key, "").isdigit():
            state[key] = int(values[key])
    if values.get("location") in ("true", "false"):
        state["location"] = values["location"] == "true"
    night = re.search(r"Night mode: (\w+)", values.get("dark", ""))
    if night:
        state["dark"] = night.group(1) == "yes"
    volume = re.search(r"volume is (\d+) in range \[\d+\.\.(\d+)\]", values.get("volume", ""))
    if volume:
        state["volume"], state["volume_max"] = int(volume.group(1)), int(volume.group(2))
    level = re.search(r"^ *level: (\d+)", output, re.M)
    status = re.search(r"^ *status: (\d+)", output, re.M)
    if level:
        state["battery"] = int(level.group(1))
        state["charging"] = bool(status) and status.group(1) in ("2", "5")
    return state


class _Helper:
    """Control.java on the phone: the flashlight, the ringer, and removing notifications."""

    def __init__(self, serial, on_torch, on_typed):
        self._serial = serial
        self._on_torch = on_torch
        self._on_typed = on_typed
        self.running = False
        self._commands = queue.SimpleQueue()
        self._closed = False
        self._proc = None
        threading.Thread(target=self._run, daemon=True).start()

    def send(self, command):
        self._commands.put(command)

    def close(self):
        self._closed = True
        self._commands.put(None)

    def _run(self):
        try:
            adb.push_tools(self._serial)
            self._proc = adb.popen(
                ["shell", "-T", f"CLASSPATH={adb.HELPER_REMOTE} app_process / phonetabs.Control 2>/dev/null"],
                self._serial, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8", bufsize=1)
        except (adb.AdbError, OSError) as e:
            log.warning("phone controls: %s", e)
            return
        threading.Thread(target=self._read, daemon=True).start()
        self.running = True
        try:
            while (command := self._commands.get()) is not None:
                self._proc.stdin.write(command + "\n")
        except OSError:
            pass  # the phone has gone
        self.running = False
        try:
            self._proc.stdin.close()  # the helper ends, and the flashlight with it
        except OSError:
            pass
        try:
            self._proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self._proc.terminate()

    def _read(self):
        with self._proc.stdout as stream:
            for line in stream:
                word, _space, rest = line.strip().partition(" ")
                if word == "torch":
                    GLib.idle_add(lambda rest=rest: (None if self._closed else self._on_torch(rest)) and False)
                elif word == "typed":
                    number, _space, answer = rest.partition(" ")
                    GLib.idle_add(lambda number=int(number), answer=answer: self._on_typed(number, answer) and False)
                elif word == "error":
                    log.warning("phone controls: %s", rest)
        self.running = False


class Controls:
    """state holds what the phone reported, with changes shown at once.
    on_change() runs on the UI thread."""

    def __init__(self, serial, on_change):
        self.serial = serial
        self.state = {}
        self._on_change = on_change
        self._pending = {}  # key -> (value, until)
        self._timer = 0
        self._reading = False
        self._closed = False
        self._helper = _Helper(serial, self._on_torch, self._on_typed)
        self._typed = {}
        self._typed_number = 0

    # Turning these off would cut the connection of a phone used without a cable.
    @property
    def locked(self):
        return {"wifi", "airplane"} if adb.is_wireless(self.serial) else set()

    def close(self):
        self._closed = True
        self.watch(False)
        self._helper.close()

    def watch(self, wanted):
        """Keep the state fresh, while somebody is looking at it."""
        if wanted and not self._timer:
            self.refresh()
            self._timer = GLib.timeout_add_seconds(_REFRESH_SECONDS, self._tick)
        elif not wanted and self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def refresh(self):
        if self._reading:
            return
        self._reading = True

        def done(output, error):
            self._reading = False
            if self._closed or error:
                return
            fresh = parse_state(output)
            if "torch" in self.state:
                fresh["torch"] = self.state["torch"]
            now = time.monotonic()
            for key, (value, until) in list(self._pending.items()):
                if fresh.get(key) == value or now > until:
                    del self._pending[key]
                else:
                    fresh[key] = value
            self._update(fresh)

        adb.in_thread(lambda: adb.run(["shell", _READ], self.serial), done)

    def set(self, key, value):
        if self.state.get(key) == value:
            return
        self._pending[key] = (value, time.monotonic() + _PATIENCE)
        self._update({**self.state, key: value})
        if key == "torch":
            self._pending.pop(key)
            self._helper.send(f"torch {'on' if value else 'off'}")
        elif key == "ringer":
            self._helper.send(f"ringer {value}")
        else:
            def done(_output, error):
                if error:
                    log.warning("%s: %s", key, error)
                    self._pending.pop(key, None)
                    self.refresh()
            adb.in_thread(lambda: adb.run(["shell", _WRITE[key](value)], self.serial), done)

    def type_text(self, display, text, answer):
        """Write into the focused field without the clipboard, if the phone is
        locked. answer("yes" | "failed" | "open" | None): "open" when the phone is
        not locked, None when this is not possible."""
        if not self._helper.running or not display:
            answer(None)
            return
        self._typed_number += 1
        self._typed[self._typed_number] = answer
        encoded = base64.b64encode(text.encode(errors="ignore")).decode()
        self._helper.send(f"type {self._typed_number} {display} {encoded}")

    def _on_typed(self, number, result):
        answer = self._typed.pop(number, None)
        if answer:
            answer(result)

    def dismiss(self, item):
        """Remove a notification from the phone."""
        user = item.key.split("|", 1)[0]
        self._helper.send(f"dismiss {user if user.isdigit() else 0} {item.package} {item.key}")

    def _on_torch(self, value):
        if value in ("on", "off"):
            self._update({**self.state, "torch": value == "on"})

    def _update(self, state):
        if state != self.state and not self._closed:
            self.state = state
            self._on_change()
