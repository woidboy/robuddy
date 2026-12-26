# SPDX-License-Identifier: GPL-3.0-or-later
"""A simulated Cozmo that speaks the real protocol over a local socket.

It lets you try the app and run the tests without a robot. It simulates movement, the camera, the
charger, table edges and three cubes. It is not an exact model of the firmware.
"""

import io
import json
import math
import threading
import time

import pycozmo
from PIL import Image, ImageDraw
from pycozmo import protocol_encoder as proto
from pycozmo.frame import Frame
from pycozmo.protocol_declaration import MAX_SEQ, FrameType

TABLE = 600.0           # Half the width of the table, in mm.
CHARGER = 90.0          # The robot starts on the charger and leaves it after this distance.
CHUNK = 1000
FOCAL = 290.0
BALL = (520.0, 15.0, 80.0)               # Position and size of a red ball.
# Position, height above the camera, and size of the faces. One is only in sight when Cozmo looks up.
FACES = ((620.0, 230.0, 130.0, 150.0), (620.0, -150.0, 480.0, 150.0))
CUBES = {
    0x1001: (proto.ObjectType.Block_LIGHTCUBE1, 380, 90, (224, 27, 36)),
    0x1002: (proto.ObjectType.Block_LIGHTCUBE2, 460, -130, (46, 194, 126)),
    0x1003: (proto.ObjectType.Block_LIGHTCUBE3, -300, 280, (53, 132, 228)),
}


def draw_face(size: int) -> Image.Image:
    """Draw a simple face, which the face detection recognizes."""
    image = Image.new("RGBA", (size, round(size * 1.3)))
    draw = ImageDraw.Draw(image)
    scale = size / 100

    def ellipse(box, color):
        draw.ellipse([v * scale for v in box], fill=color)
    hair, skin = (70, 45, 30), (232, 190, 160)
    ellipse((0, 0, 100, 95), hair)
    ellipse((8, 14, 92, 128), skin)
    draw.pieslice([v * scale for v in (6, 2, 94, 80)], 180, 360, fill=hair)
    for x in (32, 68):
        ellipse((x - 11, 57, x + 11, 69), (250, 250, 250))
        ellipse((x - 6, 57, x + 6, 69), (60, 40, 30))
        draw.line([v * scale for v in (x - 13, 49, x + 13, 48)], fill=hair, width=max(1, int(4 * scale)))
    draw.line([v * scale for v in (50, 62, 46, 86, 55, 87)], fill=(190, 140, 115), width=max(1, int(3 * scale)))
    draw.chord([v * scale for v in (33, 88, 67, 110)], 10, 170, fill=(180, 70, 70))
    return image


