# Dyson Sphere Program (DSP) dedicated server with Nebula, in Docker

A headless multiplayer server for [Dyson Sphere Program](https://store.steampowered.com/app/1366540/),
using the [Nebula multiplayer mod](https://github.com/NebulaModTeam/nebula). It runs the Windows game
under Wine, next to a real Steam client. Made for Unraid, works with plain Docker too.

Image: `ghcr.io/matthewariel/dsp-nebula-server` (tags `<Nebula version>-r<N>` and `latest`).

This is an unofficial community project. It is not made or supported by Youthcat Studio, Gamera Games,
Valve or the Nebula team. **Questions and problems go to the
[issue tracker of this project](https://github.com/matthewariel/dsp-nebula-server/issues), not to the
Nebula team.**

## What you need

- A Steam account that owns Dyson Sphere Program. The game is not in the image; your account downloads it.
- Memory: plan for 12 GB for a new or small game and 18 GB or more for a large late-game save. The server
  uses about 7-14 GB after loading and grows while it runs. See [Memory](#memory).
- About 12 GB of disk space.
- Every player needs the game and the same Nebula version as the server.

## Quick start on Unraid

1. **Give containers time to stop.** The server needs up to 150 seconds to save when it stops.
   - *Settings > Docker > Docker Stop Timeout*: set `150` (the default is 10).
   - *Settings > Disk Settings > Shutdown time-out*: set at least 150 plus the VM shutdown time-out
     (*Settings > VM Manager*), plus a margin. With VMs, `240` is a good value. The default is 90.

   Both are global settings: they apply to every container and to every shutdown of the server.

2. **Install.** In *Apps*, search for `Dyson Sphere Program` and install *Dyson-Sphere-Program-Nebula*.
   It starts by itself.

   For a much faster first start, change *Appdata* to `/mnt/cache/appdata/dyson-sphere-program-nebula`
   (your pool's name in place of `cache`) before you click *Apply*, or make appdata an exclusive share.
   The default `/mnt/user/...` path works too, only slower. See [Storage on Unraid](#storage-on-unraid).

3. **Sign in to Steam (once).** Open the container's WebUI. Scan the QR code with the Steam app on
   your phone, or type your account name and password. Leave *Remember me* ticked, so the sign-in is
   kept. The first start prepares Wine and installs Steam before the window appears. The page lists
   every step and marks the one under way.

4. **Wait.** Steam downloads the game (about 2 GB) and the mods are fetched. The page and the
   container log show the progress. Then the server starts, and the page closes once it has loaded.

5. **Join.** The log says `Listening server on port 8469` when the server is ready. In the game:
   *Multiplayer* > *Join Game*, then your server's address and port `8469`.
   For friends outside your home, forward TCP port 8469 on your router.

Later starts skip all of this and go straight to the server. The WebUI only answers while a setup step
is running, and after one until the server has loaded.

The server runs Steam in offline mode, which is meant to leave your account free for your own PC.

## Quick start with Docker Compose

```
curl -O https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/docker-compose.yml
docker compose up -d
docker compose logs -f      # open http://localhost:8479/ when the log asks for the sign-in
```

The setup page is only reachable from the same machine. For a server without a screen, run
`ssh -L 8479:localhost:8479 yourserver` on your PC first, then open the same address there.
Everything is kept in `./dsp-nebula/`.

## Folders

One folder holds everything (`/mnt/user/appdata/dyson-sphere-program-nebula` on Unraid, `./dsp-nebula` with
Compose; mounted at `/appdata`):

| Folder | What is in it |
|---|---|
| `steam/` | The Steam client and its saved sign-in. |
| `game/` | The game, as downloaded by Steam. |
| `mods/` | BepInEx, Nebula and the other mods. Your own mods go in `mods/user/`. |
| `data/` | Saves, settings and logs. |

### Storage on Unraid

The template's default, `/mnt/user/appdata/dyson-sphere-program-nebula`, is the usual Unraid path and works.
But unless the appdata share is *exclusive*, everything under `/mnt/user` goes through Unraid's share layer (a
FUSE file system called shfs), and the first start writes tens of thousands of small files (Wine and the Steam
client; the `steam` folder ends up at about 2.6 GB). That is much slower there. Measured:

- One Unraid server, default path, appdata on the cache pool but not exclusive: about 23 minutes before the
  Steam window appeared.
- Our test server, writing to the pool directly (`/mnt/cache/...`): the whole first start takes about 1 minute.
  Different hardware, so not a strict comparison.
- The first server after switching to `/mnt/cache/...`: a restart took 47 s from container start to
  `Game load completed`. The game and Steam were already in place then, so that is not like-for-like either.

Two ways to avoid it:

- Set *Appdata* to `/mnt/cache/appdata/dyson-sphere-program-nebula`, with your pool's name in place of
  `cache`. Do this only when the appdata share stays on that pool (*Shares > appdata*: *Secondary storage* is
  *None*; on older Unraid, *Use cache pool* is *Only*), or the mover can move files away from that path. When
  appdata is on that pool only, it is the same folder, so nothing needs to be moved.
- Or turn on *Settings > Global Share Settings > Permit exclusive shares* (Unraid may ask you to stop the
  array first). A share kept on one pool only, as appdata usually is, then becomes exclusive, and
  `/mnt/user/appdata` no longer goes through the share layer. Restart the container afterwards.

When the container finds its folders on the share layer, the log says so in one line starting with
`Storage:`, and the setup page shows a short note. It is not an error; the server works either way.

## Settings

| Variable | What it does |
|---|---|
| `SAVE` | Name of a save to load, without `.dsv`. It is loaded on **every** start while it is set. Empty (normal): load the newest save, or create a new game when there is none. |
| `UPS` | Simulation speed in ticks per second. Empty: the game's default of 60. |
| `NEBULA_VERSION` | Nebula version to install. Empty (normal): the version this image was tested with. `latest`: the newest one on Thunderstore when the mods folder is built. It does not update by itself later: stop the server, delete `mods/BepInEx`, start again. |
| `MODS` | More mods from Thunderstore, as `Author-Name` or `Author-Name-1.2.3`, separated by spaces. Their dependencies are added too. |
| `WORKERS` | Simulation worker threads. `auto` (default) fits them to the CPUs the container may use, `game` leaves the game's own choice, or give a number. |
| `STEAM_OFFLINE` | `1` (default) runs Steam offline, which is meant to leave your account free for your own PC. |
| `PUID`, `PGID` | Owner of the files. Unraid: `99` and `100`. |
| `STOP_WAIT`, `STEAM_WAIT`, `EXTRA_ARGS` | Advanced; normally left as they are. See [docs/how-it-works.md](docs/how-it-works.md#server-settings). |

Nebula's own settings, such as the server password, are in
`data/game/BepInEx/config/nebula.cfg`. The settings for a new game are in
`nebulaGameDescSettings.cfg` in the same folder. Edit them while the server is stopped.

Both files only exist after the first start, which has already created a game. To set a password or
your own galaxy settings before you play: start once, stop, edit the files, delete the saves in the
Save folder, and start again.

## Mods

- The server installs Nebula and what Nebula needs by itself. The list is in `mods/profile.lock`.
- More mods from Thunderstore: name them in `MODS` and restart.
- Your own files: put Thunderstore zip files, plugin folders or single `.dll` files in `mods/user/`
  and restart. The log lists what was added. Dependencies of these are not downloaded; the log names
  a missing one.
- Config files that come in your zips are only added once. Changes you make to them in
  `data/game/BepInEx/config/` are kept.
- Players need the same mods as the server.

## Saves

Saves are in `data/docs/Dyson Sphere Program/Save/` inside your appdata folder.

- Stopping the server saves the game as `_lastexit_`. With `SAVE` empty, the next start loads the
  newest save.
- To use your own save, copy the `.dsv` file into that folder, set `SAVE` to its name and start the
  server once. Then clear `SAVE` again. While it is set, every start loads that same file and the
  progress since then is not used.
- To back up, copy the folder while the server is stopped.

Give the server time to stop: see step 1 of the quick start.

## Memory

Plan for 12 GB for a new or small game and 18 GB or more for a large late-game save: what the server uses
after loading, plus 4 GB of room.

What the whole container used on a test server (Steam, Wine and the game together), with nobody on the
server. "GB" here is the unit of a Docker memory limit (`8g` = 8 GiB).

| Save | Save file | After loading | Short peak |
|---|---|---|---|
| New game | - | 7.2 GB | 7.6 GB |
| Mid game, several planets | 310 MB | 8.1 GB | 8.5 GB |
| Mid game, Dark Fog battles | 660 MB | 9.6 GB | 9.9 GB |
| Late game, very large factory | 860 MB | 13.7 GB | 14.0 GB |

- About 2.8 GB of this is the Steam client, whatever the save.
- The short peak was measured about 2 minutes after the start, when Steam checks for a client update.
  Steam repeats that check every few hours, and a short peak came back then too (0.2-0.35 GB, for a
  second or two).
- It grows while the server runs, in steps: on an idle new game about 0.4 GB in the first 2-3 hours, then
  almost flat (under 0.03 GB over the next 5 hours). One test server with an 8 GB limit and an idle new
  game was ended after about 2 days.
- One player joining a new game added very little (about 0.02 GB). Joins on big saves were not measured.
- The size of the save file is only a rough guide. Look at your own server once it has loaded your save.
- Your Docker tab may show somewhat more than this table: file cache that the system can free.
- This was measured over up to 7 hours on the current image. If the server runs for weeks with a limit,
  check its memory now and then, or restart it now and then (it saves when it stops).

**The template sets no memory limit, and that is the safest choice for the game.** When a container reaches
its limit, the system ends the game at once, without saving: everything since the last save is lost. Without
a limit, make sure the host has that much memory free. If the whole machine runs out, Linux ends the largest
process, which may be a VM or another container.

If you want a limit anyway, take what your server uses after loading and add at least 4 GB. That makes
12 GB for a new or small game and about 18 GB for a save like the late-game one above. Check again as your
factory grows.

## Updating

Each Nebula release works with exactly one game version. Every release of this image names the pair
it was tested with, and the server log says at each start whether the pair on disk matches:

```
Versions: game 0.10.35.29659, Nebula 0.9.27 (a matching pair)
```

- **Image:** on Unraid use the Docker tab and *apply update*. With Compose: `docker compose pull && docker compose up -d`.
- **Game:** the server's copy never updates by itself. To update it: stop the container, empty the
  `game` folder, start the container. Steam downloads the current version. Do this only when a Nebula
  release for that game version exists.
- **Nebula:** a new image brings its tested version. Or set `NEBULA_VERSION` yourself.
- Steam always delivers the newest game version. After a game update, a fresh install can therefore
  get a game that is newer than Nebula supports. The log then says so in one line starting with
  `WARNING: game`. Wait for the next Nebula release, then update the image, or set `NEBULA_VERSION` to
  that release.
- Players get game updates first. Ask them to hold an update back until Nebula supports it.

## Troubleshooting

| What you see | What to do |
|---|---|
| `Setup: open ... and sign in to Steam` | Open the WebUI and sign in. This is the first start, or the saved sign-in has run out (after some months, or after a password change). |
| The first start takes a long time before the Steam window appears, and the log has a line starting with `Storage:` | The appdata folder is on `/mnt/user` and goes through Unraid's share layer: about 23 min instead of about 1 min on our servers. It works; to make it faster, see [Storage on Unraid](#storage-on-unraid). |
| `Steam is not downloading the game` | Check the internet connection, and that the account you signed in with owns the game. Then start the container again. |
| Signed in with the wrong Steam account | Stop the container, delete the `steam` folder, start it again and sign in. |
| `Could not download the mods from Thunderstore` | Check the internet connection and start again. |
| `WARNING: game ... does not match Nebula ...` | See [Updating](#updating). |
| `No game in /game` or `No mods in /mods`, with `read-only` | The folder must be writable for the first start. |
| The container stops while a save loads | Not enough memory. Raise or remove the memory limit; see [Memory](#memory). |
| The container stopped by itself, exit code 137, and `docker inspect` shows `"OOMKilled": true` | It ran out of memory. Raise or remove the limit, or free memory on the host; see [Memory](#memory). Exit code 137 right after you stopped it means the stop time-out was too short (step 1). |
| Players cannot connect | Check that TCP port 8469 is forwarded, and that Nebula and game versions match. |
| Progress is missing after a restart | The stop was cut short: check both time-outs in step 1. Or `SAVE` is still set, see [Saves](#saves). |

When a setup step fails, the message is in the log and on the setup page. The container waits 5 minutes
before it stops (with Compose it then tries again).

Logs are in `data/logs/`, and the server's own log is `data/game/BepInEx/LogOutput.log`.

The setup page is not encrypted and has no password. It only answers while a setup step runs, and until the
server has loaded after it. Use it
on your home network only, and prefer the QR code.

## Support

Open an issue at https://github.com/matthewariel/dsp-nebula-server/issues. Add the image tag, the
`Versions:` line from the log, and the last lines of the log. Please do not ask the Nebula team about
this container.

## Building it yourself

`scripts/build.sh` builds the image (tag `dsp-nebula-server:local`). `tests/test-lib.sh`,
`python3 tests/test_mods.py`, `tests/test-repo.sh` and `node tests/test-tracker.mjs` run offline. `scripts/inspect-image.sh IMAGE` checks
a built image without starting it. Releases are built by the workflow in `.github/workflows/` from a tag
like `0.9.27-r1`; the Wine version of each release is in its workflow summary and in
`/usr/share/doc/dsp-nebula-server/packages.txt` inside the image.
How the scripts work, and how to build an image on top of this one: [docs/how-it-works.md](docs/how-it-works.md).

## Credits

- [NebulaModTeam](https://github.com/NebulaModTeam/nebula) for the Nebula multiplayer mod and its
  headless server mode.
- [Plutainer](https://github.com/Ayymoss/Plutainer) by Ayymoss, a game server image that also runs
  Dyson Sphere Program with Nebula, for showing that it can be done in a container. No code from it is used here.
- [BepInEx](https://github.com/BepInEx/BepInEx), [Wine](https://www.winehq.org/), [noVNC](https://novnc.com/)
  and the mod authors on [Thunderstore](https://thunderstore.io/c/dyson-sphere-program/).

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). What the image contains and what it downloads at the first start, with their
licences: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). The game and the Steam client are never in the
image; your own Steam account downloads them.

Dyson Sphere Program is a trademark of its owners.
