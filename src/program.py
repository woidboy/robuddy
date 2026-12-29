# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs block programs.

A program is the state that Blockly saves. It is not turned into code. Instead, this module walks
through the blocks. Every stack of blocks is a generator that yields whenever it has to wait, and the
main loop resumes all of them about 30 times per second. So a program can never block the app, and
closing the generators stops everything at once.
"""

import logging
import math
import operator
import random
import time
from gettext import gettext as _

from gi.repository import GLib

from . import cubes, vision
from .blocks import COLORS, get_faces, get_notes

log = logging.getLogger(__name__)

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
# For picking up cubes. Distances are in mm, from the robot's center to the side of the cube.
DOCK_HEAD = math.radians(-10)
DOCK_SPEEDS = (45.0, 30.0)  # Driving and turning, in mm/s.
DOCK_DISTANCE = 28.0        # Where the lift has the cube.
DOCK_PUSH = 12.0            # Drive a bit further, so that the cube sits against the lift.
DOCK_NEAREST, DOCK_FARTHEST = 105, 230   # Where he lines up, in mm from the side.
DOCK_PICTURES = 4           # To measure where the cube is.
MAX_SIDE_ERROR = 2.5
MAX_TURN_ERROR = 4.0        # Degrees
SMALL_TURN_SPEED = 15.0     # mm/s
STILL_SECONDS = 0.45        # The robot may react that late.
DOCK_TRIES, DOCK_SECONDS = 3, 60
PICTURE_SECONDS = 0.6       # Until a picture has arrived for sure.
LOST_SECONDS = 1.5
SIGHT_PAUSE = 1.5           # Seconds out of sight before something counts as seen again.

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
    return any(block["type"] in ("robuddy_act", "robuddy_animation") for block in walk(state))


def get_wanted_sights(state: dict) -> set[str]:
    """What the camera has to look for in this program."""
    return {block["fields"]["WHAT"] for block in walk(state)
            if block["type"] in ("robuddy_when_seen", "robuddy_sees", "robuddy_look_at", "robuddy_pick_up")}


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
    def __init__(self, robot, on_step=lambda block_id: None, on_finished=lambda error: None,
                 on_picture=lambda image, detections: None) -> None:
        self.robot = robot
        self.on_step = on_step
        self.on_finished = on_finished
        self.running = False
        self._tasks: dict[str, object] = {}
        self._tap_hats: list[dict] = []
        self._sight_hats: list[dict] = []
        self._in_sight: dict[str, float] = {}
        self.watcher = vision.Watcher(robot, on_picture)
        self._timer = 0
        robot.connect("cube-tapped", lambda _r, number: self._on_cube_tapped(number))

    # Life cycle

    def start(self, state: dict) -> None:
        """Run a program. on_finished(error) is called when it ends, unless stop() ends it."""
        self.stop()
        tops = [block for block in state.get("blocks", {}).get("blocks", []) if is_enabled(block)]
        starts = [block for block in tops if block["type"] == "robuddy_start"]
        self._tap_hats = [block for block in tops if block["type"] == "robuddy_when_tapped"]
        self._sight_hats = [block for block in tops if block["type"] == "robuddy_when_seen"]
        if not starts and not self._tap_hats and not self._sight_hats:
            self.on_finished(ProgramError(_("Begin with a block from “Start”")))
            return
        sights = get_wanted_sights(state)
        if sights and not vision.available():
            self.on_finished(ProgramError(_("The camera blocks need OpenCV, which is not installed")))
            return
        self._variables: dict[str, object] = {}
        self._speed = "normal"
        self._turn_early, self._turn_rate = 1.0, 25.0   # Degrees and degrees per second, learned while turning.
        self._tasks = {block["id"]: self._run_stack(block.get("next", {}).get("block")) for block in starts}
        self._connect_cubes(state)
        self._in_sight = {}
        self.watcher.start(sights)
        self.running = True
        self._timer = GLib.timeout_add(TICK_MS, self._tick)

    def stop(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self.running = False
        self._tap_hats = []
        self._sight_hats = []
        self.watcher.stop()
        tasks, self._tasks = self._tasks, {}
        for task in tasks.values():
            task.close()        # Runs the "finally" parts, which stop the wheels.
        self.on_step(None)

    def _tick(self) -> bool:
        self._check_sights()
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
        if not self._tasks and not self._tap_hats and not self._sight_hats:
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

    def _check_sights(self) -> None:
        now = time.monotonic()
        for block in self._sight_hats:
            what, key = block["fields"]["WHAT"], block["id"]
            if self.watcher.find(what):
                # Run again only after it was out of sight for a moment.
                is_new = now - self._in_sight.get(what, 0.0) > SIGHT_PAUSE
                if is_new and key not in self._tasks:
                    self._tasks[key] = self._run_stack(block.get("next", {}).get("block"))
        for block in self._sight_hats:
            if self.watcher.find(block["fields"]["WHAT"]):
                self._in_sight[block["fields"]["WHAT"]] = now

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

    def _move(self, target: float, sign: int, turn: bool, speeds=None, tolerance: float = 0.0):
        """Drive or turn until the robot reports that it moved as far as the target."""
        robot = self.robot
        gain = TURN_GAIN if turn else DRIVE_GAIN
        tolerance = tolerance or (TURN_TOLERANCE if turn else DRIVE_TOLERANCE)
        top_speed = (speeds or SPEEDS[self._speed])[turn]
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

    _do_robuddy_animation = _do_robuddy_act

    def _do_robuddy_look_at(self, block):
        """Turn and tilt the head until something is in the middle of the picture."""
        what = block["fields"]["WHAT"]
        for _i in range(3):
            since = time.monotonic() + (PICTURE_SECONDS if _i else 0.0)
            yield from self._wait_for(lambda: self.watcher.find(what, since), 2.0)
            seen = self.watcher.find(what, since)
            if not seen:
                return
            turn = math.remainder(seen.heading - self.robot.read().heading, 360)
            if abs(turn) < 4 and abs(seen.y) < 0.35:
                return
            if abs(seen.y) >= 0.35:
                self.robot.set_head(seen.pose.head + math.radians(seen.y * vision.HORIZONTAL_VIEW * 0.75 / 2))
            if abs(turn) >= 4:
                yield from self._turn_to(seen.heading)

    # Cubes

    def _do_robuddy_pick_up(self, block):
        """Find a cube, drive to it and lift it. Does nothing if that fails several times."""
        what, robot = block["fields"]["WHAT"], self.robot
        if robot.carrying:
            return
        self.watcher.set_sharp(True)
        try:
            for _i in range(DOCK_TRIES):
                robot.set_head(DOCK_HEAD)
                robot.move_lift_to(0.0, 0.5)
                yield from self._wait_for(lambda: robot.read().lift < 0.05, 2.0)
                if not (yield from self._search(what)):
                    log.info("Cube: none in sight")
                    return
                if not (yield from self._dock(what)):
                    continue
                robot.move_lift_to(1.0, 1.0)
                yield from self._wait_for(lambda: robot.read().lift > 0.9, 2.5)
                yield from self._wait(0.3)
                # If the cube still stands there, the lift missed it.
                yield from self._move(50.0, -1, turn=False, speeds=DOCK_SPEEDS)
                yield from self._wait(PICTURE_SECONDS)
                since = time.monotonic()
                yield from self._wait_for(lambda: self.watcher.find(what, since), 0.8)
                seen = self.watcher.find(what, since)
                missed = seen and seen.side.forward < 200
                log.info("Cube: %s", f"missed, still {seen.side.forward:.0f} mm away" if missed else "lifted")
                if not missed:
                    robot.carrying = True
                    return
        finally:
            self.watcher.set_sharp(False)

    def _do_robuddy_put_down(self, block):
        robot, carried = self.robot, self.robot.carrying
        robot.move_lift_to(0.0, 1.0)
        yield from self._wait_for(lambda: robot.read().lift < 0.05, 2.5)
        yield from self._wait(0.3)
        robot.carrying = False
        if carried:
            yield from self._move(70.0, -1, turn=False, speeds=DOCK_SPEEDS)

    def _search(self, what: str):
        """Look around in small steps until a cube is in sight. Returns whether there is one."""
        since = time.monotonic()
        start = self.robot.read().heading
        # First a bit to both sides, then all the way around.
        for offset in (0, 28, -28, *range(-56, -330, -28)):
            step = self._turn_to(start + offset)
            try:
                for _tick in step:
                    if self.watcher.find(what, since):
                        return True     # Stop at once. _dock() turns back to it.
                    yield
            finally:
                step.close()
            yield from self._wait_for(lambda: self.watcher.find(what, since), PICTURE_SECONDS + 0.4)
            if self.watcher.find(what, since):
                return True
        return False

    def _dock(self, what: str):
        """Drive up to a side of a cube, until the lift is below it. Returns whether that worked.

        The robot stands still to measure where the cube is, because pictures are a lot better then. If it
        is not in line with the cube, it goes to a place in front of it, on the shortest way, and
        measures again. If it is, it drives in and only steers a little.
        """
        track, tries = cubes.CubeTrack(), 0
        yield from self._turn_to_seen(what)
        started = time.monotonic()
        while time.monotonic() - started < DOCK_SECONDS:
            if not (yield from self._measure(what, track)):
                tries += 1
                if tries > 2 or track.is_empty:
                    log.info("Cube: lost")
                    return False
                # Too close, or it looks past the cube. Look at it from further away.
                log.info("Cube: out of sight, step back")
                x, y, _straight = track.get()
                pose = self.robot.read()
                yield from self._turn_to(math.degrees(math.atan2(y - pose.y, x - pose.x)))
                yield from self._move(60.0, -1, turn=False, speeds=DOCK_SPEEDS)
                continue
            distance, sideways, turned = self._get_offset(track)
            log.info("Cube %s: %.0f mm away, %.1f mm to the side, straight at %.1f degrees, picture %.0f ms late",
                     track.number, distance, sideways, turned, self.robot.picture_age * 1000)
            # From further away, there is enough room to correct a bit more on the way.
            allowed = MAX_SIDE_ERROR * (2 if distance > 130 else 1)
            if abs(sideways) < allowed and abs(turned) < MAX_TURN_ERROR and distance < 260:
                if (yield from self._drive_in(what, track)):
                    return True
            elif abs(sideways) < allowed and distance < 260:
                yield from self._turn_exactly_to(self.robot.read().heading + turned)
            else:
                yield from self._line_up(track)
        log.info("Cube: gave up")
        return False

    def _turn_to_seen(self, what: str):
        seen = self.watcher.get_latest(what)
        if seen:
            yield from self._turn_to(seen.heading)

    def _measure(self, what: str, track: cubes.CubeTrack):
        """Stand still and measure where the cube is. Returns whether it is in sight."""
        self.robot.run_wheels(0.0, 0.0)
        yield from self._settle()
        start = last = time.monotonic()
        count = 0
        while count < DOCK_PICTURES and time.monotonic() - start < LOST_SECONDS:
            picture = self.watcher.get_latest(what)
            if picture and picture.time > last:
                last = picture.time
                if not picture.pose.moving:
                    track.add(picture.sides, picture.pose)
                    count += 1
            yield
        return count >= 2

    def _get_offset(self, track: cubes.CubeTrack) -> tuple[float, float, float]:
        """How far the side is away and to the left, in mm, and how far to turn left to look straight at it."""
        pose = self.robot.read()
        x, y, straight = track.get()
        dx, dy, angle = x - pose.x, y - pose.y, math.radians(straight)
        return (dx * math.cos(angle) + dy * math.sin(angle), dy * math.cos(angle) - dx * math.sin(angle),
                math.remainder(straight - pose.heading, 360))

    def _line_up(self, track: cubes.CubeTrack):
        """Go to the place in front of the side that takes the least turning, forward or backward."""
        pose = self.robot.read()
        x, y, straight = track.get()
        angle = math.radians(straight)
        ways = []
        for distance in range(DOCK_NEAREST, DOCK_FARTHEST, 5):
            dx = x - distance * math.cos(angle) - pose.x
            dy = y - distance * math.sin(angle) - pose.y
            length = math.hypot(dx, dy)
            for sign in (1, -1):
                heading = math.degrees(math.atan2(dy * sign, dx * sign))
                turns = (abs(math.remainder(heading - pose.heading, 360)), abs(math.remainder(straight - heading, 360)))
                # Rather drive a bit more than turn so far that the cube is out of sight.
                ways.append((sum(turns) + max(turns) + length * 0.4, heading, length, sign))
        _cost, heading, length, sign = min(ways)
        log.info("Cube: line up, %.0f mm %s", length, "forward" if sign > 0 else "back")
        yield from self._turn_exactly_to(heading, tolerance=3.0)
        yield from self._move(length, sign, turn=False, speeds=DOCK_SPEEDS)
        yield from self._turn_exactly_to(straight)

    def _drive_in(self, what: str, track: cubes.CubeTrack):
        """Drive straight to the side. Returns False if it turns out on the way that it is not in line."""
        robot = self.robot
        progress, best, last = time.monotonic(), math.inf, 0.0
        try:
            while True:
                now = time.monotonic()
                picture = self.watcher.get_latest(what)
                if picture and picture.time != last:
                    last = picture.time
                    track.add(picture.sides, picture.pose)
                distance, sideways, turned = self._get_offset(track)
                if 70 < distance < 90 and abs(sideways) > 2 * MAX_SIDE_ERROR:
                    log.info("Cube: %.1f mm to the side on the way, line up again", sideways)
                    return False
                if distance < best - 1:
                    progress, best = now, distance
                # Push a bit further, so that the cube sits flat against the lift.
                arrived = distance < DOCK_DISTANCE - DOCK_PUSH
                if arrived or now - progress > 1.0:
                    log.info("Cube: %s at %.0f mm, %.1f mm to the side, straight at %.1f degrees",
                             "arrived" if arrived else "stuck", distance, sideways, turned)
                    return True
                # Gentle, so that it also works when the robot reacts late.
                steer = max(-6.0, min(6.0, (turned + max(-6.0, min(6.0, sideways * 1.2))) * 0.6))
                speed = DOCK_SPEEDS[0] if distance > 80 else 30.0
                if not robot.run_wheels(speed - steer, speed + steer):
                    log.info("Cube: too close to an edge")
                    return False
                yield
        finally:
            robot.run_wheels(0.0, 0.0)

    def _turn_to(self, heading: float):
        turn = math.remainder(heading - self.robot.read().heading, 360)
        if abs(turn) > 1:
            yield from self._move(abs(turn), 1 if turn > 0 else -1, turn=True, speeds=DOCK_SPEEDS, tolerance=1.0)

    def _turn_exactly_to(self, heading: float, tolerance: float = 1.5):
        """Turn, look how far it went, and correct that, because the robot reacts late and turns too far."""
        robot = self.robot
        for _i in range(5):
            before = robot.read().heading
            turn = math.remainder(heading - before, 360)
            if abs(turn) < tolerance:
                return
            sign = 1 if turn > 0 else -1
            if abs(turn) > 12:
                yield from self._move(abs(turn), sign, turn=True, speeds=DOCK_SPEEDS, tolerance=self._turn_early)
                yield from self._settle()
                too_far = math.remainder(robot.read().heading - heading, 360) * sign
                self._turn_early = min(10.0, max(1.0, self._turn_early + 0.7 * too_far))
                continue
            # Small turns go by time. That does not depend on how late the robot reacts.
            seconds = max(0.06, abs(turn) / self._turn_rate)
            robot.run_wheels(-SMALL_TURN_SPEED * sign, SMALL_TURN_SPEED * sign)
            try:
                yield from self._wait(seconds)
            finally:
                robot.run_wheels(0.0, 0.0)
            yield from self._settle()
            turned = math.remainder(robot.read().heading - before, 360) * sign
            self._turn_rate = min(60.0, max(8.0, (self._turn_rate + max(0.0, turned) / seconds) / 2))

    def _settle(self):
        """Wait until the robot stands still."""
        end = time.monotonic() + 1.5
        last, since = self.robot.read(), time.monotonic()
        while time.monotonic() < end and time.monotonic() - since < STILL_SECONDS:
            yield
            now = self.robot.read()
            turned = abs(math.remainder(now.heading - last.heading, 360))
            if turned > 0.3 or math.hypot(now.x - last.x, now.y - last.y) > 0.5:
                last, since = now, time.monotonic()

    def _get_robuddy_sees(self, block):
        return self.watcher.find(block["fields"]["WHAT"]) is not None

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
                "charger": readings.on_charger, "carrying": self.robot.carrying}[block["fields"]["WHAT"]]
