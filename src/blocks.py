# SPDX-License-Identifier: GPL-3.0-or-later
"""The blocks of the Code page, in Blockly's JSON format, and the lists that their menus use."""

from gettext import gettext as _

COLORS = {
    "off": None, "white": (255, 255, 255), "red": (255, 0, 0), "orange": (255, 90, 0),
    "yellow": (255, 200, 0), "green": (0, 255, 0), "cyan": (0, 255, 255), "blue": (0, 0, 255),
    "purple": (150, 0, 255), "pink": (255, 0, 120),
}

# From the GNOME palette and accent colors.
RED, BLUE, PURPLE, ORANGE, BROWN, GREEN, GRAY, TEAL, PINK = (
    "#c01c28", "#1c71d8", "#813d9c", "#c64600", "#865e3c", "#26a269", "#5e5c64", "#2190a4", "#d56199")


def pretty_name(name: str) -> str:
    """Turn the name of an animation, such as anim_launch_wakeup_01, into "Launch wakeup 01"."""
    name = name.removeprefix("anim_").replace("_", " ").strip()
    return name[:1].upper() + name[1:]


def get_color_names() -> list[tuple[str, str]]:
    return [
        (_("Off"), "off"), (_("White"), "white"), (_("Red"), "red"), (_("Orange"), "orange"),
        (_("Yellow"), "yellow"), (_("Green"), "green"), (_("Cyan"), "cyan"), (_("Blue"), "blue"),
        (_("Purple"), "purple"), (_("Pink"), "pink"),
    ]


def get_faces() -> list[tuple[str, str]]:
    """Names of the faces, with PyCozmo's class for each. The first is the automatic face."""
    return [
        (_("Automatic"), "auto"),
        (_("Happy"), "Happiness"),
        (_("Excited"), "Excitement"),
        (_("Amazed"), "Amazement"),
        (_("Surprised"), "Surprise"),
        (_("Pleading"), "Pleading"),
        (_("Confused"), "Confusion"),
        (_("Skeptical"), "Skepticism"),
        (_("Suspicious"), "Suspicion"),
        (_("Embarrassed"), "Embarrassment"),
        (_("Guilty"), "Guilt"),
        (_("Vulnerable"), "Vulnerability"),
        (_("Sad"), "Sadness"),
        (_("Disappointed"), "Disappointment"),
        (_("Rejected"), "Rejection"),
        (_("Desperate"), "Despair"),
        (_("Afraid"), "Fear"),
        (_("Horrified"), "Horror"),
        (_("Disgusted"), "Disgust"),
        (_("Annoyed"), "Annoyance"),
        (_("Angry"), "Anger"),
        (_("Furious"), "Fury"),
        (_("Bored"), "Boredom"),
        (_("Tired"), "Tiredness"),
        (_("Asleep"), "Asleep"),
    ]


def get_animations() -> list[tuple[str, str]]:
    """A few of Cozmo's animations. The first groups are moods, the rest are animals."""
    return [
        (_("say hello"), "anim_greeting_happy_01"),
        (_("dance"), "anim_dancing_mambo_01"),
        (_("celebrate"), "anim_majorwin"),
        (_("be disappointed"), "anim_majorfail"),
        (_("hiccup"), "anim_hiccup_01"),
        (_("be bored"), "anim_bored_01"),
        (_("be dizzy"), "anim_dizzy_reaction_medium_01"),
        (_("be scared"), "anim_codelab_frightenedcozmo_01"),
        (_("wake up"), "anim_launch_wakeup_01"),
        (_("act like a duck"), "anim_codelab_duck_01"),
        (_("act like a chicken"), "anim_codelab_chicken_01"),
        (_("act like a rooster"), "anim_codelab_rooster_01"),
        (_("act like a cow"), "anim_codelab_cow_01"),
        (_("act like a sheep"), "anim_codelab_sheep_01"),
        (_("act like a frog"), "anim_codelab_frog_01"),
        (_("act like a lion"), "anim_codelab_lion_01"),
        (_("act like a tiger"), "anim_codelab_tiger_01"),
        (_("act like an elephant"), "anim_codelab_elephant_01"),
        (_("act like a snake"), "anim_codelab_rattle_snake_01"),
    ]


