"""The tiles and sliders of the phone's quick settings."""

from gi.repository import GLib, Gtk

from .i18n import _

_TILES = [
    ("wifi", _("Wi-Fi"), "network-wireless-symbolic"),
    ("bluetooth", _("Bluetooth"), "bluetooth-active-symbolic"),
    ("data", _("Mobile data"), "network-cellular-signal-excellent-symbolic"),
    ("airplane", _("Airplane mode"), "airplane-mode-symbolic"),
    ("dnd", _("Do not disturb"), "notifications-disabled-symbolic"),
    ("ringer", _("Ringer"), "phonetabs-bell-symbolic"),
    ("location", _("Location"), "location-services-active-symbolic"),
    ("torch", _("Flashlight"), "phonetabs-torch-symbolic"),
    ("rotation", _("Auto-rotate"), "rotation-allowed-symbolic"),
    ("dark", _("Dark mode"), "weather-clear-night-symbolic"),
]
_RINGER = {2: _("Sound"), 1: _("Vibrate"), 0: _("Muted")}
_SLIDER_DELAY_MS = 120


class _Tile(Gtk.Button):
    def __init__(self, title, icon, on_click):
        super().__init__(hexpand=True)
        self._title = title
        self.add_css_class("quick-tile")
        box = Gtk.Box(spacing=9)
        box.append(Gtk.Image(icon_name=icon))
        self._label = Gtk.Label(label=title, xalign=0, ellipsize=3, hexpand=True)
        box.append(self._label)
        self.set_child(box)
        self.connect("clicked", lambda *_: on_click())

    def show_state(self, on, title=None):
        (self.add_css_class if on else self.remove_css_class)("on")
        self._label.set_label(title or self._title)
        self.set_tooltip_text(f"{self._title}: {title or (_('on') if on else _('off'))}")
        self.update_state([Gtk.AccessibleState.PRESSED], [int(on)])


class _Slider(Gtk.Box):
    """Sends the value while it is dragged, but not more often than the phone can follow."""

    def __init__(self, icon, title, low, high, on_value):
        super().__init__(spacing=6)
        self._on_value = on_value
        self._timer = 0
        self.append(Gtk.Image(icon_name=icon, tooltip_text=title))
        self.scale = Gtk.Scale(hexpand=True, draw_value=False, tooltip_text=title,
                               adjustment=Gtk.Adjustment(lower=low, upper=high, step_increment=max(1, high // 15)))
        self._handler = self.scale.connect("value-changed", self._changed)
        self.append(self.scale)

    def show_value(self, value, high):
        if self._timer:
            return  # the hand on the slider knows better
        with self.scale.handler_block(self._handler):
            self.scale.get_adjustment().set_upper(high)
            self.scale.set_value(value)

    def _changed(self, _scale):
        if not self._timer:
            self._timer = GLib.timeout_add(_SLIDER_DELAY_MS, self._send)

    def _send(self):
        self._timer = 0
        self._on_value(round(self.scale.get_value()))
        return GLib.SOURCE_REMOVE


class QuickSettings(Gtk.Box):
    def __init__(self, application):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._application = application
        self._tiles = {}
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=8, row_spacing=8,
                           min_children_per_line=2, max_children_per_line=2)
        for key, title, icon in _TILES:
            tile = self._tiles[key] = _Tile(title, icon, lambda key=key: self._click(key))
            flow.append(Gtk.FlowBoxChild(child=tile, focusable=False))
        self.append(flow)
        self._brightness = _Slider("display-brightness-symbolic", _("Phone brightness"), 1, 255,
                                   lambda value: self._set("brightness", value))
        self._volume = _Slider("audio-volume-high-symbolic", _("Media volume"), 0, 15,
                               lambda value: self._set("volume", value))
        self.append(self._brightness)
        self.append(self._volume)

    def _set(self, key, value):
        if self._application.controls:
            self._application.controls.set(key, value)

    def _click(self, key):
        controls = self._application.controls
        if not controls:
            return
        if key == "ringer":
            controls.set(key, {2: 1, 1: 0}.get(controls.state.get(key), 2))
        else:
            controls.set(key, not controls.state.get(key))

    def refresh(self):
        controls = self._application.controls
        state = controls.state if controls else {}
        self.set_visible(bool(state))
        for key, tile in self._tiles.items():
            tile.get_parent().set_visible(key in state)
            tile.set_sensitive(bool(controls) and key not in controls.locked)
            if key == "ringer":
                tile.show_state(state.get(key) == 2, _RINGER.get(state.get(key)))
            else:
                tile.show_state(bool(state.get(key)))
        for slider, key, high in ((self._brightness, "brightness", 255),
                                  (self._volume, "volume", state.get("volume_max", 15))):
            slider.set_visible(key in state)
            if key in state:
                slider.show_value(state[key], high)
