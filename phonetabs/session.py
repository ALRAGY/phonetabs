"""Client for the scrcpy server (the protocol of version 5.0.1, which is shipped
in data/ so that a system update of scrcpy can never break the app)."""

import collections
import logging
import queue
import random
import re
import socket
import struct
import subprocess
import threading
import time

from gi.repository import GLib

from . import adb
from .i18n import _

log = logging.getLogger(__name__)

ACTION_DOWN, ACTION_UP, ACTION_MOVE = 0, 1, 2
POINTER_MOUSE = 2 ** 64 - 1
POINTER_VIRTUAL_FINGER = 2 ** 64 - 3
BUTTON_PRIMARY = 1

KEY_BACK = 4
KEY_VOLUME_UP = 24
KEY_VOLUME_DOWN = 25

_FLAG_CONFIG = 1 << 62
_WINDOW_SECURE = 0x2000
WINDOWS_COMMAND = "dumpsys window windows | grep -E 'Window #|mDisplayId=|^ *fl=|isVisible='"
_PTS_MASK = (1 << 61) - 1
_TEXT_MAX = 300
# After the phone has confirmed a paste, how long an app may take to read it.
_PASTE_SETTLE_MS = 150
_PASTE_LOST_MS = 1500
_KEYS_SETTLE_MS = 100
_DIRECT_LOST_MS = 2500
# What was typed through the clipboard, by any tab: it must not come back as something
# that was copied on the phone.
_own_clips = collections.deque(maxlen=200)
_CLIPBOARD_MAX = (1 << 18) - 14


def forbids_pictures(windows, display_id):
    """Whether an app shows something on this display that it does not let anybody
    record. Android sends black in its place. Windows are described by "dumpsys",
    the flags by their names or, on Samsung phones, as one number."""
    for window in re.split(r"^ *Window #", windows, flags=re.MULTILINE)[1:]:
        if not re.search(rf"\bmDisplayId={display_id}\b", window) or "isVisible=true" not in window:
            continue
        flags = re.search(r"^ *fl=(.*)", window, re.MULTILINE)
        words = flags[1].split() if flags else []
        if "SECURE" in words:
            return True
        if len(words) == 1 and re.fullmatch(r"(0x)?[0-9a-f]+", words[0]) and int(words[0], 16) & _WINDOW_SECURE:
            return True
    return False


def key_message(action, keycode, repeat=0, meta=0):
    return struct.pack(">BBIII", 0, action, keycode, repeat, meta)


def text_message(text):
    data = text.encode()[:_TEXT_MAX]
    return struct.pack(">BI", 1, len(data)) + data


def touch_message(action, x, y, size, pointer=POINTER_MOUSE, buttons=BUTTON_PRIMARY):
    pressure = 0 if action == ACTION_UP else 0xFFFF
    held = 0 if action == ACTION_UP else buttons
    action_button = buttons if action in (ACTION_DOWN, ACTION_UP) else 0
    return struct.pack(">BBQiiHHHII", 2, action, pointer, int(x), int(y), size[0], size[1],
                       pressure, action_button, held)


def scroll_message(x, y, size, horizontal, vertical):
    def fixed(value):
        return max(-0x8000, min(0x7FFF, int(max(-1.0, min(1.0, value / 16)) * 0x8000)))
    return struct.pack(">BiiHHhhI", 3, int(x), int(y), size[0], size[1],
                       fixed(horizontal), fixed(vertical), 0)


def get_clipboard_message(copy_key=0):
    return struct.pack(">BB", 8, copy_key)


def set_clipboard_message(text, paste, sequence=0):
    data = text.encode()
    if len(data) > _CLIPBOARD_MAX:
        data = data[:_CLIPBOARD_MAX].decode(errors="ignore").encode()
    return struct.pack(">BQBI", 9, sequence, int(paste), len(data)) + data


def start_app_message(package):
    data = package.encode()[:255]
    return struct.pack(">BB", 16, len(data)) + data


def resize_message(width, height):
    return struct.pack(">BHH", 21, width, height)


def _receive(sock, count):
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return bytes(data)


