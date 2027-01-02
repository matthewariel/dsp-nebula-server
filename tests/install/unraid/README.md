# A pretend Unraid

A container with a Docker of its own and the code of Unraid's Docker page, for tests of a template. `box.py` says how to use it.

- **Real:** Apply, Edit, "apply update", Stop, Start, and the address behind WebUI are Unraid's own PHP, at the versions in `versions.json`.
- **Pretended:** the registry, the browser, and the folders `/mnt/user/appdata` and `/boot/config`.
- **Not in here:** the look of the form, Community Apps, user shares (`/mnt/user` is a plain folder), and the array. For those look at a real server.

A new version of Unraid: add its number to `versions.json` with the sha256 of `https://codeload.github.com/unraid/webgui/tar.gz/refs/tags/NUMBER`.

Another project can take this folder as it is. Unraid's code is GPL-2.0 and is fetched while building, so it is in no repository of ours.
