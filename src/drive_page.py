# SPDX-License-Identifier: GPL-3.0-or-later
import math
import time
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from .graphics import texture_from_image
from .joystick import Joystick  # noqa: F401  (used by the template)

SPEEDS = {"slow": 50.0, "normal": 110.0, "fast": 200.0}
# Letters work anywhere on the page. The arrow keys only drive while the stick has the focus, so
# they can still move between controls.
DRIVE_KEYS = {Gdk.KEY_w: (0, 1), Gdk.KEY_s: (0, -1), Gdk.KEY_a: (-1, 0), Gdk.KEY_d: (1, 0)}
MOTOR_KEYS = {
    Gdk.KEY_r: ("move_lift", 1.5), Gdk.KEY_f: ("move_lift", -1.5),
    Gdk.KEY_t: ("move_head", 1.0), Gdk.KEY_g: ("move_head", -1.0),
}
FOLLOW_DELAY = 1.5      # Seconds after a slider was used before it follows the robot again.


@Gtk.Template(resource_path="/app/robuddy/drive_page.ui")
class RobuddyDrivePage(Adw.Bin):
    __gtype_name__ = "RobuddyDrivePage"

    layout: Gtk.Box = Gtk.Template.Child()
    picture: Gtk.Picture = Gtk.Template.Child()
    light_button: Gtk.ToggleButton = Gtk.Template.Child()
    color_button: Gtk.ToggleButton = Gtk.Template.Child()
    photo_button: Gtk.Button = Gtk.Template.Child()
    lift_scale: Gtk.Scale = Gtk.Template.Child()
    head_scale: Gtk.Scale = Gtk.Template.Child()
    joystick: Joystick = Gtk.Template.Child()
    speed_group: Adw.ToggleGroup = Gtk.Template.Child()

    def __init__(self, **kwargs) -> None:
        self._narrow = False
        self.robot = None
        super().__init__(**kwargs)
        self._used = {self.lift_scale: 0.0, self.head_scale: 0.0}
        self._held_motors: set[int] = set()
        self._active = False

    def setup(self, robot, settings, toast) -> None:
        self.robot, self.toast = robot, toast
        self.joystick.connect("moved", lambda _s, x, y: robot.drive(x, y))
        settings.bind("speed", self.speed_group, "active-name", Gio.SettingsBindFlags.DEFAULT)
        settings.bind("color-picture", self.color_button, "active", Gio.SettingsBindFlags.DEFAULT)
        robot.connect("camera-frame", self._on_frame)
        robot.connect("telemetry", self._on_telemetry)
        self.on_speed_changed()

    @GObject.Property(type=bool, default=False)
    def narrow(self) -> bool:
        return self._narrow

    @narrow.setter
    def narrow(self, narrow: bool) -> None:
        self._narrow = narrow
        self.layout.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)

    def set_active(self, active: bool) -> None:
        """Run the camera only while this page is visible. It takes most of the Wi-Fi bandwidth."""
        if active != self._active:
            self._active = active
            self._update_camera()
        if not active:
            self.release()

    def reset(self) -> None:
        self._active = False
        self.picture.set_paintable(None)
        self.photo_button.set_sensitive(False)
        self.light_button.set_active(False)

    def release(self) -> None:
        self.joystick.release()
        for key in list(self._held_motors):
            self.handle_key(key, False)

    def handle_key(self, keyval: int, pressed: bool) -> bool:
        keyval = Gdk.keyval_to_lower(keyval)
        if keyval in DRIVE_KEYS:
            self.joystick.hold(DRIVE_KEYS[keyval], pressed)
            return True
        if keyval in MOTOR_KEYS:
            # Ignore key repeat.
            if pressed != (keyval in self._held_motors):
                (self._held_motors.add if pressed else self._held_motors.discard)(keyval)
                method, speed = MOTOR_KEYS[keyval]
                getattr(self.robot, method)(speed if pressed else 0.0)
            return True
        return False

    def _update_camera(self) -> None:
        self.robot.set_camera(self._active, self.color_button.get_active())

    def _on_frame(self, _robot, image) -> None:
        if self._active:
            self.picture.set_paintable(texture_from_image(image))
            self.photo_button.set_sensitive(True)

    def _on_telemetry(self, _robot, telemetry) -> None:
        now = time.monotonic()
        for scale, value in ((self.lift_scale, telemetry.lift * 100),
                             (self.head_scale, math.degrees(telemetry.head))):
            if now - self._used[scale] > FOLLOW_DELAY and abs(scale.get_value() - value) > 0.5:
                scale.set_value(value)

    @Gtk.Template.Callback()
    def on_lift_changed(self, scale, _scroll, value: float) -> bool:
        self._used[scale] = time.monotonic()
        self.robot.set_lift(value / 100)
        return False

    @Gtk.Template.Callback()
    def on_head_changed(self, scale, _scroll, value: float) -> bool:
        self._used[scale] = time.monotonic()
        self.robot.set_head(math.radians(value))
        return False

    @Gtk.Template.Callback()
    def on_speed_changed(self, *_args) -> None:
        if self.robot:
            self.robot.max_speed = SPEEDS.get(self.speed_group.get_active_name(), SPEEDS["normal"])

    @Gtk.Template.Callback()
    def on_light_toggled(self, button) -> None:
        self.robot.set_head_light(button.get_active())

    @Gtk.Template.Callback()
    def on_color_toggled(self, _button) -> None:
        if self.robot and self._active:
            self._update_camera()

    @Gtk.Template.Callback()
    def on_photo_clicked(self, _button) -> None:
        # Keep the picture from the moment of the click, not from when the dialog closes.
        texture = self.picture.get_paintable()
        # Translators: File name of a photo. The rest is the date and time.
        name = _("Cozmo {}.png").format(GLib.DateTime.new_now_local().format("%Y-%m-%d %H-%M-%S"))
        dialog = Gtk.FileDialog(title=_("Save Photo"), initial_name=name)
        pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
        if pictures:
            dialog.set_initial_folder(Gio.File.new_for_path(pictures))

        def saved(dialog, result) -> None:
            try:
                file = dialog.save_finish(result)
                file.replace_contents(
                    texture.save_to_png_bytes().get_data(), None, False, Gio.FileCreateFlags.NONE, None)
                self.toast(_("Photo saved"))
            except GLib.Error as e:
                if not e.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.toast(_("Could not save the photo"))
        dialog.save(self.get_root(), None, saved)
