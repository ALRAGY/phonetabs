"""Widgets that older versions of libadwaita (from 1.5, in Ubuntu 24.04) lack."""

from gi.repository import Adw, Gtk


def spinner(size):
    if hasattr(Adw, "Spinner"):
        widget = Adw.Spinner()
    else:
        widget = Gtk.Spinner(spinning=True)
    widget.set_size_request(size, size)
    widget.set_halign(Gtk.Align.CENTER)
    return widget


def wrap_box():
    """A row of buttons that continues on the next line; has append() and remove_all()."""
    if hasattr(Adw, "WrapBox"):
        return Adw.WrapBox(child_spacing=7, line_spacing=7, align=0.5)
    return Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=7, row_spacing=7,
                       min_children_per_line=3, max_children_per_line=12)


def shortcuts_dialog(sections):
    """sections: (title, [(label, accelerator), ...])"""
    if hasattr(Adw, "ShortcutsDialog"):
        dialog = Adw.ShortcutsDialog()
        for title, rows in sections:
            section = Adw.ShortcutsSection(title=title)
            for label, accelerator in rows:
                section.add(Adw.ShortcutsItem(title=label, accelerator=accelerator))
            dialog.add(section)
        return dialog
    dialog = Adw.PreferencesDialog()
    page = Adw.PreferencesPage()
    dialog.add(page)
    for title, rows in sections:
        group = Adw.PreferencesGroup(title=title)
        for label, accelerator in rows:
            row = Adw.ActionRow(title=label)
            row.add_suffix(Gtk.ShortcutLabel(accelerator=accelerator, valign=Gtk.Align.CENTER))
            group.add(row)
        page.add(group)
    return dialog


def ensure_icons(display, names):
    """Some desktops use an icon theme without these icons; Adwaita has them all."""
    theme = Gtk.IconTheme.get_for_display(display)
    if not all(theme.has_icon(name) for name in names):
        Gtk.Settings.get_for_display(display).set_property("gtk-icon-theme-name", "Adwaita")
