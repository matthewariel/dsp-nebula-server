# Third-party notices

This project's own files (scripts, setup page, templates, docs) are under the GPL-3.0-or-later, see [LICENSE](LICENSE).
The image also contains other people's software, unchanged, and it downloads more at the first start.
This file lists both. A copy of it and of `LICENSE` is in the image at `/usr/share/doc/dsp-nebula-server/`.

## Never in the image or in this repository

| What | Owner, licence | How it gets to your server |
|---|---|---|
| Dyson Sphere Program | Youthcat Studio / Gamera Games, proprietary | Steam downloads it with your own account at the first start, into `game/`. |
| Steam client | Valve, proprietary (Steam Subscriber Agreement) | Downloaded from Valve at the first start, into `steam/`. Your sign-in stays in that folder. |

## In the image

The image is built on the Arch Linux base image (`archlinux:base`, pinned by digest in the `Dockerfile`), with
packages from one dated snapshot of the Arch Linux Archive (`ARCH_SNAPSHOT` in the `Dockerfile`). The full
list of packages and versions is in the image at `/usr/share/doc/dsp-nebula-server/packages.txt`, and each
package's licence text at `/usr/share/licenses/<package>/` where Arch ships one.

The packages this project asks for, and their main licences:

| Package | Licence |
|---|---|
| Wine | LGPL-2.1-or-later |
| Xvfb, xdpyinfo (X.Org) | MIT/X11 |
| x11vnc | GPL-2.0-or-later |
| xdotool | BSD-3-Clause |
| ImageMagick | ImageMagick licence |
| Python | PSF-2.0 |
| cabextract | GPL-3.0-or-later |
| UnZip | Info-ZIP |
| rsync | GPL-3.0-or-later |
| procps-ng | GPL-2.0-or-later, LGPL-2.1-or-later |
| iproute2 | GPL-2.0-or-later |
| GnuTLS | LGPL-2.1-or-later |
| DejaVu fonts | Bitstream Vera licence and public domain |
| Liberation fonts | OFL-1.1 |

Installed from their own releases, checked by sha256 (versions in the `Dockerfile`):

| Software | Licence | Source |
|---|---|---|
| noVNC | MPL-2.0 (some files under other free licences, see its `LICENSE.txt` in `/opt/novnc`) | https://github.com/novnc/noVNC |
| websockify | LGPL-3.0 | https://github.com/novnc/websockify |

websockify is installed into its own Python environment at `/opt/websockify`, without pip.

The WebUI's fonts, bundled so the page loads nothing from the internet (in the image at `/opt/dsp-login/fonts/`,
in this repository at `web/fonts/`, each with its licence text next to it). They are the Latin variable-weight
WOFF2 files of the Fontsource packages, unmodified:

| Font | Licence | Licence file | Source |
|---|---|---|---|
| Inter | OFL-1.1 | `inter-OFL.txt` | https://github.com/rsms/inter (via `@fontsource-variable/inter` 5.3.2) |
| Exo 2 | OFL-1.1 | `exo-2-OFL.txt` | https://github.com/googlefonts/Exo-2.0 (via `@fontsource-variable/exo-2` 5.3.1) |
| JetBrains Mono | OFL-1.1 | `jetbrains-mono-OFL.txt` | https://github.com/JetBrains/JetBrainsMono (via `@fontsource-variable/jetbrains-mono` 5.3.1) |

### Source code

All of the above are distributed unmodified. Arch's build files for each package, which name the upstream
source release, are at https://gitlab.archlinux.org/archlinux/packaging/packages, and the binary packages of
the snapshot date at https://archive.archlinux.org/.

**Written offer.** For at least three years after each release of this image, we will give anyone a complete
copy of the corresponding source code of every package in that release that is under the GPL or LGPL, for no
more than the cost of making and sending the copy. Ask by opening an issue in this repository and name the
image tag.

## Downloaded at the first start (not in the image)

The mods come from [Thunderstore](https://thunderstore.io/c/dyson-sphere-program/) into `mods/`. The set the
image is tested with (Nebula 0.9.27 and what it depends on) is checked by sha256 (`bin/dsp-mods`). With
`NEBULA_VERSION` or `MODS` you choose other packages; their licences are their authors'.

| Package | Licence | Source |
|---|---|---|
| nebula-NebulaMultiplayerMod, nebula-NebulaMultiplayerModApi | GPL-3.0 | https://github.com/NebulaModTeam/nebula |
| xiaoye97-BepInEx (BepInEx 5) | LGPL-2.1; bundles HarmonyX and MonoMod (MIT) and Unity Doorstop (LGPL-2.1) | https://github.com/BepInEx/BepInEx |
| starfi5h-BulletTime | MIT | https://github.com/starfi5h/DSP_Mod |
| starfi5h-ErrorAnalyzer, starfi5h-NebulaCompatibilityAssist | MIT | https://github.com/starfi5h/DSP_Mod_Support |
| CommonAPI-DSPModSave | MIT | https://github.com/kremnev8/DSP-Mods |
| PhantomGamers-IlLine | not stated on Thunderstore | https://thunderstore.io/c/dyson-sphere-program/p/PhantomGamers/IlLine/ |

## Credits without code

[Plutainer](https://github.com/Ayymoss/Plutainer) by Ayymoss runs Dyson Sphere Program with Nebula among other
game servers, and is credited in the README for the idea. It has no licence file, so nothing from it is copied
here: this project's scripts and setup are its own.
