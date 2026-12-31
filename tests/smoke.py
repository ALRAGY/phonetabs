#!/usr/bin/env python3
"""Runs the whole program with a pretended phone and checks what it does.

Needs a screen: on a server use
    xvfb-run -a dbus-run-session -- python3 tests/smoke.py
With --screenshots FOLDER it also saves the pictures for the README, and with
--installed FOLDER it tests that copy of the program (Windows) instead of this one.
"""

import faulthandler
import json
import os
import shlex
import shutil
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
OPTIONS = dict(zip(sys.argv[1::2], sys.argv[2::2]))
SHOTS = OPTIONS.get("--screenshots")
INSTALLED = OPTIONS.get("--installed")
HOME = tempfile.mkdtemp(prefix="phonetabs-smoke-")
FAKE = os.path.join(HOME, "phone")
PICTURES = os.path.join(HOME, "Pictures")
os.makedirs(FAKE)
os.makedirs(PICTURES)
os.makedirs(os.path.join(HOME, "config", "phonetabs"))
LANGUAGE = os.environ.get("PHONETABS_TEST_LANGUAGE", "en")
with open(os.path.join(HOME, "config", "phonetabs", "settings.json"), "w") as f:
    json.dump({"language": LANGUAGE, "pinned": ["org.example.notes", "org.example.messages"]}, f)
with open(os.path.join(HOME, "config", "user-dirs.dirs"), "w") as f:
    f.write(f'XDG_PICTURES_DIR="{PICTURES}"\n')
os.environ.update(
    XDG_CONFIG_HOME=os.path.join(HOME, "config"), XDG_CACHE_HOME=os.path.join(HOME, "cache"),
    XDG_DATA_HOME=os.path.join(HOME, "data"), PHONETABS_FAKE_DIR=FAKE, GSETTINGS_BACKEND="memory",
    PHONETABS_ADB=shlex.join([sys.executable, os.path.join(HERE, "fake_phone.py")]) if os.name != "nt"
    else f"{sys.executable} {os.path.join(HERE, 'fake_phone.py')}")
if INSTALLED:
    import runpy
    runpy.run_path(os.path.join(INSTALLED, "app", "start.py"))  # as PhoneTabs.exe does it, but without starting
else:
    sys.path.insert(0, os.path.dirname(HERE))

from phonetabs import app as program  # noqa: E402
from phonetabs import media  # noqa: E402
from phonetabs import session as proto  # noqa: E402
from gi.repository import Adw, GdkPixbuf, Gio, GLib, Graphene, Gst, Gtk  # noqa: E402

# Pretend that some GStreamer elements are not installed.
WITHOUT = os.environ.get("PHONETABS_TEST_WITHOUT", "").split()
_exists = media._exists
media._exists = lambda name: name not in WITHOUT and _exists(name)

if sys.platform != "linux":
    GLib.get_user_special_dir = lambda _which: PICTURES

PIXEL = {"state": "device", "model": "Demo phone", "sdk": 34}
NOTIFICATION = """    NotificationRecord(0x0{n}: pkg={package} user=UserHandle{{0}} id={n} tag=x importance={importance} key=0|{package}|{n}|x|10: Notification(channel=c flags=0x10 category=msg vis=PRIVATE))
      extras={{
          android.title=String ({title})
          android.text=String ({text})
      }}
      when={when}
"""


