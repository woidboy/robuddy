# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds Cozmo's cubes in the camera picture, and works out where they are.

Every side of a cube has a square frame with a symbol. The frame gives the position: its real size is
known, and so is how far the head is tilted, as the cube stands on the same ground as the robot.
"""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import numpy as np

CUBE_SIZE = 45.0
FRAME_SIZE = 25.0           # Outer edge of the frame.
# The joint of the neck, in front of and above the point between the front wheels, and the camera from there.
NECK = (-13.0, 49.0)
CAMERA = (17.5, -8.0)
EDGE_REACH = 2.6            # Pixels to look for an edge on both sides.
MIN_SCORE = 0.72
MIN_MARGIN = 0.05
MAX_ERROR = 1.6             # Pixels between the found corners and those of the best position.
SIDES = ("top", "1", "2", "3", "4", "bottom")


class Lens(NamedTuple):
    """The focal length and the middle of the camera, in pixels of the 320x240 picture."""
    focal: float = 289.0
    x: float = 160.0
    y: float = 120.0


LENS = Lens()       # Unless the robot tells its own.


@dataclass
class CubeSide:
    """A side of a cube that the camera sees, relative to the camera, on the ground."""
    number: int | None      # Which cube, or None if the symbol is not clear.
    forward: float          # Center of the side, in mm.
    left: float
    up: float
    turn: float             # How far to turn left to look straight at this side, in degrees.
    corners: np.ndarray


def camera_position(head: float) -> tuple[float, float]:
    """How far the camera is in front of the robot's center and above the ground, for a head angle."""
    return (NECK[0] + CAMERA[0] * math.cos(head) - CAMERA[1] * math.sin(head),
            NECK[1] + CAMERA[0] * math.sin(head) + CAMERA[1] * math.cos(head))


def project(points: np.ndarray, head: float, lens: Lens = LENS) -> np.ndarray:
    """Pixels for points given as forward, left and up from the camera."""
    forward, left, up = points.T
    depth = forward * math.cos(head) + up * math.sin(head)
    down = forward * math.sin(head) - up * math.cos(head)
    return np.stack([lens.x - left / depth * lens.focal, lens.y + down / depth * lens.focal], axis=1)


def side_points(forward: float, left: float, up: float, turn: float, size: float) -> np.ndarray:
    """The corners of an upright square, from the top left as seen from the robot."""
    right = np.array([math.sin(turn), -math.cos(turn), 0.0]) * size / 2
    top = np.array([0.0, 0.0, size / 2])
    center = np.array([forward, left, up])
    return np.array([center - right + top, center + right + top, center + right - top, center - right - top])


def _locate(corners: np.ndarray, head: float, lens: Lens):
    """Find the position whose picture fits the corners best. Returns it with its error in pixels."""
    size = np.hypot(*(np.roll(corners, -1, axis=0) - corners).T)
    distance = lens.focal * FRAME_SIZE / max(size[1], size[3])
    x, y = (corners.mean(axis=0) - lens[1:]) / lens.focal * distance
    start = [distance * math.cos(head) + y * math.sin(head), -x, distance * math.sin(head) - y * math.cos(head)]
    best, best_error = None, math.inf
    for turn in (-0.6, -0.15, 0.15, 0.6):
        values = np.array([*start, turn])

        def errors(v):
            return (project(side_points(*v, FRAME_SIZE), head, lens) - corners).ravel()
        for _i in range(12):
            now = errors(values)
            steps = np.array([0.1, 0.1, 0.1, 0.001])
            slope = np.stack([(errors(values + step) - now) / step.sum() for step in np.diag(steps)], axis=1)
            change = np.linalg.lstsq(slope, -now, rcond=None)[0]
            change[3] = np.clip(change[3], -0.3, 0.3)
            values = values + change
            if values[0] < 20 or abs(values[3]) > 1.4:
                break
            if np.abs(change[:3]).max() < 0.05 and abs(change[3]) < 0.001:
                break
        else:
            pass
        if values[0] < 20 or abs(values[3]) > 1.4:
            continue
        error = math.sqrt(np.square(errors(values)).mean())
        if error < best_error:
            best, best_error = values, error
    return best, best_error


