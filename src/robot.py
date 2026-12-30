# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge between GTK and PyCozmo.

PyCozmo runs its own threads and calls handlers from them. Everything in here that touches the UI
goes through GLib.idle_add(), and everything that can block runs on one worker thread, so the main
loop never waits for the robot.
"""

import logging
import math
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import IntEnum

from gi.repository import GLib, GObject

import numpy as np
import pycozmo
import soundfile
from PIL import Image
from pycozmo import event, protocol_encoder as proto

from .cubes import LENS, Lens

log = logging.getLogger(__name__)

MIN_HEAD = pycozmo.MIN_HEAD_ANGLE.radians
MAX_HEAD = pycozmo.MAX_HEAD_ANGLE.radians
MIN_LIFT = pycozmo.MIN_LIFT_HEIGHT.mm
MAX_LIFT = pycozmo.MAX_LIFT_HEIGHT.mm

TICK_MS = 50            # Motion commands go out at 20 Hz at most.
WHEELS_INTERVAL = 0.12      # Seconds between two wheel commands.
TELEMETRY_TICKS = 4     # The UI gets new readings at 5 Hz. The robot sends 30 per second.
CONNECT_ATTEMPTS = 3
CONNECT_TIMEOUT = 4.0
LOST_TIMEOUT = 4.0      # Seconds without a robot state before the connection counts as lost.
LOW_BATTERY = 3.6
MAX_SOUND_SECONDS = 120

CUBE_TYPES = {
    proto.ObjectType.Block_LIGHTCUBE1: 1,
    proto.ObjectType.Block_LIGHTCUBE2: 2,
    proto.ObjectType.Block_LIGHTCUBE3: 3,
}


class State(IntEnum):
    DISCONNECTED = 0
    CONNECTING = 1
    CONNECTED = 2


class ConnectionFailed(Exception):
    pass


class Cancelled(Exception):
    pass


@dataclass
class Telemetry:
    battery: float = 0.0
    on_charger: bool = False
    charging: bool = False
    picked_up: bool = False
    cliff: bool = False
    head: float = 0.0
    lift: float = 0.0
    x: float = 0.0
    y: float = 0.0
    heading: float = 0.0

    @property
    def battery_low(self) -> bool:
        return 0.0 < self.battery < LOW_BATTERY


@dataclass
class Pose:
    """Where the robot was at a time of its own clock, in mm and degrees. The head is in radians."""
    time: float = 0.0       # Seconds
    x: float = 0.0
    y: float = 0.0
    heading: float = 0.0
    head: float = 0.0
    moving: bool = False


@dataclass
class Cube:
    factory_id: int
    number: int
    object_id: int | None = None
    connecting: bool = field(default=False)


def mix_wheels(x: float, y: float, max_speed: float) -> tuple[float, float]:
    """Turn a stick position (x right, y forward, both -1 to 1) into left and right wheel speeds."""
    turn = x * 0.6
    left, right = y + turn, y - turn
    scale = max(1.0, abs(left), abs(right))
    return left / scale * max_speed, right / scale * max_speed


def light_state(rgb: tuple[int, int, int] | None, effect: str = "solid") -> proto.LightState:
    """Build a light pattern. Durations are in frames of 1/30 s."""
    if rgb is None:
        return pycozmo.lights.off_light
    color = pycozmo.lights.Color(rgb=rgb).to_int16()
    if effect == "blink":
        return proto.LightState(on_color=color, off_color=0, on_frames=10, off_frames=10)
    if effect == "pulse":
        return proto.LightState(on_color=color, off_color=0, on_frames=5, off_frames=5,
                                transition_on_frames=20, transition_off_frames=20)
    return proto.LightState(on_color=color, off_color=color)


def load_sound(path: str) -> list[proto.OutputAudio]:
    """Read any audio file libsndfile understands and encode it for Cozmo's speaker."""
    with soundfile.SoundFile(path) as f:
        rate = f.samplerate
        samples = f.read(MAX_SOUND_SECONDS * rate, dtype="float32", always_2d=True).mean(axis=1)
    if not len(samples):
        raise ValueError("Empty sound file")
    count = max(1, round(len(samples) * pycozmo.audio.SAMPLE_RATE / rate))
    if count != len(samples):
        # Resample in the frequency domain. Cutting the spectrum also removes aliasing.
        spectrum = np.fft.rfft(samples)[:count // 2 + 1]
        samples = np.fft.irfft(spectrum, count) * (count / len(samples))
    pcm = np.clip(samples * 32767, -32768, 32767).astype(np.int16)
    return pycozmo.audio.encode_pcm(pcm)


def make_tone(frequency: float, seconds: float) -> list[proto.OutputAudio]:
    rate = pycozmo.audio.SAMPLE_RATE
    t = np.arange(round(seconds * rate)) / rate
    wave = np.sin(2 * np.pi * frequency * t) + 0.3 * np.sin(4 * np.pi * frequency * t)
    # Fade in and out, as a hard edge clicks.
    envelope = np.minimum(1.0, t / 0.01) * np.minimum(1.0, (seconds - t) / 0.06) * np.exp(-1.5 * t)
    return pycozmo.audio.encode_pcm((wave * envelope * 16000).astype(np.int16))


class Robot(GObject.Object):
    __gtype_name__ = "RobuddyRobot"

    __gsignals__ = {
        "camera-frame": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "telemetry": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "cliff": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "cubes-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "cube-tapped": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "face-reset": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "connection-lost": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    state = GObject.Property(type=int, default=State.DISCONNECTED)
    animations_loaded = GObject.Property(type=bool, default=False)

    def __init__(self) -> None:
        super().__init__()
        self.telemetry = Telemetry()
        self.cubes: dict[int, Cube] = {}
        self.stop_at_edges = True
        self.max_speed = 120.0
        self.animating = False
        self.carrying = False
        self.turn_scale = 1.0       # Real degrees for each degree that the robot reports, from the calibration.
        # Learned while driving: seconds until a command shows an effect, and how far the robot moves
        # for each mm of its wheels, in mm when driving and in degrees when turning.
        self.reaction = 0.4
        self.wheel_effect = {False: 1.0, True: 1.27}
        # Whether the robot follows the orders of order_move(), for driving forward, driving backward and turning.
        self.follows_orders = {"forward": True, "backward": True, "turn": True}
        self._camera_users: dict[str, bool] = {}
        self._camera = (False, False)
        self._cli: pycozmo.Client | None = None
        self._simulator = None
        self._cancel = threading.Event()
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="robuddy")
        self._tick_id = 0
        self._ticks = 0
        self._last_state = 0.0
        self._frame: Image.Image | None = None
        self._frame_time = 0
        self._poses: deque[Pose] = deque(maxlen=90)     # Three seconds.
        self.frame_pose = Pose()
        self.picture_age = 0.0  # Seconds that the last picture took to arrive.
        self._frame_lock = threading.Lock()
        self._reset_motion()

    # Connection

    @property
    def connected(self) -> bool:
        return self.state == State.CONNECTED

    @property
    def simulated(self) -> bool:
        return self._simulator is not None

    def connect_robot(self, done, simulate: bool = False) -> None:
        """Connect in the background. Calls done(error), where error is None on success."""
        if self.state != State.DISCONNECTED:
            return
        self.state = State.CONNECTING
        self._cancel = cancel = threading.Event()

        def work():
            simulator = None
            address = None
            if simulate:
                from .simulator import Simulator
                simulator = Simulator()
                simulator.start()
                address = simulator.address
            try:
                return simulator, self._open(address, cancel)
            except BaseException:
                if simulator:
                    simulator.stop()
                raise

        def finished(result, error):
            if error is None and cancel.is_set():
                simulator, cli = result
                self._submit(lambda: self._close(cli, simulator))
                error = Cancelled()
            if error is not None:
                self.state = State.DISCONNECTED
                done(error)
                return
            self._simulator, self._cli = result
            self._on_connected()
            done(None)

        self._submit(work, finished)

    def cancel_connect(self) -> None:
        self._cancel.set()

    def _open(self, address, cancel: threading.Event) -> pycozmo.Client:
        for _ in range(CONNECT_ATTEMPTS):
            # The first packet can get lost, so start over instead of waiting longer.
            cli = pycozmo.Client(robot_addr=address)
            ready = threading.Event()
            cli.add_handler(event.EvtRobotReady, lambda *_: ready.set())
            cli.start()
            cli.connect()
            deadline = time.monotonic() + CONNECT_TIMEOUT
            while not ready.wait(0.1) and time.monotonic() < deadline and not cancel.is_set():
                pass
            if ready.is_set() and not cancel.is_set():
                return cli
            self._close(cli, None)
            if cancel.is_set():
                raise Cancelled
        raise ConnectionFailed

    @staticmethod
    def _close(cli: pycozmo.Client, simulator) -> None:
        try:
            cli.stop_all_motors()
            cli.disconnect()
            time.sleep(0.15)    # Let the send thread deliver both packets.
        finally:
            cli.stop()
            if simulator:
                simulator.stop()

    def _on_connected(self) -> None:
        cli = self._cli
        self._reset_motion()
        self.animating = False
        self.carrying = False
        self._camera_users = {}
        self._camera = (False, False)
        self.telemetry = Telemetry()
        self.cubes = {}
        self._last_state = time.monotonic()
        cli.add_handler(event.EvtRobotStateUpdated, self._on_state)
        self._poses.clear()
        cli.add_handler(proto.RobotState, self._on_pose)
        cli.add_handler(event.EvtNewRawCameraImage, self._on_image)
        cli.add_handler(event.EvtCliffDetectedChange, self._on_cliff)
        cli.add_handler(event.EvtAnimationCompleted, lambda *_: GLib.idle_add(self._on_animation_completed))
        cli.add_handler(proto.ObjectAvailable, self._on_object_available)
        cli.add_handler(proto.ObjectConnectionState, self._on_object_connection)
        cli.add_handler(proto.ObjectTapped, self._on_object_tapped)
        cli.enable_stop_on_cliff(self.stop_at_edges)
        self.state = State.CONNECTED
        # Cubes can announce themselves before the connection is ready.
        for factory_id, cube in list(cli.available_objects.items()):
            if cube.object_type in CUBE_TYPES:
                self._add_cube(factory_id, CUBE_TYPES[cube.object_type])
        self._tick_id = GLib.timeout_add(TICK_MS, self._tick)

    def disconnect_robot(self, wait: bool = False) -> None:
        """Stop the motors and disconnect. With wait, return only when that has happened."""
        self._cancel.set()
        cli, simulator = self._cli, self._simulator
        self._cli = self._simulator = None
        if self._tick_id:
            GLib.source_remove(self._tick_id)
            self._tick_id = 0
        if cli:
            self._submit(lambda: self._close(cli, simulator))
            self.animations_loaded = False
            self.state = State.DISCONNECTED
        if wait:
            self._worker.shutdown(wait=True)

    def _submit(self, work, finished=None) -> None:
        """Run work() on the worker thread, then finished(result, error) on the main loop."""
        def run():
            result = error = None
            try:
                result = work()
            except Exception as e:
                error = e
                if not isinstance(e, (Cancelled, ConnectionFailed)):
                    log.exception("Robot task failed")
            if finished:
                GLib.idle_add(lambda: finished(result, error) and False)
        self._worker.submit(run)

    # Events. These run on PyCozmo's threads.

    def _on_state(self, cli) -> None:
        self._last_state = time.monotonic()

    def _on_pose(self, cli, pkt) -> None:
        self._poses.append(Pose(
            pkt.timestamp / 1000, pkt.pose_x, pkt.pose_y, math.degrees(pkt.pose_angle_rad), pkt.head_angle_rad,
            bool(pkt.status & pycozmo.RobotStatusFlag.IS_MOVING)))

    def _get_pose(self, taken: int) -> Pose:
        """Find where the robot was when it took a picture. Pictures arrive late, so it has moved since."""
        poses = list(self._poses)
        if not poses:
            return Pose()
        newest = poses[-1].time
        self.picture_age = newest - taken / 1000
        if not taken or not -0.2 < self.picture_age < 2.5:
            self.picture_age = -1.0     # Unknown, so assume a usual delay.
            taken = (newest - 0.25) * 1000
        return min(poses, key=lambda pose: abs(pose.time - taken / 1000))

    def _on_image(self, cli, image: Image.Image) -> None:
        # Keep only the newest frame, so a slow device shows fewer frames instead of old ones.
        with self._frame_lock:
            pending = self._frame is not None
            self._frame = image
            self._frame_time = cli.last_image_timestamp or 0
        if not pending:
            GLib.idle_add(self._emit_frame)

    def _emit_frame(self) -> bool:
        with self._frame_lock:
            image, self._frame = self._frame, None
            taken = self._frame_time
        if image and self.connected:
            self.frame_pose = self._get_pose(taken)
            self.emit("camera-frame", image)
        return GLib.SOURCE_REMOVE

    def _on_cliff(self, cli, detected: bool) -> None:
        def report():
            if self.connected and self.stop_at_edges:
                self._motion_dirty = True
                self.emit("cliff")
        if detected:
            GLib.idle_add(report)

    def _on_object_available(self, cli, pkt) -> None:
        number = CUBE_TYPES.get(proto.ObjectType(pkt.object_type))
        if number is None:
            return

        if pkt.factory_id not in self.cubes:
            GLib.idle_add(self._add_cube, pkt.factory_id, number)

    def _add_cube(self, factory_id: int, number: int) -> bool:
        if factory_id not in self.cubes:
            self.cubes[factory_id] = Cube(factory_id, number)
            self.emit("cubes-changed")
        return GLib.SOURCE_REMOVE

    def _on_object_connection(self, cli, pkt) -> None:
        def update():
            cube = self.cubes.get(pkt.factory_id)
            if cube:
                cube.connecting = False
                cube.object_id = pkt.object_id if pkt.connected else None
                self.emit("cubes-changed")
        GLib.idle_add(update)

    def _on_object_tapped(self, cli, pkt) -> None:
        def report():
            for cube in self.cubes.values():
                if cube.object_id == pkt.object_id:
                    self.emit("cube-tapped", cube.number)
        GLib.idle_add(report)

    # Main loop tick

    def _tick(self) -> bool:
        if time.monotonic() - self._last_state > LOST_TIMEOUT:
            self._tick_id = 0
            self.disconnect_robot()
            self.emit("connection-lost")
            return GLib.SOURCE_REMOVE

        self._ticks += 1
        if self._ticks % TELEMETRY_TICKS == 0:
            self.telemetry = self.read()
            self.emit("telemetry", self.telemetry)
        self._send_motion()
        return GLib.SOURCE_CONTINUE

    def read(self) -> Telemetry:
        """Get the newest readings, without waiting for the next telemetry signal."""
        cli = self._cli
        if not cli:
            return self.telemetry
        return Telemetry(
            battery=cli.battery_voltage,
            on_charger=cli.robot_on_charger,
            charging=cli.robot_charging,
            picked_up=cli.robot_picked_up,
            cliff=self._at_edge(),
            head=cli.head_angle.radians,
            lift=min(1.0, max(0.0, cli.lift_position.ratio)),
            x=cli.pose.position.x,
            y=cli.pose.position.y,
            heading=math.degrees(cli.pose.rotation.angle_z.radians),
        )

    def _at_edge(self) -> bool:
        return bool(self._cli.robot_status & pycozmo.RobotStatusFlag.CLIFF_DETECTED)

    # Motion

    def _reset_motion(self) -> None:
        self._stick = (0.0, 0.0)
        self._wheels = self._wanted_wheels = (0.0, 0.0)
        self._wheels_time = 0.0
        self._motion_dirty = False
        self._lift_target: float | None = None
        self._head_target: float | None = None

    def drive(self, x: float, y: float) -> None:
        """Set the stick position. A release is sent right away, other changes with the next tick."""
        self._stick = (x, y)
        self._motion_dirty = True
        if x == y == 0 and self.connected:
            self._send_motion()

    def _send_motion(self) -> None:
        cli = self._cli
        if self._motion_dirty:
            self._motion_dirty = False
            x, y = self._stick
            if self.stop_at_edges and self._at_edge() and y >= 0:
                # The robot stops by itself at an edge, but would obey the next command to go on.
                # Only let it back away.
                x = y = 0.0
                self._motion_dirty = self._stick != (0.0, 0.0)
            wheels = mix_wheels(x, y, self.max_speed)
            self._wanted_wheels = wheels
        self._send_wheels()
        if self._lift_target is not None:
            cli.set_lift_height(MIN_LIFT + self._lift_target * (MAX_LIFT - MIN_LIFT))
            self._lift_target = None
        if self._head_target is not None:
            cli.set_head_angle(self._head_target)
            self._head_target = None

    def run_wheels(self, left: float, right: float) -> bool:
        """Set the wheel speeds in mm/s, for programs. Returns False if an edge is in the way."""
        if not self._cli:
            return False
        allowed = not (self.stop_at_edges and self._at_edge() and left + right >= 0 and (left or right))
        wheels = (left, right) if allowed else (0.0, 0.0)
        self._wanted_wheels = wheels
        self._send_wheels()
        return allowed

    def order_move(self, distance: float, turn: bool, speed: float) -> bool:
        """Let the robot drive (in mm) or turn (in degrees) by itself, so that it stops in time without us.

        The speed is in mm/s or degrees/s. Returns False if an edge is in the way.
        """
        cli = self._cli
        if not cli or (not turn and distance > 0 and self.stop_at_edges and self._at_edge()):
            return False
        self._wheels = self._wanted_wheels = (0.0, 0.0)
        if turn:
            cli.conn.send(proto.TurnInPlace(
                angle_rad=math.radians(distance), speed_rad_per_sec=math.radians(speed), accel_rad_per_sec2=6.0,
                angle_tolerance_rad=math.radians(1.0), is_absolute=False))
            return True
        now = self.read()
        angle = math.radians(now.heading)
        cli.conn.send(proto.ClearPath())
        cli.conn.send(proto.AppendPathSegLine(
            from_x=now.x, from_y=now.y,
            to_x=now.x + distance * math.cos(angle), to_y=now.y + distance * math.sin(angle),
            speed_mmps=math.copysign(speed, distance), accel_mmps2=150.0, decel_mmps2=150.0))
        cli.conn.send(proto.ExecutePath(event_id=1))
        return True

    def cancel_move(self) -> None:
        """End what order_move() started."""
        if self._cli:
            self._cli.conn.send(proto.ClearPath())
            self._wheels = self._wanted_wheels = (0.0, 0.0)
            self._cli.drive_wheels(0.0, 0.0)

    @property
    def at_edge(self) -> bool:
        return self.stop_at_edges and self._at_edge()

    @property
    def sent_wheels(self) -> tuple[float, float]:
        """The wheel speeds that were sent last."""
        return self._wheels

    def _send_wheels(self) -> None:
        """Send the newest wheel speeds, but not too often.

        The robot works off commands one after another. When they come in faster than that, they pile up, and
        it steers with commands that are more than a second old.
        """
        left, right = self._wanted_wheels
        wheels = (float(round(left)), float(round(right)))
        if wheels == self._wheels:
            return
        now = time.monotonic()
        if any(wheels) and any(self._wheels) and now - self._wheels_time < WHEELS_INTERVAL:
            return      # The next tick sends it.
        self._wheels, self._wheels_time = wheels, now
        self._cli.drive_wheels(*wheels)

    def set_lift(self, ratio: float) -> None:
        self._lift_target = min(1.0, max(0.0, ratio))
        if ratio < 0.3:
            self.carrying = False

    def move_lift_to(self, ratio: float, seconds: float) -> None:
        """Move the lift gently, for cubes."""
        if self._cli:
            self._lift_target = None
            self._cli.set_lift_height(MIN_LIFT + ratio * (MAX_LIFT - MIN_LIFT), duration=seconds)

    def set_head(self, radians: float) -> None:
        self._head_target = min(MAX_HEAD, max(MIN_HEAD, radians))

    def move_lift(self, speed: float) -> None:
        if self._cli:
            self._cli.move_lift(speed)

    def move_head(self, speed: float) -> None:
        if self._cli:
            self._cli.move_head(speed)

    def stop_everything(self) -> None:
        """Stop the motors, the animation and the sound."""
        if self._cli:
            self._reset_motion()
            self.animating = False
            self._cli.cancel_anim()
            self._cli.stop_all_motors()

    def leave_charger(self) -> None:
        """Drive forward until the robot is off its charger, plus a little."""
        cli = self._cli
        if not cli:
            return

        def work():
            cli.drive_wheels(60.0, 60.0)
            deadline = time.monotonic() + 5.0
            while cli.robot_on_charger and time.monotonic() < deadline and cli is self._cli:
                time.sleep(0.05)
            if not cli.robot_on_charger and cli is self._cli:
                time.sleep(1.5)
            cli.stop_all_motors()
        self._submit(work)

    def set_stop_at_edges(self, enabled: bool) -> None:
        self.stop_at_edges = enabled
        self._motion_dirty = True
        if self._cli:
            self._cli.enable_stop_on_cliff(enabled)

    # Camera

    @property
    def lens(self) -> Lens:
        """The focal length and the middle of this robot's camera. Each camera was measured in the factory."""
        config = self._cli.camera_config if self._cli else None
        if not config or config.width != 320:
            return LENS
        lens = Lens(config.focal_length.x, config.center.x, config.center.y)
        good = 230 < lens.focal < 350 and abs(lens.x - LENS.x) < 40 and abs(lens.y - LENS.y) < 40
        return lens if good else LENS

    def set_camera(self, enabled: bool, color: bool = False, user: str = "drive") -> None:
        """Say whether one part of the app needs the camera. It runs while any part does."""
        if enabled:
            self._camera_users[user] = color
        else:
            self._camera_users.pop(user, None)
        wanted = (bool(self._camera_users), any(self._camera_users.values()))
        if self._cli and wanted != self._camera:
            self._camera = wanted
            self._cli.enable_camera(*wanted)

    @property
    def moving(self) -> bool:
        """Whether the wheels, the head or the lift move."""
        return bool(self._cli and self._cli.robot_status & pycozmo.RobotStatusFlag.IS_MOVING)

    def set_head_light(self, enabled: bool) -> None:
        if self._cli:
            self._cli.set_head_light(enabled)

    # Face, sound and animations

    def show_face(self, image: Image.Image | None) -> None:
        """Show a 128x64 image on the face, or go back to the automatic face."""
        if not self._cli:
            return
        if image is None:
            self._cli.clear_screen()
        else:
            # The display shows every other line.
            self._cli.display_image(image.crop((0, 0, 128, 64)).resize((128, 32), Image.Resampling.NEAREST))

    def set_volume(self, fraction: float) -> None:
        if self._cli:
            self._cli.set_volume(round(min(1.0, max(0.0, fraction)) * 65535))

    def play_sound(self, path: str, done) -> None:
        cli = self._cli
        self._submit(lambda: cli.anim_controller.play_audio(load_sound(path)),
                     lambda _result, error: done(error))

    def load_animations(self, done) -> None:
        cli = self._cli

        def finished(_result, error):
            if cli is self._cli:
                self.animations_loaded = error is None
                done(error)
        self._submit(cli.load_anims, finished)

    @property
    def animation_names(self) -> list[str]:
        return sorted(self._cli.anim_names) if self._cli else []

    def play_animation(self, name: str, done) -> None:
        cli = self._cli

        def work():
            # An expression that stays on would leave the face blank after the animation.
            cli.clear_screen()
            cli.play_anim(name)
        def finished(_result, error):
            if error:
                self.animating = False
            done(error)
        self._reset_motion()
        self.animating = True
        self.emit("face-reset")
        self._submit(work, finished)

    def _on_animation_completed(self) -> bool:
        self.animating = False
        return GLib.SOURCE_REMOVE

    def play_tone(self, frequency: float, seconds: float) -> None:
        """Play a soft note on Cozmo's speaker."""
        if self._cli:
            self._cli.anim_controller.play_audio(make_tone(frequency, seconds))

    # Lights

    def set_backpack(self, rgb, effect: str) -> None:
        if self._cli:
            self._cli.set_all_backpack_lights(light_state(rgb, effect))

    def connect_cube(self, cube: Cube) -> None:
        if self._cli:
            cube.connecting = True
            self._cli.conn.send(proto.ObjectConnect(factory_id=cube.factory_id, object_id=cube.number - 1))
            self.emit("cubes-changed")

            def give_up():
                if cube.connecting:
                    cube.connecting = False
                    self.emit("cubes-changed")
            GLib.timeout_add_seconds(10, lambda: give_up() or GLib.SOURCE_REMOVE)

    def set_cube(self, cube: Cube, rgb, effect: str) -> None:
        if self._cli and cube.object_id is not None:
            self._cli.conn.send(proto.CubeId(object_id=cube.object_id))
            self._cli.conn.send(proto.CubeLights(states=(light_state(rgb, effect),) * 4))

    # Information

    def get_details(self) -> dict[str, str]:
        cli = self._cli
        if not cli:
            return {}
        return {
            "firmware": str((cli.robot_fw_sig or {}).get("version", "")),
            "serial": f"{cli.serial_number:08x}" if cli.serial_number else "",
        }
