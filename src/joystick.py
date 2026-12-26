# SPDX-License-Identifier: GPL-3.0-or-later
import math
from gettext import gettext as _

from gi.repository import Adw, Gdk, GObject, Graphene, Gsk, Gtk

DEAD_ZONE = 0.08
KEYS = {
    Gdk.KEY_Up: (0, 1), Gdk.KEY_Down: (0, -1), Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0),
}


class Joystick(Gtk.Widget):
    """A round stick for touch, mouse and arrow keys. It returns to the center when released."""

    __gtype_name__ = "RobuddyJoystick"
    __gsignals__ = {
        # Position with x to the right and y forward, inside the unit circle.
        "moved": (GObject.SignalFlags.RUN_FIRST, None, (float, float)),
    }

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        # GtkBuilder creates this widget and ignores properties that are passed to __init__().
        self.set_focusable(True)
        self.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                             [_("Drive"), _("Use the arrow keys to drive. Cozmo stops when you release them.")])
        self._x = self._y = 0.0
        self._held: set[int] = set()

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", lambda *_: self.release())
        drag.connect("cancel", lambda *_: self.release())
        self.add_controller(drag)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key, True)
        keys.connect("key-released", self._on_key, False)
        self.add_controller(keys)

        focus = Gtk.EventControllerFocus()
        # Only for keys: with two fingers on the screen, another control takes the focus.
        focus.connect("leave", lambda *_: self._held and self.release())
        self.add_controller(focus)
        self.connect("notify::has-focus", lambda *_: self.queue_draw())

    def release(self) -> None:
        self._held.clear()
        self.set_position(0.0, 0.0)

    def set_position(self, x: float, y: float) -> None:
        length = math.hypot(x, y)
        if length > 1:
            x, y = x / length, y / length
        if (x, y) != (self._x, self._y):
            self._x, self._y = x, y
            self.queue_draw()
            moving = length > DEAD_ZONE
            self.emit("moved", x if moving else 0.0, y if moving else 0.0)

    # Input

    def _travel(self) -> float:
        return self._radius() * 0.62

    def _radius(self) -> float:
        return min(self.get_width(), self.get_height()) / 2 - 3

    def _on_drag_begin(self, _gesture, x: float, y: float) -> None:
        self.grab_focus()
        self._start = (x, y)
        self._point_at(x, y)

    def _on_drag_update(self, _gesture, dx: float, dy: float) -> None:
        self._point_at(self._start[0] + dx, self._start[1] + dy)

    def _point_at(self, x: float, y: float) -> None:
        travel = self._travel()
        if travel > 0:
            self.set_position((x - self.get_width() / 2) / travel, (self.get_height() / 2 - y) / travel)

    def _on_key(self, _controller, keyval: int, _code: int, modifiers: Gdk.ModifierType, pressed: bool) -> bool:
        if keyval not in KEYS or modifiers & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        self.hold(KEYS[keyval], pressed)
        return True

    def hold(self, direction: tuple[int, int], pressed: bool) -> None:
        """Hold or release a key that pushes the stick in a direction."""
        (self._held.add if pressed else self._held.discard)(direction)
        self.set_position(sum(d[0] for d in self._held), sum(d[1] for d in self._held))

    # Drawing

    def do_measure(self, _orientation, _for_size):
        return 140, 220, -1, -1

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    @staticmethod
    def _circle(snapshot, x: float, y: float, radius: float, color: Gdk.RGBA) -> None:
        bounds = Graphene.Rect().init(x - radius, y - radius, 2 * radius, 2 * radius)
        outline = Gsk.RoundedRect()
        outline.init_from_rect(bounds, radius)
        snapshot.push_rounded_clip(outline)
        snapshot.append_color(color, bounds)
        snapshot.pop()

    @staticmethod
    def _with_alpha(color: Gdk.RGBA, alpha: float) -> Gdk.RGBA:
        result = color.copy()
        result.alpha *= alpha
        return result

    def do_snapshot(self, snapshot) -> None:
        radius = self._radius()
        if radius <= 0:
            return
        style = Adw.StyleManager.get_default()
        foreground = self.get_color()
        accent = style.get_accent_color_rgba()
        cx, cy = self.get_width() / 2, self.get_height() / 2
        contrast = 2.0 if style.get_high_contrast() else 1.0

        self._circle(snapshot, cx, cy, radius, self._with_alpha(foreground, 0.08 * contrast))
        if self.has_focus() and self.get_root().get_focus_visible():
            outline = Gsk.RoundedRect()
            outline.init_from_rect(Graphene.Rect().init(cx - radius, cy - radius, 2 * radius, 2 * radius), radius)
            snapshot.append_border(outline, [2] * 4, [self._with_alpha(accent, 0.6)] * 4)

        # Arrows
        size = radius * 0.09
        builder = Gsk.PathBuilder()
        for angle in range(4):
            sin, cos = math.sin(angle * math.pi / 2), math.cos(angle * math.pi / 2)
            for i, (px, py) in enumerate(((-size, -radius * 0.8), (0, -radius * 0.8 - size), (size, -radius * 0.8))):
                point = (cx + px * cos - py * sin, cy + px * sin + py * cos)
                (builder.line_to if i else builder.move_to)(*point)
        stroke = Gsk.Stroke.new(max(2.0, radius * 0.025))
        stroke.set_line_cap(Gsk.LineCap.ROUND)
        stroke.set_line_join(Gsk.LineJoin.ROUND)
        snapshot.append_stroke(builder.to_path(), stroke, self._with_alpha(foreground, min(1.0, 0.4 * contrast)))

        travel = self._travel()
        active = self._x or self._y
        knob = accent if self.get_sensitive() else self._with_alpha(foreground, 0.3)
        kx, ky = cx + self._x * travel, cy - self._y * travel
        if active:
            self._circle(snapshot, kx, ky, radius * 0.41, self._with_alpha(accent, 0.25))
        self._circle(snapshot, kx, ky, radius * 0.34, knob)


Joystick.set_accessible_role(Gtk.AccessibleRole.APPLICATION)
