import math

import pytest
from test_robot import robot, spin  # noqa: F401  (robot is a fixture)

from robuddy.cubes import (FRAME_SIZE, SIDES, CubeFinder, Lens, _locate, camera_position, find_images, project,
                           side_points)
from robuddy.examples import _b, _build, get_examples
from robuddy.program import DOCK_HEAD, Runner

cv2 = pytest.importorskip("cv2")
KEYS = {1: 0x1001, 2: 0x1002, 3: 0x1003}


def look(sim):
    import numpy as np
    gray = cv2.cvtColor(np.asarray(sim.render().convert("RGB")), cv2.COLOR_RGB2GRAY)
    return CubeFinder(cv2).find(gray, sim.head)


def clear(sim, *others):
    """Put cubes out of the way."""
    for i, number in enumerate(others):
        sim.cubes[KEYS[number]] = [-1000 - 200 * i, 0, 0]


@pytest.mark.parametrize("number", [1, 2, 3])
@pytest.mark.parametrize("distance, left, turn", [(100, 5, 0), (200, -30, 25), (200, 20, -40), (380, 60, 10)])
def test_position(robot, number, distance, left, turn):  # noqa: F811
    sim = robot._simulator
    clear(sim, *{1, 2, 3} - {number})
    sim.head = DOCK_HEAD
    sim.cubes[KEYS[number]] = [distance, left, math.radians(turn)]
    side = min(look(sim), key=lambda side: abs(side.turn))
    angle = math.radians(turn)
    # Far away, the symbol can be too small to be sure.
    assert side.number == number or (distance > 300 and side.number is None)
    assert side.turn == pytest.approx(turn, abs=6 if distance < 300 else 20)
    assert side.forward + camera_position(sim.head)[0] == pytest.approx(distance - 22.5 * math.cos(angle), rel=0.04)
    assert side.left == pytest.approx(left - 22.5 * math.sin(angle), abs=5)


@pytest.mark.parametrize("number", [1, 2, 3])
@pytest.mark.parametrize("side", SIDES)
def test_symbols(number, side):
    """Every side of every cube is recognized, also when it is small."""
    image = cv2.imread(str(find_images() / f"{number}-{side}.png"), cv2.IMREAD_GRAYSCALE)
    picture = cv2.copyMakeBorder(cv2.resize(image, (32, 32), interpolation=cv2.INTER_AREA), 90, 118, 120, 168,
                                 cv2.BORDER_CONSTANT, value=225)
    assert [found.number for found in CubeFinder(cv2).find(picture, DOCK_HEAD)] == [number]


def test_lens():
    """The robot tells where the middle of its camera is."""
    lens = Lens(300.0, 170.0, 112.0)
    place = (150.0, -20.0, -15.0, 0.2)
    found, error = _locate(project(side_points(*place, FRAME_SIZE), DOCK_HEAD, lens), DOCK_HEAD, lens)
    assert error < 0.01 and list(found) == pytest.approx(place, abs=0.1)


def test_no_cube(robot):  # noqa: F811
    sim = robot._simulator
    clear(sim, 1, 2, 3)
    assert look(sim) == []


@pytest.mark.parametrize("x, y, turn", [(200, 0, 0), (260, 60, 30), (220, -70, -40), (-250, 40, 10)])
def test_pick_up_and_put_down(robot, x, y, turn):  # noqa: F811
    sim = robot._simulator
    clear(sim, 2, 3)
    sim.cubes[KEYS[1]] = [x, y, math.radians(turn)]
    done, runner = [], None
    runner = Runner(robot, on_finished=done.append)
    runner.start(_build([_b("start"), _b("pick_up", WHAT="cube1")]))
    spin(lambda: done, 90)
    assert done == [None] and robot.carrying and sim.carried == KEYS[1]
    done.clear()
    runner.start(_build([_b("start"), _b("put_down")]))
    spin(lambda: done, 20)
    assert not robot.carrying and sim.carried is None


def test_late_pictures(robot):  # noqa: F811
    """Over Wi-Fi, the robot has moved on when a picture arrives."""
    sim = robot._simulator
    clear(sim, 2, 3)
    sim.picture_delay = 0.8
    sim.cubes[KEYS[1]] = [230, 70, math.radians(25)]
    done = []
    Runner(robot, on_finished=done.append).start(_build([_b("start"), _b("pick_up", WHAT="cube")]))
    spin(lambda: done, 40)
    assert sim.carried == KEYS[1]


def test_slow_robot(robot):  # noqa: F811
    """The robot works off wheel commands slowly, so they must not pile up."""
    sim = robot._simulator
    clear(sim, 2, 3)
    sim.command_rate = 10
    sim.cubes[KEYS[1]] = [240, -80, math.radians(-42)]
    done, waiting = [], []
    Runner(robot, on_finished=done.append).start(_build([_b("start"), _b("pick_up", WHAT="cube")]))
    spin(lambda: waiting.append(len(sim.commands)) or done, 60)
    assert sim.carried == KEYS[1]
    assert max(waiting) < 5


def test_gives_up_without_a_cube(robot):  # noqa: F811
    clear(robot._simulator, 1, 2, 3)
    done = []
    Runner(robot, on_finished=done.append).start(_build([_b("start"), _b("pick_up", WHAT="cube")]))
    spin(lambda: done, 60)
    assert done == [None] and not robot.carrying


def test_fetch_example(robot):  # noqa: F811
    state = next(state for _name, state in get_examples() if "robuddy_pick_up" in str(state))
    done = []
    Runner(robot, on_finished=done.append).start(state)
    spin(lambda: done, 120)
    assert done == [None] and robot._simulator.lift < 35
