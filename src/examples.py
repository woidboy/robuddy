# SPDX-License-Identifier: GPL-3.0-or-later
"""Example programs, written as the state that Blockly saves."""

import itertools
from gettext import gettext as _


def _build(*stacks) -> dict:
    ids = itertools.count(1)

    def convert(chain):
        """Turn a list of (type, fields, inputs) into blocks that are linked by "next"."""
        first = previous = None
        for kind, fields, inputs in chain:
            block = {"type": kind, "id": f"example{next(ids)}"}
            if fields:
                block["fields"] = fields
            if inputs:
                block["inputs"] = {
                    name: {"shadow": {"type": "math_number", "id": f"example{next(ids)}", "fields": {"NUM": child}}}
                    if isinstance(child, (int, float)) else {"block": convert(child)}
                    for name, child in inputs.items()}
            if previous:
                previous["next"] = {"block": block}
            first, previous = first or block, block
        return first

    blocks = []
    for i, stack in enumerate(stacks):
        blocks.append({**convert(stack), "x": 24 + 330 * i, "y": 24})
    return {"blocks": {"languageVersion": 0, "blocks": blocks}}


def _b(kind, inputs=None, **fields):
    return "robuddy_" + kind, fields, inputs or {}


def _builtin(kind, inputs=None, **fields):
    return kind, fields, inputs or {}


def get_examples() -> list[tuple[str, dict]]:
    start = _b("start")
    return [
        (_("Hello"), _build([
            start,
            _b("face", FACE="Happiness"),
            _b("backpack", COLOR="green", EFFECT="pulse"),
            _b("lift", POS="up"),
            _b("lift", POS="down"),
            _b("note", NOTE="c5", LENGTH="0.25"),
            _b("note", NOTE="e5", LENGTH="0.25"),
            _b("note", NOTE="g5", LENGTH="0.5"),
            _b("face", FACE="auto"),
        ])),
        (_("Drive a Square"), _build([
            start,
            _b("drive", {"CM": 20}, DIR="forward"),
            _builtin("controls_repeat_ext", {"TIMES": 4, "DO": [
                _b("drive", {"CM": 10}, DIR="forward"),
                _b("turn", {"DEG": 90}, DIR="left"),
            ]}),
            _b("face", FACE="Excitement"),
        ])),
        (_("Cube Lights"), _build(
            [_b("when_tapped", CUBE="1"), _b("cube_light", CUBE="1", COLOR="red"),
             _b("note", NOTE="c5", LENGTH="0.25")],
            [_b("when_tapped", CUBE="2"), _b("cube_light", CUBE="2", COLOR="green"),
             _b("note", NOTE="e5", LENGTH="0.25")],
            [_b("when_tapped", CUBE="3"), _b("cube_light", CUBE="3", COLOR="blue"),
             _b("note", NOTE="g5", LENGTH="0.25")],
        )),
        (_("Explorer"), _build([
            start,
            _b("speed", SPEED="slow"),
            _b("forever", {"DO": [
                _b("drive", {"CM": 20}, DIR="forward"),
                _builtin("controls_if", {"IF0": [_b("sense", WHAT="edge")], "DO0": [
                    _b("face", FACE="Surprise"),
                    _b("drive", {"CM": 10}, DIR="backward"),
                    _b("turn", {"DEG": [_builtin("math_random_int", {"FROM": 90, "TO": 180})]}, DIR="right"),
                    _b("face", FACE="auto"),
                ]}),
            ]}),
        ])),
        (_("Say Hello"), _build([
            _b("when_seen", WHAT="face"),
            _b("look_at", WHAT="face"),
            _b("face", FACE="Happiness"),
            _b("backpack", COLOR="green", EFFECT="solid"),
            _b("act", ANIM="anim_greeting_happy_01"),
            _b("backpack", COLOR="off", EFFECT="solid"),
        ], [
            start,
            _b("head", POS="up"),
        ])),
        (_("Find Something Red"), _build([
            start,
            _b("speed", SPEED="slow"),
            _b("head", POS="ahead"),
            _b("lift", POS="down"),
            _b("forever", {"DO": [
                _builtin("controls_ifelse", {"IF0": [_b("sees", WHAT="red")], "DO0": [
                    _b("look_at", WHAT="red"),
                    _b("drive", {"CM": 5}, DIR="forward"),
                ], "ELSE": [
                    _b("turn", {"DEG": 30}, DIR="left"),
                    _b("wait", {"SECONDS": 1}),
                ]}),
            ]}),
        ])),
        (_("Fetch a Cube"), _build([
            start,
            _b("pick_up", WHAT="cube"),
            _builtin("controls_ifelse", {"IF0": [_b("sense", WHAT="carrying")], "DO0": [
                _b("face", FACE="Happiness"),
                _b("note", NOTE="c5", LENGTH="0.25"),
                _b("note", NOTE="g5", LENGTH="0.5"),
                _b("turn", {"DEG": 180}, DIR="left"),
                _b("drive", {"CM": 10}, DIR="forward"),
                _b("put_down"),
            ], "ELSE": [
                _b("face", FACE="Sadness"),
            ]}),
        ])),
        (_("Do Not Lift Me"), _build([
            start,
            _b("forever", {"DO": [
                _b("wait_until", {"COND": [_b("sense", WHAT="picked_up")]}),
                _b("face", FACE="Fear"),
                _b("backpack", COLOR="red", EFFECT="blink"),
                _b("note", NOTE="c6", LENGTH="0.25"),
                _b("wait_until", {"COND": [_builtin("logic_negate", {"BOOL": [_b("sense", WHAT="picked_up")]})]}),
                _b("face", FACE="Happiness"),
                _b("backpack", COLOR="green", EFFECT="solid"),
                _b("note", NOTE="c5", LENGTH="0.5"),
            ]}),
        ])),
    ]
