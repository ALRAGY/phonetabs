#!/usr/bin/env python3
"""A pretended adb with a pretended phone behind it, for tests and screenshots.

PhoneTabs uses it when PHONETABS_ADB says so. The state is in the folder
PHONETABS_FAKE_DIR, where a test changes it and looks up what was asked:

  devices.json        {serial: {"state", "model", "sdk"}}
  notifications.txt   what "dumpsys notification" prints
  windows.txt         what "dumpsys window windows" prints
  call.txt            what "dumpsys telephony.registry" prints
  log.txt             every command and every input, one per line
"""

import base64
import io
import json
import math
import os
import queue
import re
import socket
import struct
import sys
import threading
import time

FOLDER = os.environ["PHONETABS_FAKE_DIR"]
APPS = [  # package, name, name in Arabic, colour, sign, category of Android
    ("org.example.messages", "Messages", "الرسائل", "#2f7bf6", "chat", 4),
    ("org.example.photos", "Photos", "الصور", "#e8567c", "photo", 3),
    ("org.example.music", "Music", "الموسيقى", "#8b5cf6", "note", 1),
    ("org.example.weather", "Weather", "الطقس", "#22a6d6", "sun", 7),
    ("org.example.calendar", "Calendar", "التقويم", "#ef7d32", "grid", 7),
    ("org.example.notes", "Notes", "الملاحظات", "#e3ac1c", "lines", 7),
    ("org.example.maps", "Maps", "الخرائط", "#2fa866", "pin", 6),
    ("org.example.browser", "Browser", "المتصفح", "#5b6ee1", "ring", 5),
    ("org.example.clock", "Clock", "الساعة", "#475569", "clock", 7),
    ("org.example.chess", "Chess", "الشطرنج", "#7c5c43", "grid", 0),
    ("org.example.podcasts", "Podcasts", "البودكاست", "#c2417c", "ring", 1),
    ("org.example.files", "Files", "الملفات", "#3b82a0", "lines", 7),
]


def path(*names):
    return os.path.join(FOLDER, *names)


def read(name, default=""):
    try:
        with open(path(name), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return default


def note(*words):
    with open(path("log.txt"), "a", encoding="utf-8") as f:
        f.write(" ".join(map(str, words)).replace("\n", "\\n") + "\n")


def devices():
    return json.loads(read("devices.json", "{}") or "{}")


def say(text):
    sys.stdout.buffer.write(text.encode())
    sys.stdout.buffer.flush()


# --- drawing ----------------------------------------------------------------

def rgb(colour):
    return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))


def rounded(c, x, y, w, h, r):
    c.new_sub_path()
    for cx, cy, start in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        c.arc(cx, cy, r, math.radians(start), math.radians(start + 90))
    c.close_path()