class Simulator(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True, name="Simulator")
        self.conn = pycozmo.conn.Connection(("127.0.0.1", 0), server=True)
        self.address = self.conn.sock.getsockname()
        self.running = True
        self.ready = False
        self.received: list = []        # Every command except the steady animation stream.
        self.x = self.y = self.heading = 0.0
        self.wheels = [0.0, 0.0]
        self.target_wheels = [0.0, 0.0]
        self.head = self.target_head = 0.0
        self.lift = self.target_lift = pycozmo.MIN_LIFT_HEIGHT.mm
        self.head_speed = self.lift_speed = 0.0
        self.battery = 3.95
        self.stop_on_cliff = False
        self.at_edge = False
        self.camera = self.color = False
        self.face: bytes | None = None
        self.image_id = 0

        handlers = {
            proto.Connect: self.on_connect,
            proto.Disconnect: self.on_disconnect,
            proto.Enable: self.on_enable,
            proto.SyncTime: self.on_sync,
            proto.DriveWheels: self.on_drive,
            proto.StopAllMotors: self.on_stop,
            proto.SetHeadAngle: self.on_head,
            proto.MoveHead: lambda c, p: setattr(self, "head_speed", p.speed_rad_per_sec),
            proto.SetLiftHeight: self.on_lift,
            proto.MoveLift: lambda c, p: setattr(self, "lift_speed", p.speed_rad_per_sec),
            proto.EnableStopOnCliff: lambda c, p: setattr(self, "stop_on_cliff", p.enable),
            proto.EnableCamera: self.on_camera,
            proto.EnableColorImages: lambda c, p: setattr(self, "color", p.enable),
            proto.DisplayImage: lambda c, p: setattr(self, "face", bytes(p.image)),
            proto.ObjectConnect: self.on_object_connect,
            proto.StartAnimation: lambda c, p: self.send(proto.AnimationStarted(anim_id=p.anim_id)),
            proto.EndAnimation: lambda c, p: self.send(proto.AnimationEnded()),
        }
        for packet, handler in handlers.items():
            self.conn.add_handler(packet, handler)
        self.conn.add_handler(pycozmo.event.EvtPacketReceived, self.on_packet)
        self.conn._on_ping = lambda conn, pkt: self.send(pkt)

    # Life cycle

    def start(self) -> None:
        self.conn.start()
        super().start()

    def stop(self) -> None:
        self.running = False
        self.join()
        self.conn.stop()

    def send(self, pkt) -> None:
        if not pkt.is_oob():
            self.conn.send(pkt)
            return
        # The robot sends events outside of the numbered sequence, in frames that repeat the last
        # sequence number. PyCozmo's server connection would number them.
        thread = self.conn.send_thread
        with thread.lock:
            following, ack = thread.window.next_seq, thread.last_ack
        frame = Frame(FrameType.ROBOT, following, (following - 1) % MAX_SEQ, ack, [pkt])
        thread._send_raw_frame(frame.to_bytes())

    # Commands

    def on_packet(self, pkt) -> None:
        if not isinstance(pkt, (proto.OutputSilence, proto.DisplayImage, proto.Ping, proto.OutputAudio)):
            self.received.append(pkt)

    def on_connect(self, conn, pkt) -> None:
        self.send(proto.HardwareInfo(serial_number_head=0x51))
        signature = {"version": pycozmo.protocol_declaration.FIRMWARE_VERSION, "build": "SIMULATOR"}
        self.send(proto.FirmwareSignature(signature=json.dumps(signature)))

    def on_disconnect(self, conn, pkt) -> None:
        self.ready = self.camera = False
        self.on_stop(conn, pkt)

    def on_enable(self, conn, pkt) -> None:
        if not self.ready:
            self.ready = True
            self.send(proto.BodyInfo(serial_number=0x51C0, body_hw_version=5, body_color=proto.BodyColor.WHITE_v15))

    def on_sync(self, conn, pkt) -> None:
        for factory_id, (kind, *_rest) in CUBES.items():
            self.send(proto.ObjectAvailable(factory_id=factory_id, object_type=kind, rssi=-50))

    def on_drive(self, conn, pkt) -> None:
        self.target_wheels = [pkt.lwheel_speed_mmps, pkt.rwheel_speed_mmps]

    def on_stop(self, conn, pkt) -> None:
        self.target_wheels = [0.0, 0.0]
        self.head_speed = self.lift_speed = 0.0
        self.target_head, self.target_lift = self.head, self.lift

    def on_head(self, conn, pkt) -> None:
        self.head_speed, self.target_head = 0.0, pkt.angle_rad

    def on_lift(self, conn, pkt) -> None:
        self.lift_speed, self.target_lift = 0.0, pkt.height_mm

    def on_camera(self, conn, pkt) -> None:
        self.camera = proto.ImageSendMode(pkt.image_send_mode) == proto.ImageSendMode.Stream

    def on_object_connect(self, conn, pkt) -> None:
        kind = CUBES[pkt.factory_id][0]
        self.send(proto.ObjectConnectionState(
            object_id=pkt.object_id, factory_id=pkt.factory_id, object_type=kind, connected=True))

    # World

    @property
    def on_charger(self) -> bool:
        return math.hypot(self.x, self.y) < CHARGER

    def run(self) -> None:
        period = 1 / 30
        frame = 0
        while self.running:
            if self.ready:
                self.step(period)
                self.send_state()
                if self.camera and frame % 2 == 0:
                    self.send_image()
                frame += 1
            time.sleep(period)

    @staticmethod
    def approach(value: float, target: float, step: float) -> float:
        return target if abs(target - value) <= step else value + math.copysign(step, target - value)

    def step(self, dt: float) -> None:
        for i in range(2):
            self.wheels[i] = self.approach(self.wheels[i], self.target_wheels[i], 900 * dt)
        left, right = self.wheels
        speed = (left + right) / 2
        self.heading += (right - left) / pycozmo.TRACK_WIDTH.mm * dt * 0.5
        self.x += speed * math.cos(self.heading) * dt
        self.y += speed * math.sin(self.heading) * dt

        # The cliff sensor is under the front of the robot.
        front_x = self.x + 40 * math.cos(self.heading)
        front_y = self.y + 40 * math.sin(self.heading)
        at_edge = max(abs(front_x), abs(front_y)) > TABLE
        if at_edge and not self.at_edge and self.stop_on_cliff:
            self.wheels = [0.0, 0.0]
            self.target_wheels = [0.0, 0.0]
        self.at_edge = at_edge

        if self.head_speed:
            self.target_head = self.head + self.head_speed
        self.head = self.approach(self.head, self.target_head, 3.0 * dt)
        self.head = min(pycozmo.MAX_HEAD_ANGLE.radians, max(pycozmo.MIN_HEAD_ANGLE.radians, self.head))
        if self.lift_speed:
            self.target_lift = self.lift + self.lift_speed * 60
        self.lift = self.approach(self.lift, self.target_lift, 150 * dt)
        self.lift = min(pycozmo.MAX_LIFT_HEIGHT.mm, max(pycozmo.MIN_LIFT_HEIGHT.mm, self.lift))

    def send_state(self) -> None:
        flags = pycozmo.RobotStatusFlag
        status = 0
        if self.on_charger:
            status |= flags.IS_ON_CHARGER | flags.IS_CHARGING
        if self.at_edge:
            status |= flags.CLIFF_DETECTED
        if abs(self.head - self.target_head) > 0.01 or abs(self.lift - self.target_lift) > 1:
            status |= flags.IS_MOVING
        if any(self.wheels):
            status |= flags.IS_MOVING | flags.ARE_WHEELS_MOVING
        lift = pycozmo.robot.LiftPosition(height=pycozmo.util.Distance(mm=self.lift))
        self.send(proto.RobotState(
            pose_origin_id=1, pose_x=self.x, pose_y=self.y,
            pose_angle_rad=math.remainder(self.heading, math.tau),
            lwheel_speed_mmps=self.wheels[0], rwheel_speed_mmps=self.wheels[1],
            head_angle_rad=self.head, lift_angle_rad=lift.angle.radians,
            accel_x=9806.65 * math.sin(self.head), accel_z=9806.65 * math.cos(self.head),
            battery_voltage=self.battery, status=status, cliff_data_raw=(800, 0, 0, 0)))

    # Camera

    def render(self) -> Image.Image:
        image = Image.new("RGB", (320, 240), (152, 193, 217))
        draw = ImageDraw.Draw(image)
        horizon = 120 + FOCAL * math.tan(self.head)
        edge = horizon + 14
        if horizon < 240:
            draw.rectangle((0, horizon, 320, 240), fill=(94, 92, 100))
        if edge < 240:
            draw.rectangle((0, edge, 320, 240), fill=(205, 171, 143))

        for face_x, face_y, height, width in FACES:
            dx, dy = face_x - self.x, face_y - self.y
            depth = dx * math.cos(self.heading) + dy * math.sin(self.heading)
            side = dx * math.sin(self.heading) - dy * math.cos(self.heading)
            size = int(FOCAL / depth * width) if depth > 150 else 0
            if size > 8:
                face = draw_face(size)
                center = (160 + side * FOCAL / depth, horizon - height * FOCAL / depth)
                image.paste(face, (int(center[0] - size / 2), int(center[1] - face.height / 2)), face)
        dx, dy = BALL[0] - self.x, BALL[1] - self.y
        depth = dx * math.cos(self.heading) + dy * math.sin(self.heading)
        if depth > 60:
            x = 160 + (dx * math.sin(self.heading) - dy * math.cos(self.heading)) * FOCAL / depth
            size, bottom = BALL[2] * FOCAL / depth, horizon + 40 * FOCAL / depth
            draw.ellipse((x - size / 2, bottom - size, x + size / 2, bottom), fill=(210, 30, 40))

        cubes = []
        for kind, cx, cy, color in CUBES.values():
            dx, dy = cx - self.x, cy - self.y
            depth = dx * math.cos(self.heading) + dy * math.sin(self.heading)
            side = dx * math.sin(self.heading) - dy * math.cos(self.heading)
            if depth > 40:
                cubes.append((depth, side, color))
        for depth, side, color in sorted(cubes, reverse=True):
            scale = FOCAL / depth
            x, bottom, size = 160 + side * scale, horizon + 40 * scale, 44 * scale
            box = (x - size / 2, bottom - size, x + size / 2, bottom)
            draw.rounded_rectangle(box, size * 0.12, fill=(61, 56, 70), outline=color, width=max(1, int(size * 0.12)))

        # The arm of the lift crosses the picture when it is halfway up.
        lift = horizon - (self.lift - 49) * 6
        draw.rectangle((60, lift - 10, 260, lift + 10), fill=(36, 31, 49))
        return image if self.color else image.convert("L")

    def send_image(self) -> None:
        buffer = io.BytesIO()
        self.render().save(buffer, "JPEG", quality=60)
        data = buffer.getvalue()
        chunks = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)]
        self.image_id = (self.image_id + 1) % 0xFFFF
        for i, chunk in enumerate(chunks):
            self.send(proto.ImageChunk(
                frame_timestamp=1, image_id=self.image_id, image_encoding=proto.ImageEncoding.JPEGColor,
                image_resolution=proto.ImageResolution.QVGA, image_chunk_count=len(chunks), chunk_id=i, data=chunk))
