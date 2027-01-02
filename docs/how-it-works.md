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
| `/mods` | mod profile; `user/` for your own mods; `.previous/` the profile before the last update |
| `/data` | staged game, saves, settings, logs |
| `/backups` | save backups (optional volume; else `backups/` next to the others under `/appdata`, else `/data/backups`) |

Two ways to mount them:

- One volume at `/appdata` (the template and the compose file do this). The entrypoint, as root, creates
  `steam/`, `game/`, `mods/` and `data/` in it and turns the four paths into links.
- Four volumes, one per path. A path that has a volume of its own stays as it is, so both can be mixed.

The container starts as root only to give the folders to `PUID:PGID`, then runs everything as that user.
It refuses to start only where the mount of `/data` or `/steam` (or of `/appdata`, when they are in it) is read-only by its options.
Where root may not write (NFS with `root_squash`, `--cap-drop DAC_OVERRIDE`) the user often may, so a folder that the user
cannot write to either gives a warning and nothing more.

## First run (`bin/firstrun.sh`)

In `server` mode, before the server starts, whatever is missing is set up. When nothing is missing, this
does nothing: no Steam start, no network.

1. **Sign-in.** No saved sign-in in `/steam`: the setup view of the WebUI (port 6080 in the container) shows the
   Steam window until somebody signs in. Steam is installed first if needed. See [WebUI](#webui) for who serves the
   page in which case.
2. **Game.** No `DSPGAME.exe` in `/game`: an app record with `StateFlags 2` ("update required") is written to
   Steam's `steamapps` folder and Steam is started online with `-silent`. It downloads the game by itself, no
   window and no click. When Steam reports it installed, the files are moved to `/game` and the app record is
   deleted, so Steam no longer knows the game and cannot update it by itself (only `bin/update.sh` does, see
   [Updates](#updates)). A download that was cut short goes on at the next start.
3. **Mods.** No `BepInEx/core` in `/mods`: `dsp-mods build` downloads Nebula and its dependencies (BepInEx
   among them) from Thunderstore. `managed.txt` records what the profile was built from; when
   `NEBULA_VERSION` or `MODS` changes, the profile is rebuilt. A profile without `managed.txt` (one put there
   by hand) is never touched. During a rebuild `managed.txt` says `incomplete`, so a build that was cut short
   is simply done again at the next start. The 8 tested packages are checked by sha256; every other zip's sha256
   is recorded at its first download (`cache/SHA256SUMS`) and a later download of the same version must match.
   Each zip's `manifest.json` must name the package and version asked for. A build keeps the profile it replaces
   in `.previous/` and writes `state.json` (the Nebula version and the game build it is made for).
   A package named without a version (Nebula when `NEBULA_VERSION` is empty, `MODS` entries without one) does
   not make the first-run step rebuild: moving it to the newest is the update's part.

Progress goes to the log and to `status.json` on the setup page, as short texts. The page shows it as a list
of steps (`web/tracker.js`). When a setup ran, the page stays open while the server starts and closes once the
game has loaded (`==== Game load completed ====` in BepInEx's log); a game that ends before that is shown as a
failed start. With the WebUI on, "closes" means the Steam window's relay ends and the page turns into the tabs.

`status.json` (written by `login_status` in `bin/lib.sh`):

| Field | Meaning |
|---|---|
| `state` | What happens now, see below. |
| `detail` | An optional short text, such as `40% of 1.9 GB · 240 Mbps · about 40 s left` (the speed is worked out from how the download folder grew in the last 15 seconds; Steam logs none). Never an account name. |
| `since` | When the line was written (seconds since 1970). |
| `step` | The step of the page's list the state belongs to. For `failed` and `steam-stopped`: the step that was under way. |
| `step_since` | When that step began. The page shows the time spent in it; the health check reads it. |
| `last` | The last step of this run: `server-running`, or `save-sign-in` in the `steam-login` mode. |
| `storage` | `shfs` when the folders go through Unraid's user share layer (see [Storage on Unraid](#storage-on-unraid)), else empty. The page then shows a note. |
| `storage_path` | For that note: the Appdata folder as a pool path (`/mnt/cache/...`), when it can be told; else empty. |
| `notices` | A list of ids (`backup-space`, `steam-sign-in`); the page has a note for each (`NOTICE` in `web/tracker.js`). No free text. |

| Step | States |
|---|---|
| `wine` | `wine-prefix` (first start only) |
| `steam-install` | `steam-install` (first start only) |
| `steam-start` | `starting` |
| `sign-in` | `waiting-for-sign-in` |
| `save-sign-in` | `saving`, `signed-in` (end of the `steam-login` mode) |
| `update` | `update-check`, `backup` (before an update), `waiting-for-nebula` |
| `game` | `game-download`, `game-move`, `game-update` |
| `mods` | `mods` |
| `server-start` | `server-starting`, `server-loading`, `rolled-back`, `switching`, `needs-attention`, `stopping`, `stopped` |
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
| `NEBULA_VERSION` | A Nebula version pins it. Empty or `latest`: the newest (kept up to date by the updates). In mode server a setting (first value only; see Settings). |
| `MODS` | More Thunderstore packages, `Author-Name` (the newest, kept up to date) or `Author-Name-1.2.3`, separated by spaces or commas. In mode server a setting (first value only). |
| `GAME_STALL` | Seconds without any download progress before giving up. Default 600. |
| `LOGIN_URL` | Address of the setup page, only for the log line. |
| `STEAM_FAIL_HOLD` | Seconds to wait before the container exits after a failed setup or a needed sign-in. Default 300. |

Own mods: Thunderstore zips, plugin folders or single `.dll` files in `/mods/user`. They are added to the
staged game at every start. Their dependencies are not downloaded; a missing one is named in the log.

## Storage on Unraid

On Unraid, `/mnt/user/...` goes through the user share layer, a FUSE file system (`shfs`). The first start writes tens of thousands of small files (the Wine prefix and the Steam client; the
`steam` folder ends at about 2.6 GB, the game at 4.6 GB), which is much slower through it. On one server with
a `/mnt/user/...` path (appdata on the cache pool) the first start took about 23 min before
the Steam window appeared; our test server, writing to `/mnt/cache` directly, does a whole first start in about
1 min (other hardware). After that server switched to `/mnt/cache/...`, a restart took 47 s from container start
to `Game load completed`, with the game and Steam already in place, so not like-for-like either.

The template's default is `/mnt/user/appdata/dsp-nebula`, which exists on every server. The pool path
(`/mnt/cache/...`, the pool's name in place of `cache`) is much faster on the first start; the Appdata description,
the README and the setup page's note point to it. Two checks in the container:

- `storage_ram` (`bin/lib.sh`), run by `entrypoint.sh` before any mode but `shell`: when `/appdata`, `/backups`,
  `/steam`, `/game`, `/mods` or `/data` is mounted from the host's memory (`rootfs`, `tmpfs` or `ramfs` in
  `mountinfo`), the container stops with one `Storage:` line. On Unraid that is a `/mnt/<pool>` path whose pool
  does not exist: Docker makes the folder in the RAM-based root file system, and about 17 GB of Steam and the game
  would fill the server's memory.

- `storage_check` (`bin/lib.sh`), run once per start by `server.sh` (before the setup) and `steam-login.sh`,
  reads `/proc/self/mountinfo` (`DSP_MOUNTINFO` overrides it, for the tests). When `/appdata`, `/steam`,
  `/game`, `/mods` or `/data` (or a folder below them) is mounted with type `fuse.shfs`, it logs one line starting
  with `Storage:` and sets `DSP_STORAGE=shfs`, which `login_status` writes as `storage` into `status.json`.
- The setup page then shows a note (`NOTICE` in `web/tracker.js`): the first start is much slower; set the
  Appdata path to `/mnt/cache/appdata/dsp-nebula` (the pool's name in place of `cache`), when the
  appdata share is kept on that pool only.

A pool path shows up in `mountinfo` as the pool's own file system (`btrfs`, `xfs`,
`zfs`), and then nothing is said.

A user share also treats open files in its own way (libfuse without `hard_remove`): a file that is deleted, or replaced by a rename,
while somebody has it open stays in its folder as `.fuse_hidden...` until it is closed. So a folder with such a file cannot be
removed yet, a replaced file is missing for a moment, and the room of a deleted one comes back a little later. Hard links can be
switched off in Unraid's settings. What follows from that: `read_json_checked` reads again when the file seems to be missing
but its folder shows it (missing settings would mean the defaults, and fewer backups to keep), `rmtree_open` and `put_away`
(`bin/dsp-mods`) do not fail on a folder that cannot go yet, and `backup_set` waits up to 10 s for the room of what it
deleted. The backup scenarios run on such a file system too (`scripts/test-user-share.sh`).

## Server settings

The README lists the settings (all in the WebUI) and the variables that seed them. `STOP_WAIT` (seconds to wait
for the save at a stop, default 90; closing the game and Steam takes up to 45 more, so keep it at least 45 below the
container's stop timeout), `STEAM_WAIT` (seconds to wait for Steam at start, 180, before it is closed and started once more with the
same wait), `STEAM_CLOSE_WINDOWS` (on/off, default off; see [Steam without its windows](#steam-without-its-windows)) and
`EXTRA_ARGS` (more command line arguments for the game) are settings too, on *Settings > Advanced* (see Settings below). These variables are for
special cases and are read at every start:

| Variable | Meaning |
|---|---|
| `STEAM_ARGS` | Switches for the Steam client. Default `-silent`. |
| `NEW_GAME` | `1`: create a new game from `nebulaGameDescSettings.cfg`, but only when there is no save yet (`NEW_GAME_FORCE=1`: always). Without saves the server does this anyway. |
| `SEED_OPTIONS` | `0`: do not write a starting `options.xml` when there is none. Without one the game stops at a language choice that nobody can click, so leave it alone. |

An optional read-only mount at `/seed` can hold `options.xml`, `Achievement` and `Property` from an install that
was started once; each one is copied into the documents folder when it is not there yet.

## Steam without its windows

Steam draws its windows with a browser of its own (`steamwebhelper.exe`, several processes), also with `-silent`, where nobody
sees them. With `steam_close_windows` on, `steam_web_keeper` (`bin/lib.sh`, in the background of `server.sh`) closes it once the
save has loaded, and looks again every minute until the game ends.

- Steam starts an ended browser again at once. When that one start fails it writes a line with `chrome_ipc_client.cpp` to
  `logs/steam-wine.log`, does not try again, and goes on serving the game. So `steam_web_close` takes the rights of the
  browser's file away (`chmod 0`), ends the browser, waits for that line (15 s at most) and gives the rights back.
  Steam's words and timing may change with an update of Steam.
- It waits until the browser is 30 s old, Steam's own log says `Success` for the sign-in since this start, no sign-in page is open,
  no app record is unfinished and Steam is not updating itself (its words in `steam-wine.log`, or a file in `package/` that
  is less than 2 minutes old).
- Steam opens the browser again all the same: 30 minutes of rest, 3 tries in one run of the server, then it stays. Anything unexpected
  (no browser, two of them, a file that is not there, a folder that keeps no rights, Steam gone) leaves Steam alone, with
  one line in the log for each reason.
- A browser file without rights would keep Steam from starting. The rights come back when the keeper ends or is told to, at every
  stop (`steam_web_end`, before the save), and in `start_steam` before every start of Steam, also with the setting off.
- Every start, restart, update and sign-in starts Steam anew, so its windows are there when a sign-in needs them.

## Stop time-outs

The server saves when it stops and needs up to 150 s: `STOP_WAIT` (90; the *Stop wait* setting, read by
`stop_wait_now` in `server.sh` at the stop itself, so a change needs no restart) for the save, then up to 45 s to
close the game and Steam (measured exit saves: 5-6 s for 660-860 MB saves, 8-12 s for a 2 GB save (24 stops), 52 s
for a 12.5 GB save). The template sets `--stop-timeout=150` and the compose file `stop_grace_period: 150s`, which a
plain `docker stop` uses.

Unraid passes its own time-out instead (its webgui source): the Docker tab's Stop button calls the Docker API's
`/containers/<id>/stop?t=<DOCKER_TIMEOUT>` (`DockerClient.php`, `stopContainer`), and stopping the Docker service,
the array, or a shutdown or reboot runs `docker stop --time=${DOCKER_TIMEOUT:-10}` (`rc.docker`). `DOCKER_TIMEOUT`
is *Settings > Docker > Docker stop timeout* (default 10 s), and an explicit time-out overrides the container's
own. A shutdown is also capped by *Settings > Disk Settings > Shutdown time-out* (default 90 s), after which
everything is force-stopped. The README recommends 150 (60 for saves up to about 1 GB) and a shutdown time-out
above it; neither is required.

**Never two saves at once** (`autosave_wait`, at the start of `save_and_stop`, so for every stop, restart, update and switch).
BulletTime, which Nebula needs, writes autosaves on a second thread and does not hold back another save, and the game copies
buildings and belts through one shared buffer (`UnsafeIO.buf`). An exit save that begins meanwhile mixes with the autosave: both have
the right size and no error, and wrong buildings in them (shown with the real code outside the game: 80 of 80 overlaps).
`autosave_now` looks at the files, as BulletTime's log lines come up to 2 s late: `_autosave_tmp.*` changed in the last 20 s, or an
unfinished `_autosave_errored.dsv`. One that has not changed for 20 s is stuck or left over and is not waited for. A
container stop has Docker's time-out over it: the wait counts against *Stop wait*, and from 15 s before its end on there is no exit
save anymore (stage `wait-over`): a broken one would be loaded without a word, and the autosave, which gets the rest of the time to
finish, is as good. Only when that is not enough either does the next start load the autosave before, with the players' file
of the newer one: Nebula moves the `.server` files one place on when an autosave begins, the game the `.dsv` files when it
ends. Any kill during an autosave leaves that. Other stops wait up to 5 minutes. `keep-exit` runs before the wait, so nothing slow comes
between the last look and the exit save; an autosave that begins in that very moment is only noted in the log afterwards.

What a cut-short stop costs: `GameSave.SaveCurrentGame` opens `_lastexit_.dsv` with `FileMode.Create` (truncated,
rewritten in place, the header's length 0 until the end), so a kill leaves an incomplete `_lastexit_`. Nebula writes
`_lastexit_.server` (`SaveManager.SaveServerData`, `File.WriteAllBytes`) in its prefix to `SaveCurrentGame`, before
the `.dsv`, so after a kill the `.server` is new and the `.dsv` incomplete. Autosaves go to `_autosave_tmp` and are
renamed (or, after an error, written over `_autosave_errored` in place), and the backups are separate files; a stop
does not touch them. Two guards keep a cut-short exit save from costing more than the play since the last autosave:

- **Before the exit save** (`save_and_stop`, also before the restart for an update): `dsp-backup keep-exit` renames
  the set `_lastexit_.*` (`.dsv`, `.server`, mod files; `save_set`) to `_lastexit_prev.*`: first the older set's other
  files go, then the `.dsv` is renamed (over the older one), then the rest. When it is killed halfway, `_lastexit_.dsv`
  is gone and some of its files still have the old name: the next start (`world init`, `pick`; `finish_exit`)
  renames those too, before a save is picked. Only what is not more than 5 s newer than `_lastexit_prev.dsv`: a newer
  one is of a later exit save that was killed when it had only its `.server`, and stays. A rename: no time, no room, nothing to clean up. A
  hard link would not do (the game's `FileMode.Create` truncates the shared inode), and a copy of a 12 GB save
  would eat the stop's time and need room. Only a complete `_lastexit_` is renamed; an incomplete one (an earlier
  stop cut short, its file never replaced) leaves `_lastexit_prev` as it is. The name has no dot, so it is a save
  name of its own for the game (`-load _lastexit_prev`), Nebula (`_lastexit_prev.server`) and `save_set`.
- **At start** (`server.sh`, before Steam starts): `dsp-backup pick` chooses the save instead of the game's
  `-load-latest` (Nebula's `FindLatestSaveFile`: the newest `*.dsv` by write time, links followed, whatever its
  state). It goes through the `.dsv` files newest first by the same time (links followed; `_autosave_tmp` included,
  as the game does, which only happens after a crash between an autosave and its rename) and takes the first whose
  header is complete: magic `VFSAVE` and the stored length (offset 6, written last) equal to the file's size. Each
  newer file passed over gets one log line naming it, why, and the save loaded instead. `server.sh` then passes
  `-load <name>`, so Nebula loads `<name>.server` with it: the players always come from the same save as the world.
  The incomplete file is not renamed or deleted: it stays for a look, cannot be picked again (its header stays
  incomplete), and the next exit save writes over it, so repeated short stops do not pile up broken files of
  several GB. No complete `.dsv` at all: the start stops (`die`) rather than create a new game that would autosave
  and exit-save over them.
- **`SAVE` names an incomplete save:** the start stops with an error that says to clear `SAVE` or restore a backup (a save's id whose file is incomplete: no switch, the save before runs on). It does not
  fall back to another save: a named save is a deliberate choice (a test world, a restored copy), and loading a
  different world in its place, then autosaving it, would be a bigger surprise than a server that does not start.
  With worlds on (mode server), a `SAVE` that names neither a world nor a `.dsv` in the Save folder is ignored with
  a log line, and `SAVE` applies once per value (see Worlds). `RESTORE` saves come from backups, which are only made
  from complete saves.
- `dsp-backup now` / `restore` / `status` use the same rule (`newest_save` passes over incomplete files).

### What a stop leaves behind (`data/.last-stop.json`, `bin/dsp-stop`)

`server.sh` notes how far each stop came (`stop_begin`, `stop_record`): one small JSON file, written beside and renamed,
never synced (a kill does not lose what was written, and the stop's time is the game's). The first write is the first
thing a stop does, before the keeper is ended and before `keep-exit`.

| `stage` | When |
|---|---|
| `saving` | the stop was asked for; the save had loaded and the game was alive |
| `saved` | both files of the exit save are newer than the request and the `.dsv` is whole (`exit_save_whole`: the length in its header is its size), seen by the loop that looks every second |
| `wait-over` | `STOP_WAIT` ran out first (`saved` when the game still finished while it was being closed) |
| `failed` | the game ended before its save was whole |

`by` is who asked (`container`, `webui`, `switch`, `restore`, `restart`, `update`), `docker` whether a stop of the container
came (also during one of the others), `requested` and `started` (the game's start) are times, `wait` is `STOP_WAIT`, `saved` the
exit save's own time and `size` the `.dsv`'s. Nothing is written when there is nothing to save (still loading, or the
game had crashed).

The next start runs `dsp-stop judge` before any save moves (before `world init`). It takes the file away and keeps the
outcome in `data/.stop-state.json` (under `data/.stop.lock`):

- `last_save` {`took`, `size`, `at`}: from the request to the last write of the exit save.
- `note`: play was lost, or null. Nothing was lost when the stage is `saved`, or when a whole save is newer than the
  request (killed between the save's last byte and the next look). `why`: `docker` (`saving` with a stop of the container),
  `wait`, `failed`, or `interrupted` (killed during a restart of its own, without a stop request: no advice about Docker).
  `lost`: at most so many seconds of play, from the newest whole save, or this run's start when that is later, to the request.
  Then `dsp-stop loaded STEM [SAVE|RESTORE|NEW]`, once the save is chosen, adds `loaded` {`save`, `at`, `chosen`} and logs
  one line (`NEW`: a new game although there are saves, `NEW_GAME_FORCE=1`). A `note` goes with *Dismiss*, or with the next stop of the container or *Save and stop* that saved; a restart of the
  server's own that saved leaves it, since it says nothing about Docker's time.
- `time_set`: *I have set it*. A `docker` note clears it.

No file (a power cut, out of memory, a kill without a stop) changes nothing.

**The hint** (`hint` in `/api/state`'s `stop`, `Stops.hint`): only with `HOST_OS=Unraid`, which Unraid passes to its containers, and
without `time_set`: `last_save.took` is 8 s or more for a save of about this size (within 1.5 times), or no such
measurement and the newest save is over 1.2 GB. Unraid's own setting cannot be read from inside, so the page never says it is wrong.
The stop timeout named everywhere is 150, or *Stop wait* plus 60 when that is more.

### Save and stop

`POST /api/stop` runs `dsp-stop save`: it checks that the state is `server-running` and no switch or restart is due now, writes
`/tmp/dsp-save-stop` and sends SIGHUP. `server.sh` then does the usual `save_and_stop` (state `stopping`), and waits in
`stopped()` as `needs_attention` does: a `sleep` that every signal ends, no cpu. It goes on when `/tmp/dsp-start` is there
(*Start server*, `dsp-stop start`) or a world request with `when: now` (a load or roll back from the page); any other
signal changes nothing. It then starts the script again as a start of the container does (a Steam sign-in may ask,
updates are looked for). A stop of the container ends it with exit code 0.

- An `idle` switch, restore or restart stays in its file and is carried out at that start, once. Save and stop wins over an
  update or switch signaled at the same moment.
- The two files in `/tmp` are removed at every start, so a restarted container starts the server. A `/tmp/dsp-start` left
  from an earlier start is removed when Save and stop begins, so it cannot start the server again.
- A stop of the container that comes while any save is under way (Save and stop, a restart, a switch) lets that one
  finish, Steam closed properly too, and then ends (`stop`, `stop_end`) instead of asking the game a second time. One
  that comes after the save, just before the script starts again, ends it too (`stop_end` sets that trap first).
- Refused: while an import or a restore job runs (it may load a save when it is done), and a load or roll back while the
  state is `stopping`.

## Versions

Each Nebula release is made for one game build. Three sources say which: Thunderstore's changelog endpoint for that
version (`api/experimental/package/nebula/NebulaMultiplayerMod/<version>/changelog/`, the line `Compatible with game
version X` in that version's section; every release since 0.9.20 has it), the `CHANGELOG.md` in the zip, and the one
build string in `NebulaPatcher.dll`. `dsp-mods needs-game` reads them in that order (the zip first when it is in the
cache). A player is checked against the game's major.minor.release only, not the build, and the exact versions of
mods that use the Nebula API; the exact build matters for Nebula's patches on the server.

The image still carries the pair it was tested with (`NEBULA_VERSION` and `DSP_GAME_VERSION` in the `Dockerfile`, as
`DSP_NEBULA_PIN` and `DSP_GAME_PIN`; `tests/test-lib.sh` checks that the README names it and that `bin/dsp-mods` has
the checksums), now only as "tested with" information. The `Versions:` line at start takes the build Nebula is made
for from `/mods/state.json`.

## Updates

`bin/update.sh`, sourced by `server.sh` after the first-run step (skipped with `SETUP=off`, automatic updates off
(the `auto_update` setting, `DSP_CFG_AUTO_UPDATE`; else `AUTO_UPDATE`), or a hook that sets `update=off`):

1. A game swap cut short is finished or undone, also with automatic updates off and before the first-run step (journal `/game/.swap.json`; states `swap-1`, `swap-2`, `back-1`,
   `back-2`; the exe moves first out and last in).
2. `dsp-mods check /mods GAME /data/.updates.json SPEC...` prints one JSON line: `action`, `text` (the log line and
   the page's detail), `watch`, the versions. The decision (`plan()` in `bin/dsp-mods`, tested row by row in
   `tests/test_mods.py`), with A = the installed game, N = the wanted Nebula (newest or pinned), B = the build N is
   made for, P = the Nebula in the profile:

   | Situation | Action | Log line |
   |---|---|---|
   | B = A, N = P, no other mod newer | `none` | `Updates: up to date (game A, Nebula N)` |
   | B = A, N or another mod newer | `mods` | `Updating Nebula P → N (made for game A)` |
   | B newer than A | `game` | `Updating the game A → B and Nebula P → N` |
   | B newer than A, but Steam had another build in the last 24 h | `keep` | `Nebula N needs game B, but Steam offered L. Staying on game A with Nebula P; checking again later.` |
   | B newer than A, but the last game update failed in the last 24 h (no room, sign-in, no download, the move) | `keep` | `Nebula N needs game B; the last try to update the game did not work (...). ...` |
   | B older than A, P made for A (N pinned), or N did not load with A and P is known to | `keep` | `Nebula N is made for game B, older than this server's game A. Staying on Nebula P.` |
   | B older than A, nothing better (a new install after a game patch) | `mods`/`none`, watched | `Nebula N is made for game B; this server has game A. Trying it.` |
   | the same, after N did not load with A | `wait` | `The game was updated to A, and Nebula does not support it yet (newest: N, made for B). ...` |
   | B unknown | `mods`, watched | `Could not tell which game build Nebula N needs; trying it.` |
   | a pair that did not load before (after a crash or a hang only for a while, and the line says until when) | `keep` | `Nebula N did not load with game A before; staying on Nebula P ...` |
   | the same with N = P: another mod is newer or was added, and with it the server did not load | `keep` | `The last change of the mods did not load; staying with the ones installed. Held back: ...` |
   | Thunderstore not reachable | `offline` | `Updates: could not reach Thunderstore (...); starting with what is installed.` |

3. `mods`: a backup (`dsp-backup now update`), then `dsp-mods build`. `game`: a backup; Steam downloads the newest
   game into its own folder exactly as at the first start (`game_download update`, state `game-update`), after a
   check for 10 GB free; when its version is B, or newer than B and that pair is not recorded as `bad` (Steam only
   offers its newest build, and a hotfix Nebula has not caught up with often still loads), it is swapped into
   `/game` (the old one to `/game/.previous`), then the mods; the first load is watched as below. When Steam's folder
   and `/game` are on different mounts the move is a copy, so the new game's size must be free in `/game` too. A move
   that fails halfway is undone (the previous game back, the download dropped). Another build is deleted and
   recorded (`steam` in `/data/.updates.json`), not downloaded again for 24 h; so is a game update that failed for
   want of room, a sign-in or a download (with `why`), so the running server does not restart for it every hour. A
   start of the container (not `DSP_UNATTENDED`) clears that record and tries at once.
   When Steam asks for a sign-in: at a start by the user, the sign-in page opens as at the first start; at the
   server's own restart (`DSP_UNATTENDED`), the update is dropped and the note `steam-sign-in` is set.
   `wait`: the setup page shows `waiting-for-nebula`, the game is not started, and the check runs again every hour. A
   request (SIGHUP) ends the wait: `server.sh` starts again at once (`switch_early`), which carries it out and reads the
   settings anew.
4. When the pair that starts changed, or is not known to load, `/data/.update-pending` is written and the first load
   is watched: `Nebula Multiplayer Mod is incompatible with game version` or `Unhandled exception occurred while
   patching the game` in BepInEx's log (SIGUSR2 to `server.sh`), or the game ending before `==== Game load completed
   ====`, roll back (`dsp-mods rollback`, the game from `/game/.previous` when it changed), record the pair as `bad`,
   and run `server.sh` once more (`DSP_ROLLED_BACK=1`; a second failure ends as usual). A load that completes records
   the pair as `good`. A game that ended before the load without Nebula's words is recorded with `why: crash` and
   counts as bad for 24 h only (it may have been memory or another one-off; after a hang longer, see below). When the mods had changed, the record also has
   the list of them (`mods`). A list changed in the settings is built earlier, by `first_run`; that build is watched and
   rolled back the same way, and `first_run` leaves the old mods in place while the list is still the one that did not load
   (`mods_held`). A load of the old mods does not take that list off the record, a load of changed ones does.

   `/data/.update-pending` stays until that pair has loaded, was rolled back, or another game or Nebula is installed, also
   when the container is restarted in between. A first load that *hangs* (`update_hung`) is rolled back as well: one that
   has not begun to read the save and has written nothing to either log for 10 minutes (or not begun after 30 minutes,
   whatever it writes), or that takes three times as long as the last good load of the same
   save (`/data/.last-load`) and longer than *Save load time-out*. Without an earlier load of that save, a hang while it
   is read is not recognized, because a huge save takes many minutes. A hang is marked with the field `hung`, and when the container
   ends before the rollback, the next start rolls back before it looks at the mods (`update_unfinished`). Stopped earlier, it is
   only watched again. A hang counts as `crash`, and as each try costs the players up to half an hour, a pair that hangs again
   waits longer: 24 h, 3 days, then 7 days each time (`retry_h` in the record, `update_retry_h`). The rollback writes the field `undo` first, so one that was cut
   short is finished by the next start, also with `SETUP=off`.

While the server runs, the keeper (`dsp-backup keeper`) runs the same check every `UPDATE_CHECK_HOURS` (the first one
hour after the start; `UPDATE_CHECK_SECONDS` overrides it for tests). When it would update, it downloads the new mods
ahead (`dsp-mods fetch`), logs `Update ready: ...`, and counts players as established TCP connections on the port
Nebula listens on (from `/proc/net/tcp` and `tcp6`; `ss` only when those cannot be read). After 5 minutes with none it sends SIGUSR1 to `server.sh`, which saves (`save_and_stop`) and
runs itself again (`DSP_RESTART=update`, `DSP_UNATTENDED=1`) in the same container. A game update needs Steam online,
which cannot happen next to the running game's offline Steam, so it is downloaded during that restart.

| Setting (variable) | Meaning |
|---|---|
| `auto_update` (`AUTO_UPDATE`) | `on` (default) or `off`. The keeper re-reads it with the other settings: turned off, it stops checking (and forgets an update it had found); turned on, it checks again without a restart. A mode without updates (or `SETUP=off`) passes `DSP_UPDATES_OFF=1`, which wins. |
| `update_check_hours` (`UPDATE_CHECK_HOURS`) | While running, default 6 (fractions allowed); `0` = only at a start. A shorter interval takes effect at once. |

### Update notices (`bin/dsp-notice`)

The image cannot update itself, so it tells its owner when an important release is out. `notices.json` in the root of
the main branch is the source (how to write one: [CONTRIBUTING.md](../CONTRIBUTING.md#update-notices)):

```
{"v": 1, "latest": "1.2.1", "notices": [{"id": "2027-01-critical", "level": "critical", "below": "1.2.1",
  "title": "...", "text": "..."}]}
```

`level` is `critical` or `info`; `below`: shown to releases older than that. Unknown fields and entries that are not
right are left out, so an old image can read a later file; `v` stays 1 as long as that holds (any other `v` is refused).

- `dsp-notice loop`: started once per container by `entrypoint.sh` in mode server (also with `WEBUI=off`), like the
  WebUI's subshell: it stays through every `exec server.sh` and ends with the container. It checks 60 s after the start, then every
  12 hours, give or take 10%, each time in a process of its own. With the setting off it only looks at `settings.json`
  every 10 minutes, so turning it on works without a restart.
- `dsp-notice check`: one request with a fixed `User-Agent` (no version, id or name), https only, no redirect,
  10 s in all (only a name lookup that hangs can take longer; the loop ends the check after 120 s), at most 64 KB. The checked answer goes to `data/.notice.json`, written whole. Any failure is
  silent and keeps the last good answer.
- `dsp-notice log`: `server.sh` runs it at each of its starts: one `WARNING: Update needed: ...` line per critical
  notice, else one plain line when `latest` is newer. The loop logs a notice that is new since then.
- **Which release this is:** `DSP_IMAGE_VERSION` as `x.y.z`, compared as numbers. Anything else (`dev`,
  `dev-<commit>`, an own build) makes no request and shows nothing.
- **Trust:** the file is only words. A title has at most 80 characters, a text 400 (longer ones are cut), at most 5 notices;
  control and invisible characters go out; the page uses text nodes, and its link is the releases page, fixed in
  `views.js`. Nothing in the file can start an action.
- **Setting:** `update_notices`, read through `dsp-backup settings get` (`Settings.notices_on`). A settings file that
  cannot be read counts as off: it may say so. With `ENV_WINS=on` and a valid `UPDATE_NOTICES` the file does not matter.
  An `UPDATE_NOTICES` that is not valid (`disabled`) is not stored, but counts as off as long as no stored value applies.
- **On the page:** `notice` in `/api/state` (also with `--setup-only`): `{critical: [{id, title, text}], info: [...],
  latest}` for this release, or null. `noticeBanners` and `noticeLines` in `views.js` draw it. *Hide for 7 days* is kept in the
  browser (`localStorage`, by `id`); a hidden critical notice still has its quiet line on the Server tab.

## Worlds

Users call a world a **save**: the WebUI (the *Saves* tab, *New save*, *Load this save*), the README, the template
and the messages the WebUI shows say save. The code, the `dsp-backup world ...` commands, the API (`/api/worlds`,
the `world` fields) and the folders (`saves/worlds/<id>/`) keep the word world; this section uses it too.

`bin/dsp-backup world ...`, on in mode server (`worlds=on` in `server.sh`; an image built on this one can turn it
off in its hook, and then everything behaves as in 1.0). One folder for the user, the game's `Save/` for the
running world only.

| Path | What |
|---|---|
| `saves/` | `DSP_WORLDS`; default `/appdata/saves`, else `/data/saves` (Compose with separate volumes) |
| `saves/README.txt` | written at every start: which world runs, what goes where |
| `saves/import/` (`done/`, `rejected/`) | drop zone; sources move to `done/` after an import, refused ones to `rejected/` with `<name>.why.txt` |
| `saves/worlds/<id>/` | `world.json` (`id`, `name`, `created`, `source`, `last_played`; `moving` while an import's originals still have to move to `done/`: {file: [size, mtime in ns]}, finished by the next import or start; while they cannot move, a start does not import them again), `<id>.dsv` + its other files while the world is not running, `previous/` (the Save folder's other files from its last good switch-out, one generation; `previous/failed-<time>/` what a load that failed left), `kept/` (other named saves, as 1.0's Save folder may hold; never deleted), `RUNNING.txt` on the running world; `previous.restore/` only while a restore over it runs |
| `saves/trash/<time>_<id>/` | deleted worlds, purged at a start after `TRASH_DAYS` (14) days |
| `backups/<id>/` | that world's backups (the 1.0 ones stay in `backups/` and count as `legacy_world`'s, `main`, when they are older than `migrated_at`; newer ones there, or any on an install without a migration, belong to no known world: listed with world `""`, never pruned, restored only with `--new`) |
| `data/.world-state.json` | `{active, since, previous, legacy_world, migrated_at, pending_load, switch_failed, needs_attention, retry}`; like the request, written to a temporary file that is fsynced, renamed over, and the folder fsynced |
| `data/.world-request.json` | the pending request, `{action: switch, to, when: idle\|now, by, created}` or `{action: restore, backup, when}`; plus `journal` once `world apply` has begun (for a restore: `begun`) |
| `data/.save-applied` | `{value, identity}`: SAVE applies once per value and file |
| `data/.worlds.lock` | `flock`: every command that changes worlds takes it (10 s, then `busy`); `world apply` waits for it |
| `/data/.last-load` | the world loaded last and the seconds it took; only `update_hung` compares with it |
| `/tmp/dsp-load-refused` | why the game did not take the save in this run (`load_watch`) |
| `data/.import.lock` | `flock`: held for a whole import, from the look at the files until the originals are in `done/`. A second import is `busy` after 10 s; a start waits for a running one (30 minutes at most), so it does not import the same files again. A killed import leaves it free |
| `/tmp/dsp-server.pid` | `server.sh`'s pid (the same across its `exec`s); `world load --now` sends SIGHUP to it, only when `/proc/<pid>/cmdline` names `server.sh` |

World id: `[a-z0-9][a-z0-9_-]{0,39}`, not `import`, `previous`, `trash`, `worlds`, `done`, `rejected`, `saves`,
`world`, `kept` or `restored-*`. It is the folder name and the name passed to `-load`, and never changes; the display
name is in `world.json` (`world.json` and `RUNNING.txt` are never part of a save set).

**Galaxy names.** A new world made without an id (the first start of a new install, *New save* with the name left
empty, `world new` without ID) gets a random name written like a container name: `galaxy_name` joins a star or
constellation name, an adjective and a noun from our own short lists (`NAME_STAR`, `NAME_ADJ`, `NAME_NOUN`) as
`star-noun`, `adjective-noun` or `adjective-star-noun` (`cygnus-drift`, `silent-expanse`, `pale-orion-reach`), with
`random.SystemRandom`. `Worlds.galaxy_id` draws until the name is a valid id that no world folder, trash entry
(`<time>_<id>`) or backup folder (`backups/<id>/`) uses; after 200 tries a number goes on the end. The display name
of such a world is the id itself. A 1.0 upgrade still becomes `main`.

**Seed of a new game.** The server starts a world without a `.dsv` with `-newgame-cfg`. Nebula
(`NebulaModel/CommandLineOptions.cs`, `ParseNewGameConfigArguments`) first makes a game description with a random
seed (`new DotNet35Random((int)(DateTime.UtcNow.Ticks / 10000L))`, then `random.Next(100000000)`, 64 stars,
resources 1.0), then `GameDescSettings.ApplyModConfigFileSettings` reads `BepInEx/config/nebulaGameDescSettings.cfg`,
whose `galaxySeed` defaults to `-1` ("Negative value: Random") and replaces the seed only when it is 0 or more. So
two fresh servers get different galaxies unless the user set a seed in that file; the image writes no seed of its
own and never changes the file. When the game has loaded (`world loaded`, called by the keeper), the line
`>> Creating new game (SEED, STARS, RESOURCES)` from the game's log goes into the world's `world.json`
(`galaxy_seed`, `star_count`, `resource_multiplier`), so the WebUI shows the seed and the stars before the first autosave; after that
the save's own header is read.

**The mecha in an imported `.dsv`** (`carry_mecha`). The `.dsv` holds the mecha of whoever played at that PC. Nebula's
`.server` holds those of the players who joined, and for the host an entry without one; a dedicated server hands out
mechas from the `.server` alone. So the import reads the mecha in its own copy of the `.dsv` and writes it into its own
copy of the `.server`; the originals go to `done/` as they came, and the other entries stay byte for byte.

- *Finding it.* The file is searched in 4 MB pieces for the number that ends every mecha with the bag right behind it
  (at most 2 GB and 60 s); then a player has to fit exactly between a start in the 8 MB before and the factories
  behind. Exactly one fit counts. `MECHA_FORMATS` lists the known versions, each read in real saves: GameData patch
  20 with Player 6 and Mecha 10 or 11 (game 0.10.32 and 0.10.33), patch 23 with Player 8 and Mecha 11 (0.10.35). A new
  format goes in there only after it was read in real saves.
- *The host's entry* is the last one in the file, because Nebula writes it last. It is filled when it holds no mecha, no
  other entry with its key holds one (Nebula takes the first of those), and it stands on the same planet at the same
  place as the player of the `.dsv` (`joins`). An entry with a mecha is never replaced. Nebula writes the host's
  entry without one; loaded and saved again it has a bag of 4 slots, which counts as none too.
- *Else*, and without a `.server`, the mecha goes into an entry of its own (`command`). Its key starts with `mecha`, and
  Nebula's `/playerdata load mecha` copies it into the mecha of the player who types it: bag, logistics slots, warpers,
  energy and looks, and it takes him to where the save was made. Any player can do that, as with every entry.
- *In hand.* A stack at the mouse pointer is in no slot of the bag, and Nebula has no field for it. It goes into the first
  free slot; with a full bag it stays behind, and the result says so.
- *A dedicated server's own save* (`server`) is left alone: Nebula marks the server's player as dead with his drones
  off, and every player is in the `.server` already. That player keeps his health. One who was really destroyed has
  none, so he is not taken for a server when his drones are switched off.
- *Anything else* (`left`): another format or revision, bytes too many or too few, a player who was dead when it was
  saved. The `.server` stays as it came and the import goes on. Its result says so in plain words, and the log has the exact reason.

**Start** (`server.sh`, before the setup and Steam, the game stopped): `world init` (folders, README, stale staging
folders, trash purge; with no state yet, migration: the saves in `Save/` become world `main` in place, nothing
moves; then every good set in `import/` is imported; with still no world running, the first imported world, else
an existing one, else a new empty world with a galaxy name; a restore over a world that was cut short is finished, or its save put
back), then `world apply` when a request is pending (a SAVE never replaces it), then SAVE (`world save-var`), then
`world apply --final`. With no request, `world apply` puts the active world's save back into an empty `Save/` (a
switch cut short whose record was lost), and `--final` keeps a world that needed attention waiting (exit 3) across
restarts, unless `world retry` set `retry` for one more go.

**Switch** (`world apply`, journal steps in the request, each written before the next step starts):
`picked` (the running world's newest complete regular `.dsv` and its set, or, for a world that never finished
loading (`back`, or `pending_load` on it), its own `<id>.dsv` when complete; none complete while `.dsv` files exist:
refused, nothing moves, `switch_failed`; a `.dsv` in `Save/` that is another world's own `<id>.dsv`, missing from
its folder, is a switch cut short whose journal is lost: needs attention, nothing moves), `filed` (that set renamed
to `worlds/<from>/<from>.*`, the `.dsv` last), `cleared` (other named saves, not `_*` or `restored-*`, to `kept/`;
everything else in `Save/` to `previous.new/`), `swapped` (`previous.new/` becomes `previous/` when it holds
anything; for a world that never loaded it goes to `previous/failed-<time>/` instead, so its last good autosaves
stay),
`moved-in` (`worlds/<to>/<to>.*` into `Save/`, the `.dsv` last), then the records: `RUNNING.txt`, `last_played`,
state (`active`, `pending_load`), the request deleted. A container stopped at any point, or a disk error (exit 3:
`server.sh` waits on needs-attention; the next try goes on), resumes from the journal. Renames only; across file
systems (EXDEV) a copy checked by sha256, then the source is deleted. A world with no `.dsv` starts a new game.
A restore over the running world has no journal: when it fails (no room, a damaged backup) or was cut short (`begun` is
found at a start), the request is dropped, the save there is loads, and `switch_failed` says why.

**Signals.** `world load ID --now` writes the request and sends SIGHUP to `server.sh`; `when: idle` leaves it to the
keeper (world loaded, nobody connected for 5 minutes, a backup under way finishes first). The keeper looks who is connected in
every round, so the time before the request counts, and when nobody has been on since the game loaded it asks at once
(`nobody`); it writes when the last player left to `/tmp/dsp-last-left`, which `/api/state` gives as `players.left_at`. An
automatic update does not go by this: it always waits 5 minutes. SIGHUP sets
`restart_for=switch` (trapped at the very top of `server.sh`): before Steam starts the script starts again at once;
once the game runs, the switch branch does `keeper_end`, `save_and_stop`, then `exec server.sh`, whose `world apply`
carries it out. An update restart pending at the same time is done by the same restart. While `server.sh` only waits
(`needs-attention`, `waiting-for-nebula`) there is no keeper and nobody can be connected, so `when: idle` is signaled at once
too (`nobody_can_be_on`; `world load`, `world restore --over`, `restart`).

Docker can start a container with SIGHUP ignored. On two Unraid servers about 1 in 6 starts did (18 of 102, December 2026), none of 41 on a PC with
Docker as a system service. Bash cannot trap a signal that was ignored when it started, so `server.sh` looks right after its trap
(`trap -p HUP`) and, when it did not take, starts itself once more with the signal at its default (`DSP_HUP_RESET`). Until 1.1.0
every restart, switch and roll back was lost in such a container, and the keeper, which ended itself after asking, was gone
too: no more backups. Now the keeper runs on until `server.sh` ends it, and asks again after 10 minutes (`Keeper.ask`).

**A world that does not load.** After a switch, `pending_load` is set until the keeper sees
`==== Game load completed ====` (`world loaded`; status.json then says `server-running`). The game ending before
that (`server.sh` greps the log) or `WORLD_LOAD_TIMEOUT_MIN` (30) passing (the keeper) runs `world failed`: a
request back to the world before (`back: true`), `switch_failed` with the log's last error line. When the world gone
back to fails too, or there was none: `needs_attention`, and once the game has ended (after a time-out it is left running) `server.sh` waits (no cpu, no restart loop) for a new
request (SIGHUP) or a stop; a restart or reboot keeps it waiting (`world apply --final`), and *Try again* (`world
retry`) gives the world one more go, as do a restore over it and a restart for new settings. The health check stays healthy while it waits (an autoheal restart would only
land there again).

**A save the game refuses.** A damaged save, or one from a newer game, does not end the program: it stays up without a world and
refuses every player. `load_watch` in `server.sh` reads the game's own log (`/data/logs/player.log`, emptied at every start)
every 5 seconds until the save has loaded. The load of a save is over when `Game loaded. Loading total time` is there; when
`GameMain.Begin()` is missing before it and the game gave a reason or an error, the save was refused (`load_refused`). Seen
for 30 seconds, it ends the game, and `world failed ... --refused` goes back to the world before, or to `needs_attention`
without one. The time a load takes plays no part. Not seen: a load that goes on without end, and an error of a mod
after the save itself was read.

**SAVE** (`world save-var`): never while a request is pending (it waits for the next start, and is not recorded);
a world id that is not running becomes a switch request; a stem in `Save/` is loaded
at this start (1.0 behavior) when its `.dsv` is complete; either is recorded in `.save-applied` with its identity
(the world's `created`, or the save's header time, tick and size) and not applied again until SAVE changes, the file
is replaced, or SAVE is emptied (which clears the record).

**Backups per world.** `Config.world` is `DSP_WORLD` (set by `server.sh`) or the state's `active`; backups go to
`backups/<world>/`, `backup.json` and the small `.<name>.meta.json` next to each backup carry `world`. Prune keeps
`BACKUP_KEEP` per world (for `main` the 1.0 ones count too and are deleted like the others); other worlds get no new backups, and the disk-fit warning
counts what their backups take. `RESTORE` takes the running world's backups (for `main` the 1.0 ones too); `world restore` the rest.

### Interface for the WebUI (stable)

Every command prints one JSON object on stdout with `--json`: `{"ok": true, ...}`, or
`{"ok": false, "error": CODE, "message": TEXT, ...}`. Log lines go to stderr. Exit codes: 0 done, 2 refused
(`bad-request`, `not-found`, `exists`, `running`, `refused`, `no-room`, `copying`, `needs-confirm`, `fixed`, `settings-unreadable`, `damaged`, `io`),
4 `players-connected` (with `players`), 5 `busy`. Ids and names are checked here; no command takes a path.

| Command | Result fields |
|---|---|
| `world list` | `active`, `since`, `worlds_folder`, `save_override` (SAVE as set), `request`, `pending_load`, `switch_failed`, `needs_attention`, `ignored` [{`name`, `why`}], `worlds` [{`id`, `name`, `running`, `created`, `source`, `last_played`, `size`, `large` (>= 1 GB), `has_save`, `has_server`, `mod_files`, `galaxy_seed` and `star_count` (without a save: from `world.json`), `backups` (count), `save`: {`file`, `game_name`, `saved_with`, `game_tick`, `play_time_h`, `save_time_utc`, `galaxy_seed`, `star_count`, `dark_fog`, `resource_multiplier`, `length_ok`} or null}] |
| `world status` | `active`, `since`, `previous`, `request`, `pending_load`, `switch_failed` {`world`, `back_to`, `error`, `at`}, `needs_attention` {`world`, `error`, `at`}, `save_override`, `server_running` |
| `world scan` | `folder`, `installed_game`, `ignored`, `sets` [{`name`, `source` (import or save-folder), `files`, `size`, `save` {header fields}, `status` (ok, warn, needs-confirm, copying, refused), `refused` [text], `warnings` [{`code` (older, no-server, server-mismatch, mods), `text`}], `mod_files`, `suggested_id`}] |
| `world import NAME [--id ID] [--name TEXT] [--source import\|save-folder] [--allow-server-mismatch] [--load [--now [--force]]]` | `id`, `name`, `warnings`, `mecha` {`way`: joins, command, there, server or left, `type`: for command, what to type in the game, `text`: for the person, "" when there is nothing to say}, `load` (as `world load`) or, when the import is done but the load was refused, `load_error` {`error`, `message`} (`ok` stays true). The display name: TEXT, else ID when it is given and is not the `suggested_id`, else the in-game name (which stays in `save.game_name`) |
| `world load ID [--now [--force]] [--by web]` | `requested` (the request), `signalled` |
| `world cancel` | `cancelled`, `request` |
| `world new ID [--name TEXT]` / `world rename ID TEXT` | `id` (, `name`) |
| `world delete ID --confirm ID` | `id`, `trash` |
| `world restore BACKUP --new [--id ID] [--name TEXT]` | `id`, `backup`, `from_world`. The display name: TEXT, else ID when it is given and does not end like the default id (`-restored-<date>-<time>`), else `<name> (restored <time>)` |
| `world restore BACKUP --over [--now [--force]]` | `id`, `backup`, `done` (true: an idle world, done now; false: a request for the running one), `signalled`. An idle world: unpacked and checked first without the worlds lock (100 MB/s and paused while the game saves, when it runs), then renames only under the lock, its old set held in `previous.restore/` until done; a stop halfway is finished or undone by the next `world init` (the file `.all` in there says that the old set is complete in it, so what lies in its place is the backup's) (refused while a switch of that world is under way); a backup of no known world: `refused`. The backup of a request is read only when the server has stopped for it, at the next start |
| `world backups` | `folder`, `keep`, `backups` [{`name`, `world`, `legacy`, `reason`, `time`, `size`, `compressed`, `game_version`, `stem`, `play_time_h`}] |
| `world restore BACKUP --over ... [--by web]` | also `world`: the world it restores over (the backup's own, not always the running one) |
| `world verify BACKUP` | *Check backup* on the page: reads all of it and compares the size and sha256 of every file with its `backup.json`; changes nothing. `backup`, `world`, `legacy`, `files`, `stem`, `game_version`; at the lowest priority and 100 MB/s. A backup that does not match, or that the disk cannot read (EIO): `damaged`; `world restore` gives the same code when it reads the backup at once (`--new`, or `--over` an idle world). A folder backup in which every file is right and only one too many lies there (`Thumbs.db`, `.DS_Store`): `refused`, and the message names that file |
| `world move-backups` | `moved`, `bytes`, `left` [{`name`, `why`}], `stopped` (why it ended early, or ""), `cancelled`, `over` and `over_later` (moved ones over Backups to keep: of the running save, of the others); `refused` when both folders are one (with `same`, unless the paths already show it); `busy` while another move runs. See Backups, Moving old backups |
| `world dismiss` | `dismissed`: closes the `switch_failed` note |
| `world retry` | `signalled`: with `needs_attention` or a journal, SIGHUP to `server.sh` (the switch resumes, or the world loads again); otherwise `refused` |
| `now manual --json` | `backup` (its name as `world backups` lists it, or null) and `skipped` (why not); `busy` (exit 5) while another backup is written or moved: it and the keeper's worker share the non-blocking `flock` `data/.backup.lock` |
| `settings show` | `values`, `origin` {key: {`from`: webui, template, default or env (`ENV_WINS=on`), `stored`}}, `fixed` {key: the variable that fixes it}, `env` {key: {`var`, `raw`, `valid`, `value`, `differs`}}, `defaults`, `ranges`, `cpus` {`allowed`: the CPU threads this container may use, `host`: the host's, `quota`: a CPU quota and not the cpu set is what limits it, `workers_auto`: the game's worker threads with `workers` on `auto`, `backup_threads_auto`: the compression threads with `backup_threads` on `auto` at the compression set now, `cores`: the CPU threads of the container's cpu set by core, each with its hyperthread, `[[0,16],[1,17],...]`, without the isolated ones, `isolated`: the CPU threads left out of `cores` because the host keeps them isolated, usually `[]`}, `pin` {`state`, `from`}, `mods_installed`, `restart_needed` (the mods), `restart_keys` (the settings read only at a start), `pending_restart` (those that changed since the server started), `restart` (the restart asked for, `data/.restart-request.json`, or null) |
| `settings set` | stdin `{"set": {...}, "reset": [...]}`, all or nothing; the answer is `settings show`'s |
| `settings pin` | stdin `{"new": PIN}` or `{"remove": true}`: `pin` {`state`} |

`save_override` (in `list` and `status`) is null, or `{value, applied, at}`: `applied` once `.save-applied` has
that value (SAVE is then not applied again, so switching stays possible).

A backup is named as `dsp-backup list` shows it, or `<world>/<name>` when two worlds have one of that name.
Internal (server.sh and the keeper): `world init`, `world apply`, `world save-var VALUE`, `world failed WHY [--refused]`,
`world loaded`, `world active`, `settings seed`, `settings shell [--started]`, `settings get KEY`. Console only: `settings reset pin`,
`settings reset KEY`.

**What the log and status.json say during a switch.** Every step has a line in the log, and `state` and `detail`
(`since`: when that step began) in status.json, in this order:

| `state` | `detail` | Log |
|---|---|---|
| `switching` | Saving before the switch | `Saves: saving A before the switch to B...`, `Stop requested: ...`, `Shutdown save is complete` |
| `switching` | Closing the game | `Closing the game...` |
| `switching` | Closing Steam | `Closing Steam...`, `Restarting the server to switch saves` |
| `switching` | Switching saves to B | `Saves: switching from A to B ...`, `Saves: B is the running save now` |
| `server-starting` | Getting ready to start | the settings, versions, backups and workers lines |
| `server-starting` | Starting Steam | `Starting Steam (-silent)`, `Waiting for Steam (offline mode)` |
| `server-loading` | Loading the save B (130 MB) | `Saves: loading B (130 MB)...` (with the file's name when it is not B's own, such as `_lastexit_`) |
| `server-running` | empty | `Saves: B is loaded (46 s); players can join` |

The last line comes from the keeper (`step_loaded`, which looks at the game's log every 3 s until then), also with
backups off and for a new game (`Creating the new game B`). A restore over the running save says *Saving before the
restore* and *Restoring the backup*. A restart and an update are the same with `server-starting` and *Saving before the
restart* or *the update*, without the switch itself (an update adds its own states). When the save had not finished
loading (`game_loaded`: the game's log lacks its line), there is nothing to save: *Stopping the load*, and `Saves: A had
not finished loading; nothing to save`. A game that ends by itself during the load gives `server-starting` with *Closing
Steam*, then the switch back. A stop of the container has the
log lines (`Saves: saving A before the stop...`), but status.json stays at `server-running`. *Save and stop* has the
state `stopping` with *Saving before the stop*, *Closing the game* and *Closing Steam*, then `stopped` with *Saved and stopped* or
*Stopped, but the game was not saved*.

status.json (`login_status`, `bin/lib.sh`) also carries `world`, `switching` (the world a switch goes to while it
is under way), `switch_failed` and `needs_attention` (texts, empty when none), and the states `switching` and
`needs-attention`.

## Settings

`data/settings.json` (mode 0600, written whole under the `flock` `data/.settings.lock`) holds what the WebUI sets
(the backup settings on its Backups tab, the rest on Settings), each with its `origin` (`from`: `template` or
`webui`, `at`), and the PIN. The keys, their variables and the values the WebUI may send (`setting_check`; a
variable's number out of range is moved into it and a fraction rounded, a value above 0 never to 0 (not for `WORKERS`, `BACKUP_THREADS` and `BACKUP_COMPRESSION`, nor a fraction in `BACKUP_KEEP` or `BACKUP_EVERY`: those are not valid), with a log line
at the seed, `setting_from_env` and `setting_env_note`; `EXTRA_ARGS` from a variable is split on any white space):

| Key | Variable | Values | Read by |
|---|---|---|---|
| `backups_on`, `backup_keep`, `backup_every`, `backup_compression` | `BACKUP_KEEP` (0 = off), `BACKUP_EVERY`, `BACKUP_COMPRESSION` | on/off, 1-1000, 0-100000 min, 0-4 | `Config`, the keeper (live) |
| `backup_threads` | `BACKUP_THREADS` | `auto` or 1-64 (as text), default `auto` | `Config` (live): the threads that compress a backup |
| `backup_activity` | `BACKUP_ACTIVITY` | on/off (default on) | the keeper (live): the extra backup after big changes |
| `mods` | `MODS` | up to 30 `Author-Name[-version]` | `server.sh` at a start (a change makes the Game card offer the restart: `restart_needed`) |
| `auto_update` | `AUTO_UPDATE` | on/off (a variable: anything but off, 0, false, no is on) | `update.sh` at a start, the keeper (live) |
| `update_check_hours` | `UPDATE_CHECK_HOURS` | 0-720, fractions allowed | the keeper (live) |
| `nebula_version` | `NEBULA_VERSION` | `""` (newest; `latest` too) or `X.Y.Z` | `firstrun.sh`, `update.sh` at a start |
| `workers` (*CPU cores*) | `WORKERS` | `auto` or `cpus:LIST` (stored sorted, as ranges: `cpus:0-3,16-19`); the older `game` or 0-999 (as text) still work | `server.sh` at a start |
| `steam_offline` | `STEAM_OFFLINE` | on/off (a variable: 1/0, on/off, true/false, yes/no) | `server.sh` at a start |
| `stop_wait` | `STOP_WAIT` | 5-3600 s | `server.sh` at the stop |
| `world_load_timeout_min` | `WORLD_LOAD_TIMEOUT_MIN` | 0-1440 min (0: no limit) | the keeper (live) |
| `trash_days` | `TRASH_DAYS` | 0-100000 days | `Config` (each `dsp-backup` run, the WebUI) |
| `steam_wait` | `STEAM_WAIT` | 10-3600 s | `server.sh` at a start |
| `steam_close_windows` | `STEAM_CLOSE_WINDOWS` | on/off (default off) | `server.sh` at a start; see [Steam without its windows](#steam-without-its-windows) |
| `extra_args` | `EXTRA_ARGS` | up to 1000 characters on one line | `server.sh` at a start |
| `update_notices` | `UPDATE_NOTICES` | on/off (default on) | `bin/dsp-notice` before each check, `dsp-web` (live) |
| `join_port` | none (WebUI only) | 1-65535, default 8469 | `dsp-web` (`join_port` in `/api/state`: the port the header and the Server tab's join address show; not set, the game's own port) |

```
{"version": 1,
 "values": {"backups_on": true, "backup_keep": 12, "backup_every": 60, "backup_compression": 2, "mods": ["A-B"]},
 "origin": {"backup_keep": {"from": "template", "raw": "12", "at": 1766300000}, "mods": {"from": "webui", "at": ...}},
 "pin": {"state": "set", "salt": ..., "hash": ..., "iter": 200000, "from": "webui", "at": ..., "ver": 1}}
```

One rule, in `Settings.effective` (so the keeper, `server.sh`, the console and the WebUI agree): the stored value
when the key is there, else a valid environment value (`BACKUP_KEEP=0` means `backups_on` false), else the
default (off for an `UPDATE_NOTICES` that is not valid). `server.sh` runs `dsp-backup settings seed` at every
start in mode server, before `world init`: each key the file does not have and the environment gives validly is
stored with origin `template`; a stored key the environment now contradicts stays, with one log line
(`Settings: BACKUP_KEEP=24 in the template is ignored; the WebUI's value 12 is used ...`). Resetting a key deletes it,
so the environment (or the default) applies at once. Modes that never seed (an image built on this one) keep plain
environment behavior. `ENV_WINS=on` puts the environment first (below). A hook's `backups=off` is `DSP_BACKUPS_OFF=1`, which turns backups off whatever is stored.

- `ENV_WINS=on` (on, 1, true, yes; default off, because the 1.0 template put nine of these variables into every
  install): `Settings.fixed` is asked first in `effective`, and a variable with a valid value wins (origin `env`). The
  seed stores nothing for it and leaves a stored value alone, so that one applies again when the variable is gone.
  `change` refuses a fixed key (error `fixed`, HTTP 409; a reset too), and `show` lists them as `fixed: {key: variable}`
  for the page. An empty variable or one that is not valid fixes nothing; `AUTO_UPDATE` then has to be one of the
  on/off words, and a `MODS` that cannot be read is not passed on. Out of range is moved into it, as always. The
  seed logs each problem, and one line with the names in use (`Settings: ENV_WINS=on; set by variables, over the WebUI:
  BACKUP_KEEP, ...`). A value that differs from the stored one gets its own line (`overruled_note`), a WARNING when
  fewer backups are kept or none. A stored value with origin `template` whose variable is gone still applies, also with
  `ENV_WINS=on`, with a line that names `dsp-backup settings reset KEY`: dropping it by itself could delete backups or
  take away mods a save needs. `WEBUI=off` does not turn it on.
- The keeper re-reads the backup settings when the file changes (one `stat` per 15 s round), so they apply live;
  the worker it starts reads them itself. Compression applies from the next backup.
- `server.sh` (mode server) runs `settings_load --started` (`bin/lib.sh`) right after the seed, before the setup:
  `dsp-backup settings shell --started` prints `DSP_CFG_<KEY>=VALUE` lines for `auto_update`, `nebula_version`,
  `workers`, `steam_offline`, `stop_wait`, `steam_wait`, `steam_close_windows`, `extra_args` and `mods`, which become shell variables of
  that name, not exported. The variables of the template (`MODS`, `WORKERS`, ...) are never written: `server.sh` starts
  itself again for a restart (`exec`), and a value written over them would come back at the next seed as the
  template's. Every reader takes `${DSP_CFG_X-${X:-default}}`: the setting when it is set (also when empty, such as
  the newest Nebula over a pinned `NEBULA_VERSION`), else the variable, so other modes (no `settings_load`) and a
  `dsp-backup` that cannot answer keep plain environment behavior. `workers` left at its default prints `""`, so a
  hook's `WORKERS_DEFAULT` still applies. A `MODS` this version cannot read (not stored) is passed on as it is, as
  in 1.0, and `dsp-mods` reports it.
- `--started` also writes `data/.settings-started.json`: the values of the settings read only at a start
  (`SETTINGS_RESTART`: `nebula_version`, `workers`, `steam_offline`, `steam_close_windows`, `extra_args`) this run uses. `settings
  show` lists those that differ now as `pending_restart`; the WebUI then says *Applies at the next restart* on that
  card and offers the same restart as *Multiplayer* (`dsp-backup restart`, the keeper's `step_restart`), which runs
  `server.sh` again and so reads them. `stop_wait` is read again at the stop (`stop_wait_now`, 5 s at most, else the
  start's value), `steam_wait` only matters at a start, and the keeper re-reads `auto_update`,
  `update_check_hours` and `world_load_timeout_min` with the backup settings, so none of those needs a restart.
  Extra mods that differ from the installed ones (`restart_needed`) make the Game card offer the same restart:
  `server.sh` builds them again at its start (`mods_needed`). A restart request is shown, with *Cancel*, on each
  card that needs it, and on the Game card when none does anymore (`views.restartBits`, `showRequest`), so a
  request whose setting was put back can still be canceled.
- CPU cores (`workers`): the game sizes its worker pool from the host's CPUs, so `server.sh` writes the number into the
  game's `options.xml` at every start (`workers_pick`). `auto`: the CPU threads the container may use (cpu set or quota,
  the smaller one) minus 1; 2 with 2, no workers with 1. `cpus:LIST` (the page's *Manual*): the same rule for the CPUs of LIST that are in the
  container's cpu set and not isolated on the host (`cpus_pick`); when none is, a warning in the log and `auto`. Linux does not spread
  threads over isolated CPUs (`isolcpus`, Unraid's *CPU Isolation*; `/sys/devices/system/cpu/isolated`): all that is started there stays on
  one of them. `auto` is not changed by them. `game` (the game's own number) and a number,
  both from 1.1, still work and limit no CPUs; the page shows such a value as *Set earlier* until *Auto* or *Manual* is saved
  (a list too, when there is no core to choose from).
  With `cpus:LIST` the script moves itself onto those CPUs (`taskset`) before it starts Steam, so Steam, Wine, the game
  and the keeper with the regular backups start there. `dsp-web` and the jobs it runs were started by `entrypoint.sh`
  and keep all CPUs; the first setup and an update at a start come before the move, so they have all CPUs too.
  The game asks for all CPUs again for each thread it starts (`SetThreadGroupAffinity`), and Wine
  grants it; a few threads of Steam's do the same. So `cpus_hold` puts all threads of every Windows program (an `.exe` in its
  command line) and of the wineserver back every 2 s while the game runs. The affinity survives the script's own restart (`exec`): with `DSP_CPUS_PINNED` set, the next run first takes all CPUs
  again. `backup_threads` on `auto` counts the container's CPU threads, not the ticked ones.
- Ticks per second: not a setting (1.0 and the first 1.1 builds had `UPS`, passed as Nebula's `-ups`). Nebula sets
  the game's tick target right after the game starts, but the game puts it back to its own 60 while it loads, so on a
  dedicated server it never held (measured: the target was 0, the game's default, in every window). Holding one
  needs a plugin, which is planned with a later stats plugin. A stored `ups` is dropped at the next seed
  (`SETTINGS_RETIRED`) and never read; a `UPS` still set gets one line at each start from `server.sh`
  (`Settings: UPS=... is ignored: ...`), and the game gets no `-ups`.
- `SAVE` and `RESTORE` stay variables only (one-shot actions, applied once per value); they are not settings, not in
  the template, and the WebUI's *Load* and *Roll back* do the same.
- The PIN: pbkdf2-sha256, 200 000 rounds, 16-byte salt. It is set in the WebUI only (*Settings > Access*, `settings
  pin`); no template variable gives one. A removed PIN is `{"state": "off"}`. `ver` goes up at every change.
  `settings reset pin` (the console recovery) sets it to off, so the WebUI is open on the home network until a new
  PIN is set there. Neither the PIN nor its hash is ever logged or put in argv: `settings set` and `settings pin`
  read JSON on stdin.
- A file that is there but cannot be read (not JSON, a permission error) is never taken for "no PIN": the backup
  settings fall back to the template's values and the defaults, but reading the PIN raises (the WebUI is read-only,
  `settings-unreadable`) and every write refuses; only `settings reset pin` moves it aside
  (`settings.json.bad-<time>`) and starts again from the template.
- Run as root (the Unraid console, `docker exec`), `dsp-backup` first starts itself again as `PUID:PGID` through
  `setpriv`, as `entrypoint.sh` does, so the files it writes stay the server's.

### Multiplayer (nebula.cfg)

*Settings > Multiplayer* sets five keys of `[Nebula - Settings]` in `data/game/BepInEx/config/nebula.cfg`
(`dsp-backup multiplayer show|set|apply`, class `Multiplayer`): `ServerPassword`, `RemoteAccessEnabled`,
`RemoteAccessPassword`, `AutoPauseEnabled`, `EnableInvincibleMode`. Nebula reads the file once, at game start
(BepInEx `ConfigFile`, which also writes it back whole then), so a change applies at the next start.

- Writing: only those keys' values change; every other line, comment, spacing and line ending stays byte for byte
  (a key that is there keeps its line; a missing one is added at the end of its section with BepInEx's two comment
  lines; a missing section at the end of the file). Strings are escaped as BepInEx does (`\\`, `\"`). The old file
  is copied to `nebula.cfg.bak`, the new one written to a temporary file and renamed over it, under the `flock`
  `data/.multiplayer.lock`. The same values again write nothing.
- Passwords: up to 64 printable characters, no spaces at either end; `""` removes one. They come on stdin (never
  argv), are never logged (the log says `join_password set`) and never sent back: `show` gives `passwords:
  {join_password: true|false, commands_password: true|false}`. Player commands on with no commands password is
  refused (`bad-request`, `field: commands_password`): Nebula would then give the commands to everybody.
- Before the first start (no file yet) the values wait in `data/.multiplayer-pending.json` (0600). `server.sh` runs
  `dsp-backup multiplayer apply` after staging, before the game starts: pending values go into the file (a new one
  when there is none: BepInEx adds the other keys with their defaults), and `data/.multiplayer-restart` (a change
  since the game started: "applies at the next restart") and `data/.restart-request.json` are removed.
- With `ENV_WINS=on` (see Settings) `JOIN_PASSWORD`, `PLAYER_COMMANDS`, `COMMANDS_PASSWORD`, `AUTO_PAUSE` and
  `INVINCIBLE` fix these five (`MP_ENV`, `mp_fixed`); a password also as `..._FILE`, the full path of a file (its line end is
  dropped; the plain variable wins when both are set and it can be used). Without `ENV_WINS` they do nothing but one warning in the log.
  `multiplayer apply` writes them into `nebula.cfg` at every start. That file is also where the WebUI's values live, so
  apply first keeps the WebUI's own value of each overruled switch in `data/.multiplayer-webui.json` (0600, never a
  password) and puts it back at the first start without the variable. A password is not put back: the last one stays,
  so a variable that goes missing never opens the server. Commands on without a password are written as off, with a
  log line (also a change still waiting in `data/.multiplayer-pending.json` whose password variable is gone).
- A join password that is asked for but cannot be used, with no other one set, or that could not be written to
  `nebula.cfg`, stops the start: `multiplayer apply` ends with exit code 3, and `server.sh` stops as after a failed
  setup (`setup_failed`: one ERROR, the wait of `STEAM_FAIL_HOLD`, exit code 1). A `JOIN_PASSWORD` that is set but empty
  asks for nothing: a warning when the server is open. The problems name a file's path only when it starts with `/`, and
  never the value of a switch, as either may be a password in the wrong place.
- The passwords' variables stay with `entrypoint.sh`, `dsp-web`, `server.sh` itself and the two `dsp-backup` commands
  that need them (`with_passwords`, `restart_self`): `server.sh` takes them out of its exported variables first, so
  Steam, Wine, the game and the keeper start without them (`steam-login` mode: `entrypoint.sh`; the `wine --version` of
  *Download logs*: `dsp-web`). This keeps them out
  of what Steam, the game or a mod may print about its environment. It does not hide them from a program that looks for
  them: everything runs as the same user, and `nebula.cfg` holds them too.
- Restart: `dsp-backup restart [--now|--cancel]` (`POST /api/restart {when: idle|now|cancel}`) writes
  `data/.restart-request.json`. The keeper restarts (SIGHUP to `server.sh`) once the game has loaded and nobody has
  been connected for 5 minutes, as for an idle switch. `--now` is refused while players are connected
  (`players-connected`) and signals `server.sh` at once, as does either while `server.sh` only waits (see Worlds, Signals). With no switch request, `server.sh` takes the HUP as a plain
  restart (exit save, then itself again with `DSP_RESTART=restart`).

### /server load (Nebula's chat command)

With player commands on, `/server load NAME` loads a save of the Save folder inside the running game: Nebula writes
`_lastexit_`, goes to the menu and starts the save again (`StartDedicatedServer`), which logs a second
`==== Game load completed ====`. The keeper counts these lines (reading only what is new in the log) and on a
second one writes `loaded_at` into status.json; `dsp-web` then measures the game speed and its trend line from
`loaded_at` (the autosaves before it belong to the timeline that was left), while the uptime stays. Nothing else
changes: the world was confirmed loaded once already, the start backup is not taken again, and the scheduled
backups go on from the autosaves (the same world). The progress before the rewind stays in `_lastexit_` (and in the
backups), until the next stop's exit save moves it to `_lastexit_prev`.

## WebUI

`bin/dsp-web`, Python standard library only, one process.

**Who runs it.** With `WEBUI` not `off`, in mode server, `entrypoint.sh` starts it after the drop to `PUID:PGID`,
just before `exec server.sh`, in a subshell that restarts it when it ends (5 s; after five quick ends, 60 s) and
ignores SIGHUP. That subshell keeps the same parent process across every `exec server.sh` (update, switch, rollback,
needs-attention), so the page stays up through them, and ends with the container. It exports `DSP_WEBUI=on`. It
binds `0.0.0.0:6080` (`NOVNC_PORT`). websockify listens on `127.0.0.1:6081` (`DSP_VNC_WS`) without `--web`, started by
`setup_page_start` (firstrun.sh) only while a setup step or sign-in needs the Steam window; `SETUP_PAGE_PID` is its
pid. With the WebUI off (`WEBUI=off`, the `steam-login` mode, added modes), `setup_page_start` also starts
`dsp-web --setup-only` (`SETUP_WEB_PID`), which serves only the setup view, `/status.json`, a reduced
`/api/state`, the PIN sign-in and the relay; `setup_page_stop` ends both, so port 6080 is closed again as in 1.0.
`server.sh`, `lib.sh`, `firstrun.sh` and `update.sh` never call a bare `wait` (the subshell is `server.sh`'s child;
tests/test-lib.sh checks).

**Cost.** `serve_forever(poll_interval=None)`: the accepting thread blocks in `select` until a connection comes; no
timer there; one watchdog thread, blocked with no timeout while no request is being read; one thread that wakes every 30 s for the trend line and the players list (not with `--setup-only`). It sets nice 19 and
`ionice -c2 -n7` on itself at start (not `SCHED_IDLE` or the idle disk class: the page and quick actions must answer
when the game keeps every cpu busy or writes a save), and long jobs lower themselves further. Thread stacks are
256 KB; at rest it holds about 30 MB (the test bound is 64 MB). One request per connection (`Connection: close`),
which must arrive whole (line, headers, body) within 10 s of the accept (the watchdog shuts the socket), at most 16
handler threads and 8 from one address (then a raw 503 with `Retry-After: 2`), at most 4 relays (TCP keepalive:
a sleeping browser frees its view within about 90 s), a listen queue of 32, POST bodies up to 4096 bytes with a
`Content-Length` (an upload: see below). Quick actions past 30 s get SIGTERM, then SIGKILL 5 s later. A running backup, verify or move of old backups can be
stopped (`/api/job/cancel`, SIGTERM; import and restore never). No access log. Every read is cached until the
file it comes from changes (`st_ino`, `st_mtime_ns`, `st_size`): status.json, the world state and request,
settings; the world list and the import scan for 5 s and backups for 15 s, all dropped after any action; players
for 5 s (read from `/proc/net/tcp` and `tcp6`, no process); the game's port once found in the log (then only that
line's bytes are read again). Reads import `dsp-backup` as a
module and call the same functions as its JSON commands; every change runs `dsp-backup` as a process (argv a list,
never a shell). Quick actions (load, cancel, new, rename, delete, dismiss, retry, settings, PIN) run one at a time
with a 30 s limit; long ones (import, restore, back up save now, verify, moving old backups) run in a single job slot, answer 202 at once,
and a thread that only waits for the process records the result in `/api/state`'s `job` (an import's also has `source`
and `save`, the id asked for; a running move has `progress` {`done`, `count`, `bytes`, `size`, `waiting`}, from the file
`DSP_JOB_PROGRESS` names). The page polls
`/api/state` every 2 s while something changes and every 10 s otherwise, not while its tab is hidden, and reads the
lists again only when `rev` changes. The Server tab also asks for `/api/log` every 5 s while it is open and visible.

**Support bundle** (`GET /api/logs.tar.gz`, *Download logs* on the Server tab). One `.tar.gz`,
`dsp-nebula-logs-<image version>-<UTC time>.tar.gz`, with one folder of that name holding `server.log` and `server.log.1`,
the game's `LogOutput.log` (and `LogOutput.log.1` if there is one), `versions.txt` (image, Nebula, game, Wine,
Python, kernel, `profile.lock`, the own mods in `/mods/user`, the extra mods), `summary.txt` (state, running save,
players, game port, free disk for saves and backups, memory and the container's limit, cpus allowed, uptime),
`settings.json` and `nebula.cfg` when there, and `README.txt` (what was left out). Same right as `/api/log`; it
changes nothing. Secrets: in `settings.json` every value under a name that says password, PIN, token, secret,
hash, salt, credential or key (`ServerPassword`, `RemoteAccessPassword`, the PIN record...) becomes `(removed)`
(empty ones stay empty; the PIN record keeps its `state`), in `nebula.cfg` every such `Name = value` line, and in
the game's log every line that mentions one, as on the Server tab. From every log: the known secret values, also in base64;
what follows `Authorization:` (websocket-sharp logs each join's request with it, which is `nebula-player:<join password>` in
base64; the Server tab and the container's output leave it out too); public IP addresses behind `WebUI:`, public IPv6
addresses anywhere, the value of `Host:` and Nebula's Ngrok address, and the addresses and names in `X-Forwarded-For`,
`X-Forwarded-Host`, `X-Real-IP`, `CF-Connecting-IP`, `Forwarded`, `Origin` and `Referer`, each as `(public address 1)` or `(server name 2)`, the same number for the same one
(`address_hider`); Steam IDs. A `settings.json` that is not valid JSON is
left out. Each log is its last 20 MB (whole lines), the logs 60 MB in all, the newest first
(`DSP_LOGS_FILE_MAX`, `DSP_LOGS_TOTAL_MAX`: tests only). It is made while it is sent: each log is copied through a
temporary file in `DSP_WEB_JOBS` (its size goes first in the tar header), never the whole bundle in memory, on a
thread in the idle disk class (its cpu priority stays the process's nice 19), one at a time (else `409 busy`). One line is logged: `WebUI: logs
downloaded by <ip>`.

**Feedback** (`feedbackView` in `views.js`, `feedbackMenu` in `app.js`). A button in the header, and *Get help* on the setup page, with a list
of links that open in a new tab: a bug or an idea on GitHub, the Unraid forum thread when `unraid` in `/api/state` is true (Unraid
gives `HOST_OS=Unraid` to the containers of its Docker page; one made with Compose does not get it), and the log download. The page sends
nothing. The address of a new issue fills in the form with the image, game and Nebula version and `Unraid`, `Docker` or `Demo`, by the
field ids of `.github/ISSUE_TEMPLATE/`. Installed servers keep those addresses, so the forms' file names and these ids stay. GitHub reads the
forms from `main` only. With `--setup-only` there is no log download, and the list names the log file instead.

**Server log** (`GET /api/log`). `{server, game, now}`: the last 150 lines of the server log and the last lines of
the game's `BepInEx/LogOutput.log`, each read from at most the last 256 KB of the file and cached until it changes.
It carries an `ETag` made from the three files' stat keys; the page sends it back (`If-None-Match`) and gets a `304`
with no body while nothing changed.
The server log is `DSP_LOG_FILE` (`data/logs/server.log`, exported by `entrypoint.sh` in mode server): `log()` in
`lib.sh`, `dsp-backup` and `dsp-web` append each line there as well as printing it, with one `O_APPEND` write;
`entrypoint.sh` moves it to `server.log.1` at a start past 1 MiB, `dsp-backup` past 4 MiB (`server.log.1` fills up a
short file). The game's own output stays in the container log only. From the game's log, Nebula's list of packet
processors and empty lines are dropped, and any line mentioning a password, PIN or token is replaced (a mod could
log one; the server's own lines never hold one). It names client addresses, saves and every action, so it needs
the right to change things (`need_writable`: with a PIN a session, without one a home-network `Host` and client),
not just the lists' rule. `dsp-web` moves the file to `.1` past 4 MiB too, as `lib.sh`'s `log()` does, and logs
refused requests at most 20 times a minute per client address (the next line says how many were left out); an
upload's name is logged only once it passed the checks.

**Game speed** (`speed` in `/api/state`, while `server-running`). `dsp-backup game_speed`: the two newest complete
autosaves (`_autosave_0`-`_3`, `_autosave_errored`, and `_lastexit_`) whose modification time is after the game had
loaded (status.json's `step_since`), headers only (64 bytes each): ticks between them over the seconds between
them. `{ups, paused, at, from, running_since}`: `ups` null while there are fewer than two of this run (or they are
under 20 s apart, or the ticks went back), `paused` when the ticks did not move (Nebula pauses the game while nobody
is connected). Cached until one of those files changes. The game renames its autosaves (0 to 1 to 2 ...), which
keeps their times. `running_since` is when the game had loaded: the header's *up* time. `history` is kept by
`dsp-web` in memory: the last 24 `ups` values of this run (one per newer autosave pair; emptied when
`running_since` changes or `dsp-web` restarts), for the trend line. A thread in `dsp-web` looks every 30 s, so the
line fills while no page is open (one status read and a few `stat()` calls; headers only when an autosave changed).

**Join address** (`join_port` in `/api/state`): the container cannot see Docker's port mapping, so the host port
players use is a WebUI setting (*Settings > Game > Game port*, `join_port`). Not set, it is `port`, the game's own
port from the mod loader's log. The page shows the browser's host (`location.hostname`; an IPv6 address in
brackets) with it, and *Copy* (the clipboard API needs HTTPS: on plain HTTP the text is selected and copied with
`execCommand`). A page opened as `localhost` shows `<server IP>:port` instead.

**Next backup** (`backup` in `/api/state`, while `server-running`): `{every, due}`, `due` being the last backup's
time (`last_timed_at` in `data/.backup-state.json`, else `last_at`; an `activity` backup does not move it) plus
`every` minutes, or null before the first one; the keeper takes
the backup at the first finished autosave after it. Null while backups are off or only at start and updates.
`backup_skipped` in `/api/state`, in every state: `{since, at, why}` once a backup that was due could not be made (no room, or
the folder cannot be used), until one works again; else null. The page shows it as a banner on every tab.
`backup_slow`, while `server-running`: `{since}` when the backup that began then is still not done after two hours (a disk that does
not answer?); no other one is made until it is. Else null. Also a banner. A network share that hangs can hold up `/api/state`
itself (it asks the folder for its free room); then the page says *No answer*.

### Players and game speed (for the stats plugin)

The Server tab is drawn from two fields of `/api/state` that a stats plugin (planned for a later release) can fill with more
detail without any change to the page (the player names already come from the game's log); `web/views.js`
(`playersCard`, `speedCard`) shows whatever rows and values come, and tests/test-views.mjs checks both shapes,
with and without the optional parts.

```
players: null                                   (the game does not run, or the count cannot be read)
       | { count: 2,
           source: "connections" | "log" | "plugin",  (count: established TCP connections on the game port)
           list?: [ { name: "Matt", status?: "playing" | "joining", since?: 1797830484,
                      ping_ms?: 18, planet?: "Eta Lupi III", ...any } ],
           log?: { playing: 1, joining: 1 },
           left_at?: 1797830484 }                  (count 0: when the last player left; missing: nobody was on since the game loaded)
speed:   null                                   (the game does not run)
       | { ups: 59.9 | null, paused: false, at: 1797830484, from: ["_autosave_0", "_autosave_1"],
           running_since: 1797826584, history: [59.8, 60, 59.9],
           planets?: [ { name: "Eta Lupi III", ups?: 57.8, ...any } ] }
```

`count` is always the connections on the game's port. `list` comes from the game's log (`PlayerLog` in
`dsp-web`): Nebula writes, at Info level in BepInEx's `LogOutput.log`, `Client connected ID: <hash>` when a client
connects, `Client<N> - <name> joined` when it plays (`SimulatedWorld.cs`), `Client disconnected: <hash>, reason:
...` and `Client<N> - <name> left` when it goes. A connected client with no `joined` yet is `joining` (it has no
name yet; a `joined` removes one joining row, and which one does not matter since they have no name: connect order
is not join order, as a new player waits in the lobby while a returning one can sync first). A `disconnected` removes
only a joining client; a playing one goes at its `left`, which Nebula logs after `disconnected` for every player that
joined (the `joined` line has no hash, so `disconnected` cannot tell which player it was). A client turned away
while another syncs (host still loading) logs `connected` and nothing after it, so the list shows at most `count`
minus the playing ones as joining. `since` is when `dsp-web` read the line
(the log lines carry no time); entries replayed when `dsp-web` starts have none. `source` is `log` when the log gave
at least one name, else `connections`; `log` gives the log's own numbers, so a difference with `count` stays
visible (the card notes it, and the count stays the connections). `dsp-web` reads only the bytes added since its
last read, at most every 3 seconds (on a request, and every 30 s in its sampler thread), 8 MiB at most per read; the
log is emptied at each game start (`server.sh`), so a shorter file, another inode or other bytes where the last read
ended start the list again from the top. It keeps at most 64 entries. Names are chosen by the players (not unique,
not checked): control characters are removed, they are cut at 32 characters, and the page shows them as text only.

With `list`, the PLAYERS card shows one row per entry: the name on the left (a small *joining* tag while one
joins), then on the right `ping_ms` (as "18 ms"), `planet`, `status` (other than playing and joining), any other
string, number or true/false field in name order, and `since` as "since 14:02"; objects and lists inside an entry
are not shown. `planets` in `speed` becomes a sub-list of the GAME SPEED card in the same way (`ups` as "57.8 UPS"
first). A bare number in `players` (an older `dsp-web`) still counts. A plugin only adds data: no page change is
needed for new fields.

**Uploads** (`POST /api/upload?name=NAME&mtime=MS`, the body the file's bytes, `Content-Type:
application/octet-stream`). The same rules as every change (`X-DSP-Request: 1`, `Origin`, `Sec-Fetch-Site`, the PIN or
the home-network rule). `NAME` is a plain file name (no `/`, `\`, control characters, leading `.` or `-`) of a
save's file: `NAME.dsv`, `.server`, `.moddsv` or `.dsv.<mod>`; a `.dsv` must start with `VFSAVE` (else 415
`not-a-save`). `Content-Length` is required, up to 64 GiB (413). One upload at a time (409 `busy`); a name already
in `saves/import/` is 409 `exists`. A `.server`, `.moddsv` or `.dsv.<mod>` is capped at 2 GiB. Free room is checked
before: twice the file (the upload, then the import's copy into `saves/worlds/` when that is the same disk) plus
`SAVE_DISK_MIN` (5 GB, which the import also keeps; `DSP_UPLOAD_MARGIN` in tests), else 507 `no-room`; and every
256 MiB while it arrives (the rest of the file plus `SAVE_DISK_MIN`). Only the request's headers have the 10 s
watchdog; the body has an idle time-out of 60 s per read (`DSP_UPLOAD_IDLE_S`), and past 120 s it must average
64 kB/s (`DSP_UPLOAD_GRACE_S`, `DSP_UPLOAD_MIN_RATE`; reads take what has arrived, so a byte now and then cannot hold
the slot). A refusal while the body still arrives reads and drops the rest (up to 64 MiB or 5 s) after the answer,
so the browser sees it instead of a reset connection. It is written in 1 MiB pieces by a thread at `ionice -c3`,
synced and dropped from the page cache every 256 MiB, fsynced at the end, given the file's own time (`mtime`, from
the browser: the import compares the `.server` file's time to the `.dsv`'s; a time to come is cut to now, one before
2015 is ignored), and only then moved from `saves/import/.uploading-<random>/` into `saves/import/` with a hard link
(never over a file of that name copied in meanwhile). Anything cut short (a cancel, a time-out, an error) is
removed at once; `.uploading-*` left by a dsp-web that ended is removed when dsp-web starts, and those older than
6 hours at each upload. The import scan ignores dot-folders. The page sends a save's other files first and the `.dsv`
last, one at a time with progress and *Cancel* (XHR), and checks names, sizes, room and the `.dsv`'s first bytes
before it sends anything.

**Where the backups are** (`disk.backups.used` and `.place` in `/api/state`). A container cannot see the host's paths,
but `/proc/self/mountinfo` gives the file system and the folder on it behind each Docker path. `place` is `{folder,
share, shared}`: `share` the Unraid user share for a path under `/mnt/user` (file system `fuse.shfs`), `shared` whether
the backups are on the saves' storage: the same share, the same device, or the same ZFS pool. It is null for two
different shares, since nothing in the container tells whether a share is on a pool or on the array. The page warns
(`backupsPlace` in `views.js`) only when it is true and all backups together take 50 GB, or 10 GB that are a fifth of the
disk. It works the same on any Docker host. `disk.backups.old` is `{count, size, over, over_later, stay, place}` while
the old folder holds backups that can be moved to the one in use, or that a move had to leave (`stay`: [{`name`, `why`}], not
counted) (else null; a poll only lists that folder, at most once a minute), and
`movable` is true while the backups in use are in that default folder, so the warning can promise the button.

**The save finder** (Saves tab, in the page only; no API of its own). A page on plain HTTP has no
`showDirectoryPicker`, and no browser lets a page open a folder by itself. So the page shows the save folder's path
(*Where are my saves?*) for Windows or Linux (guessed from the user agent) to paste into the window of an `<input webkitdirectory>`, or takes
a dropped folder (`webkitGetAsEntry`, up to 20,000 entries and 8 folders deep). `folderSaves` in `views.js` groups the
files of the chosen folder by save (subfolders are left out; when it has no `.dsv`, a `Dyson Sphere Program/Save` inside
it is used) and lists at most 500, newest first. Of each `.dsv` the browser reads 64 bytes (`readSaveHeader`, the same
layout as `read_header` in `dsp-backup`) and the save's own PNG (at most 2 MB, 4096 px); nothing leaves the PC until
*Upload*. A save that is cut short or made by a newer game than the server's cannot be ticked. Ticked saves go through the
uploads above. Phones get the file picker only.

**The Saves tab's import card**, top to bottom: the drop area (tiles for `.dsv` and `.server`; *Choose save folder*, *Choose
files*), the saves in `saves/import/` (`GET /api/import`), the saves found in a chosen folder, the uploads, the path
help. The folder is read when the tab opens, when `rev` changes, when an import ends, and every 10 s while a save in it is
`copying` (its files are less than a minute old). A row that can be imported is amber until *Import* is pressed (an old
named save in the Save folder is not: it may stay there). A name that is not valid, or a refused request, is told next to
the name. When `POST /api/import` is accepted, the page takes that save's finished uploads away (`importStarted`), and a
line stands where the row was (`importNow`, from `job` in `/api/state`): that it is being imported, then the result, with what became of the mecha in it (`mecha.text`).
While it runs, that save has no row although the folder still holds it; when it failed, its row comes back first and says
why. With `load_error` in the result ({`error`, `message`}, in place of `load`) the save is imported and only its load was
refused: the line says so, in amber. The tab has no other card for an import.

**Notes and finished actions.** The note under the tabs stays in view while the page scrolls. It goes after 8 s or with a change of tab; an error stays until
the next action. A finished job that went well shows only on its own tab (import: Saves; backup, restore, verify:
Backups); running and failed ones, and a backup that was skipped, show on Server, Saves and Backups. A backup asked for
on the Server tab also gives a note there once it is made.

**No answer.** When three polls in a row, over at least 15 seconds, get no answer (one that takes longer than 15 seconds counts
as none), the badge says *No answer*, the header leaves out the uptime and the next backup, and a banner over the tabs says from
when the page is (`lostBanner`). The next answer takes it away, and the lists are read again; a list that got no answer itself
is asked for again at the next poll, also after a shorter break. A miss more than a minute after
the one before starts the count anew: a computer that wakes from sleep needs a moment for its own network. The setup view keeps
its last message instead when nothing more happens on it (`STICKY` in `tracker.js`: *you can close this page*).

**While the server waits with no game** (`needs-attention`, `waiting-for-nebula`) nobody can be connected, so Load, Roll
back, Import and load and the restart for changed settings have one choice, sent as `now` (`loadDialog`, `restartBits`).
A restart request left from before the wait is not shown: *Restart now* writes a new one over it.

**The live line** at the end of the Server log card (`liveLine` in `views.js`) comes from `status` in `/api/state` while the
state is not `server-running`: `detail` (or the state in words) and the time since `since` (since `step_since` for a
percentage, which is written again and again). The time on the state card above is the same one. States that wait for
somebody show no clock and no pulse.

**The size estimate** under *Backups to keep* (`keepEstimate`): the kept number, plus 3 `activity` backups while they are
on and one `update`, times the middle size of the newest three stored like the newest one (compressed or not). With 4 or more `hourly`
backups of different sizes, the median step between them (never below 0) is added for each backup still to come. It is
amber as the server decides: when all of them, and the one written before the oldest goes, would leave less than
`disk.backups.reserve` free (`backup_reserve`, the floors of `room_for`: a tenth of the disk, 1 to 10 GB, and on the game's
disk 5 GB or twice the save), when the next one would already be skipped, or when `space_warning` would warn. With *All
saves* only the running save is estimated; the others count as they are. A save that does not run gets no estimate.

**Security.** Every answer carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: no-referrer` and a Content-Security-Policy without inline script (`script-src 'self'`); `/api/*`
is `no-store`. Static files come from a fixed list (`/`, `app.js`, `views.js`, `tracker.js`, `/status.json`), from `fonts/` (`.woff2` and `.txt`, a plain-name pattern) and
from `/opt/novnc` for `core/` and `vendor/` (a plain-name pattern, no `..`, the real path must stay inside). Every
POST, the sign-in too, needs `Content-Type: application/json`, `X-DSP-Request: 1`, an `Origin` equal to `Host`, and
`Sec-Fetch-Site: same-origin` when the browser sends it (else 403 `csrf`). Because `Origin == Host` does not stop
DNS rebinding and browsers apply no same-origin rule to WebSockets, without a PIN changes and the relay are
accepted only for a `Host` that is an IP address, `localhost`, a single-label name or one ending in `.local`,
`.lan`, `.home`, `.home.arpa`, `.internal`, `.localdomain` or `.fritz.box` (else read-only, `why_readonly: host`),
and only from a client address on a home network: private, loopback, link-local, ULA or CGNAT `100.64.0.0/10`
(else `why_readonly: outside`: a port forwarded from the internet). The `/api/*` lists (all but `/api/state`)
follow the same `Host` rule, or need a session. `/api/state` leaves out the player names (`players.list`) for a page that may not read those. A `settings.json` that cannot be read makes every request
read-only (`why_readonly: settings`, 503 `settings-unreadable`), never cached. With a PIN,
every POST but the sign-in and the relay need the session cookie `dsp_session_<port>`
(`expiry ‖ HMAC-SHA256(key, expiry ‖ ver ‖ salt)`, key in `data/.web-secret`, `HttpOnly; SameSite=Strict`, 30 days;
any PIN change ends every session). The cookie name carries the port so two servers on one host keep apart. Wrong
PINs: each try is counted before the hash is computed (parallel tries cannot pass the limit) and given back when
right; 5 per address per minute, then 429; 10 wrong in all within 10 minutes, then no new sign-ins for 10 minutes
for the addresses that failed, while any other address keeps 3 tries; `X-Forwarded-For` is never trusted. Ids are
checked against `[a-z0-9][a-z0-9_-]{0,39}`, backup names against their pattern (no control characters), texts must
be printable on one line, an import name must be in a fresh `scan` of that source, nothing starting with `-`
reaches argv, options go as `--id=VALUE`. Every POST logs one line `WebUI: <address> <action> <target> -> ok|<error>`
with control characters escaped and only known setting keys (never a PIN). The page
puts text in with `textContent` only. A reverse proxy must pass `Host` on unchanged.

**The relay.** `GET /websockify` with `Upgrade: websocket`, only in the states with a Steam window (wine-prefix,
steam-install, starting, waiting-for-sign-in, steam-stopped), with the Origin, Host and PIN rules: dsp-web opens
`127.0.0.1:6081`, sends the request line and headers on, plus anything already read, and copies bytes both ways
in a blocking `select` until either side closes. websockify does the WebSocket handshake and framing; `vnc_stop`
ends x11vnc, which ends the relays.

**API.** Errors are `{"ok": false, "error": CODE, "message": TEXT}`; the page keys on the code. `dsp-backup`'s codes
map to 400 (`bad-request`), 404 (`not-found`), 409 (`exists`, `running`, `refused`, `fixed`, `needs-confirm`, `copying`,
`busy`, `players-connected` with `players`), 507 (`no-room`), 500 (`io`); dsp-web's own: 401 `pin-required` /
`wrong-pin` (with `left`), 403 `csrf` / `host` / `no-sign-in`, 411, 413, 415 `not-a-save`, 400 `cut-short` (408 when the upload was too slow), 429
`too-many` (with `retry_after`), 502 `vnc-down`, 503, 504 `timeout`.

| Endpoint | Body | Runs |
|---|---|---|
| `GET /api/state` | | polled: `{v, now, webui, status, world (world status), players, port, disk, versions {image, game, nebula}, job, auth {pin_set, authed, writable, why_readonly}, vnc, rev, speed, stop, unraid}`. `stop`: `{note, hint, ended, asked, timeout, unraid}` (see [Stop time-outs](#stop-time-outs)); `ended` only in the state `stopped`: `{ok, save, at, size, next}` or `{ok: false, why, wait, next}`, `next` being the save a start loads; null when `.last-stop.json` has no final stage (it could not be written), and the page then points to the log. An `image` that starts with `dev-` makes the page gold with a DEV BUILD tag; `--setup-only` sends only that version. `unraid`: the container was made on Unraid's Docker page |
| `GET /api/worlds`, `/api/backups`, `/api/import`, `/api/settings` | | `world list` (+ `trash_days`), `world backups` (+ `at`: each backup's time in seconds since 1970), `world scan`, `settings show`, in-process |
| `GET /api/log` | | the server log and the game's key lines (see Server log) |
| `GET /api/logs.tar.gz` | | the support bundle, streamed (see Support bundle) |
| `POST /api/upload?name=NAME&mtime=MS` | the file's bytes | into `saves/import/` (see Uploads) |
| `POST /api/login`, `/api/logout` | `{pin}`, `{}` | the session cookie |
| `POST /api/worlds/load` | `{id, when: idle\|now, force?}` | `world load ID --by web [--now [--force]]` |
| `POST /api/worlds/cancel`, `dismiss`, `retry` | `{}` | `world cancel` / `dismiss` / `retry` |
| `POST /api/worlds/new`, `rename`, `delete` | `{id, name?}`, `{id, name}`, `{id, confirm}` | `world new` / `rename` / `delete --confirm=ID` |
| `POST /api/import` (job) | `{name, source, id?, display?, allow_server_mismatch?, load: no\|idle\|now, force?}` | `world import` |
| `POST /api/backups/now` (job) | `{}` | `now manual --json` (holds the worlds lock while it runs: refused while a switch is under way, and a switch waits for it) |
| `POST /api/backups/restore` (job) | `{backup, mode: new\|over, id?, name?, when?, force?}` | `world restore` |
| `POST /api/backups/verify` (job) | `{backup}` | `world verify` |
| `POST /api/backups/move` (job) | `{}` | `world move-backups` |
| `POST /api/stop`, `/api/start` | `{}` | `dsp-stop save` / `start`; `already: true` when it was asked for before |
| `POST /api/steam/switch`, `/api/steam/keep-old` | `{force?}` | `dsp-steam switch` / `keep-old`; `players-connected` (with `players`) without `force`. See [Another Steam account](#another-steam-account) |
| `POST /api/stop/dismiss`, `/api/stop/time-set` | `{}` | `dsp-stop dismiss` / `time-set` |
| `POST /api/settings` | `{set?, reset?}` | `settings set` (stdin) |
| `POST /api/pin` | `{current?, new}` or `{current, remove: true}` | `settings pin` (stdin); `current` is checked in dsp-web |
| `POST /api/multiplayer` | `{set}` | `multiplayer set` (stdin) |
| `POST /api/restart` | `{when: idle\|now\|cancel}` | `restart --by web [--now\|--cancel]` |
| `POST /api/job/dismiss` | `{id}` | clears a finished job |
| `POST /api/job/cancel` | `{id}` | SIGTERM to a running backup, verify or move (an import or restore: `refused`) |

`web/index.html` is the shell and CSS; `web/app.js` the page code (fetch, elements, the noVNC viewer loaded only
when `vnc` is true); `web/views.js` pure functions of the state (tested by `tests/test-views.mjs`); `web/tracker.js`
the setup's list of steps. The setup view takes the page in the first-run states and in `--setup-only`.

## Backups

`bin/dsp-backup`. A save set is every regular file `Save/<name>.*` (`.dsv`, Nebula's `.server`, `.moddsv`, other mod
files); links are skipped (the lab links its seed saves in). The game writes an autosave to `_autosave_tmp` and then
renames it (`_autosave_0` to `_3`); a renamed file is never written again. `_lastexit_` is rewritten in place at
every stop (and by Nebula's save command); the one before is kept as `_lastexit_prev` (see Stop time-outs). Once the game has shown an error (`GameMain.errored`: any exception it
reports, such as the UI minimap's on some saves on a headless server), it writes every autosave over
`_autosave_errored` in place instead (`GameSave.AutoSaveAfterErrored`: no `_autosave_tmp`, no rename).
It writes it once more when it closes (`GameMain.End`), just after Nebula's exit save, and then without a `.server`
file, since Nebula's session has ended: loaded, every player would be new. So when `_autosave_errored` is the newest
save, the save of the same moment (3600 ticks and 15 minutes at most apart) with a newer `.server` file is taken in its
place (`with_players`): at a start, when a switch files the save away, and for backups. 1.0 and 1.1.0 did not do this.

- **Triggers.** The keeper, started by `server.sh` once the game process runs: after `==== Game load completed ====`
  the save that was loaded (when its header identity, the save time and game tick, is not backed up yet); then,
  once `BACKUP_EVERY` minutes have passed, the next settled autosave, the newer of `_autosave_0` and
  `_autosave_errored`: no `_autosave_tmp.*` exists, `_autosave_errored` is not being written over, the header's
  length (offset 6, written last by the game) equals the file size, the set's sizes and times are unchanged over two
  polls 15 s apart and at least 10 s old. One backup at a time; while one is written, none is started.
  Between timed backups (`backup_activity` on, `BACKUP_EVERY` not 0, 15 minutes or more since the keeper's last
  backup of any kind) each new settled autosave is weighed once against `last_identity` in the backup state, the [save time,
  tick, size] of the last backup (`big_change`): at least 54000 ticks (15 minutes at 60 per second) played and the
  size changed by at least 1 % (and 1 MiB) gives a backup with reason `activity`. Inputs are only what the settle
  check already has: the 64-byte header and `stat`; nothing polls the game. Measured in the tests: three rounds
  with a 2 GB autosave read 294 bytes and took under 1 ms. The tick only moves while the game runs, so a paused
  server never triggers it; an older save loaded (a smaller tick) never does either. The timed backups count from
  the last backup that was not an `activity` one (`last_timed_at`), so extra backups never push them back. After a
  backup was skipped (no room, the folder unusable, a write error) `activity_held` is set in the backup state and no
  extra backup is tried until a backup works again (the next timed one), not every 15 minutes. `skipped` there (`since`,
  `at`, `why`; not for an extra backup) is what the page shows until then (`note_skip`).
  `server.sh` also runs `dsp-backup now update` before an update and `restore` before a restore. Nothing at a stop:
  its time is the game's.
- **Not slowing the game.** The worker opens all files of the set at once and reads through them, so a rename or
  delete does not change what it reads (no copy, no hard link). Size and time of each file are compared before and
  after; a change discards the backup. Files of two saves never go into one backup: once all are open, the set is
  listed again and must be the same files (the game may have renamed its autosaves in between): the same names and sizes,
  and the same file on the disk or the same time (`same_file`: a network disk may give an open file and its name
  different times). And the set must not be halfway (`half_saved`). Nebula writes `_autosave_tmp.server` and renames it to `_autosave_0.server` before the game begins with
  the `.dsv`, so for that long the `.server` is more than 5 s newer than the `.dsv` beside it. A backup made while the
  game may run waits for that to end; after a minute without a write (a crash left it so) it takes what is there.
  It runs with nice 19, `SCHED_IDLE`, `ionice -c3` (every thread: they are all
  started after that and inherit it), compresses in-process (`compression.zstd`) on `backup_threads` threads, reads at
  most 100 MB/s per thread and 400 MB/s in all in 4 MB chunks dropped from the page cache, writes with
  `fdatasync` and a cache drop every 64 MB, and pauses while `_autosave_tmp.*` (changed in the last two minutes) or `_autosave_errored` is
  being written (changed in the last minute, header incomplete). A file that changes stops the read at the
  next chunk. `_autosave_errored` at compression 1-4 is first copied the same way into `.stage-<name>.partial` in
  the backups folder (room for the copy and the backup is checked) and compressed from that copy, so the game's next
  autosave over it cannot spoil a long compression. The keeper ends it first at every stop (5 s, then a kill, and 5 s
  more at most: a disk that hangs must not eat the game's stop time); its `.partial` files are removed. A finished
  backup is renamed into place. Measured with a 760 MB save (3 runs per arm): with 16 threads UPS stayed at 60 at levels 2 and 4 (tick p50 12.4 ms, 13.7 ms while compressing at 2, 13.3 ms at 4);
  with 4 cores the game was already CPU-bound and ran 6 % slower while compressing at 2 (34.2 to 32.0 UPS, 0.7 %
  over the whole run). Level 2 took 20-35 s (51 % smaller), level 4 (zstd 19) about 500 s (58 % smaller). That was
  with one compression thread; with several threads on a 2 GB save that keeps the server busy: 11 % slower for
  11 s at 2 with 4 of 16 threads, 5.7 % for 12 s with 8 of 32, 20 % for 20 s at 3 (README, Backups).
- **Compression threads.** `threads_for`: `auto` is the allowed CPU threads / 4, 1 to 8; a number is capped at the
  allowed threads (`cpus_allowed`, the rules of `bin/lib.sh`: the smaller of the cpu set and the quota). When the quota is
  the smaller one (`cpu_quota_limits`), `auto` is 1: `SCHED_IDLE` threads spend the container's quota like any other, and
  once it is used up the kernel throttles the whole container. Measured with busy processes in place of the game and a
  backup that never stops: a quota of 8 CPUs, level 2: 12 % less work done with one thread, 24 % with two; 4 CPUs, level
  3: 23 % and 43 %. Pinned to 4 or 8 CPUs without a quota: within the noise of no backup. Above 1 they
  are zstd's `nb_workers`; the reading and hashing stays on the main thread. At level 4 at most 4 run and
  at level 3 at most 16 (`THREADS_AT_STEP`): zstd 19 peaked at 710-870 MB with 4 threads and 1.1 GB with 8, zstd 9 at
  870 MB with 16 and 1.2 GB with 32. The 100 MB/s for one thread is what
  held level 2 back, so the read limit grows with the threads; `world verify`, `world import` and, while the server runs,
  `world restore` keep 100 MB/s, and so do plain copies. zstd's calls run on a thread of their own (`Packer`): with several workers one call can take many
  seconds, and Python handles a stop only between calls. A stop removes the partial file and ends the process without
  waiting for the pieces still being compressed (`finish`). While the game saves, nothing is read or written; the
  workers may still finish the pieces they have. The log's `Backups:` line at the start names the threads. Measured
  (Ryzen 5 5500, 6 cores, 12 threads, no game, nice 19, reads limited as above; five saves of 0.3-0.86 GB, level 4 on
  the 0.31 GB one only, with 4 threads also on the 0.86 GB one, which compresses less): seconds per GB of
  save, CPU seconds per GB, highest memory:

  | Level | 1 thread | 2 threads | 4 threads | 8 threads |
  |---|---|---|---|---|
  | 1 (zstd 1) | 10, 4.2, 50 MB | 5.1, 4.4, 90 MB | 2.7, 4.4, 90 MB | 2.8, 4.6, 130 MB |
  | 2 (zstd 3) | 10, 7.6, 50 MB | 5.2, 7.2, 120 MB | 3.2, 8.4, 160 MB | 3.1, 8.9, 230 MB |
  | 3 (zstd 9) | 21, 20, 60 MB | 12, 25, 230 MB | 9.6, 37, 310 MB | 9.1, 56, 560 MB |
  | 4 (zstd 19) | 148, 145, 140 MB | 100, 182, 410 MB | 76-113, 204-432, 710-870 MB | 51, 205, 1.1 GB (not used) |

- **Format.** `<YYYY-MM-DD_HH-MM-SS>_<reason>_<name>.tar.zst` (zstd content checksum on) with `backup.json` last
  (`order`, `clock`, `seen`, `created`, sha256 and size per file, the game version, tick and save time from the header, the compression); at
  `BACKUP_COMPRESSION=0` a plain folder of the same name. `BACKUP_COMPRESSION` 1-4 are zstd levels 1, 3, 9, 19.
- **Keeping.** After each backup: the newest `BACKUP_KEEP` of `start`/`hourly`/`restore`/`manual`, plus the newest
  `update`, plus the newest 3 `activity` (`ACTIVITY_KEEP`, not counted in `BACKUP_KEEP`; the disk-fit warning counts
  them while they are on), so a long building session never shortens the timed history or removes the start backup.
  Only names of that form are deleted. The newest is not the one with the latest name: names have the container's local
  time, which goes back with another `TZ`, at the end of summer time and with a clock that was wrong at boot, and the
  new backup would be deleted as the oldest. So each has an `order` in its `backup.json` and its `.<name>.meta.json`: the
  time in seconds since 1970, and always at least one more than any other backup of the save, those still in the old
  folder included (see *Moving old backups*), and than the last one written (`last_order` in `data/.backup-state.json`;
  `next_backup`). Everything that picks the newest goes by it: keeping, the lists, the move. The small record is written before the backup and again after it, so a full disk or a kill leaves none without. Without it (1.1.0 and older)
  `created` counts (UTC, in the same records), and for the archives of 1.0, which have no record next to them, the
  file's own time (for a plain backup whose record is damaged, its oldest file's), unless it is more than 27 hours before
  the name's or more than 2 hours after it (a copy made without its times). Once a clock was ahead, all later orders are
  ahead of the time too, and 1.1.0, run again, writes backups without one. So each backup also has `clock`, the time by the
  clock when it was written, and `seen`, that of the latest backup without an order there was. One without an order whose
  time is after both was written later and counts as newer, whatever the orders (`newest_first`); only `seen` counts when
  a later backup has an earlier `clock`, as that clock was ahead then. A name that is
  taken, here or in the old folder, gets the next free second.
  The backup just written, the one a restore reads next, and the one named in a waiting restore request are never
  deleted, so there can be one more than `BACKUP_KEEP` until the next backup. Nor is one that is being read, by any
  process: `restore`, `world restore`, `verify` and `extract` hold a shared `flock` on it (`being_read`), and only what
  can be locked exclusively is deleted (`delete_lock`; a file system without locks goes without). A plain backup is renamed to
  `.<name>.partial` before its files are deleted; what a kill leaves of it is removed at the keeper's start, in the
  folders of other saves and in the old folder once it is a day old (another server may use the same folder). So is the small
  record of a backup that is not there, once it is a day old (`clear_records`). At start the log has one line about the folder and a
  warning (and the page note `backup-space`) when all the backups to keep, each like the newest one (before the first one: the
  save times 0.65), would leave less than what the server keeps free and room for one more, or less than 10 GB (on a small disk:
  less than half of what is free). A backup is skipped when it would leave less than max(5 GB, twice the save) on the
  disk the game saves to, or less than a tenth of the backups disk's size (at least 1 GB, at most 10 GB) free there:
  on Unraid that disk is often a pool other containers write to as well. Before it is skipped, what is over
  `BACKUP_KEEP` (it was lowered) is deleted, by the rules above, and the room is looked at once more. Then the extra backups
  after big changes make room for a backup that is due (`drop_extras`): the oldest first, as many as it takes, or none when all of
  them would not be enough. The newest backup of all stays, and so does one that is being read or that a restore waits for; an
  extra backup never makes another extra one go. Two shares below `/mnt/user` have one device number also when they are on
  different disks, so the free room is asked of each folder. A Backups folder that does not exist yet is
  made; one that cannot be written gives one log line, not a traceback.
- **Moving old backups** (`MoveBackups`, `world move-backups`). From `/appdata/backups` (`DSP_OLD_BACKUPS` in tests) to the
  folder in use: backups and their `.meta.json`, from the top folder (1.0) and the saves' folders, to the same place,
  newest first (by their order, not their names). Each keeps its place in that order: its record comes along, and files
  keep their times, which is all an archive of 1.0 has. Links, unknown files and partial files stay. Whatever happens, each backup is whole in at least one folder:
  - *Apart.* On Unraid `/mnt/cache/appdata/...` and `/mnt/user/appdata/...` are one folder with different device and inode
    numbers. So a file with a random name, made in one, must not show in the other: for the top folders and what is next
    to and above them before anything moves, and for each save's folder before a copy and again before a delete. Any doubt
    or error refuses. The new folder is never walked: it may be a share with other files.
  - *Copy.* To `.<name>.<random>.moving`, synced, read back, sha256 compared, renamed (`RENAME_NOREPLACE`). A name that is
    there already: equal contents count as moved (they get the old one's times), others stay on both sides and are
    reported; the server itself never makes such a name, as new backups look at the old folder too. The record goes along
    the same way; when it cannot be written, the old backup stays too. A record without a backup that lies there under that
    name is of another one and goes first. A save's folder in the new place that is a link is
    followed, as everywhere else.
  - *Delete.* The original is renamed to `.<name>.moved`, and the new one is listed and opened again. When it is gone, both
    were the same file: the original gets its name back and the move stops. Only then is the original deleted (a plain
    folder as `.<name>.deleting`). This works alone too, without the test files.
  - *Locks.* `data/.move.lock` for the whole move, the backup lock per backup. The keeper's worker, which skips its backup
    when that lock is held, waits instead while a move runs (`wait_for_move`): it holds `data/.backup.wait`, the move lets
    it go first, and it backs up the newest finished autosave there is by then. `now update` and `restore` take no lock.
    A backup that is not done after two hours, waiting or not, gets a line in the log (`Keeper.busy`), as no other starts
    meanwhile.
  - *Room.* Each copy must leave what `room_for` keeps free plus all that the running save's backups still grow (`to_come`):
    `BACKUP_KEEP`, the extra ones, one `update` and one more (a backup is written before older ones are pruned), less its own
    that are there already (not the one a waiting restore was asked of, which is not deleted yet), and the staging copy of `_autosave_errored`. Backups of other saves are never pruned for it, so
    with less room its backups would end once the disk is full. When both folders are on one block device a move takes
    nothing, and room for one more backup is enough. A save that itself grows a lot later is not foreseen, and other
    saves are not counted. The move itself never prunes.
  - *Stop.* SIGTERM ends it at the next 4 MB piece, never between the rename and the delete. After a kill, `world init` at the
    next start removes its half copies (named in `data/.move.json` before they are made; other ones may be of another server
    that uses the same Backups folder) and gives set-aside originals their name back, and the page offers the rest again. There
    it also tests whether the two folders are one, for the offer (`data/.old-backups.json`).
  - *What cannot be moved* (another backup with that name, something in it that is not a plain file, one folder in both
    places) is kept in that file as well (`stay`), with the time of the old backup and whether the name is in the new folder.
    While neither changes, the page names it with the reason and does not offer it again. Every move tries it again.
- **Restore.** `RESTORE=<name>`: at the next start `dsp-backup restore` backs up the newest save (`restore`, at
  normal priority, as the start waits for it), checks the backup (only plain files named `<name>.<ext>`, in any language, every sha256), and links the files into the Save folder as
  `restored-<YYYY-MM-DD_HHMM>.<ext>` (never over a file); `server.sh` loads it with `-load` and writes the name to
  `/data/.restored`, so the same `RESTORE` is not applied again. `dsp-backup list`, `verify NAME`, `extract NAME DIR`
  work in the container's console.

| Variable | Meaning |
|---|---|
| `BACKUP_KEEP` | Default 12; `0` = no backups. |
| `BACKUP_EVERY` | Minutes, default 60; `0` = only at start and before updates. |
| `BACKUP_COMPRESSION` | 0-4, default 2. |
| `BACKUP_THREADS` | `auto` (default) or 1-64: the compression threads. |
| `BACKUP_ACTIVITY` | on/off, default on: the extra backup after big changes. |
| `RESTORE` | A backup's name, restored once. |

## When the saved sign-in has expired

Steam then shows its sign-in window at server start. With `SETUP=auto` the server marks that
(`/steam/.sign-in-needed`), runs the setup again, which opens the sign-in page, and then starts. This happens
once per start; a second failure ends with exit code 78. With `SETUP=off` the first failure does. Both wait `STEAM_FAIL_HOLD` (300 s) before the exit.

## When Steam hangs at a start, and crashes in Wine

Steam sometimes never gets to `Success` and asks for nothing either, for example after an update of its own client. When
`STEAM_WAIT` is over, `server.sh` closes it, ends what is left in Wine and starts it once more (`steam_again`). The log says so.
After a second wait it gives up with exit code 78. While Steam downloads an update of itself the time stands still, for 15 min at
most (`steam_downloading_itself`). A Steam that asks for a sign-in is not started again (see above).

When a program crashes in native code, Wine starts `winedbg --auto`, and its crash window would hold the dead program until somebody
closes it. So `start_steam` sets `HKCU\Software\Wine\WineDbg` `ShowCrashDialog` to 0 in the prefix, once
(`wine_crash_quiet`). The report still goes to `data/logs/game-wine.log` or `steam-wine.log`, the program ends, and the container with
it, so its restart policy acts. Tried in this image with a small program that writes to address 0: without the value it was still
there when the test ended it after 25 s, with it the program ended after 1.7 s with exit code 5.

## Another Steam account

*Settings > Steam account*, the setup page, or `dsp-steam switch` and `dsp-steam keep-old` in the console. The request goes
into `/tmp/dsp-steam-request`, then SIGHUP to `server.sh`: it saves and stops as for a restart, closes Steam, starts
itself again and runs `dsp-steam apply` before anything else, with Steam and Wine closed. The waits of the setup, for Steam and before
an exit after a failure look for the request too, so the way out is there when the download never begins.

In the `steam-login` mode (see [Modes](#modes)), with the server stopped, give the container the command `steam-login --another`:
it sets the sign-in aside, opens the sign-in page and ends after the sign-in. `steam-login --keep-old` brings the old account back.

Steam has no command that signs out for good, and Valve does not document where a sign-in is kept. These are moved out of its reach:

| What | Holds |
|---|---|
| `Steam/config` | `loginusers.vdf`: the accounts, the last one marked ([1]); `config.vdf`: tokens of older versions ([2]) |
| `AppData/Local/Steam` | `local.vdf`: the token that signs in without a password, encrypted ([3], [4]); `htmlcache`: cookies |
| `Steam/userdata`, `Steam/ssfn*` | Settings of each account; Steam Guard files of older versions |
| `user.reg`, `Software\Valve\Steam` | `AutoLoginUser`, `RememberPassword` ([1]) |

They wait in `/steam/prefix/.dsp-old-sign-in` (mode 0700). Its `state.json` is written before the first file moves and says how
far the change is: `out`, `waiting` (the sign-in page is open, also after a restart of the container), `signed`, `clear`, `back`, `done`.
Each move is a rename on the same disk and can be done twice, so the next start finishes what a kill cut short.

- **The old sign-in is deleted** (`dsp-steam loaded`) once a save has loaded with the new account. Until then *Keep the
  old account* brings it back: also when the new account turns out not to own the game.
- **What is not deleted:** copies of `/steam`, such as an Appdata backup; the image never signs an account out at Steam. A
  config folder (or one of the others above) that is a link is refused, because only the link would be deleted.
- **The new account does not own the game.** Without the game's files: the download ends at a line in Steam's
  `content_log.txt` that says so, or after the usual wait without progress. With them: the game ends at its start and its log has
  `SteamAPI_Init() failed`, which Valve gives for an account without a license ([5]), among other reasons; so the page says "most likely".
  The exact words in `content_log.txt` are a guess (*No License*, *No subscription*): nobody has seen them here yet.
- **The name** on the card is Steam's public display name (`PersonaName`), only in `GET /api/settings` and only for those who may change things. It is left out when it
  equals the login name. `/api/state` has `steam: {another, old, asked}`: which buttons there are. Nothing here writes a
  name or an ID to the log, `status.json` or the support bundle.

[1]: https://github.com/TCNOco/TcNo-Acc-Switcher/wiki/Platform:-Steam
[2]: https://github.com/jobucaldas/xboxnative/issues/179
[3]: https://github.com/Belagum/SteamDock
[4]: https://github.com/RequiDev/SteamAccountManager/
[5]: https://partner.steamgames.com/doc/api/steam_api

## Health check

Every 60 s; failures in the first 30 min do not count. Healthy when the server listens on its port (the one
it logged, else 8469), while the first-run setup or an update is still busy (Wine, Steam, sign-in, download, mods,
the update check, the backup before an update), while it waits for a Nebula release (`waiting-for-nebula`: on purpose,
nothing a restart would fix), after *Save and stop* (`stopped`; `stopping` for 30 min), during a switch (`switching`, for 30 min), while it waits for another save to be picked (`needs-attention`), or for 30 min after the setup finished while the server starts (counted from
`step_since`, which begins anew when Steam is started a second time and when the save begins to load). Other modes always report healthy. The check looks the socket up with `ss` and never
connects: a bare TCP connect makes Nebula log an error with a stack trace.

## Building on this image

An image `FROM` this one can add modes and hooks without copying any script:

- An executable `/usr/local/lib/dsp-nebula-server/modes/<name>` makes `<name>` a mode. The entrypoint runs it
  after the switch to `PUID:PGID`, with `DSP_MODE=<name>` and the container's arguments.
- `/usr/local/lib/dsp-nebula-server/hooks/<mode>.sh` is sourced by `bin/server.sh` when it runs in that mode
  (a mode file can `exec /usr/local/bin/server.sh`). It may set `setup` (`auto` or `off`), `update`, `backups` and `worlds` (`on` or `off`;
  these three are on in mode `server` only, so a new mode starts without updates, backups and worlds), and `WORKERS_DEFAULT`, and define
  `hook_prepare` (after the instance is staged, before Steam starts) and `hook_run` (once the game runs).
  The comment at the top of `bin/server.sh` is the full contract.

This image itself has no files in either folder; `scripts/inspect-image.sh` checks that.

## Tests

- `tests/test-lib.sh`: shell helpers, first-run failure paths, the game swap cut short at every step, and the
  update steps with stand-ins for Steam and `dsp-mods`; offline.
- `python3 tests/test_mods.py`: the mod tool against a made-up Thunderstore, offline, with the update decision
  table row by row.
- `python3 tests/test_backup.py`: save headers, settling, the exit-save guard (a truncated `_lastexit_` next to a good autosave, `keep-exit`, `pick`), backups, restore, keeping, disk checks, the worker's stop,
  the keeper's steps; worlds: the full header parser, ids, migration, import checks, `world apply` with a disk error
  injected at every file operation and a stop after every journal step (then resumed), the switch back, SAVE once,
  per-world prune, trash, the JSON commands and the SIGHUP to a stand-in `server.sh`; moving old backups, killed before every file
  operation, with one folder under two paths and each guard alone; the mecha in an imported save (made-up `.dsv` and `.server`
  files, also cut and damaged at random) and the import's lock, with an import killed at its worst moments; offline (compression needs Python 3.14, as in the image; CI runs it in the built image too).
- `python3 tests/torture_backup.py`: random scenarios, several at once, that try to make `dsp-backup` lose a backup or
  a save: the real program in real processes, killed at any change it makes to the files or in the middle of a write,
  asked to stop, on a full disk, or held while the game saves or another command runs; the start after that may be cut
  short too. Checked after every command: each backup is whole and only "Backups to keep" deletes one, each save is
  whole and the newest one, a restored save equals its backup, and the next backup works. A number replays a scenario
  (only the keeper, and what runs next to a held command, go by the clock). CI runs one minute with new numbers every
  time, on a machine without compression.
  `python3 tests/torture_prove.py` checks the runner: it takes safety steps out of a copy of `dsp-backup`, one at a
  time, and each has to be caught (three of them take a mount; where that is not allowed they are left out, and it says so).
  How to use them: [CONTRIBUTING.md](../CONTRIBUTING.md).
- `tests/test-repo.sh`: template, profile, names, icon, workflow pins, script syntax.
- `node tests/test-tracker.mjs`: the setup page's list of steps for every state, offline.
- `node tests/test-views.mjs`: the WebUI's view module (which view, polling, banners, the tabs' contents, what may be
  done when, the game speed line, the upload plan, no "world" in shown text), offline.
- `python3 tests/test_web.py`: `bin/dsp-web` on a free port: static files and path tricks, headers, CSRF, the Host
  rule, the PIN (set in the WebUI only, sessions, rate limits), the server log, the game speed, uploads (names,
  limits, room, auth, one at a time, cancel, slow bodies, the idle time-out), each action's exact `dsp-backup`
  command line and answer mapping,
  input checks, jobs, stops: the whole `server.sh` with stand-ins for Steam and the game, killed with SIGKILL at
  different moments of its save, *Save and stop* and what may follow it, the real `dsp-backup` end to end (a switch request and SIGHUP to a stand-in `server.sh`),
  the relay, `--setup-only`, and the cost at rest (cpu ticks, wake-ups, memory, nice 19, overload, a connection
  that never sends).
- `python3 tests/test_notice.py`: `bin/dsp-notice` against a web server on this machine: good, huge, slow, redirecting,
  wrong and hostile answers, 404, offline, the setting off (no request), dev builds, the loop and the log lines.
- `node tests/test-demo.mjs` and `python3 tests/test_demo.py`: the demo's pretend server against the page and against the
  real `bin/dsp-web`, and the built demo site; offline.
- `scripts/inspect-image.sh IMAGE`: a built image, without starting it.
- `python3 tests/install/run.py --image IMAGE`: installs a built image the way people do, up to Steam's sign-in window. A
  check runs in a box of its own: a container with a Docker inside and no way to the internet. For Unraid it has the real
  code of Unraid's Docker page (7.3 and 7.4), which turns our template into the command, and Stop gives 10 seconds as
  there. Checked: a new install, Stop, Start and Edit; updates of containers made by 1.0.0, 1.1.0 and 1.2.0 with the
  templates of then (`tests/install/forms`), with saves, a backup, settings and a PIN; the README's steps for Compose,
  `docker run`, *Without the WebUI* and Windows, each typed as it stands there by a user who is not root, with a real update of the image; and
  the messages after a wrong `PUID` or a read-only folder. Steam is a stand-in there (`tests/install/steam`): a small
  Windows program that Steam's installer leaves in its place. It opens a window in Wine and writes the line that the setup
  waits for. So nobody can sign in, and no game is ever there.
  `tests/install/approved/unraid.txt` is the command that Unraid runs; after a change of the template look at the difference and use `--approve`.
  `python3 tests/install/prove.py --image IMAGE` plants one mistake at a time in a copy, and the check has to find it.
- `tests/install/windows.ps1`: the README's steps on a real Docker Desktop for Windows, run by hand on that PC.

Not covered by tests: a real start (it needs a Steam account that owns the game), a real game update through
Steam, `server.sh`'s update and rollback paths end to end, whether a backup costs the running game anything
(to be measured on a lab server), and the WebUI in a real browser against a real container (the relay to a real
websockify and noVNC, a switch with a client connected).