def sign(c, kind, s):
    """A white sign in a square of size s."""
    c.set_source_rgb(1, 1, 1)
    c.set_line_width(s * .07)
    c.set_line_cap(1)
    if kind == "chat":
        rounded(c, s * .24, s * .27, s * .52, s * .37, s * .1)
        c.fill()
        c.move_to(s * .34, s * .6), c.line_to(s * .34, s * .77), c.line_to(s * .52, s * .6)
        c.fill()
    elif kind == "photo":
        c.arc(s * .36, s * .36, s * .08, 0, 7)
        c.fill()
        c.move_to(s * .2, s * .74), c.line_to(s * .43, s * .48), c.line_to(s * .55, s * .6)
        c.line_to(s * .66, s * .42), c.line_to(s * .82, s * .74)
        c.fill()
    elif kind == "note":
        c.arc(s * .38, s * .68, s * .1, 0, 7)
        c.fill()
        c.move_to(s * .465, s * .68), c.line_to(s * .465, s * .28), c.line_to(s * .66, s * .36)
        c.stroke()
    elif kind == "sun":
        c.arc(s * .5, s * .5, s * .15, 0, 7)
        c.fill()
        for i in range(8):
            a = i * math.pi / 4
            c.move_to(s * (.5 + .24 * math.cos(a)), s * (.5 + .24 * math.sin(a)))
            c.line_to(s * (.5 + .31 * math.cos(a)), s * (.5 + .31 * math.sin(a)))
        c.stroke()
    elif kind == "grid":
        for i in range(9):
            rounded(c, s * (.26 + .18 * (i % 3)), s * (.26 + .18 * (i // 3)), s * .12, s * .12, s * .03)
        c.fill()
    elif kind == "lines":
        for i, w in enumerate((.48, .48, .3)):
            c.move_to(s * .26, s * (.35 + .15 * i)), c.line_to(s * (.26 + w), s * (.35 + .15 * i))
        c.stroke()
    elif kind == "pin":
        c.arc(s * .5, s * .42, s * .18, math.radians(150), math.radians(30))
        c.line_to(s * .5, s * .78)
        c.close_path()
        c.fill()
        c.set_source_rgba(0, 0, 0, .35)
        c.arc(s * .5, s * .42, s * .07, 0, 7)
        c.fill()
    else:
        c.arc(s * .5, s * .5, s * .24, 0, 7)
        c.stroke()
        if kind == "clock":
            c.move_to(s * .5, s * .36), c.line_to(s * .5, s * .5), c.line_to(s * .6, s * .56)
            c.stroke()
        else:
            c.arc(s * .5, s * .5, s * .08, 0, 7)
            c.fill()


def write(c, x, y, size, text, bold=False):
    """The text with its baseline at y."""
    import gi
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo
    layout = PangoCairo.create_layout(c)
    font = Pango.FontDescription.from_string("Sans Bold" if bold else "Sans")
    font.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(font)
    layout.set_text(text, -1)
    c.move_to(x, y - layout.get_baseline() / Pango.SCALE)
    PangoCairo.show_layout(c, layout)


def icon(app, size):
    import cairo
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    c = cairo.Context(surface)
    red, green, blue = rgb(app[3])
    shade = cairo.LinearGradient(0, 0, 0, size)
    shade.add_color_stop_rgb(0, min(1, red + .1), min(1, green + .1), min(1, blue + .1))
    shade.add_color_stop_rgb(1, red * .85, green * .85, blue * .85)
    c.set_source(shade)
    rounded(c, 0, 0, size, size, size * .24)
    c.fill()
    sign(c, app[4], size)
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue()


ROWS = {
    "Messages": [("Lina", "See you at six, then?"), ("Book club", "Chapter four was the best so far"),
                 ("Omar", "The photos are wonderful, thank you!"), ("Workshop", "Your bicycle is ready"),
                 ("Mum", "Did you eat?"), ("Sara", "I found the recipe you asked for")],
    "Notes": [("Shopping", "Bread, tea, tomatoes, batteries"), ("Ideas for the garden", "Mint near the wall, more light for the figs"),
              ("Books to read", "The Left Hand of Darkness"), ("Trip", "Tickets, chargers, water")],
}


def draw(app, width, height, dpi, touch, text):
    """One picture of an invented app. A touch paints a pure red dot."""
    import cairo
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    c = cairo.Context(surface)
    u = dpi / 160
    colour = rgb(app[3])
    c.set_source_rgb(.965, .97, .98)
    c.paint()
    c.set_source_rgb(*colour)
    c.rectangle(0, 0, width, 64 * u)
    c.fill()
    c.set_source_rgb(1, 1, 1)
    write(c, 22 * u, 40 * u, 21 * u, app[1], bold=True)
    rows = ROWS.get(app[1])
    y = 82 * u
    if rows:
        for index, (title, line) in enumerate(rows):
            c.set_source_rgb(1, 1, 1)
            rounded(c, 16 * u, y, width - 32 * u, 72 * u, 14 * u)
            c.fill()
            c.set_source_rgba(*colour, .25 + .12 * index)
            c.arc(52 * u, y + 36 * u, 20 * u, 0, 7)
            c.fill()
            c.set_source_rgb(.12, .14, .18)
            write(c, 86 * u, y + 32 * u, 15 * u, title, bold=True)
            c.set_source_rgb(.4, .43, .48)
            write(c, 86 * u, y + 53 * u, 13.5 * u, line)
            y += 82 * u
    else:
        columns = max(2, int(width / (190 * u)))
        side = (width - 16 * u) / columns
        index = 0
        while y < height:
            for column in range(columns):
                angle = index * 2.4
                shade = cairo.LinearGradient(0, y, side, y + side)
                shade.add_color_stop_rgb(0, *(min(1, v * .55 + .3 + .15 * math.sin(angle + i)) for i, v in enumerate(colour)))
                shade.add_color_stop_rgb(1, *(min(1, v * .75 + .1 + .12 * math.cos(angle + i)) for i, v in enumerate(colour)))
                c.set_source(shade)
                rounded(c, 16 * u + column * side, y, side - 16 * u, side * .75, 14 * u)
                c.fill()
                index += 1
            y += side * .75 + 16 * u
    if text:
        c.set_source_rgb(1, 1, 1)
        rounded(c, 16 * u, height - 64 * u, width - 32 * u, 48 * u, 24 * u)
        c.fill()
        c.set_source_rgb(.12, .14, .18)
        write(c, 36 * u, height - 34 * u, 15 * u, text)
    if touch:
        c.set_source_rgb(1, 0, 0)
        c.arc(*touch, 24, 0, 7)
        c.fill()
    surface.flush()
    return bytes(surface.get_data())


# --- the stream -------------------------------------------------------------

class Encoder:
    def __init__(self, width, height):
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
        self._gst = Gst
        encoder = next((e for name, e in (
            ("x264enc", "x264enc tune=zerolatency speed-preset=ultrafast bitrate=6000 key-int-max=30"),
            ("openh264enc", "openh264enc bitrate=6000000 gop-size=30"),
        ) if Gst.ElementFactory.find(name)), None)
        if not encoder:
            raise SystemExit("ERROR: neither x264enc nor openh264enc is installed")
        self._pipeline = Gst.parse_launch(
            f"appsrc name=src format=time caps=video/x-raw,format=BGRx,width={width},height={height},framerate=30/1 "
            f"! videoconvert ! video/x-raw,format=I420 ! {encoder} ! h264parse config-interval=-1 "
            "! video/x-h264,stream-format=byte-stream,alignment=au ! appsink name=sink sync=false")
        self._pipeline.set_state(Gst.State.PLAYING)
        self._count = 0

    def frame(self, pixels):
        buffer = self._gst.Buffer.new_wrapped(pixels)
        buffer.pts = self._count * self._gst.SECOND // 30
        buffer.duration = self._gst.SECOND // 30
        self._count += 1
        self._pipeline.get_by_name("src").emit("push-buffer", buffer)
        sample = self._pipeline.get_by_name("sink").emit("try-pull-sample", self._gst.SECOND)
        if not sample:
            return b""
        buffer = sample.get_buffer()
        return buffer.extract_dup(0, buffer.get_size())

    def close(self):
        self._pipeline.set_state(self._gst.State.NULL)


def receive(sock, count):
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return data


def read_control(sock, changes):
    """The messages of the computer, as (name, values...)."""
    try:
        while True:
            kind = receive(sock, 1)[0]
            if kind == 0:
                action, code, _repeat, meta = struct.unpack(">BIII", receive(sock, 13))
                changes.put(("key", action, code, meta))
            elif kind == 1:
                changes.put(("text", receive(sock, struct.unpack(">I", receive(sock, 4))[0]).decode()))
            elif kind == 2:
                action, _pointer, x, y = struct.unpack(">BQii", receive(sock, 17))
                receive(sock, 14)
                changes.put(("touch", action, x, y))
            elif kind == 3:
                receive(sock, 20)
                changes.put(("scroll",))
            elif kind == 8:
                receive(sock, 1)
            elif kind == 9:
                sequence, _paste, length = struct.unpack(">QBI", receive(sock, 13))
                changes.put(("paste", receive(sock, length).decode()))
                sock.sendall(struct.pack(">BQ", 1, sequence))
            elif kind == 16:
                changes.put(("start", receive(sock, receive(sock, 1)[0]).decode()))
            elif kind == 21:
                changes.put(("resize", *struct.unpack(">HH", receive(sock, 4))))
            else:
                note("unknown message", kind)
                return
    except (EOFError, OSError):
        changes.put(None)


def stream(command):
    options = dict(o.split("=", 1) for o in re.search(r"PHONETABS_ARGS='([^']*)'", command).group(1).split()[1:])
    note("stream", json.dumps(options))
    listener = socket.create_server(("127.0.0.1", 0))
    os.makedirs(path("ports"), exist_ok=True)
    temporary = path("ports", options["scid"] + ".tmp")
    with open(temporary, "w") as f:
        f.write(str(listener.getsockname()[1]))
    os.replace(temporary, path("ports", options["scid"]))
    first = listener.accept()[0]
    first.sendall(b"\0")
    if options.get("video") == "false":
        first.sendall(b"Pretended".ljust(64, b"\0") + b"opus")
        moment = 0
        try:
            while True:
                first.sendall(struct.pack(">QI", moment, 3) + b"\xfc\xff\xfe")  # 20 ms of silence
                moment += 20_000
                time.sleep(.02)
        except OSError:
            return
    control = listener.accept()[0]
    first.sendall(b"Pretended".ljust(64, b"\0") + b"h264")
    width, height, dpi = map(int, re.split("[x/]", options["new_display"]))
    display = os.getpid() % 100000 + 1
    os.makedirs(path("displays"), exist_ok=True)
    with open(path("displays", str(display)), "w"):
        pass
    say(f"[server] INFO: New display: {width}x{height}/{dpi} (id={display})\n")
    changes = queue.SimpleQueue()
    threading.Thread(target=read_control, args=(control, changes), daemon=True).start()
    encoder, app, touch, text, start = None, APPS[0], None, "", time.time()
    try:
        while True:
            try:
                change = changes.get(timeout=.25)
            except queue.Empty:
                change = ("still",)
            if change is None:
                return
            if change[0] != "still":
                note(*change)
            if change[0] == "start":
                app = next((a for a in APPS if a[0] == change[1]), app)
            elif change[0] == "touch":
                touch = change[2:] if change[1] != 1 else None if change[2] < 40 else change[2:]
            elif change[0] in ("text", "paste"):
                text += change[1]
            elif change[0] == "resize":
                width, height = change[1:]
                if encoder:
                    encoder.close()
                encoder = None
            if encoder is None:
                encoder = Encoder(width, height)
                first.sendall(struct.pack(">III", 0x80000000, width, height))
            data = encoder.frame(draw(app, width, height, dpi, touch, text))
            if data:
                first.sendall(struct.pack(">QI", int((time.time() - start) * 1e6), len(data)) + data)
    except OSError:
        pass
    finally:
        os.unlink(path("displays", str(display)))


# --- the commands -----------------------------------------------------------

STATE = """wifi=1
bluetooth=0
data=1
airplane=0
dnd=0
rotation=1
brightness=140
ringer=2
location=true
dark=Night mode: no
volume=[V] volume is 7 in range [0..15]
  status: 2
  level: 84
"""


def shell(serial, command):
    device = devices().get(serial)
    if not device:
        sys.exit(f"adb: device '{serial}' not found")
    if "phonetabs.Stream" in command:
        stream(command)
    elif "phonetabs.Helper list" in command:
        language = command.split("Helper list ")[1].split()[0]
        for package, name, arabic, _colour, _sign, category in APPS:
            say(json.dumps({"pkg": package, "label": name, "label_en": name, "updated": 1,
                            "label_local": arabic if language.startswith("ar") else name, "category": category}) + "\n")
    elif "phonetabs.Helper icons" in command:
        words = command.split("Helper icons ")[1].split()
        for app in APPS:
            if app[0] in words:
                say(json.dumps({"pkg": app[0], "png": base64.b64encode(icon(app, int(words[0]))).decode()}) + "\n")
    elif "phonetabs.Control" in command:
        say("torch off\n")
        for line in sys.stdin:
            if not line.startswith("type "):
                note("control", line.strip())
            words = line.split()
            if words[0] == "type":
                locked = devices().get(serial, {}).get("locked")
                if locked == "yes":
                    note("typed", base64.b64decode(words[3]).decode())
                say(f"typed {words[1]} {locked or 'open'}\n")
            else:
                say(line if words[0] == "torch" else "ok\n")
    elif command.startswith("logcat"):
        before = None
        while serial in devices():
            now = read("notifications.txt") + read("call.txt")
            if before is not None and now != before:
                say("I notification_enqueue: x\n")
            before = now
            time.sleep(.1)
    elif "getprop ro.build.version.sdk" in command:
        say(f"{device.get('sdk', 34)}\n{device['model']}\n{device['model']}\n")
    elif command.startswith("dumpsys notification"):
        say(read("notifications.txt"))
    elif command.startswith("dumpsys telephony"):
        say(read("call.txt", "mCallState=0\n"))
    elif command.startswith("cmd activity stack list"):
        for display in os.listdir(path("displays")) if os.path.isdir(path("displays")) else ():
            say(f"RootTask displayId={display}\n")
        say(read("windows.txt"))
    elif "settings get" in command:
        say(STATE)
    elif command.startswith("ls -a"):
        say(".\n..\nphoto.jpg\n")
    elif command.startswith("ip "):
        say("    inet 127.0.0.1/8 scope host lo\n    inet 192.0.2.7/24 brd 192.0.2.255 scope global wlan0\n")
    elif not command.startswith("stat "):
        note("shell", command)


def main(arguments):
    serial = None
    if arguments[:1] == ["-s"]:
        serial, arguments = arguments[1], arguments[2:]
    command, rest = arguments[0], arguments[1:]
    if command in ("shell", "exec-out"):
        shell(serial, " ".join(word for word in rest if word != "-T"))
    elif command == "track-devices":
        before = None
        while True:
            now = "".join(f"{s}\t{d['state']}\n" for s, d in devices().items())
            if now != before:
                say(f"{len(now.encode()):04x}{now}")
                before = now
            time.sleep(.1)
    elif command == "devices":
        say("List of devices attached\n" + "".join(
            f"{s}    {d['state']} product:x model:{d['model'].replace(' ', '_')} device:x\n" for s, d in devices().items()))
    elif command == "forward" and rest[0] == "tcp:0":
        name = rest[1].rpartition("_")[2]
        for _attempt in range(200):
            port = read(os.path.join("ports", name))
            if port:
                say(port + "\n")
                return
            time.sleep(.05)
        sys.exit("no such stream")
    elif command == "connect":
        note(command, *rest)
        say(f"connected to {rest[0]}\n" if rest[0].startswith("192.0.2.") else "failed to connect\n")
    elif command == "pair":
        note(command, *rest)
        say(f"Successfully paired to {rest[0]}\n" if rest[1] == "123456" else "Failed: wrong code\n")
    elif command == "install" and rest[-1].endswith("bad.apk"):
        sys.exit("adb: failed to install bad.apk: Failure [INSTALL_FAILED_INVALID_APK]")
    elif command not in ("start-server", "forward"):
        note(command, *rest)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (BrokenPipeError, KeyboardInterrupt):
        pass
