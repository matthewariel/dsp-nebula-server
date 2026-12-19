# How the image works

For people who change or extend the image. Players need only the [README](../README.md).

## Modes

The container's command picks a mode: `server` (default), `steam-login` (only the Steam sign-in, then stop) or
`shell`. An unknown mode prints one line naming the modes the image has, and exits 2.

## Folders

| Path | Holds |
|---|---|
| `/steam` | Wine prefix, Steam client, saved sign-in |
| `/game` | game files (read-only is fine once they are there) |
| `/mods` | mod profile; `user/` for your own mods |
| `/data` | staged game, saves, settings, logs |

Two ways to mount them:

- One volume at `/appdata` (the template and the compose file do this). The entrypoint, as root, creates
  `steam/`, `game/`, `mods/` and `data/` in it and turns the four paths into links.
- Four volumes, one per path. A path that has a volume of its own stays as it is, so both can be mixed.

The container starts as root only to give the folders to `PUID:PGID`, then runs everything as that user.

## First run (`bin/firstrun.sh`)

In `server` mode, before the server starts, whatever is missing is set up. When nothing is missing, this
does nothing: no Steam start, no network.

1. **Sign-in.** No saved sign-in in `/steam`: the setup page (port 6080 in the container) shows the Steam
   window until somebody signs in. Steam is installed first if needed.
2. **Game.** No `DSPGAME.exe` in `/game`: an app record with `StateFlags 2` ("update required") is written to
   Steam's `steamapps` folder and Steam is started online with `-silent`. It downloads the game by itself, no
   window and no click. When Steam reports it installed, the files are moved to `/game` and the app record is
   deleted, so Steam no longer knows the game and cannot update it. A download that was cut short goes on at
   the next start.
3. **Mods.** No `BepInEx/core` in `/mods`: `dsp-mods build` downloads Nebula and its dependencies (BepInEx
   among them) from Thunderstore. `managed.txt` records what the profile was built from; when
   `NEBULA_VERSION` or `MODS` changes, the profile is rebuilt. A profile without `managed.txt` (one put there
   by hand) is never touched. During a rebuild `managed.txt` says `incomplete`, so a build that was cut short
   is simply done again at the next start. The 8 tested packages are checked by sha256.

