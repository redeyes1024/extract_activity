"""Small shared GTK controls for the extractor and its settings page."""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk


def style(widget, *classes):
    for name in classes:
        widget.get_style_context().add_class(name)
    return widget


def line(*widgets, gap=10, vertical=False):
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    box = Gtk.Box(orientation=orientation, spacing=gap)
    for widget in widgets:
        box.add(widget)
    return box


def label(text, name):
    return style(Gtk.Label(label=text, xalign=0), name)


def page_heading(title, subtitle, *actions):
    caption = label(subtitle, "subtitle")
    caption.set_line_wrap(True)
    caption.set_max_width_chars(58)
    text = line(label(title, "title"), caption, vertical=True, gap=5)
    text.set_hexpand(True)
    return line(text, *actions)


def button(text, icon, callback, *classes, trailing=False):
    widget = style(Gtk.Button(valign=Gtk.Align.CENTER), "action", *classes)
    image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    caption = Gtk.Label(label=text)
    widget.add(line(*([caption, image] if trailing else [image, caption]), gap=8))
    widget.get_accessible().set_name(text)
    widget.connect("clicked", lambda _: callback())
    return widget
