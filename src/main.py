# SPDX-License-Identifier: GPL-3.0-or-later
import logging
import os
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib

# PyCozmo keeps the resources in ~/.pycozmo. Share them if they are there, and otherwise use the
# app's own data directory, which is also writable in the Flatpak.
if not os.path.exists(os.path.expanduser("~/.pycozmo/assets")):
    os.environ.setdefault("PYCOZMO_DIR", os.path.join(GLib.get_user_data_dir(), "robuddy"))

from .window import RobuddyWindow


class RobuddyApplication(Adw.Application):
    __gtype_name__ = "RobuddyApplication"

    def __init__(self, app_id: str, version: str) -> None:
        super().__init__(application_id=app_id, resource_base_path="/app/robuddy")
        self.version = version
        self.simulate = False
        self.add_main_option("simulate", ord("s"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             _("Connect to a simulated robot"), None)
        self.add_main_option("debug", ord("d"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             _("Print debug messages"), None)

        for name, callback in {"quit": lambda *_: self.close(), "about": self.on_about}.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
        self.settings = Gio.Settings.new(app_id)
        self.add_action(self.settings.create_action("language"))
        self.settings.connect("changed::language", lambda *_: self.on_language_changed())
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("window.close", ["<Control>w"])
        for i in range(5):
            self.set_accels_for_action(f"win.show-page({i})", [f"<Alt>{i + 1}"])

    def do_handle_local_options(self, options) -> int:
        self.simulate = options.contains("simulate")
        level = logging.DEBUG if options.contains("debug") else logging.WARNING
        logging.basicConfig(level=level, format="%(asctime)s %(name)s %(levelname)s %(message)s")
        return -1

    def do_activate(self) -> None:
        window = self.get_active_window()
        if not window:
            window = RobuddyWindow(self)
            if self.simulate:
                window.connect_robot(simulate=True)
        window.present()

    def close(self) -> None:
        for window in self.get_windows():
            window.close()

    def on_language_changed(self) -> None:
        # Shown in both languages, as only one of them may be understood.
        window = self.get_active_window()
        if window:
            window.toast("Restart the app to change the language · App neu starten, um die Sprache zu ändern")

    def on_about(self, *_args) -> None:
        about = Adw.AboutDialog(
            application_name=_("Robuddy"),
            application_icon=self.get_application_id(),
            version=self.version,
            developer_name="woidboy",
            website="https://github.com/woidboy/robuddy",
            issue_url="https://github.com/woidboy/robuddy/issues",
            license_type=3,     # Gtk.License.GPL_3_0
            comments=_("Robuddy is an independent project. It is not affiliated with the makers of Cozmo. "
                       "The app and its icon were made with the help of AI."),
        )
        about.add_acknowledgement_section(_("Built With"), [
            "PyCozmo https://github.com/zayfod/pycozmo", "Blockly https://github.com/RaspberryPiFoundation/blockly"])
        about.add_credit_section(_("Made With AI"), ["Claude, an AI by Anthropic https://claude.ai"])
        about.present(self.get_active_window())


def main(app_id: str, version: str) -> int:
    import sys
    return RobuddyApplication(app_id, version).run(sys.argv)