class _Connection:
    """One scrcpy server on the phone and the sockets to it."""

    def __init__(self, serial, options, sockets):
        self.serial = serial
        self.options = options
        self.count = sockets
        self.sockets = []
        self.log = collections.deque(maxlen=40)
        self.display_id = None
        self.closed = False
        self._proc = None

    def open(self):
        scid = random.randrange(1 << 31)
        args = " ".join(f"{k}={v}" for k, v in self.options.items())
        self._proc = adb.popen(
            # Through Stream.java and a variable: see there why.
            ["shell", f"PHONETABS_ARGS='{adb.SERVER_VERSION} scid={scid:08x} tunnel_forward=true "
                      f"cleanup=false power_on=false {args}' "
                      f"CLASSPATH={adb.SERVER_REMOTE}:{adb.HELPER_REMOTE} app_process / phonetabs.Stream"],
            self.serial, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._read_log, daemon=True).start()
        port = int(adb.run(["forward", "tcp:0", f"localabstract:scrcpy_{scid:08x}"], self.serial))
        try:
            self._connect_first(port)
            for _number in range(self.count - 1):
                self._add(socket.create_connection(("127.0.0.1", port), timeout=5))
            _receive(self.sockets[0], 64)  # device name
        finally:
            try:
                adb.run(["forward", "--remove", f"tcp:{port}"], self.serial, timeout=5)
            except adb.AdbError:
                pass
        for sock in self.sockets:
            sock.settimeout(None)

    def _connect_first(self, port):
        # adb accepts the connection before the server listens: the first byte
        # is the proof that somebody answered.
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and not self.closed:
            if self._proc.poll() is not None:
                break
            sock = None
            try:
                sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                if sock.recv(1):
                    self._add(sock)
                    return
            except OSError:
                pass
            if sock:
                sock.close()
            time.sleep(0.05)
        raise adb.AdbError(self.problem() or _("The phone did not start the stream"))

    def _add(self, sock):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sockets.append(sock)

    def _read_log(self):
        with self._proc.stdout as stream:
            self._read_lines(stream)

    def _read_lines(self, stream):
        for raw in stream:
            line = raw.decode(errors="replace").rstrip()
            self.log.append(line)
            log.debug("phone: %s", line)
            found = re.search(r"New display: .*\(id=(\d+)\)", line)
            if found:
                self.display_id = int(found.group(1))

    def problem(self):
        errors = [line.split("ERROR:", 1)[1].strip() for line in self.log if "ERROR:" in line]
        return errors[0] if errors else ""

    def close(self):
        self.closed = True
        for sock in self.sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        proc = self._proc
        if proc and proc.poll() is None:
            # The server leaves by itself once its sockets are closed.
            def reap():
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait()
            threading.Thread(target=reap, daemon=True).start()


