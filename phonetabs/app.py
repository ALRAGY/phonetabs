"""The application: the phone in use, its apps, and what runs beside the windows."""

import logging
import os
import subprocess
import sys

from .i18n import AVAILABLE, RIGHT_TO_LEFT, _  # first: see there

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gst", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gst, Gtk  # noqa: E402

from . import APP_ID, VERSION, WEBSITE, adb, compat, desktop, library, media, phone_events  # noqa: E402
from . import session as proto  # noqa: E402
from .controls import Controls  # noqa: E402
from .phones import PhonesDialog  # noqa: E402
from .window import Window, app_gicon  # noqa: E402

log = logging.getLogger(__name__)

HELP = _("""PhoneTabs: the apps of your Android phone, in tabs on your computer

  phonetabs                   open the program
  phonetabs --launch PACKAGE  open one app at once
  phonetabs --rofi            choose an app from a Rofi menu
  phonetabs --version         show the version
  phonetabs --debug           tell in the terminal what happens, to find a problem
""")
OLDEST_SDK = 29         # Android 10: apps on displays of their own
OLDEST_SOUND_SDK = 30   # Android 11: recording the sound
_ICONS = ("phone-symbolic", "call-start-symbolic", "view-app-grid-symbolic", "rotation-allowed-symbolic",
          "airplane-mode-symbolic", "bluetooth-active-symbolic", "weather-clear-night-symbolic")


