"""Tests of the block programs. They run on the simulated robot."""

import json
import math
import re
from pathlib import Path

import pytest
from pycozmo import protocol_encoder as proto
from test_robot import robot, sent, spin, wait  # noqa: F401  (robot is a fixture)

from robuddy import programs
from robuddy.blocks import get_block_definitions, get_toolbox
from robuddy.examples import _b, _build, _builtin, get_examples
from robuddy.program import ProgramError, Runner, walk


class Result:
    def __init__(self, robot):  # noqa: F811
        self.steps, self.done = [], []
        self.runner = Runner(robot, self.steps.append, self.done.append)

    def run(self, *stacks, timeout=20.0):
        self.runner.start(_build(*stacks))
        spin(lambda: self.done, timeout)
        return self.done[0]


@pytest.fixture
def result(robot):  # noqa: F811
    result = Result(robot)
    yield result
    result.runner.stop()


START = _b("start")


def test_every_block_can_run():
    kinds = {block["type"] for block in get_block_definitions()}
    toolbox = [b["type"] for c in get_toolbox()["contents"] for b in c.get("contents", [])]
    assert kinds <= set(toolbox)
    for kind in [*toolbox, "variables_get", "variables_set", "math_change"]:
        assert hasattr(Runner, "_do_" + kind) or hasattr(Runner, "_get_" + kind) \
            or kind in ("robuddy_start", "robuddy_when_tapped", "robuddy_when_seen"), kind


def test_examples_use_known_blocks_and_values():
    definitions = {d["type"]: d for d in get_block_definitions()}
    toolbox = {b["type"] for c in get_toolbox()["contents"] for b in c.get("contents", [])}
    for _name, state in get_examples():
        for block in walk(state):
            assert block["type"] in toolbox
            if block["type"] in definitions:
                args = {a["name"]: a for a in definitions[block["type"]].get("args0", [])}
                for name, value in block.get("fields", {}).items():
                    assert value in [v for _label, v in args[name]["options"]]


@pytest.mark.parametrize("cm, direction, expected", [(20, "forward", 200), (15, "backward", -150), (-10, "forward", -100)])
def test_drive(robot, result, cm, direction, expected):  # noqa: F811
    sim = robot._simulator
    assert result.run([START, _b("drive", {"CM": cm}, DIR=direction)]) is None
    assert sim.x == pytest.approx(expected, abs=8)
    assert sim.wheels == [0, 0]


@pytest.mark.parametrize("degrees, direction, expected", [(90, "left", 90), (360, "right", -360), (720, "left", 720)])
def test_turn(robot, result, degrees, direction, expected):  # noqa: F811
    assert result.run([START, _b("turn", {"DEG": degrees}, DIR=direction)], timeout=40) is None
    assert math.degrees(robot._simulator.heading) == pytest.approx(expected, abs=5)


@pytest.mark.parametrize("delay", [0.0, 0.25, 0.6])
def test_late_robot(robot, result, delay):  # noqa: F811
    """The robot reacts late. It has to brake early enough, and not drive back."""
    sim = robot._simulator
    sim.command_delay = delay
    sim.takes_orders = 0
    drive, turn = _b("drive", {"CM": 10}, DIR="forward"), _b("turn", {"DEG": 90}, DIR="left")
    places, headings = [], []
    result.runner.start(_build([START, drive, drive, drive, drive, drive, turn, turn, turn, turn]))
    spin(lambda: places.append(sim.x) or headings.append(math.degrees(sim.heading)) or result.done, 60)
    assert max(places) == pytest.approx(500, abs=8)
    assert headings[-1] == pytest.approx(360, abs=5)
    # Only the first step may go too far, while the delay is not known yet.
    second = next(i for i, x in enumerate(places) if x > 150)
    assert max(a - b for a, b in zip(places[second:], places[second + 1:], strict=False)) < 0.5
    assert max(headings) < 366


@pytest.mark.parametrize("takes_orders", [1, 0, -1])
def test_orders(robot, result, takes_orders):  # noqa: F811
    """The robot moves by itself. If it does not, or the wrong way, the app steers instead."""
    sim = robot._simulator
    sim.takes_orders = takes_orders
    places, headings = [], []
    result.runner.start(_build([
        START, *[_b("drive", {"CM": 10}, DIR="forward")] * 3, _b("drive", {"CM": 20}, DIR="backward"),
        _b("turn", {"DEG": 90}, DIR="left"), _b("turn", {"DEG": 45}, DIR="right")]))
    spin(lambda: places.append(sim.x) or headings.append(math.degrees(sim.heading)) or result.done, 60)
    assert sim.x == pytest.approx(100, abs=8)
    # When the app has to steer, the first step may go a bit too far, while the delay is not known yet.
    assert max(places) == pytest.approx(300, abs=5 if takes_orders == 1 else 25)
    assert math.degrees(sim.heading) == pytest.approx(45, abs=4)
    assert robot.follows_orders == dict.fromkeys(("forward", "backward", "turn"), takes_orders == 1)
    if takes_orders == 1:
        assert max(headings) < 91


def test_stop_ends_an_order(robot, result):  # noqa: F811
    sim = robot._simulator
    result.runner.start(_build([START, _b("drive", {"CM": 100}, DIR="forward")]))
    spin(lambda: sim.x > 50, 10)
    result.runner.stop()
    wait(0.6)
    place = sim.x
    wait(0.5)
    assert sim.x == pytest.approx(place, abs=0.5) and place < 250


