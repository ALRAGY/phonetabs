"""The side panel: the phone's quick settings, and its notifications."""

import time

from gi.repository import Adw, GLib, Gtk, Pango

from .i18n import _
from .quick import QuickSettings


def describe_time(milliseconds):
    """How long ago, in the few words that fit beside the app's name."""
    if not milliseconds:
        return ""
    seconds = time.time() - milliseconds / 1000
    if seconds < 60:
        return _("now")
    if seconds < 3600:
        return _("{minutes} min ago").format(minutes=int(seconds // 60))
    then = GLib.DateTime.new_from_unix_local(milliseconds // 1000)
    now = GLib.DateTime.new_now_local()
    if then.format("%F") == now.format("%F"):
        return then.format("%H:%M")
    if then.format("%F") == now.add_days(-1).format("%F"):
        return _("yesterday") + then.format(" %H:%M")
    return then.format("%d/%m")


def _label(text, *classes, lines=1):
    label = Gtk.Label(label=text, xalign=0, hexpand=True, wrap=lines > 1, lines=lines,
                      wrap_mode=Pango.WrapMode.WORD_CHAR, ellipsize=Pango.EllipsizeMode.END)
    for name in classes:
        label.add_css_class(name)
    return label


class NotificationRow(Gtk.ListBoxRow):
    def __init__(self, item, app_name, icon, on_dismiss, can_open):
        super().__init__(activatable=can_open)
        self.item = item
        box = Gtk.Box(spacing=12, margin_top=11, margin_bottom=11, margin_start=12, margin_end=6)
        box.append(Gtk.Image(gicon=icon, pixel_size=36, valign=Gtk.Align.START))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._item_time = item.time
        self._app_name = app_name
        self._head = _label("", "caption", "dim-label")
        texts.append(self._head)
        if item.title:
            texts.append(_label(item.title, "heading"))
        if item.text:
            texts.append(_label(item.text, lines=4))
        box.append(texts)
        hide = Gtk.Button(icon_name="window-close-symbolic", tooltip_text=_("Remove from the phone"),
                          valign=Gtk.Align.START)
        hide.add_css_class("flat")
        hide.add_css_class("circular")
        hide.connect("clicked", lambda *_: on_dismiss(item))
        box.append(hide)
        self.set_child(box)
        self.update_time()

    def update_time(self):
        self._head.set_label(" · ".join(filter(None, (self._app_name, describe_time(self._item_time)))))


class NotificationPanel(Adw.Bin):
    def __init__(self, application, on_close):
        super().__init__()
        self._application = application
        self._on_close = on_close
        self._shown = None
        self._rows = []

        self._title = Adw.WindowTitle(title=_("Phone panel"))
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False,
                               title_widget=self._title)
        self._quick = QuickSettings(application)
        self._clear = Gtk.Button(label=_("Clear all"), tooltip_text=_("Remove these notifications from the phone"))
        self._clear.add_css_class("flat")
        self._clear.connect("clicked", lambda *_: application.dismiss_notifications(
            application.panel_notifications()))
        notifications = Gtk.Box(margin_start=6)
        notifications.append(_label(_("Notifications"), "heading"))
        notifications.append(self._clear)
        self._heading = notifications
        close = Gtk.Button(icon_name="window-close-symbolic", tooltip_text=_("Close the panel (F9)"))
        close.connect("clicked", lambda *_: on_close())
        header.pack_end(close)

        self._list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._empty = Adw.StatusPage()
        self._empty.add_css_class("compact")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=6, margin_bottom=18,
                          margin_start=12, margin_end=12)
        for widget in (self._quick, notifications, self._list, self._empty):
            content.append(widget)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, child=content))
        view.add_top_bar(header)
        self.set_child(view)
        self.refresh()
        self.refresh_controls()

    def refresh_controls(self):
        self._quick.refresh()
        state = self._application.controls.state if self._application.controls else {}
        battery = _("Battery {level}%").format(level=state["battery"]) if "battery" in state else ""
        self._title.set_subtitle(battery + (" · " + _("charging") if battery and state["charging"] else ""))

    def refresh(self):
        items = self._application.panel_notifications()
        connected = self._application.serial is not None
        if (items, connected) != self._shown:
            self._shown = (items, connected)
            self._build(items, connected)
        for row in self._rows:
            row.update_time()

    def _build(self, items, connected):
        while child := self._list.get_first_child():
            self._list.remove(child)
        self._rows = []
        loud = [item for item in items if not item.silent]
        silent = [item for item in items if item.silent]
        self._add_group(loud)
        if silent:
            title = _label(_("Silent"), "heading", "dim-label")
            title.set_margin_start(6)
            self._list.append(title)
            self._add_group(silent)
        self._heading.set_visible(connected)
        self._clear.set_visible(bool(items))
        self._empty.set_icon_name("phonetabs-bell-symbolic" if connected else "phone-symbolic")
        self._empty.set_title(_("No notifications") if connected else _("The phone is not connected"))
        self._empty.set_visible(not items)

    def _open(self, item):
        self._on_close()
        self._application.open_app(item.package)

    def _add_group(self, items):
        if not items:
            return
        group = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        group.add_css_class("boxed-list")
        group.connect("row-activated", lambda _list, row: self._open(row.item))
        for item in items:
            app = self._application.find_app(item.package)
            row = NotificationRow(
                item, app.name if app else item.package, self._application.icon_of(app),
                lambda item: self._application.dismiss_notifications([item]), can_open=app is not None)
            self._rows.append(row)
            group.append(row)
        self._list.append(group)


class NotificationButton(Gtk.ToggleButton):
    """The bell, with the number of notifications that came since the last look."""

    def __init__(self):
        super().__init__(tooltip_text=_("Phone panel: quick settings and notifications (F9)"), focus_on_click=False)
        self._count = Gtk.Label(valign=Gtk.Align.CENTER, visible=False)
        self._count.add_css_class("badge")
        box = Gtk.Box(spacing=5)
        box.append(Gtk.Image(icon_name="phonetabs-bell-symbolic"))
        box.append(self._count)
        self.set_child(box)
        self.add_css_class("bell")

    def set_count(self, count):
        self._count.set_label("9+" if count > 9 else str(count))
        self._count.set_visible(count > 0)
