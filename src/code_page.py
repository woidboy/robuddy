# SPDX-License-Identifier: GPL-3.0-or-later
import json
import logging
import mimetypes
from gettext import gettext as _
from pathlib import Path

import gi
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import programs, resources
from .blocks import get_block_definitions, get_messages, get_toolbox
from .animation_dialog import RobuddyAnimationDialog
from .examples import get_examples
from .graphics import marked_texture
from .program import Runner, get_wanted_sights, uses_animations

log = logging.getLogger(__name__)

EDITOR_URI = "robuddy://editor/editor.html"


@Gtk.Template(resource_path="/app/robuddy/code_page.ui")
class RobuddyCodePage(Adw.Bin):
    __gtype_name__ = "RobuddyCodePage"

    program_button: Gtk.MenuButton = Gtk.Template.Child()
    program_label: Gtk.Label = Gtk.Template.Child()
    undo_button: Gtk.Button = Gtk.Template.Child()
    redo_button: Gtk.Button = Gtk.Template.Child()
    run_button: Gtk.Button = Gtk.Template.Child()
    run_content: Adw.ButtonContent = Gtk.Template.Child()
    stack: Gtk.Stack = Gtk.Template.Child()
    editor_bin: Adw.Bin = Gtk.Template.Child()
    camera_picture: Gtk.Picture = Gtk.Template.Child()

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._view = None
        self._ready = False
        self._starting = False
        self._name = ""

    def setup(self, robot, settings, toast) -> None:
        self.robot, self.settings, self.toast = robot, settings, toast
        self.runner = Runner(robot, self._on_step, self._on_finished, self._on_picture)

        group = Gio.SimpleActionGroup()
        for name, callback, kind in (
                ("run", lambda *_: self.toggle(), None),
                ("undo", lambda *_: self._call("undo", False), None),
                ("redo", lambda *_: self._call("undo", True), None),
                ("new", lambda *_: self._new(), None),
                ("rename", lambda *_: self._rename(), None),
                ("delete", lambda *_: self._delete(), None),
                ("example", lambda _a, index: self._open_example(index.get_int32()), "i")):
            action = Gio.SimpleAction.new(name, kind and GLib.VariantType.new(kind))
            action.connect("activate", callback)
            group.add_action(action)
        self._open_action = Gio.SimpleAction.new_stateful(
            "open", GLib.VariantType.new("s"), GLib.Variant("s", ""))
        self._open_action.connect("activate", lambda _a, name: self._open(name.get_string()))
        group.add_action(self._open_action)
        self.insert_action_group("code", group)

        shortcuts = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        for trigger, action in (("<Control>Return", "run"), ("<Control>z", "undo"), ("<Control><Shift>z", "redo")):
            shortcuts.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(trigger), Gtk.NamedAction.new(f"code.{action}")))
        self.add_controller(shortcuts)

    @Gtk.Template.Callback()
    def on_undo_clicked(self, _button) -> None:
        self._call("undo", False)

    @Gtk.Template.Callback()
    def on_redo_clicked(self, _button) -> None:
        self._call("undo", True)

    @Gtk.Template.Callback()
    def on_run_clicked(self, _button) -> None:
        self.toggle()

    # Editor

    def open(self) -> None:
        """Create the editor when the page is first shown, as a web view takes time and memory."""
        if self._view or self.stack.get_visible_child_name() == "unavailable":
            return
        try:
            gi.require_version("WebKit", "6.0")
            from gi.repository import WebKit
        except (ImportError, ValueError):
            self.stack.set_visible_child_name("unavailable")
            self.run_button.set_sensitive(False)
            self.program_button.set_sensitive(False)
            return

        bundle = Path(__file__).parent.parent / "blockly.gresource"
        Gio.Resource.load(str(bundle))._register()
        context = WebKit.WebContext()
        context.register_uri_scheme("robuddy", self._on_request)
        content = WebKit.UserContentManager()
        content.register_script_message_handler("robuddy")
        content.connect("script-message-received::robuddy", self._on_message)
        self._view = view = WebKit.WebView(
            web_context=context, user_content_manager=content,
            network_session=WebKit.NetworkSession.new_ephemeral())
        view.get_settings().set_enable_write_console_messages_to_stdout(log.isEnabledFor(logging.DEBUG))
        view.connect("context-menu", lambda *_: True)       # Blockly has its own.
        view.connect("decide-policy", self._on_decide_policy, WebKit)
        view.connect("web-process-terminated", self._on_crashed)
        style = Adw.StyleManager.get_default()
        self._update_background()
        style.connect("notify::dark", self._on_dark_changed)
        self.editor_bin.set_child(view)
        view.load_uri(EDITOR_URI)

    @staticmethod
    def _on_request(request) -> None:
        """Serve the editor's files from the resources of the app. There is no other source."""
        path = request.get_path()
        if path == "/blockly/msg/current.js":
            # Translators: The code of your language, if Blockly has it. It must be a file in
            # third_party/blockly/msg. Otherwise keep "en".
            path = "/blockly/msg/{}.js".format(_("en"))
        try:
            data = Gio.resources_lookup_data("/app/robuddy/editor" + path, Gio.ResourceLookupFlags.NONE)
        except GLib.Error as error:
            request.finish_error(error)
            return
        kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
        request.finish(Gio.MemoryInputStream.new_from_bytes(data), data.get_size(), kind)

    @staticmethod
    def _on_decide_policy(_view, decision, kind, WebKit) -> bool:
        if kind == WebKit.PolicyDecisionType.RESPONSE:
            return False
        uri = decision.get_navigation_action().get_request().get_uri()
        if uri == EDITOR_URI:
            return False
        decision.ignore()
        return True

    def _on_crashed(self, *_args) -> None:
        self.stop()
        self._ready = False
        self._view.load_uri(EDITOR_URI)

    def _update_background(self) -> None:
        color = Gdk.RGBA()
        color.parse("#1d1d20" if Adw.StyleManager.get_default().get_dark() else "#ffffff")
        self._view.set_background_color(color)

    def _on_dark_changed(self, style, _pspec) -> None:
        self._update_background()
        self._call("setDark", style.get_dark())

    def _call(self, function: str, *args, done=None) -> None:
        """Call a function of the editor. done(result) gets what it returns, as a string."""
        if not self._ready:
            return

        def finished(view, result) -> None:
            try:
                value = view.evaluate_javascript_finish(result)
            except GLib.Error as error:
                log.warning("Editor: %s", error.message)
                return
            if done:
                done(value.to_string())
        # JSON is valid JavaScript.
        script = f"editor.{function}({', '.join(json.dumps(arg) for arg in args)})"
        self._view.evaluate_javascript(script, -1, None, None, None, finished)

    def _on_message(self, _content, value) -> None:
        message = json.loads(value.to_string())
        kind = message["type"]
        if kind == "ready":
            self._ready = True
            self._call("init", {"blocks": get_block_definitions(), "toolbox": get_toolbox(),
                                "messages": get_messages(),
                                "dark": Adw.StyleManager.get_default().get_dark()})
        elif kind == "initialized":
            self.stack.set_visible_child_name("editor")
            self._open_last()
        elif kind == "changed":
            self._save(message["state"])
        elif kind == "history":
            self.undo_button.set_sensitive(message["undo"])
            self.redo_button.set_sensitive(message["redo"])
        elif kind == "unreadable":
            self.toast(_("This program cannot be read"))
        elif kind == "dialog":
            self._show_dialog(message)

    def _show_dialog(self, message: dict) -> None:
        def answer(value) -> None:
            self._call("answer", message["id"], value)
        if message["kind"] == "prompt":
            self._ask_name(message["message"], "", _("_OK"), message["value"], answer, lambda: answer(None))
            return
        if message["kind"] == "animation":
            self._choose_animation(answer)
            return
        dialog = Adw.AlertDialog(body=message["message"])
        if message["kind"] == "confirm":
            dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("ok", _("_OK"))
        dialog.set_default_response("ok")
        dialog.connect("response", lambda _d, response: answer(True if response == "ok" else None))
        dialog.present(self)

    def _choose_animation(self, done) -> None:
        def show(_error=None) -> None:
            if self.robot.animations_loaded:
                RobuddyAnimationDialog(self.robot, done).present(self)
            else:
                done(None)
        if self.robot.animations_loaded:
            show()
        elif resources.available() and self.robot.connected:
            self.robot.load_animations(show)
        else:
            done(None)
            self.activate_action("win.resources", None)

    # Programs

    def _update_menu(self) -> None:
        saved = Gio.Menu()
        for name in programs.list_names():
            # An underscore in a menu label marks a shortcut key.
            item = Gio.MenuItem.new(name.replace("_", "__"), None)
            item.set_action_and_target_value("code.open", GLib.Variant("s", name))
            saved.append_item(item)
        examples = Gio.Menu()
        for i, (name, _state) in enumerate(get_examples()):
            examples.append(name, f"code.example({i})")
        manage = Gio.Menu()
        manage.append(_("_New Program…"), "code.new")
        manage.append_submenu(_("_Examples"), examples)
        change = Gio.Menu()
        change.append(_("_Rename…"), "code.rename")
        change.append(_("_Delete…"), "code.delete")
        menu = Gio.Menu()
        menu.append_section(None, saved)
        menu.append_section(None, manage)
        menu.append_section(None, change)
        self.program_button.set_menu_model(menu)

    def _show(self, name: str, state: dict) -> None:
        self.stop()
        self._name = name
        self.settings.set_string("program", name)
        self.program_label.set_label(name)
        self._open_action.set_state(GLib.Variant("s", name))
        self._update_menu()
        self._call("load", state)

    def _save(self, state: dict) -> None:
        try:
            programs.save(self._name, state)
        except OSError:
            log.exception("Could not save the program")
            self.toast(_("Could not save the program"))

    def _then(self, action) -> None:
        """Save the open program, then do something else with the editor."""
        def saved(state: str) -> None:
            self._save(json.loads(state))
            action()
        self._call("save", done=saved)

    def _open_last(self) -> None:
        names = programs.list_names()
        last = self.settings.get_string("program")
        if last in names:
            self._show(last, programs.load(last))
        elif names:
            self._show(names[0], programs.load(names[0]))
        else:
            # Begin with something that already does something.
            self._add(*get_examples()[0])

    def _add(self, name: str, state: dict) -> None:
        name = programs.unique_name(name)
        self._save_as(name, state)
        self._show(name, state)

    def _save_as(self, name: str, state: dict) -> None:
        self._name = name
        self._save(state)

    def _open(self, name: str) -> None:
        if name != self._name:
            self._then(lambda: self._show(name, programs.load(name)))

    def _open_example(self, index: int) -> None:
        self._then(lambda: self._add(*get_examples()[index]))

    def _new(self) -> None:
        start = {"blocks": {"languageVersion": 0, "blocks": [{"type": "robuddy_start", "x": 24, "y": 24}]}}
        self._ask_name(_("New Program"), "", _("_Create"), programs.unique_name(_("My Program")),
                       lambda name: self._then(lambda: self._add(programs.clean_name(name), start)))

    def _rename(self) -> None:
        def rename(name: str) -> None:
            name = programs.clean_name(name)
            if name == self._name:
                return

            def apply() -> None:
                new = name if name.casefold() == self._name.casefold() else programs.unique_name(name)
                programs.rename(self._name, new)
                self._name = new
                self.settings.set_string("program", new)
                self.program_label.set_label(new)
                self._open_action.set_state(GLib.Variant("s", new))
                self._update_menu()
            self._then(apply)
        self._ask_name(_("Rename Program"), "", _("_Rename"), self._name, rename)

    def _delete(self) -> None:
        # Translators: {} is the name of a program.
        dialog = Adw.AlertDialog(heading=_("Delete Program?"),
                                 body=_("“{}” will be lost").format(self._name))
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("delete", _("_Delete"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def respond(_dialog, response: str) -> None:
            if response == "delete":
                self.stop()
                programs.delete(self._name)
                self._open_last()
        dialog.connect("response", respond)
        dialog.present(self)

    def _ask_name(self, heading: str, body: str, accept: str, value: str, done, cancelled=lambda: None) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        entry = Gtk.Entry(text=value, activates_default=True, max_length=60)
        entry.update_property([Gtk.AccessibleProperty.LABEL], [_("Name")])
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", _("_Cancel"))
        dialog.add_response("ok", accept)
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("ok")
        dialog.set_focus(entry)

        def update(*_args) -> None:
            dialog.set_response_enabled("ok", bool(programs.clean_name(entry.get_text())))
        entry.connect("changed", update)
        update()
        dialog.connect("response", lambda _d, response: done(entry.get_text()) if response == "ok" else cancelled())
        dialog.present(self)

    # Running

    def toggle(self) -> None:
        if self.runner.running or self._starting:
            self.stop()
            self.robot.stop_everything()
        elif self.robot.connected:
            self._starting = True
            self._update_run_button()
            self._call("closeMenus")
            self._call("save", done=self._prepare)

    def _prepare(self, text: str) -> None:
        if not self._starting:
            return
        state = json.loads(text)
        self._save(state)
        if uses_animations(state) and not self.robot.animations_loaded:
            if resources.available():
                self.robot.load_animations(lambda _error: self._run(state))
                return
            self.toast(_("Get the animations from the main menu first"))
        self._run(state)

    def _run(self, state: dict) -> None:
        if not self._starting:
            return
        self._starting = False
        self.camera_picture.set_paintable(None)
        self.runner.start(state)
        self.camera_picture.set_visible(self.runner.running and bool(get_wanted_sights(state)))
        self._update_run_button()

    def stop(self) -> None:
        self._starting = False
        self.runner.stop()
        self.camera_picture.set_visible(False)
        self._update_run_button()

    def _on_step(self, block_id: str | None) -> None:
        self._call("highlight", block_id)

    def _on_picture(self, image, detections) -> None:
        self.camera_picture.set_paintable(marked_texture(image, [d.box for d in detections.values()]))

    def _on_finished(self, error) -> None:
        self.camera_picture.set_visible(False)
        if error:
            self.toast(str(error))
        self._update_run_button()

    def _update_run_button(self) -> None:
        running = self.runner.running or self._starting
        self.run_content.set_label(_("Stop") if running else _("Run"))
        self.run_content.set_icon_name(
            "media-playback-stop-symbolic" if running else "media-playback-start-symbolic")
        for name, wanted in (("suggested-action", not running), ("destructive-action", running)):
            (self.run_button.add_css_class if wanted else self.run_button.remove_css_class)(name)
