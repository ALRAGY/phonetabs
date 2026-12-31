"""The widget that shows an app's display and sends it touches and keys."""

from gi.repository import Gdk, GLib, Graphene, Gtk

from . import session as proto

_SHIFT, _ALT, _CTRL = 0x1, 0x2, 0x1000
_KEYCODES = {
    Gdk.KEY_Return: 66, Gdk.KEY_KP_Enter: 66, Gdk.KEY_BackSpace: 67, Gdk.KEY_Tab: 61,
    Gdk.KEY_ISO_Left_Tab: 61, Gdk.KEY_Escape: proto.KEY_BACK, Gdk.KEY_Delete: 112,
    Gdk.KEY_Up: 19, Gdk.KEY_Down: 20, Gdk.KEY_Left: 21, Gdk.KEY_Right: 22,
    Gdk.KEY_KP_Up: 19, Gdk.KEY_KP_Down: 20, Gdk.KEY_KP_Left: 21, Gdk.KEY_KP_Right: 22,
    Gdk.KEY_Home: 122, Gdk.KEY_End: 123, Gdk.KEY_Page_Up: 92, Gdk.KEY_Page_Down: 93,
    Gdk.KEY_Insert: 124, Gdk.KEY_space: 62,
    Gdk.KEY_AudioRaiseVolume: proto.KEY_VOLUME_UP, Gdk.KEY_AudioLowerVolume: proto.KEY_VOLUME_DOWN,
}
_PHONE_RATIO = 9 / 19.5
_PHONE_WIDTH_DP = 390
_TOUCHPAD_PIXELS_PER_STEP = 40
_MAX_SIDE = 2560


