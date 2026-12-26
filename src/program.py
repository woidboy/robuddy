# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs block programs.

A program is the state that Blockly saves. It is not turned into code. Instead, this module walks
through the blocks. Every stack of blocks is a generator that yields whenever it has to wait, and the
main loop resumes all of them about 30 times per second. So a program can never block the app, and
closing the generators stops everything at once.
"""

import math
import operator
import random
import time
from gettext import gettext as _

from gi.repository import GLib

from .blocks import COLORS, get_faces, get_notes

TICK_MS = 33
MAX_STEP_SECONDS = 30       # For steps that wait for the robot.
MAX_CM = 500
MAX_DEGREES = 3600

# Wheel speeds in mm/s for driving and for turning on the spot.
SPEEDS = {"slow": (40.0, 35.0), "normal": (90.0, 60.0), "fast": (160.0, 90.0)}
# Slow down before the target, as the robot reports its position with a delay.
MIN_SPEED = 20.0
DRIVE_GAIN = 2.5            # mm/s of speed for each mm that is left.
TURN_GAIN = 1.5             # mm/s of speed for each degree that is left.
DRIVE_TOLERANCE = 2.0       # mm
TURN_TOLERANCE = 2.0        # degrees
STUCK_SECONDS = 1.5

COMPARE = {"EQ": operator.eq, "NEQ": operator.ne, "LT": operator.lt, "LTE": operator.le,
           "GT": operator.gt, "GTE": operator.ge}


class ProgramError(Exception):
    """A mistake in the program. The message is shown to the user."""


def walk(state: dict):
    """Go through all blocks of a saved workspace."""
    stack = list(state.get("blocks", {}).get("blocks", []))
    while stack:
        block = stack.pop()
        yield block
        for child in block.get("inputs", {}).values():
            stack += [child[key] for key in ("block", "shadow") if key in child]
        if "next" in block:
            stack.append(block["next"]["block"])


def uses_animations(state: dict) -> bool:
    return any(block["type"] == "robuddy_act" for block in walk(state))


def is_enabled(block: dict) -> bool:
    return not block.get("disabledReasons") and block.get("enabled", True)


def to_number(value) -> float:
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return 0.0
    return float(value) if math.isfinite(value) else 0.0


def to_text(value) -> str:
    if isinstance(value, bool):
        return _("yes") if value else _("no")
    if isinstance(value, float):
        return f"{value:.10g}" if value == int(value) else f"{value:.2f}"
    return str(value)


class Runner:
    def __init__(self, robot, on_step=lambda block_id: None, on_finished=lambda error: None) -> None:
        self.robot = robot
        self.on_step = on_step
        self.on_finished = on_finished
        self.running = False
        self._tasks: dict[str, object] = {}
        self._tap_hats: list[dict] = []
        self._timer = 0
        robot.connect("cube-tapped", lambda _r, number: self._on_cube_tapped(number))

    # Life cycle

    def start(self, state: dict) -> None:
        """Run a program. on_finished(error) is called when it ends, unless stop() ends it."""
        self.stop()
        tops = [block for block in state.get("blocks", {}).get("blocks", []) if is_enabled(block)]
        starts = [block for block in tops if block["type"] == "robuddy_start"]
        self._tap_hats = [block for block in tops if block["type"] == "robuddy_when_tapped"]
        if not starts and not self._tap_hats:
            self.on_finished(ProgramError(_("Begin with a block from “Start”")))
            return
        self._variables: dict[str, object] = {}
        self._speed = "normal"
        self._tasks = {block["id"]: self._run_stack(block.get("next", {}).get("block")) for block in starts}
        self._connect_cubes(state)
        self.running = True
        self._timer = GLib.timeout_add(TICK_MS, self._tick)

    def stop(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self.running = False
        self._tap_hats = []
        tasks, self._tasks = self._tasks, {}
        for task in tasks.values():
            task.close()        # Runs the "finally" parts, which stop the wheels.
        self.on_step(None)

    def _tick(self) -> bool:
        for key, task in list(self._tasks.items()):
            try:
                next(task)
            except StopIteration:
                self._tasks.pop(key, None)
            except ProgramError as error:
                self._finish(error)
                return GLib.SOURCE_REMOVE
            if not self.running:
                return GLib.SOURCE_REMOVE
        if not self._tasks and not self._tap_hats:
            self._finish(None)
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _finish(self, error) -> None:
        self._timer = 0         # The source is removed by the return value of _tick().
        self.stop()
        self.on_finished(error)

    def _connect_cubes(self, state: dict) -> None:
        wanted = {block["fields"]["CUBE"] for block in walk(state) if "CUBE" in block.get("fields", {})}
        for cube in list(self.robot.cubes.values()):
            if cube.object_id is None and not cube.connecting and ("any" in wanted or str(cube.number) in wanted):
                self.robot.connect_cube(cube)

    def _on_cube_tapped(self, number: int) -> None:
        for block in self._tap_hats:
            # A second tap does not restart a stack that still runs.
            if block["fields"]["CUBE"] in ("any", str(number)) and block["id"] not in self._tasks:
                self._tasks[block["id"]] = self._run_stack(block.get("next", {}).get("block"))

    # Statements

    def _run_stack(self, block: dict | None):
        while block:
            if is_enabled(block):
                self.on_step(block["id"])
                yield from getattr(self, "_do_" + block["type"], self._unknown)(block)
            yield
            block = block.get("next", {}).get("block")

    def _unknown(self, block: dict):
        raise ProgramError(_("This program needs a newer version of Robuddy"))

    @staticmethod
    def _input(block: dict, name: str) -> dict | None:
        child = block.get("inputs", {}).get(name, {})
        return child.get("block") or child.get("shadow")

    def _wait(self, seconds: float):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            yield

    def _wait_for(self, condition, seconds: float):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            yield

    def _do_robuddy_drive(self, block):
        distance = min(MAX_CM, abs(self._number(block, "CM"))) * 10
        backward = (block["fields"]["DIR"] == "backward") != (self._number(block, "CM") < 0)
        yield from self._move(distance, -1 if backward else 1, turn=False)

    def _do_robuddy_turn(self, block):
        degrees = min(MAX_DEGREES, abs(self._number(block, "DEG")))
        right = (block["fields"]["DIR"] == "right") != (self._number(block, "DEG") < 0)
        yield from self._move(degrees, -1 if right else 1, turn=True)

    def _move(self, target: float, sign: int, turn: bool):
        """Drive or turn until the robot reports that it moved as far as the target."""
        robot = self.robot
        gain, tolerance = (TURN_GAIN, TURN_TOLERANCE) if turn else (DRIVE_GAIN, DRIVE_TOLERANCE)
        top_speed = SPEEDS[self._speed][turn]
        moved = drift = best = 0.0
        last = robot.read()
        progress_time = time.monotonic()
        try:
            while target - moved > tolerance:
                speed = max(MIN_SPEED, min(top_speed, (target - moved) * gain)) * sign
                # When driving, steer against any drift to stay on a straight line.
                steer = max(-10.0, min(10.0, drift * 1.5))
                wheels = (-speed, speed) if turn else (speed + steer, speed - steer)
                if not robot.run_wheels(*wheels):
                    return      # An edge. The program can go on with driving back.
                yield
                now = robot.read()
                rotation = math.remainder(now.heading - last.heading, 360)
                if turn:
                    step = rotation * sign
                else:
                    angle = math.radians(now.heading)
                    step = ((now.x - last.x) * math.cos(angle) + (now.y - last.y) * math.sin(angle)) * sign
                    drift += rotation
                last = now
                # The position jumps when the robot is picked up and put down. Skip that.
                if abs(step) < 60:
                    moved += step
                if moved > best + 0.5:
                    best = moved
                    progress_time = time.monotonic()
                elif time.monotonic() - progress_time > STUCK_SECONDS:
                    return
        finally:
            robot.run_wheels(0.0, 0.0)
        yield from self._wait(0.15)     # Let the robot come to rest.

    def _do_robuddy_speed(self, block):
        self._speed = block["fields"]["SPEED"]
        yield

    def _do_robuddy_lift(self, block):
        ratio = {"up": 1.0, "middle": 0.5, "down": 0.0}[block["fields"]["POS"]]
        self.robot.set_lift(ratio)
        yield from self._wait_for(lambda: abs(self.robot.read().lift - ratio) < 0.06, 2.0)

    def _do_robuddy_head(self, block):
        angle = math.radians({"up": 40, "ahead": 0, "down": -23}[block["fields"]["POS"]])
        self.robot.set_head(angle)
        yield from self._wait_for(lambda: abs(self.robot.read().head - angle) < 0.06, 2.0)

    def _do_robuddy_face(self, block):
        from .graphics import face_image
        kind = block["fields"]["FACE"]
        if kind not in {value for _name, value in get_faces()}:
            self._unknown(block)
        self.robot.show_face(face_image(kind) if kind != "auto" else None)
        yield

    def _do_robuddy_text(self, block):
        from .graphics import text_image
        text = to_text(self._value(block, "TEXT", "")).strip()[:60]
        self.robot.show_face(text_image(text) if text else None)
        yield

    def _do_robuddy_backpack(self, block):
        self.robot.set_backpack(COLORS[block["fields"]["COLOR"]], block["fields"]["EFFECT"])
        yield

    def _do_robuddy_cube_light(self, block):
        wanted = block["fields"]["CUBE"]

        def cubes():
            return [cube for cube in self.robot.cubes.values() if wanted in ("any", str(cube.number))]
        yield from self._wait_for(lambda: not any(cube.connecting for cube in cubes()), 5.0)
        for cube in cubes():
            self.robot.set_cube(cube, COLORS[block["fields"]["COLOR"]], "solid")

    def _do_robuddy_act(self, block):
        if not self.robot.animations_loaded:
            return              # The page has already said that they are missing.
        failed = []
        self.robot.play_animation(block["fields"]["ANIM"], lambda error: error and failed.append(error))
        try:
            yield from self._wait_for(lambda: failed or not self.robot.animating, MAX_STEP_SECONDS)
        finally:
            if self.robot.animating:
                self.robot.stop_everything()

    def _do_robuddy_note(self, block):
        notes = dict((value, frequency) for _name, value, frequency in get_notes())
        seconds = float(block["fields"]["LENGTH"])
        self.robot.play_tone(notes[block["fields"]["NOTE"]], seconds)
        yield from self._wait(seconds)

    def _do_robuddy_wait(self, block):
        yield from self._wait(min(3600.0, self._number(block, "SECONDS")))

    def _do_robuddy_wait_until(self, block):
        while not self._value(block, "COND", True):
            yield

    def _do_robuddy_forever(self, block):
        while True:
            yield from self._run_stack(self._input(block, "DO"))
            yield

    def _do_controls_repeat_ext(self, block):
        for _i in range(int(max(0, min(1e6, self._number(block, "TIMES"))))):
            yield from self._run_stack(self._input(block, "DO"))
            yield

    def _do_controls_if(self, block):
        i = 0
        while f"IF{i}" in block.get("inputs", {}) or f"DO{i}" in block.get("inputs", {}):
            if self._value(block, f"IF{i}", False):
                yield from self._run_stack(self._input(block, f"DO{i}"))
                return
            i += 1
        yield from self._run_stack(self._input(block, "ELSE"))

    _do_controls_ifelse = _do_controls_if

    def _do_variables_set(self, block):
        self._variables[block["fields"]["VAR"]["id"]] = self._value(block, "VALUE", 0.0)
        yield

    def _do_math_change(self, block):
        name = block["fields"]["VAR"]["id"]
        self._variables[name] = to_number(self._variables.get(name, 0.0)) + self._number(block, "DELTA")
        yield

    # Values

    def _value(self, block: dict, name: str, default):
        child = self._input(block, name)
        if child is None or not is_enabled(child):
            return default
        return getattr(self, "_get_" + child["type"], self._unknown)(child)

    def _number(self, block: dict, name: str) -> float:
        return to_number(self._value(block, name, 0.0))

    def _get_math_number(self, block):
        return float(block["fields"]["NUM"])

    def _get_text(self, block):
        return block["fields"]["TEXT"]

    def _get_logic_boolean(self, block):
        return block["fields"]["BOOL"] == "TRUE"

    def _get_variables_get(self, block):
        return self._variables.get(block["fields"]["VAR"]["id"], 0.0)

    def _get_math_arithmetic(self, block):
        a, b = self._number(block, "A"), self._number(block, "B")
        try:
            result = {"ADD": operator.add, "MINUS": operator.sub, "MULTIPLY": operator.mul,
                      "DIVIDE": operator.truediv, "POWER": math.pow}[block["fields"]["OP"]](a, b)
        except ZeroDivisionError:
            raise ProgramError(_("Cannot divide by zero")) from None
        except (OverflowError, ValueError):
            raise ProgramError(_("This number is too big")) from None
        return result

    def _get_math_random_int(self, block):
        low, high = sorted((int(self._number(block, "FROM")), int(self._number(block, "TO"))))
        return float(random.randint(low, high))

    def _get_logic_compare(self, block):
        a, b = self._value(block, "A", 0.0), self._value(block, "B", 0.0)
        if isinstance(a, str) != isinstance(b, str):
            a, b = to_text(a), to_text(b)
        return COMPARE[block["fields"]["OP"]](a, b)

    def _get_logic_operation(self, block):
        a, b = bool(self._value(block, "A", False)), bool(self._value(block, "B", False))
        return a and b if block["fields"]["OP"] == "AND" else a or b

    def _get_logic_negate(self, block):
        return not self._value(block, "BOOL", True)

    def _get_robuddy_sense(self, block):
        readings = self.robot.read()
        return {"edge": readings.cliff, "picked_up": readings.picked_up,
                "charger": readings.on_charger}[block["fields"]["WHAT"]]
