# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds cubes, faces, colors and movement in Cozmo's camera picture. Everything happens on this device."""

import importlib.util
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from gi.repository import GLib

from .cubes import FOCAL_LENGTH, CubeFinder, CubeSide
from .robot import Pose

log = logging.getLogger(__name__)

MODEL = "face_detection_yunet_2026may.onnx"
HORIZONTAL_VIEW = 58.0      # Degrees that the camera sees from side to side.
FACE_CONFIDENCE = 0.7
# Ranges of hue (0 to 180), with the lowest saturation and brightness. The camera's colors are pale.
HUES = {"red": ((0, 8), (171, 180)), "yellow": ((20, 34),), "green": ((40, 88),), "blue": ((95, 128),)}
MIN_SATURATION, MIN_BRIGHTNESS = 110, 50
MIN_COLOR_AREA = 0.012      # Of the whole picture.
MIN_MOVEMENT_AREA = 0.015
CUBES = {"cube": None, "cube1": 1, "cube2": 2, "cube3": 3}
KEEP_SECONDS = 0.7          # How long something counts as seen after the last picture with it.
SETTLE_SECONDS = 0.5        # After the robot moved, everything in the picture seems to move.


@dataclass
class Detection:
    x: float        # Center, from -1 at the left to 1 at the right.
    y: float        # Center, from -1 at the bottom to 1 at the top.
    box: tuple[int, int, int, int]      # Left, top, right and bottom in pixels.
    time: float = 0.0
    count: int = 1  # In how many pictures in a row.
    side: CubeSide | None = None        # For cubes, the best side in sight.
    sides: tuple[CubeSide, ...] = ()    # For cubes, all sides in sight.
    pose: Pose | None = None            # Of the robot when it took the picture.

    @property
    def angle(self) -> float:
        """Degrees to the right of where the camera looked."""
        return self.x * HORIZONTAL_VIEW / 2

    @property
    def heading(self) -> float:
        """The heading with which the robot faces it, no matter how it moved since the picture."""
        return self.pose.heading - self.angle


def available() -> bool:
    return importlib.util.find_spec("cv2") is not None


def _find_model() -> str:
    here = Path(__file__).parent
    for path in (here.parent / MODEL, here.parent / "third_party" / "yunet" / MODEL):
        if path.exists():
            return str(path)
    raise FileNotFoundError(MODEL)


class Detector:
    """Looks for things in single pictures. Used from one thread."""

    def __init__(self) -> None:
        import cv2
        self.cv2 = cv2
        if hasattr(cv2.utils, "logging"):
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        self._faces = None
        self._previous = None
        self._cubes = None

    def detect(self, image, kinds, moving: bool = False, head: float = 0.0,
               focal: float = FOCAL_LENGTH) -> dict[str, Detection]:
        cv2 = self.cv2
        rgb = np.asarray(image.convert("RGB"))
        height, width = rgb.shape[:2]
        found = {}

        def add(kind, left, top, w, h):
            found[kind] = Detection((left + w / 2) / width * 2 - 1, 1 - (top + h / 2) / height * 2,
                                    (int(left), int(top), int(left + w), int(top + h)))
        if "face" in kinds:
            if not self._faces:
                self._faces = cv2.FaceDetectorYN.create(_find_model(), "", (width, height), FACE_CONFIDENCE)
            self._faces.setInputSize((width, height))
            faces = self._faces.detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))[1]
            if faces is not None and len(faces):
                add("face", *max(faces, key=lambda face: face[2] * face[3])[:4])
        if any(kind in CUBES for kind in kinds):
            self._cubes = self._cubes or CubeFinder(cv2)
            sides = self._cubes.find(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), head, focal)
            # The nearest first. Of two sides of a cube, the one that faces the robot more.
            sides.sort(key=lambda side: side.forward + abs(side.turn))
            for kind in kinds:
                if kind in CUBES:
                    matching = [s for s in sides if CUBES[kind] in (None, s.number)]
                    if matching:
                        side = matching[0]
                        low, high = side.corners.min(axis=0), side.corners.max(axis=0)
                        add(kind, *low, *(high - low))
                        found[kind].side, found[kind].sides = side, tuple(matching)
        if any(kind in HUES for kind in kinds):
            hsv = cv2.cvtColor(cv2.GaussianBlur(rgb, (5, 5), 0), cv2.COLOR_RGB2HSV)
            for kind in kinds:
                if kind in HUES:
                    mask = np.zeros((height, width), np.uint8)
                    for low, high in HUES[kind]:
                        mask |= cv2.inRange(hsv, (low, MIN_SATURATION, MIN_BRIGHTNESS), (high, 255, 255))
                    self._add_largest(kind, mask, MIN_COLOR_AREA, add)
        if "movement" in kinds:
            gray = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (15, 15), 0)
            previous, self._previous = self._previous, None if moving else gray
            if previous is not None and not moving and previous.shape == gray.shape:
                mask = (cv2.absdiff(previous, gray) > 14).astype(np.uint8)
                mask = cv2.dilate(mask, np.ones((9, 9), np.uint8))
                self._add_largest("movement", mask, MIN_MOVEMENT_AREA, add)
        return found

    def _add_largest(self, kind, mask, min_area, add) -> None:
        count, _labels, stats, _centers = self.cv2.connectedComponentsWithStats(mask)
        if count > 1:
            left, top, w, h, area = max(stats[1:], key=lambda s: s[4])
            if area >= min_area * mask.size:
                add(kind, left, top, w, h)


