# SPDX-License-Identifier: GPL-3.0-or-later
from gi.repository import Adw, GObject, Gtk


@Gtk.Template(resource_path="/app/robuddy/connect_page.ui")
class RobuddyConnectPage(Adw.Bin):
    __gtype_name__ = "RobuddyConnectPage"
    __gsignals__ = {
        "connect-requested": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
        "cancelled": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    button_stack: Gtk.Stack = Gtk.Template.Child()
    connect_button: Gtk.Button = Gtk.Template.Child()

    def set_connecting(self, connecting: bool) -> None:
        self.button_stack.set_visible_child_name("connecting" if connecting else "idle")

    @Gtk.Template.Callback()
    def on_connect_clicked(self, _button) -> None:
        self.emit("connect-requested", False)

    @Gtk.Template.Callback()
    def on_simulate_clicked(self, _button) -> None:
        self.emit("connect-requested", True)

    @Gtk.Template.Callback()
    def on_cancel_clicked(self, _button) -> None:
        self.emit("cancelled")
