"""The dialog with the connected phones, and with the ways to do without a cable."""

import re

from gi.repository import Adw, Gtk

from . import adb, compat
from .i18n import _

_ADDRESS = re.compile(r"[\w.\-]+|\[[0-9a-fA-F:]+\]")


def parse_address(text, port=None):
    """ "host:port", with the usual port when it is missing and one is given."""
    host, colon, number = text.strip().rpartition(":")
    if not colon or text.strip().endswith("]"):
        host, number = text.strip(), port
    if not host or not _ADDRESS.fullmatch(host) or host.startswith("-"):
        return None
    if not str(number).isascii() or not str(number).isdigit() or not 0 < int(number) < 65536:
        return None
    return f"{host}:{number}"


def parse_devices(output):
    """[(serial, state, model)] from "adb devices -l"."""
    found = []
    for line in output.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and not line.startswith("*"):
            model = next((p[6:].replace("_", " ") for p in parts if p.startswith("model:")), "")
            found.append((parts[0], parts[1], model))
    return found


class PhonesDialog(Adw.PreferencesDialog):
    def __init__(self, application):
        super().__init__(title=_("Phones"), search_enabled=False)
        self._application = application
        self._rows = []
        page = Adw.PreferencesPage()
        self.add(page)

        self._phones = Adw.PreferencesGroup(title=_("Connected"))
        page.add(self._phones)

        cable = Adw.PreferencesGroup(
            title=_("Without a cable"),
            description=_("The phone and the computer must be in the same Wi-Fi network. Only do this in a network you trust."))
        self._switch = Adw.ActionRow(title=_("Continue without the cable"),
                                     subtitle=_("For the phone that is on the cable now, until it is restarted"))
        self._switch_button = self._button(_("Start"), self._switch_to_wireless)
        self._switch.add_suffix(self._switch_button)
        cable.add(self._switch)
        page.add(cable)

        pairing = Adw.PreferencesGroup(
            title=_("Pair with a code"),
            description=_("Android 11 or newer. On the phone: Developer options › Wireless debugging › Pair device with pairing code."))
        self._pair_address = Adw.EntryRow(title=_("Address and port in the pairing message"))
        self._pair_code = Adw.EntryRow(title=_("Pairing code"), input_purpose=Gtk.InputPurpose.DIGITS)
        self._pair_code.connect("entry-activated", lambda *_: self._pair())
        self._pair_button = self._button(_("Pair"), self._pair)
        self._pair_code.add_suffix(self._pair_button)
        pairing.add(self._pair_address)
        pairing.add(self._pair_code)
        page.add(pairing)

        connecting = Adw.PreferencesGroup(title=_("Connect to a paired phone"))
        self._address = Adw.EntryRow(title=_("Address and port on the “Wireless debugging” screen"),
                                     text=application.settings["address"])
        self._address.connect("entry-activated", lambda *_: self._connect())
        self._connect_button = self._button(_("Connect"), self._connect)
        self._address.add_suffix(self._connect_button)
        connecting.add(self._address)
        page.add(connecting)
        self.refresh()

    @staticmethod
    def _button(label, on_click):
        button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda *_: on_click())
        return button

    # --- the list -------------------------------------------------------

    def refresh(self):
        adb.in_thread(lambda: parse_devices(adb.run(["devices", "-l"])), lambda devices, error: self._show(devices or []))

    def _show(self, devices):
        for row in self._rows:
            self._phones.remove(row)
        self._rows = []
        group = None
        for serial, state, model in devices:
            row = Adw.ActionRow(title=model or serial, subtitle=serial if state == "device" else f"{serial} · {state}",
                                use_markup=False, sensitive=state == "device")
            check = Gtk.CheckButton(active=serial == self._application.serial, group=group, valign=Gtk.Align.CENTER)
            group = group or check
            check.connect("toggled", self._chosen, serial)
            row.add_prefix(check)
            row.set_activatable_widget(check)
            self._add(row)
        if not devices:
            self._add(Adw.ActionRow(title=_("No phone is connected"), sensitive=False))
        serial = self._application.serial
        self._switch.set_visible(bool(serial) and not adb.is_wireless(serial))

    def _add(self, row):
        self._rows.append(row)
        self._phones.add(row)

    def _chosen(self, check, serial):
        if check.get_active():
            self._application.choose_phone(serial)

    # --- connecting -----------------------------------------------------

    def _run(self, button, work, done):
        label = button.get_label()
        button.set_child(compat.spinner(16))
        button.set_sensitive(False)

        def finished(result, error):
            button.set_label(label)
            button.set_sensitive(True)
            if error:
                self._say(str(error))
            else:
                done(result)
                self.refresh()

        adb.in_thread(work, finished)

    def _say(self, text):
        self.add_toast(Adw.Toast(title=text, use_markup=False))

    def _switch_to_wireless(self):
        serial = self._application.serial
        if serial:
            self._run(self._switch_button, lambda: adb.switch_to_wireless(serial), self._connected)

    def _pair(self):
        address, code = parse_address(self._pair_address.get_text()), self._pair_code.get_text().strip()
        if not address or not (code.isascii() and code.isdigit()):
            self._say(_("Write the address with its port, such as 192.168.1.5:37123, and the code"))
            return

        def paired(_answer):
            self._pair_code.set_text("")
            self._say(_("Paired. Now connect with the other address, on the “Wireless debugging” screen."))
            if not self._address.get_text():
                self._address.set_text(address.rpartition(":")[0] + ":")
            self._address.grab_focus()

        self._run(self._pair_button, lambda: adb.pair(address, code), paired)

    def _connect(self):
        address = parse_address(self._address.get_text(), port=5555)
        if not address:
            self._say(_("Write an address such as 192.168.1.5:37123"))
            return
        self._run(self._connect_button, lambda: adb.connect(address), lambda _answer: self._connected(address))

    def _connected(self, address):
        self._application.settings["address"] = address
        self._address.set_text(address)
        self._application.choose_phone(address)
        self._say(_("Connected. The cable is no longer needed."))
