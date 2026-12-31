"""The windows: the library of apps, and one tab for each open app."""

import logging
import os
import re

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from . import adb, compat, library, media, phone_events
from . import session as proto
from .i18n import _
from .panel import NotificationButton, NotificationPanel
from .screen import Screen

log = logging.getLogger(__name__)

_FALLBACK_ICON = "application-x-executable"


def app_image(app, size):
    image = Gtk.Image(pixel_size=size)
    set_app_icon(image, app)
    return image


def app_gicon(app):
    if app and os.path.exists(app.icon_path):
        return Gio.FileIcon.new(Gio.File.new_for_path(app.icon_path))
    return Gio.ThemedIcon.new(_FALLBACK_ICON)


def set_app_icon(image, app):
    if os.path.exists(app.icon_path):
        image.set_from_file(app.icon_path)
    else:
        image.set_from_icon_name(_FALLBACK_ICON)


def icon_button(icon, tooltip, on_click=None, action=None):
    button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, focus_on_click=False)
    if on_click:
        button.connect("clicked", lambda *_: on_click())
    if action:
        button.set_action_name(action)
    return button


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------

class AppTile(Gtk.FlowBoxChild):
    def __init__(self, app, page):
        super().__init__(tooltip_text=app.name, halign=Gtk.Align.CENTER)
        self.app = app
        self._page = page
        self.add_css_class("app-tile")
        self.set_cursor_from_name("pointer")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9, width_request=104)
        self.image = app_image(app, 60)
        box.append(self.image)
        box.append(Gtk.Label(
            label=app.name, wrap=True, wrap_mode=2, lines=2, ellipsize=3, justify=Gtk.Justification.CENTER,
            max_width_chars=12, width_chars=12, valign=Gtk.Align.START))
        self.set_child(box)
        menu = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        menu.connect("pressed", lambda _g, _n, x, y: self._open_menu(x, y))
        self.add_controller(menu)
        press = Gtk.GestureLongPress(touch_only=True)
        press.connect("pressed", lambda _g, x, y: self._open_menu(x, y))
        self.add_controller(press)

    def _open_menu(self, x, y):
        target = GLib.Variant("s", self.app.package)
        pinned = self.app.package in self._page.settings["pinned"]
        menu = Gio.Menu()
        for section in (
            [(_("Open"), "app.open"), (_("Open in a window of its own"), "app.open-window")],
            [(_("Unpin") if pinned else _("Pin to the top"), "app.pin"), (_("Rename…"), "app.rename")],
        ):
            part = Gio.Menu()
            for label, action in section:
                item = Gio.MenuItem.new(label, None)
                item.set_action_and_target_value(action, target)
                part.append_item(item)
            menu.append_section(None, part)
        popover = Gtk.PopoverMenu(menu_model=menu, has_arrow=False, halign=Gtk.Align.START)
        popover.set_parent(self)
        rectangle = Gdk.Rectangle()
        rectangle.x, rectangle.y = int(x), int(y)
        popover.set_pointing_to(rectangle)
        # Unparent later: the chosen action runs after "closed".
        popover.connect("closed", lambda p: GLib.idle_add(lambda: p.unparent()))
        popover.popup()


