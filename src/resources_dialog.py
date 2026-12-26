# SPDX-License-Identifier: GPL-3.0-or-later
import logging
import threading
from gettext import gettext as _

from gi.repository import Adw, GLib, GObject, Gtk

from . import resources


@Gtk.Template(resource_path="/app/robuddy/resources_dialog.ui")
class RobuddyResourcesDialog(Adw.Dialog):
    __gtype_name__ = "RobuddyResourcesDialog"
    __gsignals__ = {"installed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    status_page: Adw.StatusPage = Gtk.Template.Child()
    stack: Gtk.Stack = Gtk.Template.Child()
    progress_bar: Gtk.ProgressBar = Gtk.Template.Child()

    def __init__(self) -> None:
        super().__init__()
        self._cancel = threading.Event()
        self._pulse_id = 0
        self.connect("closed", lambda _d: self._cancel.set())
        self._show_state()

    def _show_state(self, error: str | None = None) -> None:
        if resources.available():
            self.stack.set_visible_child_name("installed")
            self.status_page.set_description(_("Everything is installed"))
        else:
            self.stack.set_visible_child_name("missing")
            self.status_page.set_description(error or _(
                "Cozmo’s animations come from the original app, which is archived on the internet. "
                "The download is 470 MB. Cozmo’s own network has no internet, so download before you connect."))

    @Gtk.Template.Callback()
    def on_download_clicked(self, _button) -> None:
        self._cancel = cancel = threading.Event()
        self.stack.set_visible_child_name("downloading")
        self.set_can_close(True)
        self._set_progress(0.0)

        def work() -> None:
            error = None
            try:
                resources.install(lambda fraction: GLib.idle_add(self._set_progress, fraction), cancel)
            except resources.Cancelled:
                pass
            except Exception:
                logging.exception("Could not install the resources")
                error = _("The download failed. Check that you are connected to the internet, not to Cozmo.")
            GLib.idle_add(self._finish, error)
        threading.Thread(target=work, daemon=True, name="download").start()

    def _set_progress(self, fraction: float | None) -> bool:
        if fraction is None:
            self.progress_bar.set_text(_("Unpacking…"))
            if not self._pulse_id:
                self._pulse_id = GLib.timeout_add(100, lambda: self.progress_bar.pulse() or True)
        else:
            self.progress_bar.set_text(None)
            self.progress_bar.set_fraction(fraction)
        return GLib.SOURCE_REMOVE

    def _finish(self, error: str | None) -> bool:
        if self._pulse_id:
            GLib.source_remove(self._pulse_id)
            self._pulse_id = 0
        self._show_state(error)
        if resources.available():
            self.emit("installed")
        return GLib.SOURCE_REMOVE

    @Gtk.Template.Callback()
    def on_cancel_clicked(self, _button) -> None:
        self._cancel.set()

    @Gtk.Template.Callback()
    def on_close_clicked(self, _button) -> None:
        self.close()
