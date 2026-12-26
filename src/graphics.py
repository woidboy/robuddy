# SPDX-License-Identifier: GPL-3.0-or-later
"""Conversion between Pillow images and GDK textures, and drawing for Cozmo's face display."""

import cairo
import gi

gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Pango, PangoCairo
from PIL import Image, ImageDraw
from pycozmo import expressions, procedural_face

FACE_SIZE = (128, 64)
FACE_COLOR = (111, 224, 255)


def texture_from_image(image: Image.Image) -> Gdk.Texture:
    image = image.convert("RGB")
    return Gdk.MemoryTexture.new(
        image.width, image.height, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(image.tobytes()), image.width * 3)


def marked_texture(image: Image.Image, boxes) -> Gdk.Texture:
    """Mark what was found in a camera picture, and make it small enough for a preview."""
    image = image.convert("RGB")
    draw = ImageDraw.Draw(image)
    for box in boxes:
        draw.rounded_rectangle(box, 8, outline=(248, 228, 92), width=5)
    return texture_from_image(image.resize((160, 120), Image.Resampling.BILINEAR))


def face_image(kind: str) -> Image.Image:
    """Draw one of PyCozmo's expressions by its class name, or a neutral face for "auto"."""
    face = procedural_face.ProceduralFace() if kind == "auto" else getattr(expressions, kind)()
    return face.render()


def face_texture(image: Image.Image) -> Gdk.Texture:
    """Color a black and white face image like the robot's display."""
    colored = Image.new("RGB", image.size, "black")
    colored.paste(FACE_COLOR, mask=image.convert("L"))
    return texture_from_image(colored)


def text_image(text: str) -> Image.Image:
    """Draw text for the face display, as large as it fits. Pango picks fonts for any script."""
    width, height = FACE_SIZE
    surface = cairo.ImageSurface(cairo.Format.RGB24, width, height)
    context = cairo.Context(surface)
    layout = PangoCairo.create_layout(context)
    layout.set_text(text, -1)
    layout.set_alignment(Pango.Alignment.CENTER)
    layout.set_width((width - 4) * Pango.SCALE)
    for size in range(44, 9, -2):
        font = Pango.FontDescription.from_string("Sans Bold")
        font.set_absolute_size(size * Pango.SCALE)
        layout.set_font_description(font)
        # Prefer smaller text to words that break in the middle.
        layout.set_wrap(Pango.WrapMode.WORD if size > 16 else Pango.WrapMode.WORD_CHAR)
        text_width, text_height = layout.get_pixel_size()
        if text_width <= width - 4 and text_height <= height:
            break
    else:
        layout.set_height(height * Pango.SCALE)
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        _w, text_height = layout.get_pixel_size()
    context.set_source_rgb(1, 1, 1)
    context.move_to(2, (height - text_height) / 2)
    PangoCairo.show_layout(context, layout)
    surface.flush()
    image = Image.frombuffer("RGBX", FACE_SIZE, bytes(surface.get_data()), "raw", "BGRX", surface.get_stride(), 1)
    return image.convert("L").point(lambda v: 255 if v > 110 else 0).convert("1")