Progress goes to the log and to `status.json` on the setup page, as short texts. The page shows it as a list
of steps (`web/tracker.js`). When a setup ran, the page stays open while the server starts and closes once the
game has loaded (`==== Game load completed ====` in BepInEx's log); a game that ends before that is shown as a
failed start.

`status.json` (written by `login_status` in `bin/lib.sh`):

| Field | Meaning |
|---|---|
| `state` | What happens now, see below. |
| `detail` | An optional short text, such as `40% of 1.9 GB`. Never an account name. |
| `since` | When the line was written (seconds since 1970). |
| `step` | The step of the page's list the state belongs to. For `failed` and `steam-stopped`: the step that was under way. |
| `step_since` | When that step began. The page shows the time spent in it; the health check reads it. |
| `last` | The last step of this run: `server-running`, or `save-sign-in` in the `steam-login` mode. |
| `storage` | `shfs` when the folders go through Unraid's user share layer (see [Storage on Unraid](#storage-on-unraid)), else empty. The page then shows a note. |

| Step | States |
|---|---|
| `wine` | `wine-prefix` (first start only) |
| `steam-install` | `steam-install` (first start only) |
| `steam-start` | `starting` |
| `sign-in` | `waiting-for-sign-in` |
| `save-sign-in` | `saving`, `signed-in` (end of the `steam-login` mode) |
| `game` | `game-download`, `game-move` |
| `mods` | `mods` |
| `server-start` | `server-starting`, `server-loading` |
| `server-running` | `server-running` |

`failed` (with the message as `detail`) and `steam-stopped` end the setup at the step that was under way. A page
from an older image reads only `state` and `detail`; the states it knew keep their names and meaning.

While the server loads after a setup, the page follows `BepInEx/LogOutput.log` (emptied before the game starts)
until `==== Game load completed ====`. When Nebula has not begun to listen 30 min after the start, the `detail`
says it is still loading, and the page keeps following until the game loads or ends. The page itself swaps the
rough time for a calm "taking longer than usual" note after 10 min at the server start (3 min when saving the
sign-in). With `storage` set to `shfs`, that note also says the `/mnt/user` path makes it slower.

| Variable | Meaning |
|---|---|
| `SETUP` | `auto` (default) or `off`: never set anything up, a missing part is an error. |
| `NEBULA_VERSION` | Nebula version to download, or `latest`. Default: the image's pin (`Dockerfile`). `latest` is looked up once, when the profile is built; to update, stop and delete `mods/BepInEx`. |
| `MODS` | More Thunderstore packages, `Author-Name` or `Author-Name-1.2.3`, separated by spaces or commas. |
| `GAME_STALL` | Seconds without any download progress before giving up. Default 600. |
| `LOGIN_URL` | Address of the setup page, only for the log line. |
| `STEAM_FAIL_HOLD` | Seconds to wait before the container exits after a failed setup or a needed sign-in. Default 300. |

Own mods: Thunderstore zips, plugin folders or single `.dll` files in `/mods/user`. They are added to the
staged game at every start. Their dependencies are not downloaded; a missing one is named in the log.

## Storage on Unraid

On Unraid, `/mnt/user/...` goes through the user share layer, a FUSE file system (`shfs`), unless the share is
exclusive. The first start writes tens of thousands of small files (the Wine prefix and the Steam client; the
`steam` folder ends at about 2.6 GB, the game at 4.6 GB), which is much slower through it. On one server with
the template's default path (appdata on the cache pool, not exclusive) the first start took about 23 min before
the Steam window appeared; our test server, writing to `/mnt/cache` directly, does a whole first start in about
1 min (other hardware). After that server switched to `/mnt/cache/...`, a restart took 47 s from container start
to `Game load completed`, with the game and Steam already in place, so not like-for-like either.

The template keeps `/mnt/user/appdata/...` as its default (the Unraid convention; not every server has a pool
called `cache`), and its descriptions, the README and the container give the advice instead:

- `storage_check` (`bin/lib.sh`), run once per start by `server.sh` (before the setup) and `steam-login.sh`,
  reads `/proc/self/mountinfo` (`DSP_MOUNTINFO` overrides it, for the tests). When `/appdata`, `/steam`,
  `/game`, `/mods` or `/data` (or a folder below them) is mounted with type `fuse.shfs`, it logs one line starting
  with `Storage:` and sets `DSP_STORAGE=shfs`, which `login_status` writes as `storage` into `status.json`.
- The setup page then shows a note (`NOTICE` in `web/tracker.js`): the first start is much slower; set the
  Appdata path to `/mnt/cache/appdata/dyson-sphere-program-nebula` (the pool's name in place of `cache`), or turn
  on *Settings > Global Share Settings > Permit exclusive shares* so that appdata becomes exclusive.

A pool path or an exclusive share shows up in `mountinfo` as the pool's own file system (`btrfs`, `xfs`,
`zfs`), and then nothing is said.

## Server settings

The README lists the usual settings. These are for special cases:

| Variable | Meaning |
|---|---|
| `STOP_WAIT` | Seconds to wait for the save when the server stops. Default 90. Closing the game and Steam takes up to 45 more, so keep it at least 45 below the container's stop timeout. |
| `STEAM_WAIT` | Seconds to wait for Steam at start before giving up. Default 180. |
| `EXTRA_ARGS` | More command line arguments for the game, separated by spaces. |
| `STEAM_ARGS` | Switches for the Steam client. Default `-silent`. |
| `NEW_GAME` | `1`: create a new game from `nebulaGameDescSettings.cfg`, but only when there is no save yet (`NEW_GAME_FORCE=1`: always). Without saves the server does this anyway. |
| `SEED_OPTIONS` | `0`: do not write a starting `options.xml` when there is none. Without one the game stops at a language choice that nobody can click, so leave it alone. |

An optional read-only mount at `/seed` can hold `options.xml`, `Achievement` and `Property` from an install that
was started once; each one is copied into the documents folder when it is not there yet.

## Stop time-outs

The server saves when it stops and needs up to 150 s: `STOP_WAIT` (90) for the save, then up to 45 s to close the
game and Steam. The template sets `--stop-timeout=150` and the compose file `stop_grace_period: 150s`, which a
plain `docker stop` uses. Unraid can stop containers through its own settings instead (*Docker Stop Timeout*),
and a shutdown is also capped by its *Shutdown time-out*, so the README asks for both to be raised.

## Versions

Each Nebula release works with one game build. The image carries one pair (`NEBULA_VERSION` and
`DSP_GAME_VERSION` in the `Dockerfile`, as `DSP_NEBULA_PIN` and `DSP_GAME_PIN`; `tests/test-lib.sh` checks that
the README names the same pair and that `bin/dsp-mods` has the checksums). Steam can only deliver the newest
public build. At start the server reads the game's version from `Updates/Versions.txt` and Nebula's from
`profile.lock` and prints one line: a matching pair, a pair it does not know, or a warning that they do not
match.

Updating the game is on request only: stop the container, empty the game folder, start it again.

## When the saved sign-in has expired

Steam then shows its sign-in window at server start. With `SETUP=auto` the server marks that
(`/steam/.sign-in-needed`), runs the setup again, which opens the sign-in page, and then starts. This happens
once per start; a second failure ends with exit code 78. With `SETUP=off` it is exit 78 at once.

## Health check

Every 60 s; failures in the first 30 min do not count. Healthy when the server listens on its port (the one
it logged, else 8469), while the first-run setup is still busy (Wine, Steam, sign-in, download, mods), or for 30 min
after the setup finished while the server starts (counted from `step_since`). Other modes always report healthy. The check looks the socket up with `ss` and never
connects: a bare TCP connect makes Nebula log an error with a stack trace.

## Building on this image

An image `FROM` this one can add modes and hooks without copying any script:

- An executable `/usr/local/lib/dsp-nebula-server/modes/<name>` makes `<name>` a mode. The entrypoint runs it
  after the switch to `PUID:PGID`, with `DSP_MODE=<name>` and the container's arguments.
- `/usr/local/lib/dsp-nebula-server/hooks/<mode>.sh` is sourced by `bin/server.sh` when it runs in that mode
  (a mode file can `exec /usr/local/bin/server.sh`). It may set `setup` and `WORKERS_DEFAULT`, and define
  `hook_prepare` (after the instance is staged, before Steam starts) and `hook_run` (once the game runs).
  The comment at the top of `bin/server.sh` is the full contract.

This image itself has no files in either folder; `scripts/inspect-image.sh` checks that.

## Tests

- `tests/test-lib.sh`: shell helpers and first-run failure paths, offline.
- `python3 tests/test_mods.py`: the mod tool against a made-up Thunderstore, offline.
- `tests/test-repo.sh`: template, profile, names, icon, workflow pins, script syntax.
- `node tests/test-tracker.mjs`: the setup page's list of steps for every state, offline.
- `scripts/inspect-image.sh IMAGE`: a built image, without starting it.

Not covered by tests: a real start (it needs a Steam account that owns the game).
