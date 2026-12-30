# SPDX-License-Identifier: GPL-3.0-or-later
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .code_page import RobuddyCodePage
from .connect_page import RobuddyConnectPage
from .drive_page import RobuddyDrivePage
from .faces_page import RobuddyFacesPage
from .lights_page import RobuddyLightsPage
from .play_page import RobuddyPlayPage
from .resources_dialog import RobuddyResourcesDialog
from .robot import Cancelled, Robot, State
from .robot_dialog import RobuddyRobotDialog

BATTERY_EMPTY, BATTERY_FULL = 3.5, 4.1     # Rough limits, only for the icon.


@Gtk.Template(resource_path="/app/robuddy/window.ui")
class RobuddyWindow(Adw.ApplicationWindow):
    __gtype_name__ = "RobuddyWindow"

    toast_overlay: Adw.ToastOverlay = Gtk.Template.Child()
    main_stack: Gtk.Stack = Gtk.Template.Child()
    view_stack: Adw.ViewStack = Gtk.Template.Child()
    header_bar: Adw.HeaderBar = Gtk.Template.Child()
    banner: Adw.Banner = Gtk.Template.Child()
    battery_button: Gtk.Button = Gtk.Template.Child()
    switcher_bar: Adw.ViewSwitcherBar = Gtk.Template.Child()
    connect_page: RobuddyConnectPage = Gtk.Template.Child()
    drive_page: RobuddyDrivePage = Gtk.Template.Child()
    faces_page: RobuddyFacesPage = Gtk.Template.Child()
    play_page: RobuddyPlayPage = Gtk.Template.Child()
    lights_page: RobuddyLightsPage = Gtk.Template.Child()
    code_page: RobuddyCodePage = Gtk.Template.Child()

    def __init__(self, app) -> None:
        super().__init__(application=app)
        self.set_icon_name(app.get_application_id())
        self.robot = Robot()
        self.settings = Gio.Settings.new(app.get_application_id())
        self._inhibit_cookie = 0
        self._toast: Adw.Toast | None = None

        for key, prop in (("width", "default-width"), ("height", "default-height"), ("maximized", "maximized")):
            self.settings.bind(f"window-{key}", self, prop, Gio.SettingsBindFlags.DEFAULT)

        self.drive_page.setup(self.robot, self.settings, self.toast)
        self.faces_page.setup(self.robot, self.toast)
        self.play_page.setup(self.robot, self.settings, self.toast)
        self.lights_page.setup(self.robot, self.toast)
        self.code_page.setup(self.robot, self.settings, self.toast)
        # Whoever takes the stick wants to be in control.
        self.drive_page.joystick.connect("moved", lambda _s, x, y: (x or y) and self.code_page.stop())

        self._add_actions()
        self.connect_page.connect("connect-requested", lambda _p, simulate: self.connect_robot(simulate))
        self.connect_page.connect("cancelled", lambda _p: self.robot.cancel_connect())
        self.view_stack.connect("notify::visible-child-name", lambda *_: self._update_pages())
        self.banner.connect("button-clicked", lambda _b: self.robot.leave_charger())
        self.settings.connect("changed::stop-at-edges", lambda *_: self.robot.set_stop_at_edges(
            self.settings.get_boolean("stop-at-edges")))
        self.robot.turn_scale = self.settings.get_double("turn-scale")
        self.robot.stop_at_edges = self.settings.get_boolean("stop-at-edges")

        self.robot.connect("notify::state", lambda *_: self._on_state_changed())
        self.robot.connect("telemetry", self._on_telemetry)
        self.robot.connect("cliff", lambda _r: self.toast(_("Cozmo stopped at an edge. Back away from it.")))
        self.robot.connect("connection-lost", lambda _r: self.toast(_("Lost the connection to Cozmo")))

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _c, key, _code, mods: self._on_key(key, mods, True))
        keys.connect("key-released", lambda _c, key, _code, mods: self._on_key(key, mods, False))
        self.add_controller(keys)
        # The release of a key or button can go to another window, so stop when this one loses focus.
        self.connect("notify::is-active", lambda *_: self.is_active() or self.drive_page.release())
        self.connect("notify::suspended", lambda *_: self._update_pages())
        self._on_state_changed()

    def _add_actions(self) -> None:
        self.actions = {}
        for name, callback in {
            "stop": lambda *_: self.stop(),
            "robot": lambda *_: RobuddyRobotDialog(self.robot, self.settings).present(self),
            "disconnect": lambda *_: self.robot.disconnect_robot(),
            "resources": lambda *_: self.show_resources(),
        }.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            self.actions[name] = action
        page = Gio.SimpleAction.new("show-page", GLib.VariantType.new("i"))
        page.connect("activate", lambda _a, index: self.robot.connected and self.view_stack.set_visible_child(
            self.view_stack.get_pages().get_item(index.get_int32()).get_child()))
        self.add_action(page)

    def toast(self, message: str) -> None:
        if self._toast:
            self._toast.dismiss()
        self._toast = toast = Adw.Toast(title=message, use_markup=False)

        def dismissed(_toast) -> None:
            if self._toast is toast:
                self._toast = None
        toast.connect("dismissed", dismissed)
        self.toast_overlay.add_toast(toast)

    # Connection

    def connect_robot(self, simulate: bool = False) -> None:
        self.robot.connect_robot(self._on_connect_finished, simulate)

    def _on_connect_finished(self, error) -> None:
        if error is None:
            self.play_page.send_volume()
        elif not isinstance(error, Cancelled):
            dialog = Adw.AlertDialog(
                heading=_("Could Not Reach Cozmo"),
                body=_("Check that this device is on Cozmo’s Wi-Fi network, that Cozmo is awake, "
                       "and that no other device is connected to it."))
            dialog.add_response("close", _("_Close"))
            dialog.present(self)

    def _on_state_changed(self) -> None:
        state = self.robot.state
        connected = state == State.CONNECTED
        self.connect_page.set_connecting(state == State.CONNECTING)
        self.main_stack.set_visible_child_name("control" if connected else "connect")
        for name in ("stop", "robot", "disconnect"):
            self.actions[name].set_enabled(connected)
        if connected:
            self.view_stack.set_visible_child_name("drive")
            # The page can only take the focus after the stack has shown it.
            GLib.idle_add(lambda: self.drive_page.joystick.grab_focus() and False)
        else:
            self.banner.set_revealed(False)
            self.drive_page.reset()
            self.faces_page.reset()
            self.play_page.reset()
            self.lights_page.reset()
            self.code_page.stop()
        self._update_pages()
        # Keep the screen on while there is a robot to control.
        app = self.get_application()
        if connected and not self._inhibit_cookie:
            self._inhibit_cookie = app.inhibit(self, Gtk.ApplicationInhibitFlags.IDLE, _("Controlling Cozmo"))
        elif not connected and self._inhibit_cookie:
            app.uninhibit(self._inhibit_cookie)
            self._inhibit_cookie = 0

    def _update_pages(self) -> None:
        if not self.robot.connected:
            return
        page = self.view_stack.get_visible_child_name()
        self.drive_page.set_active(page == "drive" and not self.is_suspended())
        if page == "faces":
            # Otherwise the text field gets the focus, which opens the keyboard on phones.
            self.faces_page.focus_faces()
        elif page == "code":
            self.code_page.open()
        elif page == "play":
            self.play_page.refresh()

    def _on_telemetry(self, _robot, telemetry) -> None:
        level = (telemetry.battery - BATTERY_EMPTY) / (BATTERY_FULL - BATTERY_EMPTY)
        level = round(min(1.0, max(0.0, level)) * 10) * 10
        if telemetry.charging:
            icon = "battery-level-100-charged-symbolic" if level == 100 else f"battery-level-{level}-charging-symbolic"
        else:
            icon = f"battery-level-{level}-symbolic"
        if icon != self.battery_button.get_icon_name():
            self.battery_button.set_icon_name(icon)
        if telemetry.battery_low and not telemetry.on_charger:
            title, action = _("Cozmo’s battery is low"), None
        else:
            title, action = _("Cozmo is on the charger"), _("_Drive Off")
        if telemetry.on_charger or telemetry.battery_low:
            self.banner.set_title(title)
            self.banner.set_button_label(action)
        self.banner.set_revealed(telemetry.on_charger or telemetry.battery_low)

    def stop(self) -> None:
        self.code_page.stop()
        self.drive_page.release()
        self.robot.stop_everything()

    # Input and dialogs

    def _on_key(self, keyval: int, modifiers: Gdk.ModifierType, pressed: bool) -> bool:
        if not self.robot.connected or self.get_visible_dialog():
            return False
        if pressed and modifiers & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if keyval == Gdk.KEY_Escape and pressed:
            self.stop()
            return False
        if self.view_stack.get_visible_child_name() != "drive":
            return False
        return self.drive_page.handle_key(keyval, pressed)

    def show_resources(self) -> None:
        dialog = RobuddyResourcesDialog()
        dialog.connect("installed", lambda _d: self._update_pages())
        dialog.present(self)

    def do_close_request(self) -> bool:
        self.set_visible(False)
        self.code_page.stop()
        self.robot.disconnect_robot(wait=True)
        return False