class CubeTrack:
    """Where one side of a cube is on the ground, from many pictures while the robot moves."""

    PICTURES = 8

    def __init__(self) -> None:
        self._places: list[tuple[float, float, float]] = []
        self._strange = 0
        self.number: int | None = None

    @property
    def is_empty(self) -> bool:
        return not self._places

    def add(self, sides, pose) -> None:
        """Add the sides from a picture, with the position that the robot had when it took it."""
        places = []
        for side in sides:
            heading = math.radians(pose.heading)
            ahead = side.forward + camera_position(pose.head)[0]
            places.append((pose.x + ahead * math.cos(heading) - side.left * math.sin(heading),
                           pose.y + ahead * math.sin(heading) + side.left * math.cos(heading),
                           pose.heading + side.turn, side.number))
        if self._places:
            # Stay with the same side of the same cube.
            x, y, turn = self.get()
            fitting = [p for p in places if math.hypot(p[0] - x, p[1] - y) < 45
                       and abs(math.remainder(p[2] - turn, 360)) < 35]
            if not fitting:
                self._strange += 1
                if self._strange < 5:
                    return
                self._places = []       # The cube was moved.
            else:
                places = fitting
        self._strange = 0
        *place, self.number = places[0]
        self._places = [*self._places, tuple(place)][-self.PICTURES:]

    def get(self) -> tuple[float, float, float]:
        """The center of the side on the ground, and the heading with which to look straight at it."""
        x, y, _turn = np.median(np.array(self._places), axis=0)
        first = self._places[-1][2]
        turn = first + float(np.median([math.remainder(place[2] - first, 360) for place in self._places]))
        return float(x), float(y), turn


def find_images() -> Path:
    here = Path(__file__).parent
    return next(path for path in (here.parent / "cubes", here.parent / "data" / "cubes") if path.exists())