class Application(Adw.Application):
    def __init__(self, **kwargs):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE, **kwargs)
        self.settings = library.Settings()
        self.serial = None
        self.device_name = ""
        self.sdk = 0
        self.apps = []
        self.call = (phone_events.IDLE, "")
        self.controls = None
        self.notifications = []
        self._dismissed = {}  # key -> the notification as it was when hidden
        self._seen = {}
        self._devices = []
        self._tracker = None
        self._events = None
        self._notifier = None
        self._sound = None
        self._sound_player = None
        self._waiting_to_open = None

    # --- start ----------------------------------------------------------

    def do_startup(self):
        Adw.Application.do_startup(self)
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if RIGHT_TO_LEFT else Gtk.TextDirection.LTR)
        Gtk.Window.set_default_icon_name(APP_ID)
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(adb.DATA_DIR, "style.css"))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(
            os.path.join(adb.DATA_DIR, "icons"))
        compat.ensure_icons(Gdk.Display.get_default(), _ICONS)

        for name, handler in (
            ("reload", lambda *_: self.reload_apps()), ("preferences", lambda *_: self._preferences()),
            ("shortcuts", lambda *_: self._shortcuts()), ("about", lambda *_: self._about()),
            ("notifications", lambda *_: self._toggle_panel()), ("library", lambda *_: self._show_library()),
            ("phones", lambda *_: PhonesDialog(self).present(self.get_active_window())),
            ("call-answer", lambda *_: self._answer()),
            ("call-hang-up", lambda *_: self._hang_up()),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
        for name, handler in (
            ("open", self.open_app), ("open-window", lambda p: self.open_app(p, new_window=True)),
            ("pin", self._pin), ("rename", self._rename),
        ):
            action = Gio.SimpleAction.new(name, GLib.VariantType("s"))
            action.connect("activate", lambda _a, target, handler=handler: handler(target.get_string()))
            self.add_action(action)
        sound = Gio.SimpleAction.new_stateful("sound", None, GLib.Variant("b", self.settings["sound"]))
        sound.connect("change-state", self._on_sound)
        self.add_action(sound)
        self.set_accels_for_action("app.library", ["<Control>t"])
        self.set_accels_for_action("app.notifications", ["F9"])
        self.set_accels_for_action("app.preferences", ["<Control>comma"])
        self.set_accels_for_action("win.close-tab", ["<Control>w"])
        self.set_accels_for_action("win.screenshot", ["<Control><Shift>s"])
        self.set_accels_for_action("win.fullscreen", ["F11"])

        self._notifier = desktop.create(self)
        self._start_tracking()

    def _start_tracking(self):
        if not adb.ADB or self._tracker:
            return
        self._tracker = adb.DeviceTracker(self._on_devices)
        address = self.settings["address"]
        if address:
            def answered(_answer, error):
                if error:
                    log.info("%s: %s", address, error)
            adb.in_thread(lambda: adb.connect(address), answered)

    def do_command_line(self, command_line):
        arguments = command_line.get_arguments()[1:]
        if len(arguments) == 2 and arguments[0] == "--launch":
            self.activate()
            self.open_app(arguments[1])
        else:
            self.activate()
        return 0

    def do_activate(self):
        window = self._library_window()
        if window is None:
            window = Window(self, with_library=True)
            self._update_library()
        window.present()

    def do_shutdown(self):
        for window in self._windows():
            for page in window.session_pages():
                page.stop()
        self._stop_sound()
        if self._events:
            self._events.stop()
        if self.controls:
            self.controls.close()
        if self._tracker:
            self._tracker.stop()
        Adw.Application.do_shutdown(self)

    def _windows(self):
        return [w for w in self.get_windows() if isinstance(w, Window)]

    def _library_window(self):
        return next((w for w in self._windows() if w.library), None)

    def _session_pages(self):
        return [(w, page) for w in self._windows() for page in w.session_pages()]

    def toast_window(self):
        window = self.get_active_window()
        return window if isinstance(window, Window) else next(iter(self._windows()), None)

    def _show_library(self):
        self.activate()
        self._library_window().show_library()

    # --- phone ----------------------------------------------------------

    def _on_devices(self, devices):
        self._devices = devices
        ready = [serial for serial, state in devices if state == "device"]
        # The one in use stays; otherwise the one that was chosen last.
        preferred = [serial for serial in (self.serial, self.settings["phone"]) if serial in ready]
        serial = (preferred + ready + [None])[0]
        if serial != self.serial:
            self._use(serial)
        elif serial is None:
            self._update_library()

    def choose_phone(self, serial):
        self.settings["phone"] = serial
        if serial != self.serial and (serial, "device") in self._devices:
            self._use(serial)

    @property
    def several_phones(self):
        return sum(state == "device" for _serial, state in self._devices) > 1

    def _use(self, serial):
        if self.serial:
            for _window, page in self._session_pages():
                page.phone_lost()
        if self._events:
            self._events.stop()
            self._events = None
            self._on_call(phone_events.IDLE, "")
            self._on_list([])
        if self.controls:
            self.controls.close()
            self.controls = None
        self.serial = serial
        self.device_name = ""
        self.sdk = 0
        self.apps = library.cached_apps(serial, self.settings["local_names"]) if serial else []
        self._update_library()
        if serial:
            self.reload_apps()

    def reload_apps(self):
        serial = self.serial
        if not serial:
            return
        local_names = self.settings["local_names"]

        def work():
            facts = adb.run(["shell", "getprop ro.build.version.sdk; settings get global device_name; "
                                      "getprop ro.product.model"], serial).splitlines()
            sdk = int(facts[0]) if facts and facts[0].strip().isdigit() else 0
            name = next((n.strip() for n in facts[1:] if n.strip() not in ("", "null")), serial)
            if 0 < sdk < OLDEST_SDK:
                return None, name, sdk
            # At boot the phone answers adb before it can list its apps.
            for attempt in range(4):
                try:
                    apps = library.fetch_apps(serial, local_names)
                    break
                except adb.AdbError:
                    if attempt == 3 or serial != self.serial:
                        raise
                    GLib.usleep(1_500_000)
            return apps, name, sdk

        def done(result, error):
            if serial != self.serial:
                return
            if error:
                log.warning("no app list: %s", error)
                if not self.apps:
                    self._library_status("dialog-warning-symbolic", _("The apps of the phone could not be read"),
                                         str(error), button=(_("Try again"), self.reload_apps))
                return
            self.apps, self.device_name, self.sdk = result
            if self.apps is None:
                self.apps = []
                self._update_library()
                return
            self._update_library()
            adb.in_thread(lambda: library.fetch_icons(
                serial, result[0], lambda app: GLib.idle_add(lambda: self._on_icon(app) and False)))
            for _window, page in self._session_pages():
                if page.lost_phone and self.find_app(page.app.package):
                    page.restart()
            self._update_events()
            self._update_panels()  # the names of the apps are known now
            if self._waiting_to_open:
                package, self._waiting_to_open = self._waiting_to_open, None
                self.open_app(package)

        adb.in_thread(work, done)

    def _on_icon(self, app):
        window = self._library_window()
        if window:
            window.library.update_icon(app)

    def _library_status(self, *args, **kwargs):
        window = self._library_window()
        if window:
            window.library.show_status(*args, **kwargs)

    def _update_library(self):
        window = self._library_window()
        for each in self._windows():
            each.update_title()
        if not window:
            return
        states = [state for _serial, state in self._devices]
        missing = media.missing_elements()
        if not adb.ADB:
            self._no_adb()
        elif missing:
            self._library_status("dialog-error-symbolic", _("Some media components are missing"), _("Install the GStreamer plugins that contain: {names}").format(names=", ".join(missing)))
        elif self.apps:
            window.library.show_apps(self.apps)
        elif 0 < self.sdk < OLDEST_SDK:
            self._library_status("phone-symbolic", _("This phone is too old"),
                                 _("Apps in windows need Android 10 or newer."))
        elif self.serial:
            self._library_status("phone-symbolic", _("Reading the apps of the phone…"), busy=True)
        elif "unauthorized" in states:
            self._library_status("channel-secure-symbolic", _("Allow the connection on your phone"),
                                 _("Unlock the phone, then tap “Allow” in the message about USB debugging."))
        elif any(state.startswith("no permissions") for state in states):
            self._library_status("channel-secure-symbolic", _("The computer may not use the phone"),
                                 _("Install the USB rules for Android phones (the package android-udev-rules or "
                                   "android-sdk-platform-tools-common), then plug the cable in again."))
        elif self._devices:
            self._library_status("phone-symbolic", _("The phone does not respond"), _("Unplug the cable and plug it in again."))
        else:
            self._library_status("phone-symbolic", _("Connect your phone to the computer"),
                                 _("Use a USB cable, and turn on “USB debugging” in the developer options of the phone."),
                                 button=(_("Connect without a cable"), lambda: self.activate_action("phones", None)))

    def _no_adb(self):
        if not adb.can_download():
            self._library_status("dialog-error-symbolic", _("adb is not installed"),
                                 _("Install the package android-tools or adb, then open PhoneTabs again."))
            return
        self._library_status(
            "folder-download-symbolic", _("One more part is needed"),
            _("PhoneTabs talks to the phone through adb, a free tool from Google. It can be downloaded now (about "
              "10 MB); by doing so you accept the <a href=\"{terms}\">terms of the Android SDK</a>. You can also "
              "install the package android-tools or adb yourself.").format(terms=adb.SDK_TERMS),
            button=(_("Download adb"), self._download_adb), markup=True)

    def _download_adb(self):
        self._library_status("folder-download-symbolic", _("Downloading adb…"), busy=True)

        def done(_result, error):
            if error:
                self._library_status("dialog-warning-symbolic", _("adb could not be downloaded"), str(error),
                                     button=(_("Try again"), self._download_adb))
            else:
                self._start_tracking()
                self._update_library()

        adb.in_thread(adb.download_adb, done)

    # --- opening apps ---------------------------------------------------

    icon_of = staticmethod(app_gicon)

    def find_app(self, package):
        return next((app for app in self.apps if app.package == package), None)

    def open_app(self, package, new_window=False):
        for window, page in self._session_pages():
            if page.app.package == package:
                window.select(page)
                return
        app = self.find_app(package)
        window = self._library_window()
        if not self.serial or not app:
            if self.device_name and self.serial:
                window.toasts.add_toast(Adw.Toast(title=_("This app is not on the phone")))
            else:
                self._waiting_to_open = package  # until the phone has answered
            return
        if new_window or not window:
            window = Window(self, with_library=False)
        window.add_session(app)
        window.present()

    def _pin(self, package):
        pinned = list(self.settings["pinned"])
        pinned.remove(package) if package in pinned else pinned.append(package)
        self.settings["pinned"] = pinned
        window = self._library_window()
        if window:
            window.library.show_pinned()

    def _rename(self, package):
        app = self.find_app(package)
        if not app:
            return
        entry = Gtk.Entry(text=app.name, activates_default=True)
        dialog = Adw.AlertDialog(heading=_("Rename"), body=_("Leave it empty to restore the original name."), extra_child=entry)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("save", _("Save"))
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")

        def answered(_dialog, response):
            if response == "save":
                library.save_custom_name(package, entry.get_text())
                self._rebuild_names()

        dialog.connect("response", answered)
        dialog.present(self.get_active_window())

    def _rebuild_names(self):
        if self.serial:
            self.apps = library.cached_apps(self.serial, self.settings["local_names"])
            self._update_library()

    # --- sound ----------------------------------------------------------

    def sessions_changed(self):
        if self.settings["sound"] and self.serial and self.sdk >= OLDEST_SOUND_SDK and any(
                page.running for _window, page in self._session_pages()):
            if not self._sound:
                self._sound_player = media.AudioPlayer(lambda _message: self._stop_sound())
                self._sound = proto.AudioSession(self.serial, self._sound_player.push, self._stop_sound)
        else:
            self._stop_sound()

    def _stop_sound(self):
        sound, self._sound = self._sound, None
        player, self._sound_player = self._sound_player, None
        if sound:
            sound.close()
        if player:
            player.stop()

    def _on_sound(self, action, value):
        action.set_state(value)
        self.settings["sound"] = value.get_boolean()
        self.sessions_changed()

    # --- notifications and calls ----------------------------------------

    def _update_events(self):
        if self.serial and not self._events:
            self._events = phone_events.PhoneEvents(
                self.serial, self._on_list, self._on_notification, self._on_call)
        if self.serial and not self.controls:
            self.controls = Controls(self.serial, self._on_controls)
            self.watch_controls()

    def _on_controls(self):
        for window in self._windows():
            window.update_controls()

    def watch_controls(self):
        """The phone is asked about its settings only while a panel shows them."""
        if self.controls:
            self.controls.watch(any(window.panel_open for window in self._windows()))

    def _on_list(self, items):
        for gone in {n.key for n in self.notifications} - {n.key for n in items}:
            self._notifier.withdraw(gone)
            self._dismissed.pop(gone, None)
            self._seen.pop(gone, None)
        self.notifications = items
        self._update_panels()

    def panel_notifications(self):
        """What the panel lists, newest first. One that was hidden comes back
        when its app changes it, as with a new message in the same chat."""
        items = [n for n in self.notifications
                 if not n.ongoing and not n.summary and n.category != "call" and self._dismissed.get(n.key) != n]
        return sorted(items, key=lambda n: -n.time)

    def dismiss_notifications(self, items):
        """Remove them here at once, and from the phone. One that its app has
        locked stays on the phone, but no longer in the panel."""
        items = list(items)
        for item in items:
            self._dismissed[item.key] = item
            self._notifier.withdraw(item.key)
        # A group without members would leave an empty heading on the phone.
        groups = {n.group for n in items if n.group}
        groups -= {n.group for n in self.notifications if not n.summary and self._dismissed.get(n.key) != n}
        items += [n for n in self.notifications if n.summary and n.group in groups]
        if self.controls:
            for item in items:
                self.controls.dismiss(item)
        self._update_panels()

    def notifications_seen(self):
        self._seen = {n.key: n for n in self.notifications}
        self._update_panels()

    def _update_panels(self):
        windows = self._windows()
        if any(window.panel_open for window in windows):
            self._seen = {n.key: n for n in self.notifications}
        unseen = sum(not n.silent and self._seen.get(n.key) != n for n in self.panel_notifications())
        for window in windows:
            window.update_notifications(unseen)

    def _toggle_panel(self):
        window = self.get_active_window()
        if isinstance(window, Window):
            window.toggle_panel()

    def _on_notification(self, item):
        if not self.settings["notifications"]:
            return
        app = self.find_app(item.package)
        icon = app.icon_path if app and os.path.exists(app.icon_path) else "phone-symbolic"
        title = item.title or (app.name if app else item.package)
        actions = [("default", _("Open"), lambda: self._open_from_outside(item.package))] if app else []
        self._notifier.show(item.key, title, item.text, icon, actions)

    def _open_from_outside(self, package):
        self.activate()
        self.open_app(package)

    def _on_call(self, state, who):
        if not self.settings["calls"]:
            state, who = phone_events.IDLE, ""
        self.call = (state, who)
        for window in self._windows():
            window.call_bar.update(state, who)
        if state == phone_events.RINGING:
            self._notifier.show("call", _("Incoming call"), who or _("Unknown number"), "call-start-symbolic", [
                ("answer", _("Answer"), self._answer), ("reject", _("Decline"), self._hang_up)], urgent=True)
        elif self._notifier:
            self._notifier.withdraw("call")

    def _answer(self):
        if self.serial:
            phone_events.answer(self.serial)

    def _hang_up(self):
        if self.serial:
            phone_events.hang_up(self.serial)

    # --- dialogs --------------------------------------------------------

    def _preferences(self):
        dialog = Adw.PreferencesDialog(title=_("Preferences"))
        page = Adw.PreferencesPage()
        dialog.add(page)

        def group(title, description=""):
            result = Adw.PreferencesGroup(title=title, description=description)
            page.add(result)
            return result

        def switch(parent, key, title, subtitle, changed=None):
            row = Adw.SwitchRow(title=title, subtitle=subtitle, active=self.settings[key])

            def toggled(*_):
                self.settings[key] = row.get_active()
                if changed:
                    changed()
            row.connect("notify::active", toggled)
            parent.add(row)

        def choice(parent, key, title, subtitle, options, changed=None, default=1):
            values = [value for value, _label in options]
            row = Adw.ComboRow(title=title, subtitle=subtitle,
                               model=Gtk.StringList.new([label for _value, label in options]))
            row.set_selected(values.index(self.settings[key]) if self.settings[key] in values else default)

            def selected(*_):
                self.settings[key] = values[row.get_selected()]
                if changed:
                    changed()
            row.connect("notify::selected", selected)
            parent.add(row)

        display = group(_("Display"))
        choice(display, "content_size", _("Content size"), _("Applies to open apps at once"),
               [(150, _("Small")), (180, _("Medium")), (220, _("Large")), (260, _("Very large"))],
               lambda: [page.update_shape() for _window, page in self._session_pages()])
        choice(display, "bit_rate", _("Picture quality"), _("Applies to apps opened from now on"),
               [(4_000_000, _("Economical")), (8_000_000, _("High")), (16_000_000, _("Highest"))])
        switch(display, "phone_shape", _("Open apps in the shape of a phone"), _("A tall screen instead of the whole window"))
        switch(display, "local_names", _("App names in your language"), _("When the app itself has them"), self._rebuild_names)
        choice(display, "language", _("Language"), _("Applies when PhoneTabs is opened again"),
               [("", _("The language of the desktop"))] + list(AVAILABLE.items()), default=0)
        link = group(_("Connection with the phone"))
        switch(link, "clipboard", _("Shared clipboard"), _("What you copy on the phone reaches the computer"))
        switch(link, "notifications", _("Pop-up notifications"), _("While PhoneTabs is open. The phone panel always works."))
        switch(link, "calls", _("Call alerts"), _("Answer or decline here; you still talk through the phone or its headset"))
        dialog.present(self.get_active_window())

    def _shortcuts(self):
        compat.shortcuts_dialog([
            (_("PhoneTabs"), [
                (_("Back to the list of apps"), "<Control>t"), (_("Close the tab"), "<Control>w"),
                (_("Next tab"), "<Control>Tab"), (_("Phone panel"), "F9"), (_("Full screen"), "F11"),
                (_("Save a picture of the app"), "<Control><Shift>s"), (_("Preferences"), "<Control>comma")]),
            (_("Inside an app"), [
                (_("Back (or the right mouse button)"), "Escape"), (_("Copy"), "<Control>c"),
                (_("Paste from the computer"), "<Control>v"), (_("Select all"), "<Control>a")]),
        ]).present(self.get_active_window())

    def _about(self):
        dialog = Adw.AboutDialog(
            application_name=_("PhoneTabs"), application_icon=APP_ID, version=VERSION, website=WEBSITE,
            issue_url=f"{WEBSITE}/issues", license_type=Gtk.License.APACHE_2_0,
            developer_name=_("The PhoneTabs contributors"),
            comments=_("The apps of your Android phone, in tabs on your computer."))
        dialog.add_legal_section(
            "scrcpy", "© 2018 Genymobile\n© 2018–2026 Romain Vimont", Gtk.License.APACHE_2_0)
        dialog.present(self.get_active_window())


def _rofi():
    """Choose an app in Rofi from the list of the last connected phone."""
    settings = library.Settings()
    apps = {}
    for serial in library.read_json(library.LIBRARY_FILE, {}):
        for app in library.cached_apps(serial, settings["local_names"]):
            apps.setdefault(app.package, app)
    if not apps:
        print(_("Open PhoneTabs once with the phone connected, so that it can read the list of apps."), file=sys.stderr)
        return 1
    apps = sorted(apps.values(), key=library.sort_key)
    lines = "".join(f"{app.name}\0icon\x1f{app.icon_path}\x1fmeta\x1f{app.search}\n" for app in apps)
    try:
        chosen = subprocess.run(["rofi", "-dmenu", "-i", "-show-icons", "-format", "i", "-p", _("PhoneTabs")],
                                input=lines, capture_output=True, text=True)
    except FileNotFoundError:
        print(_("rofi is not installed"), file=sys.stderr)
        return 1
    if chosen.returncode or not chosen.stdout.strip().isdigit():
        return 0
    return main(["phonetabs", "--launch", apps[int(chosen.stdout)].package])


def main(argv=None):
    argv = list(argv or sys.argv)
    debug = "--debug" in argv
    argv = [a for a in argv if a != "--debug"]
    logging.basicConfig(level=logging.DEBUG if debug else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    options = argv[1:]
    if options in (["-h"], ["--help"]):
        print(HELP)
        return 0
    if options == ["--version"]:
        print("PhoneTabs", VERSION)
        return 0
    if options == ["--rofi"]:
        return _rofi()
    if options and not (len(options) == 2 and options[0] == "--launch"):
        print(HELP, file=sys.stderr)
        return 2
    GLib.set_prgname("phonetabs")
    GLib.set_application_name(_("PhoneTabs"))
    Gst.init(None)
    return Application().run(argv)
