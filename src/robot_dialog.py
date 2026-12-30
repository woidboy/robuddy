# SPDX-License-Identifier: GPL-3.0-or-later
from gettext import gettext as _

from gi.repository import Adw, Gio, Gtk

from .program import Runner


@Gtk.Template(resource_path="/app/robuddy/robot_dialog.ui")
class RobuddyRobotDialog(Adw.Dialog):
    __gtype_name__ = "RobuddyRobotDialog"

    battery_row: Adw.ActionRow = Gtk.Template.Child()
    situation_row: Adw.ActionRow = Gtk.Template.Child()
    position_row: Adw.ActionRow = Gtk.Template.Child()
    firmware_row: Adw.ActionRow = Gtk.Template.Child()
    serial_row: Adw.ActionRow = Gtk.Template.Child()
    edges_row: Adw.SwitchRow = Gtk.Template.Child()

    calibrate_row: Adw.ActionRow = Gtk.Template.Child()
    calibrate_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, robot, settings) -> None:
        super().__init__()
        self.robot = robot
        self.settings = settings
        self.runner = Runner(robot, on_finished=self._on_calibrated)
        settings.bind("stop-at-edges", self.edges_row, "active", Gio.SettingsBindFlags.DEFAULT)
        details = robot.get_details()
        self.firmware_row.set_subtitle(details.get("firmware", ""))
        self.serial_row.set_subtitle(details.get("serial", ""))
        self._update(robot, robot.telemetry)
        handlers = [robot.connect("telemetry", self._update), robot.connect("notify::state", lambda *_: self.close())]
        self.connect("closed", lambda _d: self.runner.stop())
        self.connect("closed", lambda _d: [robot.disconnect(handler) for handler in handlers])

    def _update(self, _robot, telemetry) -> None:
        # Translators: Battery voltage.
        battery = _("{:.2f} V").format(telemetry.battery)
        if telemetry.charging:
            battery = _("{}, charging").format(battery)
        elif telemetry.battery_low:
            battery = _("{}, low").format(battery)
        self.battery_row.set_subtitle(battery)
        if telemetry.on_charger:
            situation = _("On the charger")
        elif telemetry.picked_up:
            situation = _("In the air")
        elif telemetry.cliff:
            situation = _("At an edge")
        else:
            situation = _("On the ground")
        self.situation_row.set_subtitle(situation)
        # Translators: Position in centimeters and heading in degrees.
        self.position_row.set_subtitle(_("{x:.0f} cm, {y:.0f} cm, {heading:.0f}°").format(
            x=telemetry.x / 10, y=telemetry.y / 10, heading=telemetry.heading))

    @Gtk.Template.Callback()
    def on_calibrate_clicked(self, _button) -> None:
        if self.runner.running:
            self.runner.stop()
            self.calibrate_row.set_subtitle(_("Stopped"))
        else:
            self.activate_action("win.stop")
            self.calibrate_row.set_subtitle(_("Cozmo is measuring…"))
            self.runner.calibrate()
        self._update_button()

    def _on_calibrated(self, error) -> None:
        if error:
            self.calibrate_row.set_subtitle(str(error))
        else:
            self.settings.set_double("turn-scale", self.robot.turn_scale)
            # Translators: The number is an angle, like 94.
            text = _("Done. Without the correction, a turn of 90° was really {:.0f}°.")
            self.calibrate_row.set_subtitle(text.format(90 * self.robot.turn_scale))
        self._update_button()

    def _update_button(self) -> None:
        self.calibrate_button.set_label(_("Stop") if self.runner.running else _("Start"))

    @Gtk.Template.Callback()
    def on_disconnect_activated(self, _row) -> None:
        self.robot.disconnect_robot()