class LibraryPage(Gtk.Stack):
    def __init__(self, application):
        super().__init__(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.add_css_class("library")
        self.settings = application.settings
        self._application = application
        self._apps = []
        self._tiles = {}
        self._category = "all"
        self._words = []

        self.add_named(self._status_page(), "status")
        self.add_named(self._apps_page(), "apps")

    def _status_page(self):
        self._status = Adw.StatusPage()
        self._status_button = Gtk.Button(halign=Gtk.Align.CENTER, visible=False)
        self._status_button.add_css_class("pill")
        self._status_button.add_css_class("suggested-action")
        self._status_button.connect("clicked", lambda *_: self._status_action())
        self._spinner = compat.spinner(36)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self._spinner)
        box.append(self._status_button)
        self._status.set_child(box)
        return self._status

    def _apps_page(self):
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=22, margin_bottom=28,
                          margin_start=18, margin_end=18)
        self.search = Gtk.SearchEntry(placeholder_text=_("Search the apps"), hexpand=True)
        self.search.connect("search-changed", lambda *_: self._filter())
        self.search.connect("activate", lambda *_: self._open_first())
        self.search.connect("stop-search", lambda *_: self.search.set_text(""))
        content.append(Adw.Clamp(maximum_size=520, child=self.search))

        self._categories = compat.wrap_box()
        content.append(self._categories)

        self._pinned_title = self._title(_("Pinned"))
        self._pinned = self._grid()
        self._all_title = self._title(_("All apps"))
        self._all = self._grid()
        self._all.set_filter_func(self._matches)
        for widget in (self._pinned_title, self._pinned, self._all_title, self._all):
            content.append(widget)
        self._empty = Adw.StatusPage(icon_name="edit-find-symbolic", title=_("No results"),
                                     description=_("Try another name, or choose “All”"), visible=False)
        self._empty.add_css_class("compact")
        content.append(self._empty)

        scrolled = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=Adw.Clamp(
            maximum_size=1240, child=content))
        self.search.set_key_capture_widget(scrolled)
        return scrolled

    @staticmethod
    def _title(text):
        label = Gtk.Label(label=text, xalign=0, margin_start=10)
        label.add_css_class("heading")
        label.add_css_class("dim-label")
        return label

    def _grid(self):
        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, min_children_per_line=2,
                           max_children_per_line=9, column_spacing=4, row_spacing=0, valign=Gtk.Align.START)
        grid.connect("child-activated", lambda _grid, tile: self._application.open_app(tile.app.package))
        return grid

    # --- content --------------------------------------------------------

    def show_status(self, icon, title, description="", busy=False, button=None, markup=False):
        """button: (label, callback)"""
        self._status.set_icon_name(icon)
        self._status.set_title(title)
        self._status.set_description(description if markup else GLib.markup_escape_text(description))
        self._spinner.set_visible(busy)
        self._status_button.set_visible(button is not None)
        if button:
            self._status_button.set_label(button[0])
            self._status_action = button[1]
        self.set_visible_child_name("status")

    def show_apps(self, apps):
        if apps != self._apps:
            self._apps = apps
            self._tiles = {}
            self._all.remove_all()
            for app in apps:
                tile = self._tiles[app.package] = AppTile(app, self)
                self._all.append(tile)
            self._show_categories()
        self.show_pinned()
        self.set_visible_child_name("apps")

    def show_pinned(self):
        self._pinned.remove_all()
        by_package = {app.package: app for app in self._apps}
        for package in self.settings["pinned"]:
            if package in by_package:
                self._pinned.append(AppTile(by_package[package], self))
        self._filter()

    def _show_categories(self):
        self._categories.remove_all()
        present = {app.category for app in self._apps} | {"all"}
        if self._category not in present:
            self._category = "all"
        group = None
        known = [key for key, _title in library.CATEGORIES]
        for key, title in library.CATEGORIES + [(key, key) for key in sorted(present - set(known))]:
            if key not in present:
                continue
            button = Gtk.ToggleButton(label=title, active=key == self._category)
            button.add_css_class("category")
            if group:
                button.set_group(group)
            group = group or button
            button.connect("toggled", self._on_category, key)
            self._categories.append(button)

    def _on_category(self, button, key):
        if button.get_active():
            self._category = key
            self._filter()

    def update_icon(self, app):
        for grid in (self._all, self._pinned):
            index = 0
            while tile := grid.get_child_at_index(index):
                if tile.app.package == app.package:
                    set_app_icon(tile.image, app)
                index += 1

    def _matches(self, tile):
        if self._category != "all" and tile.app.category != self._category:
            return False
        return all(word in tile.app.search for word in self._words)

    def _filter(self):
        self._words = library.normalize(self.search.get_text()).split()
        self._all.invalidate_filter()
        browsing = self._category == "all" and not self._words
        pinned = browsing and self._pinned.get_child_at_index(0) is not None
        self._pinned_title.set_visible(pinned)
        self._pinned.set_visible(pinned)
        self._all_title.set_visible(pinned)
        found = any(self._matches(tile) for tile in self._tiles.values())
        self._all.set_visible(found)
        self._empty.set_visible(not found)

    def _open_first(self):
        if self._words:
            matches = [tile.app for tile in self._tiles.values() if self._matches(tile)]
            # An app whose name starts with the words comes before a mere mention.
            query = " ".join(self._words)
            matches.sort(key=lambda app: not library.normalize(app.name).startswith(query))
            if matches:
                self._application.open_app(matches[0].package)
                self.search.set_text("")


