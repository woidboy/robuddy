<img src="data/icons/hicolor/scalable/apps/robuddy.svg" width="128" align="left" alt="">

# Robuddy

[![CI](https://github.com/woidboy/robuddy/actions/workflows/ci.yml/badge.svg)](https://github.com/woidboy/robuddy/actions/workflows/ci.yml)

<br clear="left">

A GNOME app that controls an Anki/DDL Cozmo robot from a desktop or a Linux phone. It uses GTK 4,
libadwaita and [PyCozmo](https://github.com/zayfod/pycozmo), so it needs no Anki app and no account.

- **Drive**: touch stick, mouse or keyboard, with the camera picture, lift and head
- **Faces**: 24 expressions, and any text on the display
- **Play**: sound files, and Cozmo's original animations with their sounds
- **Lights**: backpack and cubes
- **Code**: build programs from blocks, for kids and everyone else, with [Blockly](https://www.blockly.com).
  Programs can react to cubes, faces, colors and movement in the camera picture, and Cozmo can find a cube,
  pick it up and put it down. Pictures never leave the device.

In English and German. The app follows the language of the system, or choose one in the main menu.

| Desktop | Phone |
| --- | --- |
| ![Driving on a desktop](data/screenshots/drive.png) | ![Driving on a phone](data/screenshots/phone.png) |
| ![A block program](data/screenshots/code.png) | |

The pictures show the built-in simulator. The app also works with a real Cozmo. Reports are welcome.

## Install

Download a Flatpak bundle from the [Releases page](https://github.com/woidboy/robuddy/releases):
`robuddy-vX.Y.Z-aarch64.flatpak` for phones and ARM computers, or `robuddy-vX.Y.Z-x86_64.flatpak` for
most PCs. Then install it:

```sh
flatpak install --user ./robuddy-v0.3.0-x86_64.flatpak
```

The GNOME runtime comes from [Flathub](https://flathub.org/setup), so set up Flathub first.

## Build it

```sh
git clone https://github.com/woidboy/robuddy
cd robuddy
```

With [GNOME Builder](https://apps.gnome.org/Builder/), open this folder and press Run. Or in a terminal:

```sh
flatpak remote-add --if-not-exists --user flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user flathub org.flatpak.Builder
flatpak run org.flatpak.Builder --user --install --install-deps-from=flathub --force-clean _build io.github.woidboy.Robuddy.json
flatpak run io.github.woidboy.Robuddy
```

`flatpak run io.github.woidboy.Robuddy --simulate` starts with a simulated robot. "Try Without a Robot" does the same.

## Connect to the robot

1. Put Cozmo on the charger, or press its button.
2. Raise the lift by hand and lower it again. The Wi-Fi password appears on the face.
3. Join the Wi-Fi network that starts with `Cozmo_`, then press Connect.

Cozmo's network has no internet. For the original animations, use "Animations and Sounds…" in the menu
**before** you join it. That download is 470 MB and comes from the archive that PyCozmo uses.

If the connection fails although the Wi-Fi works, check for a VPN or a firewall that blocks UDP to 172.31.1.1:5551.

## Keyboard

| Keys | Action |
| --- | --- |
| W A S D, or the arrow keys while the stick has the focus | Drive |
| R / F | Lift up / down |
| T / G | Head up / down |
| Esc | Stop motors, animation and sound |
| Ctrl+Enter | Run or stop the block program |
| Alt+1 to Alt+5 | Switch page |

## Code

| File | Purpose |
| --- | --- |
| `src/robot.py` | The only file that talks to the robot. Moves PyCozmo's threads and events to the GTK main loop. |
| `src/simulator.py` | A simulated Cozmo that speaks the real protocol over UDP |
| `src/window.*`, `src/*_page.*` | One Blueprint file and one Python file for each view |
| `src/code_page.py`, `src/editor/` | The block editor: a web view with Blockly, which works offline |
| `src/blocks.py`, `src/examples.py` | The blocks and the example programs |
| `src/program.py` | Runs block programs. Has the speeds and tolerances for exact driving. |
| `src/cubes.py` | Finds the cubes and measures where they are, from the frames on their sides. `data/cubes` has the symbols of all six sides. |
| `src/vision.py` | Finds faces, colors and movement in the camera picture, with OpenCV |
| `po/` | Translations. `po/de.po` is the German one. |
| `src/joystick.py` | The stick widget |
| `src/resources.py` | Download of the original animations |

Run the tests with `python3 -m pytest` where PyCozmo and PyGObject are installed. They use the simulator.

PyCozmo's release on PyPI is from 2020, so the Flatpak uses a pinned commit from its repository.
Outside of Flatpak: `pip install git+https://github.com/zayfod/pycozmo`

## Release

Every push to `main` builds test bundles, which you can download from the run on the Actions tab. To
publish a release, update the version in `meson.build`, `NEWS` and `data/robuddy.metainfo.xml.in`,
commit, and push a tag such as `v0.1.0`. This publishes the source tarball and both bundles.

## Credits

- [PyCozmo](https://github.com/zayfod/pycozmo) by Kaloyan Tenchov talks to the robot.
- [Blockly](https://github.com/RaspberryPiFoundation/blockly) by the Raspberry Pi Foundation and Google is the block editor.
- The app and its icon were made with the help of AI ([Claude](https://claude.ai), by Anthropic).

## License

GPL-3.0-or-later. PyCozmo is under the MIT license. Blockly, in `third_party/blockly`, is under the Apache License 2.0,
and the face detection model YuNet, in `third_party/yunet`, under the MIT license. This project is not affiliated with the makers of Cozmo.