class Screen(Gtk.Overlay):
    """on_display_size(width, height, dpi) is called, once it settles, with the
    display size that fits the widget."""

    def __init__(self, dpi, phone_shape):
        super().__init__(focusable=True, hexpand=True, vexpand=True)
        self.add_css_class("screen")
        self.on_display_size = None
        self.session = None
        self._dpi = dpi
        self._phone_shape = phone_shape
        self._size = None  # of the video
        self._resize_timer = 0
        self._pressed = None
        self._pinching = False

        area = Gtk.DrawingArea()
        self._area_handler = area.connect("resize", self._on_resize)
        self._area = area
        self.set_child(area)
        self._picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True, can_target=False)
        self.add_overlay(self._picture)

        buttons = Gtk.GestureClick(button=0)
        buttons.connect("pressed", self._on_pressed)
        buttons.connect("released", self._on_released)
        buttons.connect("cancel", lambda *_: self._release())
        self.add_controller(buttons)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)
        self._pointer = (0, 0)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        self._input = Gtk.IMMulticontext()
        self._input_handler = self._input.connect("commit", self._on_text)
        keys = Gtk.EventControllerKey()
        keys.set_im_context(self._input)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: self._input.focus_in())
        focus.connect("leave", lambda *_: self._input.focus_out())
        self.add_controller(focus)
        self.connect("realize", lambda *_: self._input.set_client_widget(self))
        self.connect("unrealize", self._on_unrealize)

    def discard(self):
        if self._resize_timer:
            GLib.source_remove(self._resize_timer)
            self._resize_timer = 0
        self.on_display_size = self.session = None
        self._input.disconnect(self._input_handler)
        self._area.disconnect(self._area_handler)
        for controller in list(self.observe_controllers()):
            self.remove_controller(controller)

    def show_video(self, paintable):
        self._picture.set_paintable(paintable)

    def picture(self):
        """The picture of the app as a texture of its own size, or None."""
        paintable = self._picture.get_paintable()
        if not paintable or not self._size or not self.session:
            return None
        width, height = self._size
        snapshot = Gtk.Snapshot()
        paintable.get_current_image().snapshot(snapshot, width, height)
        node = snapshot.to_node()
        return node and self.get_native().get_renderer().render_texture(
            node, Graphene.Rect().init(0, 0, width, height))

    def set_video_size(self, width, height):
        self._release()
        self._size = (width, height)

    # --- size of the display --------------------------------------------

    def display_size(self):
        """(width, height, dpi) in the phone's pixels, or None before layout."""
        scale = self.get_scale_factor()
        width, height = self._area.get_width() * scale, self._area.get_height() * scale
        if width < 100 or height < 100:
            return None
        dpi = self._dpi * scale
        if self._phone_shape:
            width = min(width, round(height * _PHONE_RATIO))
            dpi = min(dpi, round(width * 160 / _PHONE_WIDTH_DP))
        shrink = min(1, _MAX_SIDE / max(width, height))
        return int(width * shrink) // 2 * 2, int(height * shrink) // 2 * 2, max(100, round(dpi * shrink))

    def set_shape(self, dpi, phone_shape):
        self._dpi, self._phone_shape = dpi, phone_shape
        self._schedule_resize()

    def _on_resize(self, _area, _width, _height):
        self._schedule_resize()

    def _schedule_resize(self):
        if self._resize_timer:
            GLib.source_remove(self._resize_timer)
        self._resize_timer = GLib.timeout_add(180, self._resized)

    def _resized(self):
        self._resize_timer = 0
        size = self.display_size()
        if size and self.on_display_size:
            self.on_display_size(*size)
        return GLib.SOURCE_REMOVE

    def _on_unrealize(self, *_):
        self._input.set_client_widget(None)
        self._release()

    # --- pointer --------------------------------------------------------

    def _to_video(self, x, y, clamp=False):
        """Widget coordinates to video pixels; None outside of the picture."""
        if not self._size or not self.session:
            return None
        (vw, vh), (w, h) = self._size, (self.get_width(), self.get_height())
        scale = min(w / vw, h / vh)
        x, y = (x - (w - vw * scale) / 2) / scale, (y - (h - vh * scale) / 2) / scale
        if clamp:
            return max(0, min(vw - 1, x)), max(0, min(vh - 1, y))
        return (x, y) if 0 <= x < vw and 0 <= y < vh else None

    def _touch(self, action, x, y):
        self.session.send(proto.touch_message(action, x, y, self._size))
        if self._pinching:
            # A second finger, opposite the first around the center.
            self.session.send(proto.touch_message(
                action, self._size[0] - 1 - x, self._size[1] - 1 - y, self._size,
                pointer=proto.POINTER_VIRTUAL_FINGER, buttons=0))

    def _on_pressed(self, gesture, _count, x, y):
        self.grab_focus()
        button = gesture.get_current_button()
        if button == Gdk.BUTTON_SECONDARY or button == 8:
            if self.session:
                self.session.key(proto.KEY_BACK)
        elif button == Gdk.BUTTON_PRIMARY:
            point = self._to_video(x, y)
            if point:
                self._pinching = bool(gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK)
                self._pressed = point
                self._touch(proto.ACTION_DOWN, *point)

    def _on_motion(self, _controller, x, y):
        self._pointer = (x, y)
        if self._pressed:
            self._pressed = self._to_video(x, y, clamp=True)
            self._touch(proto.ACTION_MOVE, *self._pressed)

    def _on_released(self, gesture, _count, x, y):
        if gesture.get_current_button() == Gdk.BUTTON_PRIMARY and self._pressed:
            self._pressed = self._to_video(x, y, clamp=True)
            self._release()

    def _release(self):
        """Lift the finger, wherever it is: a lost release would leave it stuck."""
        if self._pressed and self.session:
            self._touch(proto.ACTION_UP, *self._pressed)
        self._pressed = None
        self._pinching = False

    def _on_scroll(self, controller, dx, dy):
        point = self._to_video(*self._pointer)
        if not point:
            return False
        if controller.get_unit() == Gdk.ScrollUnit.SURFACE:
            dx, dy = dx / _TOUCHPAD_PIXELS_PER_STEP, dy / _TOUCHPAD_PIXELS_PER_STEP
        self.session.send(proto.scroll_message(*point, self._size, -dx, -dy))
        return True

    # --- keyboard -------------------------------------------------------

    def _on_text(self, _context, text):
        if self.session:
            self.session.type_text(text)

    def _on_key(self, _controller, keyval, hardware_keycode, state):
        if not self.session:
            return False
        meta = 0
        if state & Gdk.ModifierType.SHIFT_MASK:
            meta |= _SHIFT
        if state & Gdk.ModifierType.ALT_MASK:
            meta |= _ALT
        if state & Gdk.ModifierType.CONTROL_MASK:
            meta |= _CTRL
        if state & Gdk.ModifierType.SUPER_MASK:
            return False
        if meta & _CTRL:
            letter = self._latin_letter(keyval, hardware_keycode)
            if letter == "v":
                self.paste()
                return True
            if letter:
                self.session.key(29 + ord(letter) - ord("a"), meta)
                return True
        keycode = _KEYCODES.get(keyval)
        if keycode is None:
            return False
        self.session.key(keycode, meta)
        return True

    def _latin_letter(self, keyval, hardware_keycode):
        """The letter of a shortcut, also when the keyboard is set to Arabic."""
        candidates = [keyval]
        found, _keys, keyvals = self.get_display().map_keycode(hardware_keycode)
        if found:
            candidates += keyvals
        for value in candidates:
            if Gdk.KEY_a <= Gdk.keyval_to_lower(value) <= Gdk.KEY_z:
                return chr(Gdk.keyval_to_lower(value))
        return None

    def paste(self):
        def read(clipboard, result):
            try:
                text = clipboard.read_text_finish(result)
            except GLib.Error:
                return  # an image, or nothing
            if text and self.session:
                self.session.paste(text)
        self.get_clipboard().read_text_async(None, read)
