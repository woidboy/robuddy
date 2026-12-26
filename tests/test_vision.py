import math

import pytest
from test_robot import robot, spin, wait  # noqa: F401  (robot is a fixture)

from robuddy.examples import _b, _build, _builtin
from robuddy.program import Runner
from robuddy.vision import Detector, Watcher

pytest.importorskip("cv2")


def test_finds_face_and_colors(robot):  # noqa: F811
    sim = robot._simulator
    sim.color = True
    found = Detector().detect(sim.render(), {"face", "red", "green", "blue", "yellow"})
    assert set(found) == {"face", "red"}
    assert found["face"].x < -0.5 and abs(found["red"].x) < 0.2
    sim.heading = math.pi / 2       # Nothing in sight.
    assert Detector().detect(sim.render(), {"face", "red", "green", "yellow"}) == {}


def test_movement(robot):  # noqa: F811
    sim = robot._simulator
    detector = Detector()
    for _i in range(3):
        assert detector.detect(sim.render(), {"movement"}) == {}
    sim.x += 40
    assert "movement" in detector.detect(sim.render(), {"movement"})
    sim.x += 40
    assert detector.detect(sim.render(), {"movement"}, moving=True) == {}


def test_look_at_face(robot):  # noqa: F811
    done = []
    runner = Runner(robot, on_finished=done.append)
    runner.start(_build([_b("start"), _b("wait", {"SECONDS": 1}), _b("look_at", WHAT="face")]))
    spin(lambda: done, 15)
    sim = robot._simulator
    assert done == [None]
    assert math.degrees(sim.heading) == pytest.approx(math.degrees(math.atan2(230, 620)), abs=6)
    spin(lambda: not sim.camera)        # The camera stops with the program.


def test_when_seen_runs_once_per_sight(robot):  # noqa: F811
    sim = robot._simulator
    sim.heading = math.pi
    steps = []
    runner = Runner(robot, on_step=steps.append)
    runner.start(_build([_b("when_seen", WHAT="face"), _b("face", FACE="Happiness")]))
    wait(1.0)
    assert not [s for s in steps if s]
    sim.heading = 0.2
    spin(lambda: [s for s in steps if s])
    wait(2.5)
    assert len([s for s in steps if s]) == 1
    sim.heading = math.pi
    wait(2.5)
    sim.heading = 0.2
    spin(lambda: len([s for s in steps if s]) == 2)
    runner.stop()


def test_sees(robot):  # noqa: F811
    done, steps = [], []
    runner = Runner(robot, steps.append, done.append)
    runner.start(_build([_b("start"), _b("wait_until", {"COND": [_b("sees", WHAT="red")]}),
                         _builtin("controls_if", {"IF0": [_b("sees", WHAT="yellow")], "DO0": [
                             _b("drive", {"CM": 5}, DIR="forward")]})]))
    spin(lambda: done, 8)
    assert done == [None] and robot._simulator.x == 0


def test_camera_is_shared(robot):  # noqa: F811
    sim = robot._simulator
    robot.set_camera(True, color=False)
    spin(lambda: sim.camera)
    watcher = Watcher(robot)
    watcher.start({"face"})
    spin(lambda: sim.color)
    robot.set_camera(False)             # The Drive page is left.
    wait(0.3)
    assert sim.camera
    watcher.stop()
    spin(lambda: not sim.camera)