def test_calibration(robot):  # noqa: F811
    pytest.importorskip("cv2")
    sim, done = robot._simulator, []
    sim.gyro = 1.06
    for i, cube in enumerate(sim.cubes.values()):
        cube[:] = [-1000 - 200 * i, 0, 0] if i else [220, 10, 0.1]
    runner = Runner(robot, on_finished=done.append)
    runner.calibrate()
    spin(lambda: done, 60)
    assert done == [None]
    assert robot.turn_scale == pytest.approx(1 / 1.06, abs=0.008)
    before = sim.heading
    runner.start(_build([START, _b("turn", {"DEG": 90}, DIR="left")]))
    spin(lambda: len(done) > 1, 20)
    assert math.degrees(sim.heading - before) == pytest.approx(90, abs=4)


def test_square(robot, result):  # noqa: F811
    sim = robot._simulator
    assert result.run([START, _builtin("controls_repeat_ext", {"TIMES": 4, "DO": [
        _b("drive", {"CM": 10}, DIR="forward"), _b("turn", {"DEG": 90}, DIR="left")]})], timeout=40) is None
    assert math.hypot(sim.x, sim.y) < 25
    assert math.degrees(sim.heading) == pytest.approx(360, abs=12)


def test_stop_ends_everything(robot, result):  # noqa: F811
    sim = robot._simulator
    result.runner.start(_build([START, _b("forever", {"DO": [_b("drive", {"CM": 50}, DIR="forward")]})]))
    spin(lambda: sim.x > 30)
    result.runner.stop()
    spin(lambda: sim.wheels == [0, 0])
    x = sim.x
    wait(0.4)
    assert sim.x == x and not result.done


def test_empty_forever_does_not_block(result):
    result.runner.start(_build([START, _b("forever")]))
    wait(0.3)
    assert result.runner.running


def test_edge_stops_the_step_and_the_program_goes_on(robot, result):  # noqa: F811
    sim = robot._simulator
    sim.x = 500
    wait(0.2)
    assert result.run([START, _b("drive", {"CM": 50}, DIR="forward"),
                       _builtin("controls_if", {"IF0": [_b("sense", WHAT="edge")], "DO0": [
                           _b("drive", {"CM": 10}, DIR="backward"), _b("face", FACE="Surprise")]})]) is None
    assert 440 < sim.x < 510
    assert result.done == [None] and len(result.steps) == 6     # 5 blocks and the end.


def test_cube_tap(robot, result):  # noqa: F811
    spin(lambda: len(robot.cubes) == 3)
    result.runner.start(_build([_b("when_tapped", CUBE="2"), _b("cube_light", CUBE="2", COLOR="red")]))
    cube = next(cube for cube in robot.cubes.values() if cube.number == 2)
    spin(lambda: cube.object_id is not None)
    assert not sent(robot, proto.CubeLights)
    for _i in range(2):
        before = len(sent(robot, proto.CubeLights))
        robot._simulator.send(proto.ObjectTapped(object_id=cube.object_id, num_taps=1))
        spin(lambda: len(sent(robot, proto.CubeLights)) > before)
        wait(0.2)
    assert result.runner.running


def test_values(result):
    value = result.runner

    def number(n):
        return {"type": "math_number", "fields": {"NUM": n}}

    def get(kind, fields, **inputs):
        block = {"type": kind, "fields": fields, "inputs": {k: {"shadow": v} for k, v in inputs.items()}}
        return value._value({"inputs": {"X": {"block": block}}}, "X", None)
    assert get("math_arithmetic", {"OP": "MULTIPLY"}, A=number(6), B=number(7)) == 42
    assert get("math_arithmetic", {"OP": "ADD"}, A=number(6)) == 6
    assert get("logic_compare", {"OP": "LT"}, A=number(1), B=number(2)) is True
    assert 1 <= get("math_random_int", {}, FROM=number(6), TO=number(1)) <= 6
    with pytest.raises(ProgramError):
        get("math_arithmetic", {"OP": "DIVIDE"}, A=number(1), B=number(0))
    with pytest.raises(ProgramError):
        get("math_arithmetic", {"OP": "POWER"}, A=number(-1), B=number(0.5))


def test_errors_are_reported(result):
    assert isinstance(result.run([_b("drive", {"CM": 5}, DIR="forward")]), ProgramError)
    result.done.clear()
    assert isinstance(result.run([START, _b("from_the_future")]), ProgramError)


def test_translations_keep_placeholders():
    for path in (Path(__file__).parent.parent / "po").glob("*.po"):
        text = re.sub(r'"\n"', "", path.read_text("utf-8"))
        pairs = re.findall(r'^msgid "(.*)"\nmsgstr "(.*)"$', text, re.M)
        assert len(pairs) > 200
        for source, translation in pairs[1:]:
            pattern = r"%\d|{[^}]*}"
            assert translation and sorted(re.findall(pattern, source)) == sorted(re.findall(pattern, translation)), source


def test_programs(tmp_path, monkeypatch):
    monkeypatch.setattr(programs, "get_directory", lambda: tmp_path / "programs")
    assert programs.clean_name("../../.a/b\n") == "ab"
    assert programs.list_names() == []
    programs.save("Tanz für Mia", {"blocks": {}})
    assert programs.unique_name("tanz für mia") == "tanz für mia 2"
    assert programs.load("Tanz für Mia") == {"blocks": {}}
    programs.rename("Tanz für Mia", "Neu")
    assert programs.list_names() == ["Neu"]
    (tmp_path / "programs" / "Neu.json").write_text("{broken")
    assert programs.load("Neu") == {}
    programs.delete("Neu")
    assert programs.list_names() == []
    json.dumps(get_examples())
