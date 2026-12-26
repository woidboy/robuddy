# SPDX-License-Identifier: GPL-3.0-or-later
from gettext import gettext as _

from gi.repository import Adw, Gtk

from .blocks import pretty_name


@Gtk.Template(resource_path="/app/robuddy/animation_dialog.ui")
class RobuddyAnimationDialog(Adw.Dialog):
    """Lists all of Cozmo's animations. Each can be tried before it is chosen."""

    __gtype_name__ = "RobuddyAnimationDialog"

    search_entry: Gtk.SearchEntry = Gtk.Template.Child()
    stack: Gtk.Stack = Gtk.Template.Child()
    list_view: Gtk.ListView = Gtk.Template.Child()

    def __init__(self, robot, done) -> None:
        super().__init__()
        self._robot, self._done, self._choice = robot, done, None
        self._filter = Gtk.CustomFilter.new(self._matches)
        self._model = Gtk.FilterListModel(model=Gtk.StringList.new(robot.animation_names), filter=self._filter)
        self._model.connect("items-changed", lambda *_: self.stack.set_visible_child_name(
            "results" if self._model.get_n_items() else "empty"))
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_setup)
        factory.connect("bind", lambda _f, item: item.get_child().get_first_child().set_label(
            pretty_name(item.get_item().get_string())))
        self.list_view.set_factory(factory)
        self.list_view.set_model(Gtk.NoSelection(model=self._model))
        self.connect("closed", lambda _d: self._done(self._choice))

    def _on_setup(self, _factory, item) -> None:
        box = Gtk.Box(spacing=6)
        box.append(Gtk.Label(xalign=0, ellipsize=3, hexpand=True))
        button = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text=_("Try It"),
                            css_classes=["flat", "circular"])
        button.connect("clicked", lambda _b: self._robot.play_animation(
            item.get_item().get_string(), lambda _error: None))
        box.append(button)
        item.set_child(box)

    def _matches(self, item) -> bool:
        name = pretty_name(item.get_string()).lower()
        return all(word in name for word in self.search_entry.get_text().lower().split())

    @Gtk.Template.Callback()
    def on_search_changed(self, _entry) -> None:
        self._filter.changed(Gtk.FilterChange.DIFFERENT)

    @Gtk.Template.Callback()
    def on_activated(self, _list, position: int) -> None:
        self._choice = self._model.get_item(position).get_string()
        self.close()
