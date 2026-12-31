"""Notifications with buttons: from the desktop's own service where there is one
(Linux), otherwise inside the window."""

import logging
import os

from gi.repository import Adw, GdkPixbuf, Gio, GLib

from . import APP_ID
from .i18n import _

log = logging.getLogger(__name__)

_NAME, _PATH = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"


def create(application):
    try:
        bus = application.get_dbus_connection() or Gio.bus_get_sync(Gio.BusType.SESSION)
        bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "StartServiceByName",
                      GLib.Variant("(su)", (_NAME, 0)), None, Gio.DBusCallFlags.NONE, 2000, None)
        return Notifier(bus)
    except GLib.Error as e:
        log.info("no notification service, using the window: %s", e.message)
        return WindowNotifier(application)


def _picture(path):
    """The picture itself: the service cannot always read our files (Flatpak)."""
    pixels = GdkPixbuf.Pixbuf.new_from_file_at_size(path, 96, 96)
    return GLib.Variant("(iiibiiay)", (
        pixels.get_width(), pixels.get_height(), pixels.get_rowstride(), pixels.get_has_alpha(),
        pixels.get_bits_per_sample(), pixels.get_n_channels(), pixels.get_pixels()))


class WindowNotifier:
    """The same as Notifier, with a toast in the window in use."""

    def __init__(self, application):
        self._application = application
        self._toasts = {}

    def show(self, key, title, text, icon, actions=(), urgent=False):
        window = self._application.toast_window()
        if not window:
            return
        self.withdraw(key)
        toast = Adw.Toast(title=GLib.markup_escape_text(": ".join(filter(None, (title, text.replace("\n", " "))))),
                          timeout=0 if urgent else 6)
        if actions:
            _name, label, callback = actions[0]
            toast.set_button_label(label)
            toast.connect("button-clicked", lambda *_: callback())
        toast.connect("dismissed", lambda *_: self._toasts.pop(key, None))
        self._toasts[key] = toast
        window.toasts.add_toast(toast)

    def withdraw(self, key):
        toast = self._toasts.pop(key, None)
        if toast:
            toast.dismiss()


class Notifier:
    def __init__(self, bus):
        self._bus = bus
        self._ids = {}      # our key -> id of the service
        self._actions = {}  # id -> {action: callback}
        for signal, handler in (("ActionInvoked", self._invoked), ("NotificationClosed", self._closed)):
            bus.signal_subscribe(_NAME, _NAME, signal, _PATH, None, Gio.DBusSignalFlags.NONE, handler)

    def show(self, key, title, text, icon, actions=(), urgent=False):
        """actions: (name, label, callback); the name "default" is a click on it."""
        hints = {"desktop-entry": GLib.Variant("s", APP_ID),
                 "urgency": GLib.Variant("y", 2 if urgent else 1)}
        if os.path.isabs(icon):
            try:
                hints["image-data"] = _picture(icon)
                icon = ""
            except GLib.Error as e:
                log.info("no picture: %s", e.message)
        names = [part for name, label, _callback in actions for part in (name, label)]
        arguments = GLib.Variant("(susssasa{sv}i)", (
            _("PhoneTabs"), self._ids.get(key, 0), icon, title, GLib.markup_escape_text(text), names, hints, -1))

        def sent(bus, result):
            try:
                number = bus.call_finish(result).unpack()[0]
            except GLib.Error as e:
                log.warning("notification not shown: %s", e.message)
                return
            self._ids[key] = number
            self._actions[number] = {name: callback for name, _label, callback in actions}

        self._bus.call(_NAME, _PATH, _NAME, "Notify", arguments, GLib.VariantType("(u)"),
                       Gio.DBusCallFlags.NONE, 3000, None, sent)

    def withdraw(self, key):
        number = self._ids.pop(key, None)
        if number:
            self._bus.call(_NAME, _PATH, _NAME, "CloseNotification", GLib.Variant("(u)", (number,)),
                           None, Gio.DBusCallFlags.NONE, 3000, None, None)

    def _invoked(self, _bus, _sender, _path, _interface, _signal, parameters):
        number, name = parameters.unpack()
        callback = self._actions.get(number, {}).get(name)
        if callback:
            callback()

    def _closed(self, _bus, _sender, _path, _interface, _signal, parameters):
        number = parameters.unpack()[0]
        self._actions.pop(number, None)
        self._ids = {key: value for key, value in self._ids.items() if value != number}