def get_notes() -> list[tuple[str, str, float]]:
    # Translators: Names of the notes of a scale.
    names = [_("C"), _("D"), _("E"), _("F"), _("G"), _("A"), _("B"), _("high C")]
    values = ["c5", "d5", "e5", "f5", "g5", "a5", "b5", "c6"]
    steps = [3, 5, 7, 8, 10, 12, 14, 15]
    return [(name, value, 440 * 2 ** (step / 12)) for name, value, step in zip(names, values, steps)]


def get_block_definitions() -> list[dict]:
    def menu(name, options):
        return {"type": "field_dropdown", "name": name, "options": [list(option[:2]) for option in options]}

    def value(name, check):
        return {"type": "input_value", "name": name, "check": check}

    def statement(kind, color, message, *args, tooltip="", **extra):
        return {"type": "robuddy_" + kind, "message0": message, "args0": list(args), "colour": color,
                "previousStatement": None, "nextStatement": None, "inputsInline": True, "tooltip": tooltip, **extra}

    def hat(kind, message, *args, tooltip=""):
        return {"type": "robuddy_" + kind, "message0": message, "args0": list(args), "colour": RED,
                "nextStatement": None, "tooltip": tooltip}

    seen = [(_("a face"), "face"), (_("something red"), "red"), (_("something yellow"), "yellow"),
            (_("something green"), "green"), (_("something blue"), "blue")]
    cube_kinds = [(_("a cube"), "cube"), (_("cube 1"), "cube1"), (_("cube 2"), "cube2"), (_("cube 3"), "cube3")]
    seen += cube_kinds
    movement = [(_("something that moves"), "movement")]
    cubes = [(_("any cube"), "any"), (_("cube 1"), "1"), (_("cube 2"), "2"), (_("cube 3"), "3")]
    all_cubes = [(_("all cubes"), "any")] + cubes[1:]
    return [
        # Translators: %1, %2 and so on are the menus and holes of a block.
        hat("start", _("when program starts"), tooltip=_("Runs the blocks below when you press Run")),
        hat("when_tapped", _("when %1 is tapped"), menu("CUBE", cubes),
            tooltip=_("Runs the blocks below each time you tap the cube")),

        hat("when_seen", _("when Cozmo sees %1"), menu("WHAT", seen + movement),
            tooltip=_("Runs the blocks below each time this comes into the camera picture")),

        statement("drive", BLUE, _("drive %1 %2 cm"),
                  menu("DIR", [(_("forward"), "forward"), (_("backward"), "backward")]), value("CM", "Number")),
        statement("turn", BLUE, _("turn %1 %2 degrees"),
                  menu("DIR", [(_("left"), "left"), (_("right"), "right")]), value("DEG", "Number")),
        statement("speed", BLUE, _("set speed to %1"), menu("SPEED", [
            (_("slow"), "slow"), (_("normal"), "normal"), (_("fast"), "fast")])),
        statement("lift", BLUE, _("move lift %1"), menu("POS", [
            (_("up"), "up"), (_("to the middle"), "middle"), (_("down"), "down")])),
        statement("head", BLUE, _("look %1"), menu("POS", [
            (_("up"), "up"), (_("ahead"), "ahead"), (_("down"), "down")])),

        statement("pick_up", BLUE, _("pick up %1"), menu("WHAT", cube_kinds),
                  tooltip=_("Looks for the cube, drives to it and lifts it")),
        statement("put_down", BLUE, _("put the cube down")),

        statement("face", PURPLE, _("show face %1"), menu("FACE", get_faces())),
        statement("text", PURPLE, _("write %1"), value("TEXT", None)),
        statement("backpack", PURPLE, _("make backpack %1 %2"), menu("COLOR", get_color_names()), menu("EFFECT", [
            (_("steady"), "solid"), (_("blinking"), "blink"), (_("pulsing"), "pulse")])),
        statement("cube_light", PURPLE, _("make %1 %2"), menu("CUBE", all_cubes), menu("COLOR", get_color_names())),

        statement("act", ORANGE, _("animation: %1"), menu("ANIM", get_animations())),
        statement("animation", ORANGE, _("other animation: %1"),
                  {"type": "field_animation", "name": "ANIM", "value": "anim_launch_wakeup_01"},
                  tooltip=_("Tap the name to choose from all of Cozmo’s animations")),
        statement("note", PINK, _("play note %1 %2"), menu("NOTE", get_notes()), menu("LENGTH", [
            (_("short"), "0.25"), (_("medium"), "0.5"), (_("long"), "1")])),

        statement("wait", BROWN, _("wait %1 seconds"), value("SECONDS", "Number")),
        statement("wait_until", BROWN, _("wait until %1"), value("COND", "Boolean")),
        {"type": "robuddy_forever", "message0": _("repeat forever"), "message1": "%1",
         "args1": [{"type": "input_statement", "name": "DO"}], "colour": BROWN, "previousStatement": None},

        statement("look_at", TEAL, _("turn towards %1"), menu("WHAT", seen),
                  tooltip=_("Turns until this is in the middle of the camera picture")),
        {"type": "robuddy_sees", "message0": _("Cozmo sees %1"), "output": "Boolean", "colour": TEAL,
         "args0": [menu("WHAT", seen + movement)]},

        {"type": "robuddy_sense", "message0": _("Cozmo is %1"), "output": "Boolean", "colour": GREEN,
         "args0": [menu("WHAT", [(_("at an edge"), "edge"), (_("in the air"), "picked_up"),
                                 (_("on the charger"), "charger"), (_("carrying a cube"), "carrying")])]},
    ]


