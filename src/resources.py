# SPDX-License-Identifier: GPL-3.0-or-later
"""Download of the original Cozmo app's resources, which hold its animations and sounds."""

import os
import shutil
import urllib.request
from pathlib import Path

from pycozmo import util
from pycozmo.tools import resources as upstream


class Cancelled(Exception):
    pass


def available() -> bool:
    return (util.get_cozmo_asset_dir() / "resources.txt").exists()


def install(progress, cancel) -> None:
    """Download and unpack the resources from the archive that PyCozmo uses.

    progress(fraction) is called while downloading, and progress(None) while unpacking. cancel is a
    threading.Event. Everything is prepared in a temporary directory, so an interrupted download
    never looks like a finished one.
    """
    target = util.get_cozmo_asset_dir()
    staging = target.parent / "download"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        archive = staging / "obb.zip"
        _download(upstream.OBB_URL, archive, progress, cancel)
        progress(None)
        _extract(archive, staging / "obb", cancel)
        archive.unlink()
        _extract(staging / "obb/Android/obb/com.anki.cozmo/main.1204.com.anki.cozmo.obb", staging, cancel)
        shutil.rmtree(staging / "obb")
        sound = staging / "assets/cozmo_resources/sound"
        _extract(sound / "AudioAssets.zip", sound, cancel)
        # Without the codebooks, animations still play, but mostly without sound.
        upstream.download_codebooks(staging / "assets/wwise" / util.get_wwise_codebooks_path().name)
        shutil.rmtree(target, ignore_errors=True)
        os.replace(staging / "assets", target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _download(url: str, path: Path, progress, cancel) -> None:
    with urllib.request.urlopen(url, timeout=30) as response, open(path, "wb") as f:
        total = int(response.headers.get("Content-Length") or 0)
        received = 0
        while data := response.read(1 << 18):
            if cancel.is_set():
                raise Cancelled
            f.write(data)
            received += len(data)
            if total:
                progress(received / total)
    if total and received != total:
        raise OSError("The download is incomplete")


def _extract(archive: Path, target: Path, cancel) -> None:
    if cancel.is_set():
        raise Cancelled
    if not upstream.extract(archive, target):
        raise OSError(f"Could not unpack {archive.name}")
