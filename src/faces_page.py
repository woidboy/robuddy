# SPDX-License-Identifier: GPL-3.0-or-later
from gi.repository import Adw, Gtk

from .blocks import get_faces
from .graphics import face_image, face_texture, text_image


@Gtk.Template(resource_path="/app/robuddy/faces_page.ui")
class RobuddyFacesPage(Adw.Bin):
    __gtype_name__ = "RobuddyFacesPage"

    text_row: Adw.EntryRow = Gtk.Template.Child()
    flow_box: Gtk.FlowBox = Gtk.Template.Child()

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._images = []
        for name, kind in get_faces():
            image = face_image(kind)
            self._images.append(image if kind != "auto" else None)
            picture = Gtk.Picture(paintable=face_texture(image), can_shrink=True, width_request=112,
                                  height_request=56, overflow=Gtk.Overflow.HIDDEN, css_classes=["face"])
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.append(picture)
            box.append(Gtk.Label(label=name, css_classes=["caption-heading"]))
            child = Gtk.FlowBoxChild(child=box, css_classes=["face-choice"])
            child.update_property([Gtk.AccessibleProperty.LABEL], [name])
            self.flow_box.append(child)
        self.reset()

    def setup(self, robot, toast) -> None:
        self.robot, self.toast = robot, toast
        robot.connect("face-reset", lambda _r: self.reset())

    def focus_faces(self) -> None:
        (self.flow_box.get_selected_children() or [self.flow_box.get_child_at_index(0)])[0].grab_focus()

    def reset(self) -> None:
        self.flow_box.select_child(self.flow_box.get_child_at_index(0))

    @Gtk.Template.Callback()
    def on_face_activated(self, _box, child) -> None:
        self.robot.show_face(self._images[child.get_index()])

    @Gtk.Template.Callback()
    def on_text_applied(self, row) -> None:
        text = row.get_text().strip()
        if text:
            self.flow_box.unselect_all()
            self.robot.show_face(text_image(text))
        else:
            self.reset()
            self.robot.show_face(None)