def get_messages() -> dict[str, str]:
    """Simpler words for some of Blockly's own blocks."""
    return {
        # Translators: Keep %1 and %2.
        "MATH_RANDOM_INT_TITLE": _("random number %1 to %2"),
    }


def get_toolbox() -> dict:
    def block(kind, **shadows):
        result = {"kind": "block", "type": kind}
        if shadows:
            result["inputs"] = {name: {"shadow": shadow} for name, shadow in shadows.items()}
        return result

    def number(n):
        return {"type": "math_number", "fields": {"NUM": n}}

    def category(name, color, *contents, **extra):
        return {"kind": "category", "name": name, "colour": color, "contents": list(contents), **extra}

    text = {"type": "text", "fields": {"TEXT": _("Hello!")}}
    return {"kind": "categoryToolbox", "contents": [
        category(_("Start"), RED, block("robuddy_start"), block("robuddy_when_tapped"),
                 block("robuddy_when_seen")),
        category(_("Move"), BLUE, block("robuddy_drive", CM=number(10)), block("robuddy_turn", DEG=number(90)),
                 block("robuddy_speed"), block("robuddy_lift"), block("robuddy_head"),
                 block("robuddy_pick_up"), block("robuddy_put_down")),
        category(_("Show"), PURPLE, block("robuddy_face"), block("robuddy_text", TEXT=text),
                 block("robuddy_backpack"), block("robuddy_cube_light")),
        category(_("Animations"), ORANGE, block("robuddy_act"), block("robuddy_animation")),
        category(_("Music"), PINK, *(
            {"kind": "block", "type": "robuddy_note", "fields": {"NOTE": note}} for note in ("c5", "e5", "g5"))),
        category(_("Camera"), TEAL, block("robuddy_when_seen"), block("robuddy_sees"), block("robuddy_look_at")),
        category(_("Control"), BROWN, block("robuddy_wait", SECONDS=number(1)),
                 block("controls_repeat_ext", TIMES=number(3)), block("robuddy_forever"), block("controls_if"),
                 block("controls_ifelse"), block("robuddy_wait_until")),
        category(_("Values"), GREEN, block("robuddy_sense"),
                 block("logic_compare", A=number(1), B=number(1)), block("logic_operation"), block("logic_negate"),
                 block("math_number"), block("math_arithmetic", A=number(1), B=number(1)),
                 block("math_random_int", FROM=number(1), TO=number(6)), block("text")),
        {"kind": "category", "name": _("Variables"), "colour": GRAY, "custom": "VARIABLE"},
    ]}