class Watcher:
    """Looks for some kinds of things in the live picture, in a thread of its own."""

    def __init__(self, robot, on_picture=lambda image, detections: None) -> None:
        self.robot = robot
        self.on_picture = on_picture
        self._kinds: frozenset[str] = frozenset()
        self._found: dict[str, Detection] = {}
        self._worker = None
        self._detector = None
        self._busy = False
        self._generation = 0
        self._moved = 0.0
        robot.connect("camera-frame", lambda _r, image: self._on_frame(image))

    def start(self, kinds) -> None:
        self.stop()
        self._kinds = frozenset(kinds)
        if self._kinds:
            self._worker = self._worker or ThreadPoolExecutor(1, thread_name_prefix="vision")
            self._set_camera()

    def stop(self) -> None:
        self._generation += 1
        self._found = {}
        self._moved = 0.0
        if self._kinds:
            self._kinds = frozenset()
            self.robot.set_camera(False, user="vision")

    def _set_camera(self, sharp: bool = False) -> None:
        # Color pictures have only half of the pixels from side to side.
        color = not sharp and any(kind in HUES for kind in self._kinds)
        self.robot.set_camera(True, color=color, user="vision")

    def set_sharp(self, sharp: bool) -> None:
        """Prefer sharp pictures to colors for a while."""
        if self._kinds:
            self._set_camera(sharp)

    def find(self, kind: str, since: float = 0.0) -> Detection | None:
        """Get something that is in the picture now. Two pictures in a row must show it."""
        detection = self._found.get(kind)
        if detection and detection.count >= 2 and detection.time >= max(since, time.monotonic() - KEEP_SECONDS):
            return detection
        return None

    def get_latest(self, kind: str) -> Detection | None:
        """Get the last detection, no matter how old it is."""
        return self._found.get(kind)

    def _on_frame(self, image) -> None:
        now = time.monotonic()
        pose = self.robot.frame_pose
        if pose.moving:
            self._moved = pose.time
        if not self._kinds or self._busy:
            return      # Skip pictures while the last one is not done.
        self._busy = True
        focal = self.robot.focal_length
        kinds, generation, moving = self._kinds, self._generation, 0 <= pose.time - self._moved < SETTLE_SECONDS

        def work():
            found = {}
            try:
                self._detector = self._detector or Detector()
                found = self._detector.detect(image, kinds, moving, pose.head, focal)
            except Exception:
                log.exception("Could not look at the picture")
            GLib.idle_add(self._finish, image, found, now, pose, generation)
        self._worker.submit(work)

    def _finish(self, image, found, taken: float, pose: Pose, generation: int) -> bool:
        self._busy = False
        if generation == self._generation:
            for kind, detection in found.items():
                before = self._found.get(kind)
                detection.time, detection.pose = taken, pose
                if before and taken - before.time < KEEP_SECONDS:
                    detection.count = before.count + 1
                self._found[kind] = detection
            self.on_picture(image, found)
        return GLib.SOURCE_REMOVE
