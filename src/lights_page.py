# SPDX-License-Identifier: GPL-3.0-or-later
from gettext import gettext as _

from gi.repository import Adw, Gdk, GObject, Gtk

EFFECTS = ["solid", "blink", "pulse"]


def get_colors() -> list[tuple[str, tuple[int, int, int] | None]]:
    return [
        (_("Off"), None),
        (_("White"), (255, 255, 255)),
        (_("Red"), (255, 0, 0)),
        (_("Orange"), (255, 90, 0)),
        (_("Yellow"), (255, 200, 0)),
        (_("Green"), (0, 255, 0)),
        (_("Cyan"), (0, 255, 255)),
        (_("Blue"), (0, 0, 255)),
        (_("Purple"), (150, 0, 255)),
        (_("Pink"), (255, 0, 120)),
    ]


class Swatch(Gtk.ToggleButton):
    __gtype_name__ = "RobuddySwatch"

    def __init__(self, name: str, rgb) -> None:
        super().__init__(tooltip_text=name, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
                         css_classes=["swatch", "circular"])
        self.rgb = rgb
        self.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self.add_css_class(f"swatch-{'-'.join(map(str, rgb))}" if rgb else "swatch-off")


class LightControls(GObject.Object):
    """Rows with a color and an effect, for the backpack or a cube."""

    __gtype_name__ = "RobuddyLightControls"
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, (object, str))}

    def __init__(self) -> None:
        super().__init__()
        self.rgb = None
        self._resetting = False
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=5,
                           max_children_per_line=10, column_spacing=6, row_spacing=6,
                           margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.swatches = []
        for name, rgb in get_colors():
            swatch = Swatch(name, rgb)
            if self.swatches:
                swatch.set_group(self.swatches[0])
            swatch.connect("toggled", self._on_toggled)
            self.swatches.append(swatch)
            flow.append(Gtk.FlowBoxChild(child=swatch, focusable=False))
        self.color_row = Adw.PreferencesRow(child=flow, activatable=False, title=_("Color"))
        self.effect_row = Adw.ComboRow(
            title=_("Effect"), model=Gtk.StringList.new([_("Steady"), _("Blinking"), _("Pulsing")]))
        self.reset()
        self.effect_row.connect("notify::selected", lambda *_: self._emit())

    def reset(self) -> None:
        self._resetting = True
        self.swatches[0].set_active(True)
        self.effect_row.set_selected(0)
        self._resetting = False

    def _on_toggled(self, swatch) -> None:
        if swatch.get_active():
            self.rgb = swatch.rgb
            self._emit()

    def _emit(self) -> None:
        if not self._resetting:
            self.emit("changed", self.rgb, EFFECTS[self.effect_row.get_selected()])


@Gtk.Template(resource_path="/app/robuddy/lights_page.ui")
class RobuddyLightsPage(Adw.Bin):
    __gtype_name__ = "RobuddyLightsPage"

    backpack_group: Adw.PreferencesGroup = Gtk.Template.Child()
    cubes_group: Adw.PreferencesGroup = Gtk.Template.Child()

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.backpack = LightControls()
        self.backpack_group.add(self.backpack.color_row)
        self.backpack_group.add(self.backpack.effect_row)
        self._rows: dict[int, tuple] = {}
        self._add_styles()

    @staticmethod
    def _add_styles() -> None:
        css = "".join(f".swatch-{r}-{g}-{b} {{ background-color: rgb({r},{g},{b}); }}\n"
                      for r, g, b in (rgb for _name, rgb in get_colors() if rgb))
        provider = Gtk.CssProvider()
        provider.load_from_string(css)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def setup(self, robot, toast) -> None:
        self.robot = robot
        self.backpack.connect("changed", lambda _c, rgb, effect: robot.set_backpack(rgb, effect))
        robot.connect("cubes-changed", lambda *_: self._update_cubes())
        # Translators: {} is the number of a cube.
        robot.connect("cube-tapped", lambda _r, number: toast(_("Cube {} was tapped").format(number)))

    def reset(self) -> None:
        self.backpack.reset()
        for row, *_rest in self._rows.values():
            self.cubes_group.remove(row)
        self._rows.clear()

    def _update_cubes(self) -> None:
        for cube in sorted(self.robot.cubes.values(), key=lambda c: c.number):
            if cube.factory_id not in self._rows:
                self._add_cube(cube)
            row, button, spinner = self._rows[cube.factory_id]
            connected = cube.object_id is not None
            button.set_visible(not connected and not cube.connecting)
            spinner.set_visible(cube.connecting)
            if connected != row.get_enable_expansion():
                row.set_enable_expansion(connected)
                row.set_expanded(connected)
            row.set_subtitle(_("Connected") if connected else "")

    def _add_cube(self, cube) -> None:
        row = Adw.ExpanderRow(title=_("Cube {}").format(cube.number), enable_expansion=False)
        button = Gtk.Button(label=_("Connect"), valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: self.robot.connect_cube(cube))
        spinner = Adw.Spinner(visible=False)
        row.add_suffix(button)
        row.add_suffix(spinner)
        controls = LightControls()
        controls.connect("changed", lambda _c, rgb, effect: self.robot.set_cube(cube, rgb, effect))
        row.controls = controls
        row.add_row(controls.color_row)
        row.add_row(controls.effect_row)
        self.cubes_group.add(row)
        self._rows[cube.factory_id] = (row, button, spinner)
