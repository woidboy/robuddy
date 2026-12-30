"""End-to-end tests of the robot layer, over a real socket to the simulated robot."""

import time

import numpy as np
import pytest
import soundfile
from gi.repository import GLib
from pycozmo import protocol_encoder as proto

from robuddy.robot import MAX_HEAD, Robot, State, light_state, load_sound, mix_wheels


def spin(condition, timeout=6.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "Timed out"
        GLib.MainContext.default().iteration(False)
        time.sleep(0.005)


def wait(seconds):
    end = time.monotonic() + seconds
    spin(lambda: time.monotonic() > end)


@pytest.fixture
def robot():
    robot = Robot()
    result = []
    robot.connect_robot(result.append, simulate=True)
    spin(lambda: result)
    assert result == [None]
    yield robot
    robot.disconnect_robot(wait=True)


def sent(robot, kind):
    return [p for p in robot._simulator.received if isinstance(p, kind)]


def test_mix_wheels():
    assert mix_wheels(0, 1, 100) == (100, 100)
    assert mix_wheels(0, 0, 100) == (0, 0)
    left, right = mix_wheels(1, 0, 100)
    assert left == -right > 0
    assert max(map(abs, mix_wheels(1, 1, 100))) == 100


def test_drive_and_release(robot):
    sim = robot._simulator
    robot.drive(0, 1)
    spin(lambda: sim.x > 30)
    robot.drive(0, 0)
    spin(lambda: sim.wheels == [0, 0])


def test_motion_commands_are_rate_limited(robot):
    start = time.monotonic()
    for i in range(200):
        robot.drive(0, 0.5 + i / 1000)
        wait(0.002)
    assert len(sent(robot, proto.DriveWheels)) <= (time.monotonic() - start) * 20 + 2


def test_stops_at_edge_and_only_backs_away(robot):
    sim = robot._simulator
    cliffs = []
    robot.connect("cliff", lambda *_: cliffs.append(1))
    sim.x = 520
    robot.drive(0, 1)
    spin(lambda: cliffs)
    # Moving the stick must not push the robot over the edge.
    for y in (0.9, 0.8, 1.0):
        robot.drive(0.1, y)
        wait(0.1)
    assert sim.x < 600
    x = sim.x
    robot.drive(0, -1)
    spin(lambda: sim.x < x - 30)


def test_lift_and_head(robot):
    robot.set_lift(1.0)
    robot.set_head(10)
    spin(lambda: robot.telemetry.lift > 0.98 and robot.telemetry.head > MAX_HEAD - 0.02)


def test_stop_everything(robot):
    robot.drive(0, 1)
    spin(lambda: any(robot._simulator.wheels))
    robot.stop_everything()
    spin(lambda: sent(robot, proto.StopAllMotors))
    wait(0.6)
    assert robot._simulator.wheels == [0, 0]


def test_leave_charger(robot):
    spin(lambda: robot.telemetry.on_charger)
    robot.leave_charger()
    spin(lambda: not robot.telemetry.on_charger)


def test_camera(robot):
    frames = []
    robot.connect("camera-frame", lambda _r, image: frames.append(image))
    robot.set_camera(True, color=True)
    spin(lambda: len(frames) > 5)
    assert frames[-1].size == (320, 240)


def test_cubes(robot):
    spin(lambda: len(robot.cubes) == 3)
    cube = next(iter(robot.cubes.values()))
    robot.connect_cube(cube)
    spin(lambda: cube.object_id is not None)
    robot.set_cube(cube, (255, 0, 0), "solid")
    spin(lambda: sent(robot, proto.CubeLights))
    taps = []
    robot.connect("cube-tapped", lambda _r, number: taps.append(number))
    robot._simulator.send(proto.ObjectTapped(object_id=cube.object_id, num_taps=1))
    spin(lambda: taps == [cube.number])


def test_connection_lost(robot):
    lost = []
    robot.connect("connection-lost", lambda *_: lost.append(1))
    robot._simulator.running = False
    spin(lambda: lost, timeout=8)
    assert robot.state == State.DISCONNECTED


def test_cancel_connect():
    robot = Robot()
    result = []
    robot.connect_robot(result.append)
    robot.cancel_connect()
    spin(lambda: result)
    assert result[0] is not None and robot.state == State.DISCONNECTED
    robot.disconnect_robot(wait=True)


def test_reconnect():
    robot = Robot()
    for _ in range(2):
        result = []
        robot.connect_robot(result.append, simulate=True)
        spin(lambda: result)
        assert result == [None]
        robot.disconnect_robot()
    robot.disconnect_robot(wait=True)


def test_light_state():
    assert light_state(None).on_color == 0
    assert light_state((255, 0, 0)).on_color == light_state((255, 0, 0)).off_color == 0x7C00
    assert light_state((0, 0, 255), "blink").off_color == 0


@pytest.mark.parametrize("rate", [8000, 22320, 44100, 48000])
def test_load_sound(tmp_path, rate):
    t = np.arange(rate) / rate
    path = str(tmp_path / "tone.wav")
    soundfile.write(path, np.stack([np.sin(2 * np.pi * 440 * t) * 0.5] * 2, axis=1), rate)
    packets = load_sound(path)
    assert len(packets) == 30       # One second.