class CubeFinder:
    def __init__(self, cv2) -> None:
        self.cv2 = cv2
        self._symbols = []
        for number in (1, 2, 3):
            for side in SIDES:
                image = cv2.imread(str(find_images() / f"{number}-{side}.png"), cv2.IMREAD_GRAYSCALE)
                image = cv2.resize(image, (64, 64), interpolation=cv2.INTER_AREA)
                for turns in range(4):      # A cube can lie on its side.
                    self._symbols.append((number, self._fingerprint(np.rot90(image, turns).copy())))

    def find(self, gray: np.ndarray, head: float, lens: Lens = LENS) -> list[CubeSide]:
        sides = []
        for corners in self._find_frames(gray):
            number, score = self._identify(self._straighten(gray, corners))
            if score < MIN_SCORE:
                continue
            place, error = _locate(self._sharpen(gray, corners), head, lens)
            if place is None or error > MAX_ERROR:
                continue
            forward, left, up, turn = map(float, place)
            sides.append(CubeSide(number, forward, left, up, math.degrees(turn), corners))
        return sides

    # Frames

    def _find_frames(self, gray: np.ndarray) -> list[np.ndarray]:
        cv2 = self.cv2
        found = []
        large = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        for window, offset in ((31, 7), (63, 10), (101, 12)):
            dark = cv2.adaptiveThreshold(large, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, window, offset)
            contours, tree = cv2.findContours(dark, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
            for i, contour in enumerate(contours):
                if tree[0][i][3] >= 0 or len(contour) < 80:
                    continue
                hull = cv2.convexHull(contour)
                area = cv2.contourArea(hull)
                hole, child = 0.0, tree[0][i][2]
                while child >= 0:
                    hole = max(hole, cv2.contourArea(contours[child]))
                    child = tree[0][child][0]
                # A frame is a dark shape with one big hole.
                if area < 400 or not 0.5 < hole / area < 0.92:
                    continue
                shape = cv2.approxPolyDP(hull, 0.05 * cv2.arcLength(hull, True), True)
                if len(shape) != 4:
                    shape = cv2.boxPoints(cv2.minAreaRect(hull))
                corners = self._refine(contour, self._sort(shape.reshape(4, 2).astype(np.float32)))
                if corners is None:
                    continue
                sizes = np.hypot(*(np.roll(corners, -1, axis=0) - corners).T)
                if sizes.min() < 14 or sizes.max() > 4 * sizes.min():
                    continue
                if not 0.8 < cv2.contourArea(corners) / area < 1.35:
                    continue
                corners = corners / 2
                if all(np.abs(corners - other).max() > 4 for other in found):
                    found.append(corners)
        return found

    @staticmethod
    def _sort(corners: np.ndarray) -> np.ndarray:
        """Clockwise from the top left."""
        x, y = (corners - corners.mean(axis=0)).T
        corners = corners[np.argsort(np.arctan2(y, x))]
        return np.roll(corners, -int(np.argmin(corners.sum(axis=1))), axis=0)

    def _refine(self, contour: np.ndarray, corners: np.ndarray) -> np.ndarray | None:
        """Get exact corners where the lines of the sides cross, as the corners themselves are round."""
        points = contour.reshape(-1, 2).astype(np.float32)
        lines = []
        for i in range(4):
            start, side = corners[i], corners[(i + 1) % 4] - corners[i]
            length = float(np.hypot(*side))
            if length < 5:
                return None
            side = side / length
            along = (points - start) @ side / length
            away = np.abs((points - start) @ np.array([-side[1], side[0]]))
            middle = points[(along > 0.25) & (along < 0.75) & (away < max(2.0, 0.12 * length))]
            if len(middle) < 4:
                return None
            dx, dy, x, y = self.cv2.fitLine(middle, self.cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
            lines.append(np.array([dy, -dx, dx * y - dy * x]))
        result = []
        for i in range(4):
            crossing = np.cross(lines[i - 1], lines[i])
            if abs(crossing[2]) < 1e-6:
                return None
            result.append(crossing[:2] / crossing[2])
        return self._sort(np.array(result, np.float32))

    def _sharpen(self, gray: np.ndarray, corners: np.ndarray) -> np.ndarray:
        """Measure the outer edges of the frame to a fraction of a pixel.

        The angle of a side only shows in how much longer its nearer edge is, and that is less than a pixel.
        """
        cv2 = self.cv2
        smooth = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 0.6)
        steps = np.arange(-EDGE_REACH, EDGE_REACH + 0.01, 0.2)
        result = corners.astype(float)
        for _i in range(2):
            lines = []
            for i in range(4):
                start, side = result[i], result[(i + 1) % 4] - result[i]
                outward = np.array([side[1], -side[0]]) / np.hypot(*side)       # The corners go clockwise.
                points = start + np.linspace(0.17, 0.83, 40)[:, None] * side
                x, y = np.moveaxis(points[:, None] + steps[None, :, None] * outward, 2, 0).astype(np.float32)
                # From the dark frame outward, it gets brighter.
                rise = np.square(np.maximum(np.gradient(cv2.remap(smooth, x, y, cv2.INTER_CUBIC), axis=1), 0))
                total = rise.sum(axis=1)
                clear = total > 1
                if clear.sum() < 10:
                    return corners
                edge = points[clear] + ((rise[clear] @ steps) / total[clear])[:, None] * outward
                dx, dy, x, y = cv2.fitLine(edge.astype(np.float32), cv2.DIST_HUBER, 0, 0.001, 0.001).ravel()
                lines.append(np.array([dy, -dx, dx * y - dy * x], float))
            crossings = np.array([np.cross(lines[i - 1], lines[i]) for i in range(4)])
            if np.abs(crossings[:, 2]).min() < 1e-6:
                return corners
            result = crossings[:, :2] / crossings[:, 2:]
        return result if np.abs(result - corners).max() < EDGE_REACH else corners

    # Symbols

    def _straighten(self, gray: np.ndarray, corners: np.ndarray) -> np.ndarray:
        square = np.array([[0, 0], [64, 0], [64, 64], [0, 64]], np.float32)
        matrix = self.cv2.getPerspectiveTransform(corners.astype(np.float32), square)
        return self.cv2.warpPerspective(gray, matrix, (64, 64), flags=self.cv2.INTER_CUBIC)

    def _fingerprint(self, symbol: np.ndarray) -> np.ndarray:
        inside = self.cv2.GaussianBlur(symbol, (0, 0), 2.5)[9:55, 9:55]
        inside = self.cv2.resize(inside, (24, 24), interpolation=self.cv2.INTER_AREA).astype(np.float32)
        inside -= inside.mean()
        return inside / max(1e-6, float(np.linalg.norm(inside)))

    def _identify(self, symbol: np.ndarray) -> tuple[int | None, float]:
        mark = self._fingerprint(symbol)
        scores = {}
        for number, known in self._symbols:
            scores[number] = max(scores.get(number, -1.0), float((mark * known).sum()))
        (first, best), (_second, second) = sorted(scores.items(), key=lambda item: -item[1])[:2]
        return first if best - second >= MIN_MARGIN else None, best