# ---------------------------------------------------------------------------
# An open app
# ---------------------------------------------------------------------------

class SessionPage(Adw.Bin):
    phone_shape = GObject.Property(type=bool, default=False)

    def __init__(self, application, app):
        super().__init__()
        self.app = app
        self.lost_phone = False
        self._application = application
        self._session = None
        self._player = None
        self._display = None
        self._watch_timer = 0
        self._told_locked = -10_000_000
        self.phone_shape = application.settings["phone_shape"]

        self.screen = Screen(application.settings["content_size"], self.phone_shape)
        self.screen.on_display_size = self._on_display_size
        self._cover = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self._cover.add_css_class("session-cover")
        waiting = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20, valign=Gtk.Align.CENTER,
                          halign=Gtk.Align.CENTER)
        waiting.append(app_image(app, 96))
        name = Gtk.Label(label=app.name)
        name.add_css_class("title-2")
        waiting.append(name)
        waiting.append(compat.spinner(28))
        self._cover.add_named(waiting, "waiting")
        self._problem = Adw.StatusPage()
        retry = Gtk.Button(label=_("Open again"), halign=Gtk.Align.CENTER)
        retry.add_css_class("pill")
        retry.add_css_class("suggested-action")
        self._retry_handler = retry.connect("clicked", lambda *_: self.restart())
        self._retry = retry
        self._problem.set_child(retry)
        self._cover.add_named(self._problem, "problem")

        overlay = Gtk.Overlay(child=self.screen)
        self._hidden = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=False,
                               halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self._hidden.add_css_class("hidden-note")
        self._hidden.append(Gtk.Image(icon_name="view-conceal-symbolic", pixel_size=40))
        for text, style in ((_("The app hides this screen"), "title-3"),
                            (_("It does not let other devices show it, to protect privacy. You can see it on the phone."), "body")):
            label = Gtk.Label(label=text, wrap=True, max_width_chars=34, justify=Gtk.Justification.CENTER)
            label.add_css_class(style)
            self._hidden.append(label)
        back = Gtk.Button(label=_("Back"), halign=Gtk.Align.CENTER)
        back.add_css_class("pill")
        back.connect("clicked", self._on_hidden_back)
        self._hidden.append(back)
        overlay.add_overlay(self._hidden)
        overlay.add_overlay(self._cover)
        self.set_child(overlay)

    @property
    def running(self):
        return self._session is not None

    def _on_display_size(self, width, height, dpi):
        display = (width, height, dpi)
        if display == self._display:
            return
        previous, self._display = self._display, display
        if previous is None:
            self._start()
        elif self._session:
            if previous[2] != dpi:
                self._set_density(dpi)
            if previous[:2] != display[:2]:
                self._session.resize(width, height)

    def _start(self):
        serial = self._application.serial
        if not serial:
            self.phone_lost()
            return
        self.lost_phone = False
        self._cover.set_visible(True)
        self._cover.set_visible_child_name("waiting")
        settings = self._application.settings
        width, height, dpi = self._display
        self._player = media.VideoPlayer(self.screen.show_video, self._on_end)
        session = self._session = proto.AppSession(
            serial, self.app.package, (width, height), dpi, settings["bit_rate"], settings["clipboard"])
        session.on_frame = self._player.push
        session.on_ready = self._on_ready
        session.on_size = self.screen.set_video_size
        session.on_clipboard = self._on_clipboard
        session.on_end = self._on_end
        session.on_locked = self._on_locked
        session.type_direct = self._type_direct
        self.screen.session = session
        session.start()
        self._watch_timer = GLib.timeout_add_seconds(1, self._watch, session, {"seen": False, "last": 0, "checked": 0, "waited": 0})
        self._application.sessions_changed()

    def _on_ready(self):
        self._cover.set_visible(False)
        # Android remembers the density of an earlier display with this name.
        self._set_density(self._display[2])
        if self.get_mapped():
            self.screen.grab_focus()

    def _set_density(self, dpi):
        display_id = self._session.display_id
        serial = self._session.serial
        if display_id:
            adb.in_thread(lambda: adb.run(["shell", f"wm density {dpi} -d {display_id}"], serial))

    def _watch(self, session, state):
        """Notice that the app has left its display (closed itself, or was opened
        on the phone) or shows something that it forbids to record. Both would
        otherwise look like a black screen. The phone is asked until the app
        appears, then once whenever the picture rests, every four seconds while it
        moves, and every second while something is hidden."""
        frames = session.frames
        if not frames:
            return GLib.SOURCE_CONTINUE
        if state["seen"] and not self._hidden.get_visible():
            resting = state["last"] == frames
            state["last"] = frames
            state["waited"] += 1
            if state["checked"] == frames or not resting and state["waited"] < 4:
                return GLib.SOURCE_CONTINUE
        state["checked"] = frames
        state["waited"] = 0
        display_id = session.display_id

        def answered(output, error):
            if error or session is not self._session or "displayId=" not in output:
                return
            if re.search(rf"displayId={display_id}\b", output):
                state["seen"] = True
                self._hidden.set_visible(proto.forbids_pictures(output, display_id))
            elif state["seen"]:
                self.stop()
                self._show_problem(_("It has finished, or was opened on the screen of the phone itself."), _("The app is closed"), "phone-symbolic")

        adb.in_thread(lambda: adb.run(["shell", "cmd activity stack list; " + proto.WINDOWS_COMMAND], session.serial), answered)
        return GLib.SOURCE_CONTINUE

    def _on_hidden_back(self, _button):
        self.key(proto.KEY_BACK)
        self.screen.grab_focus()

    def _type_direct(self, display, text, answer):
        controls = self._application.controls
        controls.type_text(display, text, answer) if controls else answer(None)

    def _on_locked(self):
        now = GLib.get_monotonic_time()
        window = self.get_root()
        if isinstance(window, Window) and now - self._told_locked > 10_000_000:
            self._told_locked = now
            window.toast(_("The phone is locked, and this field takes only Latin letters until you unlock it"))

    def _on_clipboard(self, text):
        if text:
            self.get_clipboard().set(text)

    def _on_end(self, message):
        self.stop()
        self._show_problem(message or _("The connection with the app on the phone has ended."))

    def _show_problem(self, message, title=_("The picture has stopped"), icon="dialog-warning-symbolic"):
        self._problem.set_title(title)
        self._problem.set_icon_name(icon)
        self._problem.set_description(GLib.markup_escape_text(message))
        self._cover.set_visible_child_name("problem")
        self._cover.set_visible(True)

    def phone_lost(self):
        self.stop()
        self.lost_phone = True
        self._show_problem(_("The app comes back by itself when the phone is connected."), _("The phone was disconnected"))

    def stop(self):
        self._hidden.set_visible(False)
        if self._watch_timer:
            GLib.source_remove(self._watch_timer)
            self._watch_timer = 0
        session, self._session = self._session, None
        player, self._player = self._player, None
        self.screen.session = None
        if session:
            session.close()
        if player:
            player.stop()
        if session:
            self._application.sessions_changed()

    def discard(self):
        """After the tab is closed. The signal handlers and the widgets refer to
        each other through GTK, where Python's collector cannot see the circle:
        without this, every closed tab would stay in memory with its picture."""
        self.stop()
        self.screen.discard()
        self._retry.disconnect(self._retry_handler)
        self.get_child().set_child(None)
        self.set_child(None)

    def restart(self):
        self.stop()
        if self._display:
            self._start()

    def key(self, keycode):
        if self._session:
            self._session.key(keycode)

    def go_home(self):
        if self._session:
            self._session.send(proto.start_app_message(self.app.package))
            self.screen.grab_focus()

    def set_phone_shape(self, phone_shape):
        self.phone_shape = phone_shape
        self.update_shape()

    def update_shape(self):
        self.screen.set_shape(self._application.settings["content_size"], self.phone_shape)


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------

