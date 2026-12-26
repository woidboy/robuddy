# SPDX-License-Identifier: GPL-3.0-or-later
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib, Gtk

from . import resources


def pretty_name(name: str) -> str:
    """Turn anim_launch_wakeup_01 into "Launch wakeup 01"."""
    name = name.removeprefix("anim_").replace("_", " ").strip()
    return name[:1].upper() + name[1:]


@Gtk.Template(resource_path="/app/robuddy/play_page.ui")
class RobuddyPlayPage(Adw.Bin):
    __gtype_name__ = "RobuddyPlayPage"

    volume: Gtk.Adjustment = Gtk.Template.Child()
    stack: Gtk.Stack = Gtk.Template.Child()
    results_stack: Gtk.Stack = Gtk.Template.Child()
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()
    list_view: Gtk.ListView = Gtk.Template.Child()

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._loading = False
        self._names = Gtk.StringList()
        self._filter = Gtk.CustomFilter.new(self._matches)
        self._model = Gtk.FilterListModel(model=self._names, filter=self._filter)
        self._model.connect("items-changed", self._on_results_changed)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _f, item: item.set_child(Gtk.Label(xalign=0, ellipsize=3)))
        factory.connect("bind", lambda _f, item: item.get_child().set_label(
            pretty_name(item.get_item().get_string())))
        self.list_view.set_factory(factory)
        self.list_view.set_model(Gtk.NoSelection(model=self._model))

    def setup(self, robot, settings, toast) -> None:
        self.robot, self.toast = robot, toast
        settings.bind("volume", self.volume, "value", Gio.SettingsBindFlags.DEFAULT)
        self.volume.connect("value-changed", lambda *_: self.send_volume())

    def send_volume(self) -> None:
        self.robot.set_volume(self.volume.get_value() / 100)

    def refresh(self) -> None:
        """Load the animations when the page is first shown, as that takes a few seconds."""
        if self._loading:
            return
        if not resources.available():
            self.stack.set_visible_child_name("missing")
        elif self.robot.animations_loaded:
            self.stack.set_visible_child_name("list")
        elif self.robot.connected:
            self._loading = True
            self.stack.set_visible_child_name("loading")
            self.robot.load_animations(self._on_loaded)

    def reset(self) -> None:
        self._loading = False
        self._names.splice(0, self._names.get_n_items(), [])

    def _on_loaded(self, error) -> None:
        self._loading = False
        if error:
            self.stack.set_visible_child_name("missing")
            self.toast(_("Could not load the animations"))
            return
        self._names.splice(0, self._names.get_n_items(), self.robot.animation_names)
        self.stack.set_visible_child_name("list")

    def _matches(self, item) -> bool:
        name = pretty_name(item.get_string()).lower()
        return all(word in name for word in self.search_entry.get_text().lower().split())

    def _on_results_changed(self, *_args) -> None:
        self.results_stack.set_visible_child_name("results" if self._model.get_n_items() else "empty")

    @Gtk.Template.Callback()
    def on_search_changed(self, _entry) -> None:
        self._filter.changed(Gtk.FilterChange.DIFFERENT)

    @Gtk.Template.Callback()
    def on_animation_activated(self, _list, position: int) -> None:
        name = self._model.get_item(position).get_string()
        self.robot.play_animation(
            name, lambda error: error and self.toast(_("Could not play this animation")))

    @Gtk.Template.Callback()
    def on_sound_activated(self, _row) -> None:
        audio = Gtk.FileFilter(name=_("Sound Files"))
        for suffix in ("wav", "flac", "ogg", "oga", "opus", "mp3", "aiff"):
            audio.add_suffix(suffix)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(audio)
        dialog = Gtk.FileDialog(title=_("Play a Sound File"), filters=filters)

        def opened(dialog, result) -> None:
            try:
                file = dialog.open_finish(result)
            except GLib.Error:
                return      # Dismissed.
            if self.robot.connected and file.get_path():
                self.robot.play_sound(
                    file.get_path(), lambda error: error and self.toast(_("Could not play this file")))
        dialog.open(self.get_root(), None, opened)