def put(name, text):
    temporary = os.path.join(FAKE, name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as f:
        f.write(text)
    for _attempt in range(50):
        try:
            os.replace(temporary, os.path.join(FAKE, name))
            return
        except PermissionError:  # Windows: somebody is just reading it
            time.sleep(.01)
    raise OSError(f"{name} stays busy")


def plug(**phones):
    put("devices.json", json.dumps(phones))


def notify(*items):
    now = int(time.time() * 1000)
    put("notifications.txt", "".join(NOTIFICATION.format(
        n=n, package=f"org.example.{app}", title=title, text=text, importance=importance, when=now - age * 60000)
        for n, (app, title, text, importance, age) in enumerate(items, 1)))


def asked(text):
    try:
        with open(os.path.join(FAKE, "log.txt"), encoding="utf-8") as f:
            return text in f.read()
    except OSError:
        return False


def typed(*kinds):
    """All that arrived in these ways, joined."""
    with open(os.path.join(FAKE, "log.txt"), encoding="utf-8") as f:
        return "".join(line[len(kind):-1] for line in f for kind in kinds if line.startswith(kind))


def picture_of(page):
    texture = page.screen.picture()
    if not texture:
        return None
    path = os.path.join(HOME, "picture.png")
    texture.save_to_png(path)
    return GdkPixbuf.Pixbuf.new_from_file(path)


def pixel(page, x, y, _last=[0]):
    if time.monotonic() - _last[0] < .4:
        return None  # reading the picture is slow, and the program needs time as well
    _last[0] = time.monotonic()
    pixels = picture_of(page)
    if not pixels or x >= pixels.get_width() or y >= pixels.get_height():
        return None
    offset = y * pixels.get_rowstride() + x * pixels.get_n_channels()
    return tuple(pixels.get_pixels()[offset:offset + 3])


def is_red(colour):
    return colour is not None and colour[0] > 200 and colour[1] < 70 and colour[2] < 70


def paint(window):
    width, height = window.get_width(), window.get_height()
    snapshot = Gtk.Snapshot()
    Gtk.WidgetPaintable.new(window).snapshot(snapshot, width, height)
    return snapshot.to_node(), Graphene.Rect().init(0, 0, width, height)


def save(window, name):
    os.makedirs(SHOTS, exist_ok=True)
    node, area = paint(window)
    if node:
        window.get_native().get_renderer().render_texture(node, area).save_to_png(os.path.join(SHOTS, name + ".png"))


def shot(window, name):
    """Steps of the scenario. The program runs on in between: a loop of its own in
    here has stood still on macOS."""
    if not SHOTS:
        return
    if hasattr(window.toasts, "dismiss_all"):
        window.toasts.dismiss_all()
        yield from pause(.6)
    # What has just been shown is not laid out yet, and then there is nothing to paint.
    yield None, lambda: paint(window)[0] is not None
    save(window, name)


def scenario(app):
    """Every yield is (what is expected, a function that says whether it is so)."""
    def window():
        return app._library_window()

    def status():
        return window().library._status.get_title() if window() else ""

    def expect(text):
        return lambda: status() == program._(text) and window().library.get_visible_child_name() == "status"

    yield "an empty page without a phone", expect("Connect your phone to the computer")
    plug(A={**PIXEL, "state": "unauthorized"})
    yield "a phone that must allow the computer", expect("Allow the connection on your phone")
    plug(A={**PIXEL, "state": "no permissions (missing udev rules?)"})
    yield "a phone without USB rules", expect("The computer may not use the phone")
    plug(A={**PIXEL, "sdk": 28})
    yield "an old phone", expect("This phone is too old")
    plug()
    yield "the old phone gone", expect("Connect your phone to the computer")
    plug(A=PIXEL)
    yield "the list of apps", lambda: len(app.apps) == 12 and window().library.get_visible_child_name() == "apps"
    yield "the icons", lambda: all(os.path.exists(a.icon_path) for a in app.apps)
    yield "the name of the phone", lambda: app.device_name == "Demo phone" and app.controls and app._events
    yield from pause(.7)
    yield from shot(window(), "library")

    library = window().library
    library.search.set_text("mus")
    yield "a search", lambda: [t.app.name for t in library._tiles.values() if library._matches(t)] in (["Music"], ["الموسيقى"])
    library._open_first()
    page = window()._page()
    yield "the picture of the app", lambda: page._session and page._session.frames and not page._cover.get_visible()
    yield "a picture of the size of the tab", lambda: page.screen._size == page._display[:2]
    yield "the right app", lambda: asked("start org.example.music")
    yield "the sound", lambda: app._sound and asked('"video": "false"')

    page.screen._touch(proto.ACTION_DOWN, 200, 300)
    yield "a touch where it was made", lambda: is_red(pixel(page, 200, 300))
    page.screen._touch(proto.ACTION_UP, 0, 0)
    yield "the touch gone", lambda: (pixel(page, 200, 300) or (255, 0, 0))[1] > 70
    for text in ("a", "b", "س", "ل", "ا", "م", " ok"):
        page._session.type_text(text)
    page._session.key(proto.KEY_BACK)
    yield "typed text in its order", lambda: typed("text ", "paste ") == "abسلام ok"
    yield "the key after the text", lambda: asked(" ok\nkey 0 4 0\nkey 1 4 0\n")

    # A locked phone gives no app its clipboard, so all of the text goes another way.
    plug(A={**PIXEL, "locked": "yes"})
    for text in ("ن", "ع", "م"):
        page._session.type_text(text)
    yield "a text on a locked phone", lambda: page._session._locked and typed("typed ") == "نعم"
    page._session.key(67)
    for text in ("o", "k", "س"):
        page._session.type_text(text)
    yield "both languages in their order on a locked phone", lambda: typed("typed ") == "نعمokس"
    check(typed("text ", "paste ") == "abسلام ok", "nothing went through the clipboard meanwhile")
    plug(A={**PIXEL, "locked": "failed"})
    page._session.type_text("ص")
    page._session.type_text("x")
    yield "Latin letters where nothing else is possible", lambda: asked("text x")
    plug(A=PIXEL)
    page._session.type_text("ع")
    yield "the clipboard again after unlocking", lambda: typed("text ", "paste ") == "abسلام okxع"

    before = page._display
    page.set_phone_shape(True)
    yield "the shape of a phone", lambda: page._display != before and page.screen._size == page._display[:2] \
        and page.screen._size[0] < page.screen._size[1]
    page.set_phone_shape(False)
    yield "the whole window again", lambda: page.screen._size == before[:2]

    display = page._session.display_id
    put("windows.txt", f"  Window #1 Window{{1 u0 org.example/.Person}}:\n    mDisplayId={display}\n      fl=81812100\n    isVisible=true\n")
    yield "a word about a screen that the app hides", page._hidden.get_visible
    yield from shot(window(), "hidden")
    page._hidden.get_last_child().emit("clicked")
    put("windows.txt", "")
    yield "nothing more once it is left", lambda: not page._hidden.get_visible()

    window()._screenshot()
    yield "a saved picture", lambda: len(os.listdir(PICTURES)) == 1
    saved = GdkPixbuf.Pixbuf.new_from_file(os.path.join(PICTURES, os.listdir(PICTURES)[0]))
    check((saved.get_width(), saved.get_height()) == page.screen._size, "the saved picture has the size of the app")

    # Files: one name is taken on the phone, one app cannot be installed.
    names = ["photo.jpg", "good.apk", "bad.apk"]
    for name in names:
        with open(os.path.join(HOME, name), "w") as f:
            f.write("x")
    window()._send_files([Gio.File.new_for_path(os.path.join(HOME, "photo.jpg"))])
    yield "a file sent without replacing another", lambda: asked("photo.jpg /sdcard/Download/photo (1).jpg")
    window()._send_files([Gio.File.new_for_path(os.path.join(HOME, name)) for name in names[1:]])
    yield "a question before installing", lambda: isinstance(window().get_visible_dialog(), Adw.AlertDialog)
    check(not asked("install -r"), "nothing is installed before the answer")
    dialog = window().get_visible_dialog()
    yield from pause(.5)  # nobody can answer before it is painted
    dialog.emit("response", "install")
    dialog.force_close()
    yield "the question gone", lambda: window().get_visible_dialog() is None
    yield "an app installed", lambda: asked("good.apk")

    window().detach_selected()
    yield "a second window with the same app", lambda: len(app._windows()) == 2 and page.get_root() is not window() \
        and page._session and page._session.frames
    other = page.get_root()
    other.tabs.close_page(other.tabs.get_page(page))
    yield "the second window closed with its tab", lambda: len(app._windows()) == 1
    yield "the display on the phone gone", lambda: not os.listdir(os.path.join(FAKE, "displays"))

    # Notifications and calls.
    notify()
    yield from pause(1)
    notify(("messages", "Lina", "See you at six, then?", 4, 0), ("calendar", "Dentist", "Tomorrow at 10:30", 4, 12),
           ("weather", "Rain in the evening", "Take an umbrella", 2, 50))
    yield "the notifications", lambda: len(app.panel_notifications()) == 3
    check(window()._bell._count.get_label() == "2", "the bell counts those that are not silent")
    if SHOTS:
        app.open_app("org.example.photos")
        app.open_app("org.example.notes")
    app.open_app("org.example.messages")
    page = window()._page()
    yield "another app", lambda: page._session and page._session.frames and not page._cover.get_visible()
    yield from pause(.7)
    yield from shot(window(), "app")
    window().toggle_panel()
    yield "the quick settings", lambda: app.controls.state.get("wifi") is True and "torch" in app.controls.state
    check(not window()._bell._count.get_visible(), "the bell is quiet once the panel was seen")
    yield from pause(.7)
    yield from shot(window(), "panel")
    app.controls.set("wifi", False)
    app.controls.set("torch", True)
    yield "a setting changed on the phone", lambda: asked("cmd wifi set-wifi-enabled disabled") and asked("control torch on")
    app.dismiss_notifications(app.panel_notifications()[:1])
    yield "a notification removed", lambda: asked("control dismiss 0 org.example.messages") and len(app.panel_notifications()) == 2
    window().toggle_panel()
    put("call.txt", "mCallState=1\nmCallIncomingNumber=5550100\n")
    yield "a call", lambda: window().call_bar.get_reveal_child() and app.call == (1, "5550100")
    app._answer()
    yield "the call answered", lambda: asked("input keyevent 5")
    put("call.txt", "mCallState=0\n")
    yield "the end of the call", lambda: not window().call_bar.get_reveal_child()

    # The cable comes loose, and a second phone appears.
    plug()
    yield "a tab that waits for the phone", lambda: page.lost_phone and page._cover.get_visible()
    plug(A=PIXEL)
    yield "the app back by itself", lambda: page._session and page._session.frames and not page._cover.get_visible()
    plug(A=PIXEL, B={**PIXEL, "model": "Second phone"})
    yield "two phones", lambda: app.several_phones and app.serial == "A"
    app.activate_action("phones", None)
    yield "the dialog of the phones", lambda: window().get_visible_dialog() and len(window().get_visible_dialog()._rows) == 2
    dialog = window().get_visible_dialog()
    yield from pause(.5)
    yield from shot(window(), "phones")
    dialog._pair_address.set_text("192.0.2.9:4000")
    dialog._pair_code.set_text("123456")
    dialog._pair()
    yield "a pairing", lambda: asked("pair 192.0.2.9:4000 123456") and dialog._address.get_text() == "192.0.2.9:"
    dialog._address.set_text("192.0.2.9:4001")
    dialog._connect()
    yield "a wireless connection", lambda: app.settings["address"] == "192.0.2.9:4001"
    app.choose_phone("B")
    yield "the other phone", lambda: app.serial == "B" and app.device_name == "Second phone"
    dialog.force_close()
    yield "the dialog closed", lambda: window().get_visible_dialog() is None
    for name in ("preferences", "shortcuts", "about"):
        app.activate_action(name, None)
        yield f"the dialog “{name}”", lambda: window().get_visible_dialog() is not None
        yield from pause(.4)
        window().get_visible_dialog().force_close()
        yield f"“{name}” closed", lambda: window().get_visible_dialog() is None
    window().fullscreen()
    yield from pause(.4)
    window().unfullscreen()
    yield from pause(.4)
    window().close()


def pause(seconds):
    end = time.monotonic() + seconds
    yield None, lambda: time.monotonic() >= end


failures = []


def check(condition, name):
    print("  ok " if condition else "FAIL ", name, flush=True)
    if not condition:
        failures.append(name)


def main():
    faulthandler.dump_traceback_later(100, exit=True)  # when everything stands still
    Gst.init(None)
    app = program.Application()
    steps = scenario(app)
    state = {"name": None, "ready": lambda: True, "since": time.monotonic(), "finished": False}
    sys.excepthook = lambda *error: (failures.append(str(error[1])), traceback.print_exception(*error))

    def tick():
        try:
            if not state["ready"]():
                if time.monotonic() - state["since"] < 25:
                    return GLib.SOURCE_CONTINUE
                check(False, state["name"] or "pause")
                if app.get_active_window() and SHOTS:
                    save(app.get_active_window(), "failure")
                app.quit()
                return GLib.SOURCE_REMOVE
            if state["name"]:
                check(True, state["name"])
            state["name"], state["ready"] = next(steps)
            state["since"] = time.monotonic()
            faulthandler.dump_traceback_later(60, exit=True)
            return GLib.SOURCE_CONTINUE
        except StopIteration:
            state["finished"] = True
        except Exception:
            traceback.print_exc()
            failures.append(state["name"])
            app.quit()
        return GLib.SOURCE_REMOVE

    GLib.timeout_add(40, tick)
    GLib.timeout_add_seconds(600, app.quit)  # a computer without a graphics card is slow
    app.run(["phonetabs"])
    plug()
    if not state["finished"]:
        failures.append("the scenario did not reach its end")
    shutil.rmtree(HOME, ignore_errors=True)
    print("FAILED: " + "; ".join(map(str, failures)) if failures else "All is well.")
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
