"""Notifications and calls of the phone.

The phone writes a line to its event log whenever a notification is posted or
removed, and that wakes us up. Nothing is polled while the phone is quiet; only a call in
progress is checked every second, to notice its end.
"""

import dataclasses
import logging
import re
import subprocess
import threading

from gi.repository import GLib

from . import adb

log = logging.getLogger(__name__)

IDLE, RINGING, ACTIVE = 0, 1, 2

_FLAGS_ONGOING = {0x2: "ONGOING_EVENT", 0x40: "FOREGROUND_SERVICE"}
_FLAG_SUMMARY = {0x200: "GROUP_SUMMARY"}
_IMPORTANCE_DEFAULT = 3


@dataclasses.dataclass(frozen=True)
class Notification:
    key: str
    package: str
    title: str
    text: str
    category: str
    silent: bool
    ongoing: bool  # music, downloads, running services
    summary: bool = False  # stands for a whole group, whose members are listed too
    group: str = dataclasses.field(default="", compare=False)
    time: int = dataclasses.field(default=0, compare=False)

    @property
    def quiet(self):
        """Whether it should not pop up on the desktop."""
        return self.silent or self.ongoing or self.summary or self.category == "call"


def _extra(record, name):
    # Values look like "android.text=String (any text, even with ) inside)".
    found = re.search(rf"^ *android\.{name}=\w+ \((.*?)\)$(?=\n *(?:[\w.\-]+=|\}}|$))", record, re.S | re.M)
    return found.group(1).strip() if found else ""


def _has(flags, wanted):
    """Older versions of Android print a number, newer ones the names."""
    if flags.startswith("0x"):
        return any(int(flags, 16) & bit for bit in wanted)
    return any(name in flags.split("|") for name in wanted.values())


def parse_notifications(dump):
    result = {}
    for record in dump.split("NotificationRecord(")[1:]:
        head = record.split("\n", 1)[0]
        package = re.search(r"\bpkg=([\w.]+)", head)
        key = re.search(r"\bkey=(\S+?):? ", head + " ")
        if not package or not key or key.group(1) in result:
            continue
        flags = re.search(r"\bflags=(\S+)", head)
        flags = flags.group(1).rstrip(")") if flags else ""
        ongoing, summary = _has(flags, _FLAGS_ONGOING), _has(flags, _FLAG_SUMMARY)
        importance = re.search(r"\bimportance=(\d)", head)
        silent = bool(importance) and int(importance.group(1)) < _IMPORTANCE_DEFAULT
        category = re.search(r"\bcategory=(\w+)", head)
        title, text = _extra(record, "title"), _extra(record, "bigText") or _extra(record, "text")
        if not title and not text:
            continue
        group = re.search(r"^ *groupKey=(.+)$", record, re.M)
        times = re.findall(r"^ *(?:when|mUpdateTimeMs)=(\d+)", record, re.M)
        result[key.group(1)] = Notification(
            key.group(1), package.group(1), title, text, category.group(1) if category else "",
            silent, ongoing, summary, group.group(1) if group else "",
            next((int(t) for t in times if int(t)), 0))
    return result


def parse_call(dump):
    """(state, number) from the telephony registry, which lists every SIM."""
    states = [int(s) for s in re.findall(r"mCallState=(\d)", dump)]
    numbers = [n for n in re.findall(r"mCallIncomingNumber=(\S+)", dump) if n != "null"]
    state = RINGING if RINGING in states else ACTIVE if ACTIVE in states else IDLE
    return state, numbers[0] if numbers else ""


class PhoneEvents:
    """Everything runs on the UI thread: on_list(notifications) whenever the
    phone's list changes, on_notification(Notification) for each new one, and
    on_call(state, who)."""

    def __init__(self, serial, on_list, on_notification, on_call):
        self.serial = serial
        self._on_list = on_list
        self._on_notification = on_notification
        self._on_call = on_call
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._proc = None
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._work, daemon=True).start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def _listen(self):
        while not self._stop.is_set():
            try:
                self._proc = adb.popen(
                    ["shell", "logcat -b events -T 1 -s notification_enqueue:I notification_canceled:I"],
                    self.serial, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                if self._stop.is_set():
                    self._proc.terminate()
                for line in self._proc.stdout:
                    if b"notification_" in line:
                        self._wake.set()
                self._proc.wait()
            except OSError as e:
                log.warning("event log: %s", e)
            self._stop.wait(3)

    def _work(self):
        shown = None
        call = (IDLE, "")
        while not self._stop.is_set():
            try:
                current = parse_notifications(
                    adb.run(["shell", "dumpsys notification --noredact"], self.serial))
                state, number = parse_call(adb.run(
                    ["shell", "dumpsys telephony.registry | grep -E 'mCallState|mCallIncomingNumber'; true"],
                    self.serial))
            except adb.AdbError as e:
                log.info("phone events: %s", e)
                self._stop.wait(3)
                continue
            if shown != current:
                self._ui(self._on_list, list(current.values()))
            if shown is not None:
                for key, item in current.items():
                    if not item.quiet and shown.get(key) != item:
                        self._ui(self._on_notification, item)
            shown = current

            who = next((n.title for n in current.values() if n.category == "call" and n.title), "") or number
            if state == IDLE:
                who = ""
            elif state == call[0]:
                who = who or call[1]
            if (state, who) != call:
                call = (state, who)
                self._ui(self._on_call, state, who)

            self._wake.wait(1 if state != IDLE else None)
            # Apps often post several updates at once: read them together.
            if self._wake.is_set():
                self._stop.wait(0.3)
            self._wake.clear()

    def _ui(self, callback, *args):
        GLib.idle_add(lambda: (None if self._stop.is_set() else callback(*args)) and False)


def answer(serial):
    adb.in_thread(lambda: adb.run(["shell", "input keyevent 5"], serial))


def hang_up(serial):
    adb.in_thread(lambda: adb.run(["shell", "input keyevent 6"], serial))