class AppSession:
    """An Android app running on a private display of the phone.

    The callbacks: on_frame(data, pts_us) runs on a worker thread; on_ready(),
    on_size(w, h), on_clipboard(text) and on_end(message) run on the UI thread.
    on_end is called once, and not at all after close().
    """

    def __init__(self, serial, package, size, dpi, bit_rate, clipboard=True):
        self.serial = serial
        self.package = package
        self.size = None
        self.frames = 0
        self.on_frame = self.on_ready = self.on_size = self.on_clipboard = self.on_end = None
        self.on_locked = None    # called when a text could not be typed because of the lock
        self.type_direct = None  # (display, text, answer): see Controls.type_text
        self._requested = size
        self._dpi = dpi
        self._bit_rate = bit_rate
        self._clipboard = clipboard
        self._out = queue.SimpleQueue()
        self._typing = collections.deque()
        self._paste_timer = 0
        self._sequence = 0
        self._locked = False
        self._last_key = 0.0
        self._direct_timer = 0
        self._direct_number = 0
        self._conn = None
        self._closed = False
        self._lock = threading.Lock()

    @property
    def display_id(self):
        return self._conn.display_id if self._conn else None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def send(self, message):
        if not self._closed:
            self._out.put(message)

    # --- keyboard, on the UI thread ---
    #
    # Android takes only Latin letters as keys; everything else is pasted. The
    # app reads the clipboard a moment after the paste key, so the clipboard may
    # not change again before that. While the phone is locked, no app may read the
    # clipboard: then the helper on the phone writes into the field (type_direct).
    # What is typed meanwhile waits in _typing, in order, and neighbouring texts
    # leave together.

    def key(self, keycode, meta=0):
        self._type("key", key_message(ACTION_DOWN, keycode, 0, meta) + key_message(ACTION_UP, keycode, 0, meta))

    def type_text(self, text):
        self._type("text", text)

    def paste(self, text):
        self._type("paste", text)

    def _type(self, kind, content):
        if kind == "text" and self._typing and self._typing[-1][0] == "text":
            content = self._typing.pop()[1] + content
        self._typing.append((kind, content))
        self._send_typing()

    def _send_typing(self):
        while self._typing and not self._direct_timer:
            kind, content = self._typing[0]
            if kind == "key" or (kind == "text" and not self._locked
                                 and content.isascii() and len(content) <= _TEXT_MAX):
                self.send(content if kind == "key" else text_message(content))
                self._last_key = time.monotonic()
            elif self._paste_timer:
                return
            elif self.type_direct:
                # The field must have taken in the keys before it is read.
                wait = _KEYS_SETTLE_MS - int((time.monotonic() - self._last_key) * 1000)
                self._direct_timer = GLib.timeout_add(max(0, wait) if self._locked else 0, self._try_direct, kind, content)
            else:
                self._paste(content)
            self._typing.popleft()

    def _try_direct(self, kind, content):
        self._direct_number += 1
        number = self._direct_number
        self._direct_timer = GLib.timeout_add(_DIRECT_LOST_MS, self._direct_done, number, kind, content, None)
        self.type_direct(self.display_id, content, lambda answer: self._direct_done(number, kind, content, answer))
        return GLib.SOURCE_REMOVE

    def _direct_done(self, number, kind, content, answer):
        """answer: "yes", "open" (the phone is not locked), "failed", or None."""
        if number != self._direct_number or not self._direct_timer or self._closed:
            return GLib.SOURCE_REMOVE
        if answer is not None:
            GLib.source_remove(self._direct_timer)
        self._direct_timer = 0
        self._locked = answer in ("yes", "failed")
        if answer != "yes":
            if kind == "text" and content.isascii() and len(content) <= _TEXT_MAX:
                self.send(text_message(content))
            elif answer == "failed":
                if self.on_locked:
                    self.on_locked()
            else:
                self._paste(content)
        self._send_typing()
        return GLib.SOURCE_REMOVE

    def _paste(self, text):
        self._sequence += 1
        # The phone reports every change of its clipboard, ours included, to every tab.
        _own_clips.append(text)
        self.send(set_clipboard_message(text, True, self._sequence))
        self._paste_timer = GLib.timeout_add(_PASTE_LOST_MS, self._paste_done)

    def _on_paste_confirmed(self, sequence):
        if self._paste_timer and sequence == self._sequence:
            GLib.source_remove(self._paste_timer)
            self._paste_timer = GLib.timeout_add(_PASTE_SETTLE_MS, self._paste_done)

    def _paste_done(self):
        self._paste_timer = 0
        self._send_typing()
        return GLib.SOURCE_REMOVE

    def resize(self, width, height):
        self._requested = (width, height)
        self.send(resize_message(width, height))

    def close(self):
        with self._lock:
            self._closed = True
            conn = self._conn
        self._out.put(None)
        self._typing.clear()
        # The callbacks hold the tab and its decoder, which should go now.
        self.on_frame = self.on_ready = self.on_size = self.on_clipboard = self.on_end = None
        self.on_locked = self.type_direct = None
        for timer in filter(None, (self._paste_timer, self._direct_timer)):
            GLib.source_remove(timer)
        self._paste_timer = self._direct_timer = 0
        if conn:
            conn.close()

    # --- worker threads -------------------------------------------------

    def _ui(self, callback, *args):
        def call():
            if not self._closed and callback:
                callback(*args)
            return False
        GLib.idle_add(call)

    def _run(self):
        message = ""
        # The hardware encoder first; a phone whose encoder refuses the display
        # gets a second chance with Android's own software encoder.
        for encoder in (None, "c2.android.avc.encoder"):
            started = False
            try:
                started = self._stream(encoder)
            except adb.AdbError as e:
                message = str(e)
            except (OSError, EOFError):
                message = self._conn.problem() if self._conn else ""
                started = self.size is not None
            if self._closed or started:
                break
            log.warning("no picture from %s (encoder %s): %s", self.package, encoder or "default", message)
        if not self._closed:
            self._ui(self.on_end, message)

    def _stream(self, encoder):
        options = {
            "audio": "false",
            "video_bit_rate": self._bit_rate,
            "max_fps": 60,
            "new_display": f"{self._requested[0]}x{self._requested[1]}/{self._dpi}",
            "flex_display": "true",
            "vd_system_decorations": "false",
            "display_ime_policy": "hide",
            "keep_active": "true",
            "clipboard_autosync": "true" if self._clipboard else "false",
        }
        if encoder:
            options["video_encoder"] = encoder
        conn = _Connection(self.serial, options, sockets=2)
        with self._lock:
            if self._closed:
                return True
            self._conn = conn
        try:
            conn.open()
            video, control = conn.sockets
            threading.Thread(target=self._write_control, args=(control,), daemon=True).start()
            threading.Thread(target=self._read_control, args=(control,), daemon=True).start()
            self.send(start_app_message(self.package))
            return self._read_video(video)
        finally:
            conn.close()

    def _read_video(self, sock):
        codec = _receive(sock, 4)
        if codec != b"h264":
            raise adb.AdbError(self._conn.problem() or _("The phone could not encode the picture"))
        config = b""
        first = True
        while True:
            head = _receive(sock, 12)
            if head[0] & 0x80:
                size = struct.unpack(">II", head[4:])
                self.size = size
                self._ui(self.on_size, *size)
                continue
            pts, length = struct.unpack(">QI", head)
            data = _receive(sock, length)
            if pts & _FLAG_CONFIG:
                config = data
                continue
            self.frames += 1
            on_frame = self.on_frame
            if on_frame:
                on_frame(config + data, pts & _PTS_MASK)
            config = b""
            if first:
                first = False
                self._ui(self.on_ready)

    def _write_control(self, sock):
        while True:
            message = self._out.get()
            if message is None:
                return
            try:
                sock.sendall(message)
            except OSError:
                return

    def _read_control(self, sock):
        try:
            while True:
                kind = _receive(sock, 1)[0]
                if kind == 0:
                    text = _receive(sock, struct.unpack(">I", _receive(sock, 4))[0]).decode(errors="replace")
                    if text not in _own_clips:
                        self._ui(self.on_clipboard, text)
                elif kind == 1:
                    self._ui(self._on_paste_confirmed, struct.unpack(">Q", _receive(sock, 8))[0])
                elif kind == 2:
                    _receive(sock, struct.unpack(">HH", _receive(sock, 4))[1])
                else:
                    log.error("unknown message %d from the phone", kind)
                    return
        except (OSError, EOFError):
            pass


class AudioSession:
    """The sound of the whole phone. Android has one output for all apps, so one
    stream serves every tab; one per tab would play everything several times."""

    def __init__(self, serial, on_packet, on_end):
        self._conn = _Connection(serial, {"video": "false", "control": "false"}, sockets=1)
        self._on_packet = on_packet
        self._on_end = on_end
        self._closed = False
        threading.Thread(target=self._run, daemon=True).start()

    def close(self):
        self._closed = True
        self._conn.close()

    def _run(self):
        try:
            self._conn.open()
            sock = self._conn.sockets[0]
            if _receive(sock, 4) == b"opus":
                while True:
                    pts, length = struct.unpack(">QI", _receive(sock, 12))
                    data = _receive(sock, length)
                    if not pts & _FLAG_CONFIG:
                        self._on_packet(data, pts & _PTS_MASK)
        except (adb.AdbError, OSError, EOFError) as e:
            log.info("sound stopped: %s", e or self._conn.problem())
        finally:
            self._conn.close()
        if not self._closed:
            GLib.idle_add(lambda: self._on_end() and False)