class CallBar(Gtk.Revealer):
    def __init__(self, application):
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._label = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        self._label.add_css_class("heading")
        self._answer = Gtk.Button(label=_("Answer"), action_name="app.call-answer")
        self._hang_up = Gtk.Button(action_name="app.call-hang-up")
        self._hang_up.add_css_class("destructive-action")
        box = Gtk.Box(spacing=9)
        box.add_css_class("call-bar")
        box.append(Gtk.Image(icon_name="call-start-symbolic"))
        for widget in (self._label, self._answer, self._hang_up):
            box.append(widget)
        self.set_child(box)
        self.update(*application.call)

    def update(self, state, who):
        ringing = state == phone_events.RINGING
        self.set_reveal_child(state != phone_events.IDLE)
        if state != phone_events.IDLE:
            who = who or _("Unknown number")
            self._label.set_label((_("Incoming call from {who}") if ringing else _("Call with {who}")).format(who=who))
            self._answer.set_visible(ringing)
            self._hang_up.set_label(_("Decline") if ringing else _("Hang up"))


class Window(Adw.ApplicationWindow):
    """The main window has the library as its first tab; the windows made by
    dragging a tab out have only app tabs."""

    def __init__(self, application, with_library):
        super().__init__(application=application, title=_("PhoneTabs"), width_request=380, height_request=420)
        self._app = application
        self.library = None
        width, height = application.settings["window"]
        self.set_default_size(width, height)

        self.tabs = Adw.TabView()
        self.tabs.connect("notify::selected-page", lambda *_: self._on_selected())
        self.tabs.connect("close-page", self._on_close_page)
        self.tabs.connect("create-window", lambda *_: self._new_window())
        self.tabs.connect("page-detached", self._on_detached)
        self.tabs.connect("page-attached", lambda *_: self._on_selected())

        self._title = Adw.WindowTitle()
        header = Adw.HeaderBar(title_widget=self._title)
        self._phones = icon_button("phone-symbolic", _("Phones"), action="app.phones")
        header.pack_start(self._phones)
        self._navigation = Gtk.Box(spacing=3)
        for button in (
            icon_button("go-previous-symbolic", _("Back (Esc)"), lambda: self._page().key(proto.KEY_BACK)),
            icon_button("go-home-symbolic", _("First screen of the app"), lambda: self._page().go_home()),
            icon_button("view-refresh-symbolic", _("Restart the picture"), lambda: self._page().restart()),
        ):
            self._navigation.append(button)
        header.pack_start(self._navigation)

        menu = Gio.Menu()
        first, second = Gio.Menu(), Gio.Menu()
        first.append(_("Phones and wireless connection"), "app.phones")
        first.append(_("Reload the apps"), "app.reload")
        first.append(_("Send files or install an app…"), "win.send-files")
        first.append(_("Save a picture of the app"), "win.screenshot")
        first.append(_("Full screen"), "win.fullscreen")
        second.append(_("Preferences"), "app.preferences")
        second.append(_("Keyboard shortcuts"), "app.shortcuts")
        second.append(_("About PhoneTabs"), "app.about")
        menu.append_section(None, first)
        menu.append_section(None, second)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                       tooltip_text=_("Menu")))
        self._tools = Gtk.Box(spacing=3)
        self._shape = Gtk.ToggleButton(icon_name="phone-symbolic", tooltip_text=_("Shape of a phone"),
                                       focus_on_click=False)
        self._shape.connect("toggled", self._on_shape)
        for widget in (
            self._shape,
            self._sound_menu(),
            icon_button("window-new-symbolic", _("Move to a window of its own"), self.detach_selected),
        ):
            self._tools.append(widget)
        self._bell = NotificationButton()
        header.pack_end(self._bell)
        header.pack_end(self._tools)

        self.call_bar = CallBar(application)
        self.toasts = Adw.ToastOverlay(child=self.tabs)
        # Always over the content: an app should not be resized for a glance.
        self._panel = NotificationPanel(application, lambda: self._split.set_show_sidebar(False))
        self._split = Adw.OverlaySplitView(
            content=self.toasts, sidebar=self._panel, collapsed=True, show_sidebar=False,
            sidebar_position=Gtk.PackType.END, min_sidebar_width=310, max_sidebar_width=380,
            enable_show_gesture=False)
        self._split.bind_property("show-sidebar", self._bell, "active",
                                  GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self._split.connect("notify::show-sidebar", lambda *_: self._on_panel())
        view = Adw.ToolbarView(content=self._split)
        view.add_top_bar(header)
        self._tab_bar = Adw.TabBar(view=self.tabs, autohide=False)
        view.add_top_bar(self._tab_bar)
        view.add_top_bar(self.call_bar)
        self._view = view
        self.set_content(view)

        for name, handler in (
            ("fullscreen", lambda: self.unfullscreen() if self.is_fullscreen() else self.fullscreen()),
            ("close-tab", self._close_selected), ("screenshot", self._screenshot), ("send-files", self._choose_files),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _nothing, handler=handler: handler())
            self.add_action(action)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _drop, files, _x, _y: self._send_files(files.get_files()))
        self.toasts.add_controller(drop)
        self.connect("notify::fullscreened", lambda *_: self._on_fullscreen())

        if with_library:
            self.library = LibraryPage(application)
            page = self.tabs.append_pinned(self.library)
            page.set_title(_("Apps"))
            page.set_icon(Gio.ThemedIcon.new("view-app-grid-symbolic"))
        self._on_selected()

    def _sound_menu(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=8, margin_bottom=8,
                      margin_start=8, margin_end=8)
        row = Gtk.Box(spacing=18)
        row.append(Gtk.Label(label=_("Play on the computer"), hexpand=True, xalign=0))
        row.append(Gtk.Switch(action_name="app.sound", valign=Gtk.Align.CENTER))
        box.append(row)
        level = Gtk.Box(spacing=18)
        level.append(Gtk.Label(label=_("Volume of the phone"), hexpand=True, xalign=0))
        buttons = Gtk.Box()
        buttons.add_css_class("linked")
        buttons.append(icon_button("list-remove-symbolic", _("Lower"), lambda: self._page().key(proto.KEY_VOLUME_DOWN)))
        buttons.append(icon_button("list-add-symbolic", _("Raise"), lambda: self._page().key(proto.KEY_VOLUME_UP)))
        level.append(buttons)
        box.append(level)
        return Gtk.MenuButton(icon_name="audio-volume-high-symbolic", tooltip_text=_("Sound of the phone"),
                              popover=Gtk.Popover(child=box), focus_on_click=False)

    # --- tabs -----------------------------------------------------------

    def _page(self):
        page = self.tabs.get_selected_page()
        child = page.get_child() if page else None
        return child if isinstance(child, SessionPage) else None

    def session_pages(self):
        children = [self.tabs.get_nth_page(i).get_child() for i in range(self.tabs.get_n_pages())]
        return [child for child in children if isinstance(child, SessionPage)]

    def add_session(self, app):
        child = SessionPage(self._app, app)
        page = self.tabs.append(child)
        page.set_title(app.name)
        page.set_icon(app_gicon(app))
        self.tabs.set_selected_page(page)
        return child

    def show_library(self):
        if self.library:
            self.tabs.set_selected_page(self.tabs.get_page(self.library))
            self.library.search.grab_focus()

    def select(self, child):
        self.tabs.set_selected_page(self.tabs.get_page(child))
        self.present()

    def detach_selected(self):
        page = self.tabs.get_selected_page()
        if page and isinstance(page.get_child(), SessionPage) and (self.library or self.tabs.get_n_pages() > 1):
            self.tabs.transfer_page(page, self._new_window(), 0)

    def _new_window(self):
        window = Window(self._app, with_library=False)
        window.present()
        return window.tabs

    def _close_selected(self):
        page = self.tabs.get_selected_page()
        if page and not page.get_pinned():
            self.tabs.close_page(page)
        else:
            self.close()

    def _on_close_page(self, tabs, page):
        child = page.get_child()
        if isinstance(child, SessionPage):
            child.stop()
        tabs.close_page_finish(page, not page.get_pinned())
        if isinstance(child, SessionPage):
            # After the closing animation, which still shows the tab.
            GLib.timeout_add(600, lambda: child.discard())
        return Gdk.EVENT_STOP

    def _on_detached(self, *_):
        self._tab_bar.set_visible(self.tabs.get_n_pages() > 1)
        if self.library is None and self.tabs.get_n_pages() == 0:
            GLib.idle_add(lambda: self.close() if self.tabs.get_n_pages() == 0 else None)

    def _on_selected(self):
        page = self._page()
        self._tab_bar.set_visible(self.tabs.get_n_pages() > 1)
        self._navigation.set_visible(page is not None)
        self._phones.set_visible(self.library is not None and page is None)
        self.lookup_action("screenshot").set_enabled(page is not None)
        self._tools.set_visible(page is not None)
        if page:
            self._shape.set_active(page.phone_shape)
            GLib.idle_add(lambda: page.screen.grab_focus() and False)
        self.update_title()

    def _on_shape(self, button):
        page = self._page()
        if page and page.phone_shape != button.get_active():
            page.set_phone_shape(button.get_active())
            page.screen.grab_focus()

    def _on_fullscreen(self):
        self._view.set_reveal_top_bars(not self.is_fullscreen())
        if self.is_fullscreen():
            self.toasts.add_toast(Adw.Toast(title=_("Press F11 to leave full screen"), timeout=2))

    # --- files ----------------------------------------------------------

    def toast(self, text, button="", on_click=None):
        toast = Adw.Toast(title=text, use_markup=False)
        if button:
            toast.set_button_label(button)
            toast.connect("button-clicked", lambda *_: on_click())
        self.toasts.add_toast(toast)
        return toast

    def _choose_files(self):
        def chosen(dialog, result):
            try:
                self._send_files(list(dialog.open_multiple_finish(result)))
            except GLib.Error:
                pass  # closed without a choice
        Gtk.FileDialog(title=_("Send to the phone")).open_multiple(self, None, chosen)

    def _send_files(self, files):
        """Apps are installed, after a question; everything else goes to the downloads."""
        paths = [file.get_path() for file in files if file.get_path()]
        if not self._app.serial or not paths:
            self.toast(_("The phone is not connected") if paths else _("These files cannot be read"))
            return False
        apps = [path for path in paths if path.lower().endswith(".apk")]
        others = [path for path in paths if path not in apps]
        if others:
            self._transfer(others, adb.send_file, _("Sending {name}…"), _("In the downloads of the phone: {name}"))
        if apps:
            dialog = Adw.AlertDialog(
                heading=_("Install on the phone?"),
                body=_("Only install apps from sources you trust.") + "\n\n" + "\n".join(map(os.path.basename, apps)))
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("install", _("Install"))
            dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)

            def answered(_dialog, response):
                if response == "install":
                    self._transfer(apps, adb.install, _("Installing {name}…"), _("Installed: {name}"),
                                   self._app.reload_apps)
            dialog.connect("response", answered)
            dialog.present(self)
        return True

    def _transfer(self, paths, work, busy, finished, after=None):
        """One file after the other, with a message for each."""
        serial, path, rest = self._app.serial, paths[0], paths[1:]
        waiting = self.toast(busy.format(name=os.path.basename(path)))
        waiting.set_timeout(0)

        def done(name, error):
            waiting.dismiss()
            if error:
                self.toast(f"{os.path.basename(path)}: {error}")
            else:
                self.toast(finished.format(name=name or os.path.basename(path)))
            if rest:
                self._transfer(rest, work, busy, finished, after)
            elif after:
                after()

        adb.in_thread(lambda: work(serial, path), done)

    def _screenshot(self):
        page = self._page()
        texture = page and page.screen.picture()
        if not texture:
            return
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) or GLib.get_home_dir()
        name = re.sub(r'[\\/:*?"<>|\0]', "", page.app.name) + GLib.DateTime.new_now_local().format(" %Y-%m-%d %H-%M-%S")
        path = os.path.join(folder, f"{name}.png")
        os.makedirs(folder, exist_ok=True)
        if not texture.save_to_png(path):
            self.toast(_("The picture could not be saved"))
            return
        self.get_clipboard().set(texture)
        self.toast(_("Saved in your pictures, and copied"), _("Show"), lambda: Gtk.FileLauncher.new(
            Gio.File.new_for_path(path)).open_containing_folder(self, None, None))

    # --- notifications ----------------------------------------------------

    @property
    def panel_open(self):
        return self._split.get_show_sidebar()

    def toggle_panel(self):
        self._split.set_show_sidebar(not self.panel_open)

    def update_controls(self):
        self._panel.refresh_controls()

    def _on_panel(self):
        self._app.watch_controls()
        if self.panel_open:
            self._app.notifications_seen()
        elif self._page():
            self._page().screen.grab_focus()

    def update_notifications(self, unseen):
        self._bell.set_count(unseen)
        self._panel.refresh()

    # --- state of the application ---------------------------------------

    def update_title(self):
        page = self._page()
        self._title.set_title(page.app.name if page else _("PhoneTabs"))
        self._title.set_subtitle("" if page else self._app.device_name)
        self.set_title(page.app.name if page else _("PhoneTabs"))

    def do_close_request(self):
        if self.library and not self.is_maximized() and not self.is_fullscreen():
            self._app.settings["window"] = [self.get_width(), self.get_height()]
        for page in self.session_pages():
            page.stop()
        self._split.set_show_sidebar(False)
        return Adw.ApplicationWindow.do_close_request(self)
