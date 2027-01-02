# Dyson Sphere Program (DSP) dedicated server with Nebula, in Docker

This Docker image runs a Dyson Sphere Program server for you and your friends, on Unraid or another Linux Docker host.
Everything is managed from a built-in WebUI.

### **[Try the WebUI demo in your browser](https://matthewariel.github.io/dsp-nebula-server/demo/)**

It's that same WebUI with a pretend server behind it. Click anything you like, there is nothing to install.

**Install it:** [Unraid](#quick-start-on-unraid) · [Docker Compose](#docker-compose) · [docker run](#docker-run)

[![The WebUI's Server tab: the join address, the game speed, the running save, two players and the server log](docs/screenshots/server.png)](https://matthewariel.github.io/dsp-nebula-server/demo/)

Run [Dyson Sphere Program](https://store.steampowered.com/app/1366540/) on a server instead of your gaming PC. The
server takes over the heavy factory simulation, so your PC mostly just handles the graphics and the factories around
you. **That's worth it even if you play solo**, and with the [Nebula Multiplayer Mod](https://github.com/NebulaModTeam/nebula)
your friends can join a galaxy that's always up. It needs no screen: the Windows game runs under Wine, next to a real Steam
client.

- **Everything in a built-in [WebUI](#webui):** saves, backups, settings, updates, who's playing and a live log.
- **Bring your own saves.** Drop them on the page, keep several and switch between them. See [Saves](#saves).
- **Updates itself.** The game, Nebula and the mods stay a matching set, and an update that doesn't load is undone. See [Updating](#updating).
- **Hourly backups**, with one button to go back to one. See [Backups](#backups).
- **The real game with a real Steam login.** You need a Steam account that owns it.

Look at [how much memory it needs](#memory-ram) before you install it. The image is
`ghcr.io/matthewariel/dsp-nebula-server:latest` (other tags: [Releases](#releases)). Made and tested on Unraid; the same image
should run on other x86-64 Linux Docker hosts (see [Other Docker hosts](#other-docker-hosts)).

<details>
<summary>More pictures: setup, saves, backups, settings</summary>

The first start: every step is listed, and the game download shows its speed and the time left.

![The setup page in the middle of the game download](docs/screenshots/setup.png)

Saves: load another one, start a new one, rename or delete.

![The Saves tab with three saves, the running one on top](docs/screenshots/saves.png)

Backups: go back to one, or restore it as a separate copy.

![The Backups tab with the list of a save's backups](docs/screenshots/backups.png)

Settings: change them here instead of in the container's template.

![The Settings tab: CPU cores, Steam offline mode, the game port and extra mods](docs/screenshots/settings.png)

</details>

This is an unofficial community project. It is not made or supported by Youthcat Studio, Gamera Games,
Valve or the Nebula team. **Questions and problems go to the
[support thread on the Unraid forum](https://forums.unraid.net/topic/201684-support-dsp-nebula-server-dyson-sphere-program-dedicated-multiplayer-server/)
or the [issue tracker of this project](https://github.com/matthewariel/dsp-nebula-server/issues), not to the Nebula team.**

## What you need

- A Steam account that owns Dyson Sphere Program. The game is not in the image; your account downloads it.
  The server uses a real Steam login, the same Steam client you use at home: no Steam emulator, no cracked or
  patched files. The game has no separate dedicated-server download.
- Memory: plan for 12 GB for a new or small game, about 18 GB for a large save (a save file up to about 2 GB),
  40-45 GB for a late-game save of 8-10 GB and 50-60 GB for a save of 12 GB or more. See [Memory](#memory-ram).
- About 17 GB of disk space (the game, the previous game kept for a rollback, Steam and the mods), plus the
  backups: see [Backups](#backups).
- On every PC that plays, also if you play alone: the game and the Nebula mod, in the same version as the server. Install
  [NebulaMultiplayerMod](https://thunderstore.io/c/dyson-sphere-program/p/nebula/NebulaMultiplayerMod/) with a mod manager such as
  [r2modman](https://github.com/ebkr/r2modmanPlus), and update it there when the server has a newer one.

## Quick start on Unraid

1. **Install.** In *Apps*, search for `Dyson Sphere Program` and install *dsp-nebula*.
   It starts by itself.

   *Appdata* defaults to `/mnt/user/appdata/dsp-nebula` (and *Backups* to its `backups` folder), which works on
   every server. Two changes are worth making before you click *Apply*:
   - *Appdata*: for a much faster first start, the pool path, `/mnt/cache/appdata/dsp-nebula` with your pool's name in place
     of `cache`. Only when your appdata share is kept on that pool only, or the mover can move the files away.
     See [Storage on Unraid](#storage-on-unraid).
   - *Backups*: a share on the array, such as `/mnt/user/backups/dsp-nebula`, so that backups of big late-game saves
     do not fill your SSD pool. See [Backups](#backups).

2. **Sign in to Steam (once).** Open the container's WebUI. Scan the QR code with the Steam app on
   your phone, or type your account name and password. Leave *Remember me* ticked, so the sign-in is
   kept. The first start prepares Wine and installs Steam before the window appears. The page lists
   every step and marks the one under way.

3. **Wait.** Steam downloads the game (about 2 GB, with its speed and the time left on the page) and the mods are
   fetched. The page and the container log show the progress. Then the server starts, and the page turns into the
   WebUI's tabs once it has loaded.

4. **Join.** The log says `Listening server on port 8469` when the server is ready. In the game:
   *Multiplayer* > *Join Game*, then your server's address and port `8469`. The WebUI's Server tab shows the
   address to type, with *Copy*. If you mapped the game port to another host port in the template (say `8460`),
   set *Settings > Game > Game port* to it, so the page shows the right one: the container cannot see the mapping.
   For friends outside your home, forward that TCP port on your router.

5. **Strongly recommended: give it time to save when it stops.** Unraid gives every container 10 seconds by
   default, which can cut the server's exit save short. Set *Settings > Docker > Docker stop timeout* to `150`,
   and *Settings > Disk Settings > Shutdown time-out* longer than that. See
   [Stopping and Unraid's time-outs](#stopping-and-unraids-time-outs).

Later starts skip all of this and go straight to the server, after a short check for updates. The WebUI stays up
the whole time: see [WebUI](#webui).

The server runs Steam in offline mode, which is meant to leave your account free for your own PC.

## Other Docker hosts

**Tested on Unraid.** The image is the same everywhere, so Docker Compose and other Linux Docker hosts should
work the same way. The steps below run in an automatic test for every release, on Linux: install, update, stop and start,
up to the Steam sign-in page. With the game it is little tested: a test build made from this image ran on one PC with CachyOS for
speed tests, but nobody has reported a normal install there yet. If you run it somewhere else, a report in the
[issue tracker](https://github.com/matthewariel/dsp-nebula-server/issues) is welcome, working or not.

- The host needs a 64-bit x86 CPU (amd64). The image does not run on ARM: no Raspberry Pi, no ARM NAS, and no
  Apple Silicon Mac without emulation.
- The same needs as on Unraid apply: see [What you need](#what-you-need) and [Memory](#memory-ram).

### Docker Compose

```
curl -O https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/docker-compose.yml
docker compose up -d
docker compose logs -f      # open http://localhost:8479/ when the log asks for the sign-in
```

If Docker runs on another machine than your browser, that address does not open yet: run
`ssh -L 8479:localhost:8479 yourserver` on your PC first, or see [What is different from Unraid](#what-is-different-from-unraid).
The files belong to user 1000; if yours is another (`id -u`), change `PUID` and `PGID` in the file before the first start.

Everything is kept in `./dsp-nebula/`. The compose file sets only what Docker needs; the settings are in the
WebUI, and the compose file lists the variables that can give them a first value as comments (see
[Environment variables](#environment-variables-compose--docker-run)). To run it from the compose file alone, with
no WebUI: see [Without the WebUI](#without-the-webui).

### docker run

The same as the compose file, without it:

```
mkdir -p dsp-nebula
docker run -d --name dsp-nebula --init --restart unless-stopped --stop-timeout 150 \
  -p 8469:8469/tcp -p 127.0.0.1:8479:6080/tcp \
  -e PUID="$(id -u)" -e PGID="$(id -g)" -e LOGIN_URL=http://localhost:8479/ \
  -v "$PWD/dsp-nebula:/appdata" \
  ghcr.io/matthewariel/dsp-nebula-server:latest
docker logs -f dsp-nebula   # open http://localhost:8479/ when the log asks for the sign-in
```

A setting's first value can go in as more `-e NAME=value` lines (see
[Environment variables](#environment-variables-compose--docker-run)); after that the WebUI wins. Portainer and the container
apps of NAS systems ask for the same things in their own forms: the image, the two ports, one folder mounted at
`/appdata`, `PUID` and `PGID`, and a stop timeout of 150 seconds if the form has one.

### Windows (Docker Desktop)

**Not yet tried with the game.** Windows 11 should work with [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/)
and Linux containers, its default. If Docker Desktop says that WSL is missing, run `wsl --install --no-distribution` in a
terminal as administrator, then start it again. In PowerShell, in a folder of your choice:

```powershell
curl.exe -O https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/docker-compose.windows.yml
docker compose -f docker-compose.windows.yml up -d
docker compose -f docker-compose.windows.yml logs -f
```

Open `http://localhost:8479/` when the log asks for the sign-in. It is `curl.exe`, because plain `curl` is another command in
Windows PowerShell. Update with `docker compose -f docker-compose.windows.yml pull`, then the `up -d` line again.

- **Memory:** Docker may use only half of the PC's memory unless you say otherwise. If that is less than the server needs (see
  [Memory](#memory-ram)), put this into the file `%UserProfile%\.wslconfig` with your number, run `wsl --shutdown` and start
  Docker Desktop again:

  ```
  [wsl2]
  memory=24GB
  ```
- **Your files** are in the Docker volume `dsp-nebula`, not in a Windows folder. Saves and backups go in and out through
  the WebUI, and Docker Desktop shows every file under *Volumes*. `docker compose down -v` and Docker Desktop's *Clean / Purge data*
  delete them, backups included.
- **Other players:** when Windows asks whether Docker Desktop may use the network, choose *Allow*, or nobody else can join.
- **Starting with Windows:** switch on *Settings > General > Start Docker Desktop when you sign in to your computer*. The server
  then comes back by itself after you sign in.
- **Before you shut Windows down,** press *Save and stop* in the WebUI. Windows may not wait for the save.

### What is different from Unraid

- **The WebUI is only reachable from the same machine.** For a server without a screen, run
  `ssh -L 8479:localhost:8479 yourserver` on your PC first, then open the same address there. To open it to your
  home network instead, change the port to `8479:6080/tcp` and set a PIN (see [PIN](#pin)).
- **Who owns the files.** `PUID` and `PGID` are the user and group that own the data folder. Unraid uses 99 and
  100; on most Linux systems your own user is 1000 (`id -u` and `id -g` show it). 0 (root) is refused: if you run the
  command above as root, put in another user's numbers, such as 1000.
- **Time to stop.** The server saves the game when it stops, and a big save takes a minute or more. The compose
  file (`stop_grace_period: 150s`) and `--stop-timeout 150` above give it that time for `docker stop` and
  `docker compose down`. Without them, Docker waits only 10 seconds and the exit save can be cut short (the
  previous saves are kept; see [Stopping](#stopping-and-unraids-time-outs)). Before you shut the host itself
  down, stop the container first, unless you know your system gives Docker that long.
- **Players outside your network** need TCP port 8469 forwarded to the host on your router, as on Unraid.
- **Memory limits.** None is safest: at a limit the game is ended without saving. If you set one, leave 4 GB
  above what the server uses after loading (see [Memory](#memory-ram)).

## WebUI

The container's WebUI (port 8479 on Unraid; *WebUI* in the container's menu) has four tabs:

- **Server:** the join address (the address and port players type, big, with *Copy*), then three cards: *Game speed* (with a small trend line of this run), *Save* (the running save, its seed,
  stars, size and last autosave, free disk space) and *Players* (how many are connected). Under them the server
  log (the newest lines, read-only, with *Pause*, *Download logs*, *Back up save now* and *Save and stop*; while the server starts, stops or switches, a live line at its end says what it does and
  for how long). *Save and stop* saves the game and stops the server, but not the container: see
  [Save and stop](#save-and-stop).
- **Saves:** one card per save (in-game name, seed, stars, Dark Fog, play time, size, mods with data in the save)
  with *Load*, *Rename* and *Delete*, *New save*, and the import panel for saves from your PC (drop the save on the
  page, or copy its files into the import folder).
- **Backups:** the backup settings (on or off, how often, how many, compression) with a live estimate of the disk space, and
  the backups of each save, newest first, with *Roll back to this backup*,
  *Make a new save from it* and *Check backup*.
- **Settings:** every other setting, in cards: *Game* (CPU cores, game port, Steam offline mode, extra mods),
  *Multiplayer* (join password, player commands; see [Player commands and passwords](#player-commands-and-passwords)),
  *Updates*, *Advanced*, *Steam account*, *Access* (the PIN), and the versions. See [Settings](#settings).

While a save is being loaded, or waits for the players to leave, a line at the top of the page says so until players can join: what
happens now and for how long, or what it waits for, with *Load now* and *Cancel*. On the *Server* tab the list of steps does that during the load.

The header shows the address, the game port (*Settings > Game > Game port*), how long the game has run and when the next backup is due on the
left; on the right the image version (*dsp-nebula 1.2.1*), the Nebula and game versions, and the status:
*Running*, *Starting*, *Switching*, *Stopping*, *Needs attention* or *Stopped*. The page brings its own fonts and loads
nothing from the internet.

**Players** shows the number of connected players, and their names with *since* (when each joined), read from
the game's log. A player still loading in shows as *joining*. Names are what each player typed in the game:
they are not checked and two players can have the same one. The number is the network connections; when the log
and the network disagree, the card says so.

**Game speed** on the Server tab is worked out from the game's last two autosaves: about 60 ticks per second is
full speed. It says *not known yet* until there are two autosaves since the start (the game autosaves every few
minutes while someone plays). With nobody connected, Nebula pauses the game and the line says so; the number next
to it is from the last time someone played. The speed itself cannot be set: the game always runs at its own 60
(an older template's `UPS` is ignored; see the variables table).

The **Server log** on the Server tab needs the same right as changes: the PIN when one is set, and without one the
home network. *Download logs* saves one file to attach when you ask for help: the server log, the game's log,
the versions, a short summary (save, players, disk, memory) and the settings, with every password, PIN and
token removed, and public IP addresses too. Player names, home network addresses and the names of your saves stay in:
look through it before you post it.

During the first start, a Steam sign-in or a game download, the setup view takes the whole page: the
list of steps and the Steam window.

Banners above the tabs say when something needs you: a save that could not be loaded (*Try again*), a stop that was
cut off before the game was saved (which save was loaded instead, how much play is lost, and what to set), a switch
that did not work (the server went back to the save before; *Dismiss*), a switch under way, and the notes from
the log (backups that would not fit, slow storage, a Steam sign-in needed for an update).

**Who can change things.** The WebUI is open on your home network: anybody who can reach port 8479 can look and
make changes, as with most Unraid apps. Set a [PIN](#pin) to keep changes to people who know it. Looking (the
status and the lists) never needs the PIN.

- It is plain HTTP. Keep it on your home network, or put a reverse proxy with TLS in front of it. A reverse proxy
  must pass the `Host` header on unchanged (most do by default).
- Without a PIN, changes are accepted only from your home network (a private, link-local or Tailscale
  address; a port forwarded from the internet is not), and only when the page is opened by an IP address or a
  home-network name (a name without dots, or one ending in `.local`, `.lan`, `.home`, `.home.arpa`, `.internal`,
  `.localdomain` or `.fritz.box`). Opened by any other name (a reverse proxy's domain, a Tailscale name), the page
  is read-only and shows no lists: open it by the server's IP address and set a PIN there (*Settings > Access*);
  after that the other address works with the PIN too. This stops a web site you visit from reaching the server
  through your browser (DNS rebinding).
- When `data/settings.json` cannot be read (a hand edit gone wrong, a disk error), the WebUI turns read-only
  rather than guess whether there is a PIN; the log says why. `dsp-backup settings reset pin` in the console
  moves the broken file aside and starts again from the template's values.
- Every change is logged in the container log with the address it came from (never the PIN).

**What it costs.** Almost nothing while nobody looks: the web server takes a short look at the autosaves and the
game's log every 30 seconds, and runs at the lowest CPU and disk priority. An open page asks for the status every 10
seconds (every 2 seconds while something changes), and the Server tab its log every 5 seconds; both stop while
the browser tab is hidden.

### PIN

Optional, 4 to 64 characters. It keeps others on your home network from changing things: anyone who can open the
WebUI is on your network already, so a short PIN is enough.

- **Set it:** *Settings > Access > New PIN > Set PIN*. The PIN lives in the WebUI only; there is no template
  variable for it.
- **Use it:** the page is read-only until you press *Enter PIN* at the top and type it; then it remembers
  this browser for 30 days. Five wrong PINs from one address make it wait a minute; ten in all within 10 minutes
  lock new sign-ins for 10 minutes for the addresses that got it wrong (any other address still has 3 tries).
- **Why:** without a PIN anyone who can open the WebUI can change any setting, including *Extra mods* and *Extra
  game arguments*, which decide what code the server runs. Set one when the WebUI is open to your home network.
- **Change or remove it:** *Settings > Access*, with the current PIN. Every browser has to enter the new one.
- **Forgot it:** open the container's console (Unraid: container icon > *Console*) and run
  `dsp-backup settings reset pin`. That removes the PIN: the WebUI is open on your home network again, and you set
  a new PIN in *Settings > Access*. (`dsp-backup` in the console runs as the server's user, `PUID`, by itself, so
  the files it writes stay readable for the server.)

### WEBUI=off

Set *WebUI* (`WEBUI`, under *Show more settings* in the template) to `off` to run without it. Port 8479 then answers only while a
setup step or a Steam sign-in needs the page, and only for that. Saves, backups and settings are then
done in the container's console (`dsp-backup world ...`, `dsp-backup settings ...`), or with `SAVE` and `RESTORE` (see [Environment variables](#environment-variables-compose--docker-run)). *WebUI* is
read at a start only: changing it in the template restarts the server (it saves first), also to turn the WebUI back on.

Settings then come from your variables (*[Without the WebUI](#without-the-webui)*, the easier way) or from the
console. Without `ENV_WINS=on` a variable only gives a setting its first value, so to change one later use the console
(Unraid: container icon > *Console*), then restart the container:

- `dsp-backup settings show` lists every setting, its value and where it comes from.
- `echo '{"set":{"workers":"cpus:0-3,16-19"}}' | dsp-backup settings set` sets one (the names are the ones `show` lists).
- `dsp-backup settings reset workers` goes back to the variable's value (or the default).

### Without the WebUI

For Docker Compose or `docker run` users who want everything in one file:
[docker-compose.headless.yml](docker-compose.headless.yml) runs the server with `WEBUI=off` and `ENV_WINS=on`.

```
curl -O https://raw.githubusercontent.com/matthewariel/dsp-nebula-server/main/docker-compose.headless.yml
printf '%s' 'your join password' > join_password.txt && chmod 600 join_password.txt
docker compose -f docker-compose.headless.yml up -d
docker compose -f docker-compose.headless.yml logs -f
```

The user in `PUID` must be able to read `join_password.txt`. If you made it as root, give it to that user
(`chown 1000 join_password.txt` with the example's `PUID`), or the server does not start.

- **The Steam sign-in needs a browser once,** at the first start, and again if Steam asks for a new sign-in. The log
  says when, with the address. The page closes by itself afterwards.
- **Another Steam account:** `docker exec NAME dsp-steam switch`, then sign in on the page.
  `docker exec NAME dsp-steam keep-old` goes back. While players are connected both refuse, unless you add `--force`.
  With the `steam-login` mode: `steam-login --another` or `steam-login --keep-old`, while the server is stopped.
  Copies of the Steam folder, such as an Appdata backup, still hold the old sign-in. To end it everywhere, sign out all
  devices in that account's Steam Guard settings.
- **`ENV_WINS=on`:** every settings variable with a value wins over the WebUI, at every start. To change a setting,
  edit the file and run `up -d` again: the server saves, stops and starts with the new value. A variable that is empty
  or left out leaves its setting alone. `WEBUI=off` does not turn this on by itself.
- **Already have a server?** Check your variables before you turn `ENV_WINS` on, `BACKUP_KEEP` first: the 1.0 template
  set it to `12`. If you raised the number in the WebUI since then, the variable's lower one counts again, and the next
  backup deletes the older backups over it. The log names each value that replaces another one.
- A value that came from a variable at an earlier start without `ENV_WINS` stays when you take the variable away. The
  log says so at each start. To go back to the default: `dsp-backup settings reset mods` in the console (or
  `extra_args`, `nebula_version`, ...), then restart.
- One log line at each start names the variables in use. A value that is not valid is named in the log and sets
  nothing.
- **It works with the WebUI too.** The settings your variables set are grayed out there, with a badge such as *set by
  BACKUP_KEEP*; the others can be changed as usual. The value set in the WebUI is kept and is used again when the
  variable is gone.
- **Passwords:** `JOIN_PASSWORD` and `COMMANDS_PASSWORD`, or better `JOIN_PASSWORD_FILE` and `COMMANDS_PASSWORD_FILE`
  with the path of a file that holds the password (a Docker secret, as in the example; the user `PUID` must be able to
  read it). A password in a plain variable can be read with `docker inspect`. Neither is written to the log or to
  *Download logs*, and Steam and the game do not get the variables. In a Compose file, put a plain password in quotes
  and write each `$` as `$$`, or Compose changes it; a file is taken exactly as written.
- **To change the password in the file,** edit it, then run
  `docker compose -f docker-compose.headless.yml up -d --force-recreate`. A plain `up -d` does not notice the change,
  and the old password goes on working.
- **If the join password cannot be used** (no such file, not readable, longer than 64 characters, a space at either
  end) and no other one is set, the server does not start, and the log says why. If you remove a password variable, the
  last password stays. With no join password anywhere the server is open to anyone; the log warns when the variable is
  there but empty. To really remove a password, take the variable away first, then use *Settings > Multiplayer* in the
  WebUI, or in the console
  `echo '{"set":{"join_password":""}}' | dsp-backup multiplayer set` (or `commands_password`), and restart.
- **Updates:** with `AUTO_UPDATE=on` the game, Nebula and the mods update by themselves (see [Updating](#updating)). The
  image itself updates with `docker compose -f docker-compose.headless.yml pull`, then `up -d`. A tool that does this
  for you must give the container its 150 seconds to stop. The log says when an
  [important release](#important-updates) is out.

## Folders

One folder holds everything (`/mnt/user/appdata/dsp-nebula` on Unraid, `./dsp-nebula` with
Compose; mounted at `/appdata`):

| Folder | What is in it |
|---|---|
| `steam/` | The Steam client and its saved sign-in. |
| `game/` | The game, as downloaded by Steam. `game/.previous` holds the game before the last update. |
| `mods/` | BepInEx, Nebula and the other mods. Your own mods go in `mods/user/`. `mods/.previous` holds the mods before the last update. |
| `saves/` | Your saves (each in its own folder in `saves/worlds/`), the import folder for saves from your PC, and deleted saves. See [Saves](#saves). |
| `data/` | The running save's live files, settings and logs. Leave it alone. |
| `backups/` | Save backups, unless the *Backups* path points elsewhere. See [Backups](#backups). |

### Storage on Unraid

The template's default is `/mnt/user/appdata/dsp-nebula`, the usual Unraid path: it works on every server, with or
without a pool. It is only slower on the first start. Everything under `/mnt/user` goes through Unraid's share layer (a FUSE file system called shfs), and the first
start writes tens of thousands of small files (Wine and the Steam client; the `steam` folder ends up at about
2.6 GB). That is much slower there: about 23 minutes before the
Steam window appeared, instead of about 1 minute on another server with the pool path ([measurements](docs/measurements.md#first-start-on-unraid)).

For the fast path, set *Appdata* to `/mnt/cache/appdata/dsp-nebula`, your pool's name in place of
`cache`, when the appdata share is kept on that pool only (*Shares > appdata*: *Secondary storage* is *None*; on
older Unraid, *Use cache pool* is *Only*), or the mover can move files away from that path. That is how Unraid sets
up appdata by itself, so on most servers there is nothing else to do. On a server already running from
`/mnt/user/...` it is the same folder, so nothing needs to be moved.

A pool path whose pool does not exist would be made in the server's memory (RAM) by Docker, and Steam and the game
(about 17 GB) would fill it. The container stops at once then, with a log line starting with `Storage:` that says
so. Fix the pool's name, or go back to `/mnt/user/appdata/dsp-nebula`, and start it again.

When the container finds its folders on the share layer, the log says so in one line starting with
`Storage:`, and the setup page shows a short note. It is not an error; the server works either way.

## Settings

Every setting is set in the WebUI:

- *Settings > Game*: CPU cores, game port, Steam offline mode, extra mods. *Game port* is the port players
  join on, and the one to forward on your router. If your template maps it to another host port (e.g. `8460`), put
  that one here: the container cannot see it. It changes only the address the page shows; it is a WebUI setting with no variable.
- *Settings > Multiplayer*: join password, player commands, pause, invincibility (see
  [Player commands and passwords](#player-commands-and-passwords)).
- *Settings > Updates*: automatic updates, how often a running server looks, the Nebula version (newest or pinned),
  and whether to tell you about [important updates](#important-updates) of the image.
- *Settings > Advanced*: stop wait, save load time-out, how long deleted saves are kept, Steam wait, closing
  Steam's windows, extra game arguments.
- *Settings > Steam account*: who is signed in, and *Use another Steam account*. Saves and backups stay. The old sign-in
  is kept until the server has run with the new account; until then *Keep the old account* goes back.
- *Settings > Access*: the PIN (see [PIN](#pin)).
- *Backups > Backup settings*: on or off, how often, how many, an extra one after big changes, compression and its
  threads (see [Backups](#backups)).

Each setting shows where its value comes from: *default*, *seeded from template* (a variable gave the first
value), *set here*, or *set by* a variable (only with `ENV_WINS=on`; see
[Without the WebUI](#without-the-webui)). Settings marked *Applies at the next restart* are read when the server
starts; after a change the card offers *Restart when nobody is on* and *Restart now*. *Steam wait* is used at the next start of
the server (it only matters then) and needs no restart of its own. The others apply at once (within 15 seconds).
The values are kept in `data/settings.json`.

The Unraid template only has what Docker itself needs: the game port, the WebUI port, *Appdata* and *Backups*,
and under *Show more settings* *WebUI* (on or off), `PUID` and `PGID`. Variables from the 1.0 template stay in your container until you remove them (*Edit*, then *Remove* next to each); they do no harm,
since they only seed a first value (as long as `ENV_WINS` is not `on`).

### Environment variables (Compose / docker run)

With Compose or `docker run` you can still give a setting its first value with a variable. **The WebUI wins** (unless
`ENV_WINS` is `on`, see [Without the WebUI](#without-the-webui)): a variable only sets the first value (the first
start, or the first start after an update to 1.1), which is stored and shown as *seeded from template*. Change it in the WebUI afterwards (*set here*); a later change of the variable
is then ignored, and the log says so at the next start. To take the variable's value again, press *Use template
value* next to the setting (the WebUI shows *Template says ... (ignored)* there). Most numbers out of range are
moved into it (a value above 0 never becomes 0), with a line in the log. Any other value that is not valid is ignored
with a line in the log, and the default applies: also a number out of range for `WORKERS`, `BACKUP_THREADS` or
`BACKUP_COMPRESSION` (for `UPDATE_NOTICES`: `off`).

*First value only* below: with `ENV_WINS=on` it is the value at every start instead.

**Core variables**

| Variable | What it does |
|---|---|
| `PUID`, `PGID` | Owner of the files. Unraid: `99` and `100`; most Linux systems: your own user, `1000`. Read at every start. |
| `WEBUI` | `on` (default): the WebUI runs all the time. `off`: only the setup page, when a sign-in needs it. See [WEBUI=off](#webuioff). Read at every start. |
| `LOGIN_URL` | The WebUI's address, only for the log line that asks for the sign-in. |
| `ENV_WINS` | `off` (default): a settings variable gives a first value only. `on`: every settings variable with a value wins over the WebUI, at every start. See [Without the WebUI](#without-the-webui). |
| `JOIN_PASSWORD` | Only with `ENV_WINS=on`. The password players type to join, up to 64 characters. Or `JOIN_PASSWORD_FILE`: the path of a file that holds it. |
| `AUTO_UPDATE` | First value only (*Settings > Updates*). `on` (default): the game, Nebula and the mods update by themselves. `off`: never look. See [Updating](#updating). |
| `UPDATE_CHECK_HOURS` | First value only. How often a running server looks for updates, default `6`. `0`: only at a start. |
| `MODS` | First value only (*Settings > Game > Extra mods*). More mods from Thunderstore, as `Author-Name` (kept at the newest version) or `Author-Name-1.2.3` (that version), separated by spaces. Their dependencies are added too. |
| `BACKUP_KEEP` | First value only (*Backups > Backup settings*). Backups to keep per save, default `12`. `0`: no backups. See [Backups](#backups). |
| `BACKUP_EVERY` | First value only. Minutes between backups while the server runs, default `60`. `0`: only at start and before updates. |
| `AUTO_PAUSE` | Only with `ENV_WINS=on`. `on` (Nebula's default): the game stops while no player is connected. `off`: it goes on. |
| `SAVE` | Not a setting: a one-shot action. A save's id to switch to (see [Saves](#saves)), or the name of a save file in the running save's Save folder, without `.dsv`. Applied **once** per value: later starts, update restarts too, carry on from the newest progress. A switch already under way finishes first. In the WebUI: *Saves* > *Load*. |
| `RESTORE` | Not a setting: a one-shot action. The name of a backup to restore once at the next start. In the WebUI: *Backups* > *Roll back*. See [Restore](#restore). |

**Rarely needed**

| Variable | What it does |
|---|---|
| `PLAYER_COMMANDS` | Only with `ENV_WINS=on`. `on`: the `/server` commands in the game chat (see [Player commands and passwords](#player-commands-and-passwords)). They stay off without a password for them. Nebula's default is `off`. |
| `COMMANDS_PASSWORD` | Only with `ENV_WINS=on`. The password for player commands. Or `COMMANDS_PASSWORD_FILE`, as above. |
| `INVINCIBLE` | Only with `ENV_WINS=on`. `on`: players can't be hurt. Nebula's default is `off`. |
| `NEBULA_VERSION` | First value only. Empty (default): the newest Nebula, kept up to date. A version number such as `0.9.27` pins it; the game then stays on the version that Nebula is made for. `latest` is the same as empty. |
| `WORKERS` | First value only. The CPU cores the server runs on: `auto` (default), all the container may use, or a list of CPU threads such as `cpus:0-3,16-19` (your CPU's numbers: `lscpu -e`). The older values still work: `game`, or a number of worker threads from 0 to 999. See [CPU cores](#cpu-cores-and-pinning). |
| `STEAM_OFFLINE` | First value only. `1` (default) runs Steam offline, which is meant to leave your account free for your own PC. `0`: online, only for a server with its own Steam account. |
| `BACKUP_COMPRESSION` | First value only. `0` to `4`, default `2`. See [Backups](#backups). |
| `BACKUP_THREADS` | First value only. CPU threads that compress a backup: `auto` (default), a quarter of those the container may use (1 to 8; 1 with a CPU limit), or a number from 1 to 64. See [Backups](#backups). |
| `BACKUP_ACTIVITY` | First value only. `on` (default): an extra backup after big changes, between the timed ones. `off`: only the timed ones. See [Backups](#backups). |
| `STOP_WAIT` | First value only (*Settings > Advanced*). Seconds a stop waits for the exit save, default `90`; keep it at least 45 below the container's stop timeout. See [Stopping](#stopping-and-unraids-time-outs). |
| `WORLD_LOAD_TIMEOUT_MIN` | First value only. Minutes a save may take to load after a switch before the server switches back to the save before, default `30`. `0`: no limit. |
| `TRASH_DAYS` | First value only. Days a deleted save stays in `saves/trash/` before it is removed for good, default `14`; `0`: until the next start. |
| `STEAM_WAIT` | First value only. Seconds a start waits for Steam before it closes it and tries once more, default `180`. |
| `STEAM_CLOSE_WINDOWS` | First value only (*Settings > Advanced*). `on`: once the save has loaded, the server closes Steam's windows, which nobody sees, to save memory. They are back at the next start of Steam. Default `off`. See [Memory](#memory-ram). |
| `EXTRA_ARGS` | First value only. More command line arguments for the game, separated by spaces. Normally empty. |
| `UPDATE_NOTICES` | First value only (*Settings > Updates*). `on` (default): the WebUI and the log say when an important release of this image is out. `off`, or a word it does not know: never asks. See [Important updates](#important-updates). |
| `UPS` | Not used anymore. 1.0 passed it to the game as Nebula's `-ups`, but on a dedicated server that never holds: the game always runs at 60 ticks per second. A `UPS` that is still set is ignored, with one line in the log at each start; remove it when convenient. |

`SAVE` and `RESTORE` are for Compose and `docker run` (and for `WEBUI=off`); the WebUI's *Load* and *Roll back*
buttons do the same without restarting the container (only the game restarts), so they are not in the Unraid template
or on the Settings tab. The advanced
variables for special cases (`SETUP`, `STEAM_ARGS`, `NEW_GAME`, ...) are in
[docs/how-it-works.md](docs/how-it-works.md#server-settings).

Nebula's own settings are in `data/game/BepInEx/config/nebula.cfg`. The join password, player commands, pause
and invincibility are set in the WebUI (*Settings > Multiplayer*, see
[Player commands and passwords](#player-commands-and-passwords)); edit anything else there while the server is
stopped. The settings for a new game are in `nebulaGameDescSettings.cfg` in the same folder.

Both files only exist after the first start, which has already created a game. To use your own galaxy settings
before you play: start once, stop, edit `nebulaGameDescSettings.cfg`, start again, then WebUI > *Saves* >
*New save* and *Load* it (or in the console: `dsp-backup world new` (it prints the new name; or give one:
`dsp-backup world new <id>`), then `dsp-backup world load <id> --now`).
The new save is made with the edited settings; the first one stays as it was.

## Player commands and passwords

Nebula has no admins: every player has the same rights in the game. What you can set (WebUI, *Settings >
Multiplayer*):

- **Join password.** Players type it when they join. Without one, anyone who can reach the game port can join.
- **Player server commands** (`/server login`, `list`, `save`, `load`, `info` in the game chat). Off by default.
  Turn them on only with a **password for commands** (the WebUI refuses to turn them on without one). Anyone who knows
  that password gets the commands; a player types `/server login <password>` first. Nebula does not lock anyone
  out after wrong tries, so use a long password.
  - `load` can only rewind the running save to one of its own saves (its autosaves, the last exit save, or a save
    made with `/server save NAME`). It never reaches the other saves on the Saves tab. Before it loads, the game
    writes its exit save, and the server's backups go on as before.
  - `save NAME` writes a save under that name in the same folder and can write over an existing one (autosaves
    included). The backups are not touched, so a backup brings it back.
  - There is no stop or restart from the chat.
  - Our advice: Nebula has no per-player admins, so anyone with the commands password gets `/server save`,
    `load`, `list` and `info`. Keep player commands off and use the WebUI as the admin panel.
- **Pause when nobody is on** (on by default) and **Players can't be hurt** (off by default).

With `ENV_WINS=on` variables can set all five (`JOIN_PASSWORD`, `PLAYER_COMMANDS`, `COMMANDS_PASSWORD`, `AUTO_PAUSE`,
`INVINCIBLE`): see [Without the WebUI](#without-the-webui).

The game reads these when it starts, so a change applies at the next restart: the card offers *Restart when
nobody is on* (once nobody has been connected for 5 minutes; right away when nobody has been on since the start) and *Restart now* (only while nobody is connected).
Passwords are never shown again or written to the log; the card says *set* or *not set*. They are kept in
plain text in `data/game/BepInEx/config/nebula.cfg` (readable only by the server's user), and `nebula.cfg.bak`
next to it keeps the ones from before the last change. Before the first start the card keeps your values and
they apply at that start.

**Game speed buttons (BulletTime).** BulletTime, a mod Nebula needs, adds speed buttons to the game. Any connected
player can use them to speed up the server (in steps of 60 ticks per second, up to 600) or pause it for everyone.
There is no password or permission check, and turning off Nebula's SyncUps option on the server does not stop it
(tested with a real client). The speed goes back to normal (60) when a save is loaded. So only let in people you
trust, with a join password. The game speed on the Server tab can change during a session because of this.

## Joining from another PC

Nebula knows a player by the file `player.key` in the PC's `Documents/Dyson Sphere Program` folder, not by the Steam
account. On another PC, after a reinstall, or on the other system of a dual-boot PC you are a new player (star picker,
fresh mecha), unless you copy that file over. Never share it: whoever has it plays as you.

Without the file, type `/playerdata load NAME` in the game chat right after joining, with the name you had before. It brings
back the old mecha's bag and its place, and replaces what you carry now. `/playerdata list` shows the names, each after the
first characters of its key. For a name with a space type those characters instead.

## Mods

- The server installs Nebula and what Nebula needs by itself. The list is in `mods/profile.lock`.
- More mods from Thunderstore: list them in the WebUI's *Settings > Game > Extra mods* (or in `MODS` before the
  first start). They apply at the next restart of the server: the Game card then offers *Restart when nobody is
  on* and *Restart now*.
- Your own files: put Thunderstore zip files, plugin folders or single `.dll` files in `mods/user/`
  and restart. The log lists what was added. Dependencies of these are not downloaded; the log names
  a missing one.
- Config files that come in your zips are only added once. Changes you make to them in
  `data/game/BepInEx/config/` are kept.
- Players need the same mods as the server, in the same versions. Mods named without a version in the list
  follow the newest version, like Nebula; pin one (`Author-Name-1.2.3`) to keep it where it is.

## Saves

Each save (one game, with its galaxy and progress) has its own folder in `saves/worlds/`, named by the save's id.
Everything you touch is in `saves/` inside your appdata folder (`saves/README.txt` there says the same):

```
saves/
├── README.txt     which save runs, and what goes where
├── import/        saves from your PC wait here (uploads from the WebUI land here too; done/ and rejected/ inside)
├── worlds/<id>/   one folder per save; the folder name is the save's id
└── trash/         deleted saves, removed after TRASH_DAYS days
```

- **The running save** plays in the game's own folder, `data/docs/Dyson Sphere Program/Save/`; leave it alone.
  Stopping the server saves the game as `_lastexit_` and keeps the one before as `_lastexit_prev`; the next start
  loads the newest complete save file (one cut short by a stop is skipped: see [Stopping](#stopping-and-unraids-time-outs)).
- **Coming from 1.0:** the first start of 1.1 makes your saves the save `main` where they are. Nothing moves, so
  going back to 1.0.0 still works. Other named saves in that folder (ones you picked with `SAVE` in 1.0) stay there
  until the first switch away from `main`, which moves them to `saves/worlds/main/kept/`; nothing ever deletes
  that folder. Copy one into `saves/import/` to make a save of its own from it.
- **Going back to 1.0.0 after switching saves:** 1.0 sees only the save that is in the Save folder (the running
  one). Clear `SAVE` first if it holds a save's id: 1.0 does not know ids and would not start. Backups 1.0 makes
  then land in the top of `backups/`; back on 1.1 they belong to no known save (no save name, only the badge *from
  1.0*): listed under *All saves*, never pruned, and they can only be restored as a copy.
- **Bring in a save from your PC, with the WebUI:**
  1. On the PC, open the WebUI > *Saves* > *Import a save from your PC*. The big box takes two kinds of files: `.dsv` is the game
     (required: galaxy, factories, research, Dyson spheres), `.server` is the players (from multiplayer saves: mechas,
     inventory, positions). Drop the save there, or the whole save folder. Or, under *Where are my saves?*, press
     *Copy path*, then *Choose save folder* and paste the path in the window that opens. Unpack `.zip` files first.
     The saves are in:
     - Windows: `%USERPROFILE%\Documents\Dyson Sphere Program\Save` (with OneDrive: `%USERPROFILE%\OneDrive\Documents\...`)
     - Linux and Steam Deck: `~/.local/share/Steam/steamapps/compatdata/1366540/pfx/drive_c/users/steamuser/Documents/Dyson Sphere Program/Save`
       (with the game in another Steam library, `compatdata` is in that library's `steamapps` folder)
  2. The page lists the saves in it, newest first, each with its picture, date, size and play time. Tick the ones to
     bring over and press *Upload*. The browser may ask to upload the whole folder; only the saves you tick are
     sent, each with its `.server` (the players' mechas), `.moddsv` and `.dsv.<mod>` files. You can also drop or choose
     those files yourself. A single-player save has no `.server`: factories, research and the galaxy come over, and
     your own mecha (see below).
     It needs free room for the save twice (the upload, then its copy when it is imported) plus 5 GB. Each file shows
     its progress and can be canceled; keep the page open until they are in. This works from any PC that opens the
     WebUI, also a gaming PC in another room. The server can keep running.
  3. Or copy every file with that name (`.dsv`, plus `.server`, `.moddsv`, `.dsv.<mod>` when there) into
     `saves/import/` in the appdata share, for example `\\TOWER\appdata\dsp-nebula\saves\import`,
     and press *Check import folder*. Any size works this way.
  4. Each save in the import folder shows its in-game name, seed, stars, play time, size and any check it failed.
     A `.server` file that does not belong to the save needs the tick box first.
  5. The save is not imported yet: its row is amber until you do this. Type a *Save name* (its id: lowercase letters,
     digits, `-` and `_`; it is filled in from the in-game name), then press *Import* or *Import and load*. The same
     place then says that it is being imported, and how it ended. A save written less than a minute ago is first
     checked to be complete; the page does that by itself. A name you typed is also the name the save is shown under.
- **Your character in an imported save:** the `.server` file holds the mechas of those who joined. You get yours when you join
  from the same PC as before; from another one, see [Joining from another PC](#joining-from-another-pc).
- **The mecha of who hosted or played the save** is in the `.dsv`, and the import brings it along: bag, logistics slots,
  armor and upgrades. If you hosted with Nebula, join from that PC and it is there. After a single-player save, the
  import tells you to type `/playerdata load mecha` in the chat right after joining. That replaces your bag, and fuel
  in the mecha, ammo and fighters do not come along that way. Anyone on the server can use this command. If the mecha
  cannot be read, for example in a save from an older game, everything else is imported and the result says why.
- **The same by hand (no WebUI):** copy the files into `saves/import/` and restart the container: each good save
  becomes a save of its own and the log names it. If there was none yet, the new one runs. Refused files go to
  `import/rejected/` with a `.why.txt`.
- **Switch saves, with the WebUI:** *Saves* > *Load* on a save's card > *Now* or *Once nobody has been
  connected for 5 minutes*. The time before you ask counts, so with nobody on for that long (or not at all since the save was
  loaded) there is no choice to make and it goes right ahead. *Now* asks again before it disconnects anybody. A line at the top of the page shows each step until the save is loaded. While it still waits,
  *Load now* and *Cancel* are there too.
- **The same by hand:** with Compose or `docker run`, set `SAVE` to a save's id and start: it is applied once, so
  you do not have to clear it again (the WebUI shows a note while it is set). Or in the container's console: `dsp-backup world load <id>` (add
  `--now` to switch at once). If the new save does not load, the server switches back by itself and shows why on
  the WebUI. The save that failed keeps its files and its `previous/` folder (its autosaves from its last good
  run) as they were; what the failed load left behind goes to `previous/failed-<time>/`.
- **Needs attention:** when no save can be loaded (the one switched back to fails too), the server waits, with
  the WebUI showing why, instead of restarting over and over; a container restart or reboot keeps waiting. Load
  another save or roll this one back (both start the server at once), or press *Try again*.
- **Delete a save:** WebUI (*Delete*, then type the id), or `dsp-backup world delete <id> --confirm <id>`: it moves
  to `saves/trash/`. Its backups are kept. By hand: stop the server, then delete `saves/worlds/<id>/`. Never change
  `data/` by hand.
- **New save:** WebUI > *Saves* > *New save*: a new game, made with the current `nebulaGameDescSettings.cfg` when
  you load it. Leave the name empty and the server picks a galaxy name for it.
- **Save names** are written like container names: lower case, words joined by hyphens, no spaces. The first start
  of a new install names your save with a random galaxy name, like `cygnus-drift` or `pale-orion-reach`; that
  name is the save's folder, its file names and what the WebUI and the log show. Each new galaxy gets a random
  seed (Nebula picks one unless `galaxySeed` is set in `nebulaGameDescSettings.cfg`).
- Mods (*Settings > Game > Extra mods*) are the same for every save.
- The server backs up the running save by itself: see [Backups](#backups).

Give the server time to save when it stops: see [Stopping and Unraid's time-outs](#stopping-and-unraids-time-outs).

## Stopping and Unraid's time-outs

The server saves the game when it stops, as `_lastexit_`. That exit save took 5-6 s with saves of 660-860 MB, 8-12
s with a 2 GB save and 52 s with a 12.5 GB save; closing the game and Steam afterwards takes up to 45 s more. The
server waits for the exit save up to *Stop wait* (WebUI, *Settings > Advanced*, 90 s by default; read at the stop).
If the game is writing an autosave at that moment, the server lets it finish first (some seconds, about a minute with a very
big save): two saves at the same time could both come out broken.
The container asks Docker for 150 s (`--stop-timeout=150` in the template), but on Unraid that only applies to a
plain `docker stop` on the command line:

- The Docker tab's *Stop* button stops the container with the global *Settings > Docker > Docker stop timeout*
  (default 10 s) instead.
- Stopping the Docker service, stopping the array, and a shutdown or reboot of Unraid run `docker stop` with that
  same time-out.
- A shutdown or reboot also has *Settings > Disk Settings > Shutdown time-out* (default 90 s) for everything,
  VMs included. When it runs out, Unraid ends whatever still runs.

**Strongly recommended** (both are optional, global settings):

- *Settings > Docker > Docker stop timeout*: `150`. It can be changed without stopping Docker. `60` is enough
  for saves up to about 1 GB (an exit save of 5-6 s, plus up to 45 s to close). Containers that stop sooner
  are not held up: the time-out is only the longest Docker waits.
- *Settings > Disk Settings > Shutdown time-out*: longer than the Docker stop timeout, plus the VM shutdown
  time-out (*Settings > VM Manager*) if you run VMs. With VMs, `240` is a good value.

The WebUI helps with this on Unraid: once saving takes about 8 s or more (or the save is over 1.2 GB and was not timed
yet), the Server tab says so. The container cannot see Unraid's setting, so press *I have set it* when it is set, and
the note stays away.

### Save and stop

*Save and stop* on the WebUI's Server tab saves the game, closes it and Steam, and leaves the container running with the
WebUI up. It always gets the full *Stop wait*, whatever Docker's stop timeout is. The page shows each step, then
*Saved and stopped* with the save's name and time. From there:

- Stop the container, shut the server down, or leave it as it is. Stopping the container takes a second then.
- *Start server* starts the server again. Restarting the container does too.
- Loading another save (*Saves*) or rolling back to a backup works as well: it starts the server with that save, or
  waits until you start it. Settings can be changed. A switch or an update that was waiting happens at the next start.

If the save did not work, the page says so, and which save the next start loads.

### When a stop is cut off

**When a time-out is too short,** the game is ended before its exit save is done, and the play since its last
autosave is lost. While the server runs, the game autosaves every 8 minutes (its default); an idle server does
not autosave, so it has nothing newer to lose. The autosaves (`_autosave_0` to `_autosave_3`, or
`_autosave_errored` after the game has shown an error) and the backups are separate files that the exit save does
not touch.

The next start tells you: a banner in the WebUI (and one line in the log) names the save that was loaded instead, says
from when it is and how much play is lost at most, and what to set. It goes away with *Dismiss*, or after a stop that
saved the game.

The exit save itself cannot take your game with it:

- Before the server asks the game to save, it renames the last exit save to `_lastexit_prev` (with Nebula's
  `.server` file for the players, and any mod's file). That is instant and needs no room.
- A cut-short exit save leaves `_lastexit_` incomplete. At the next start the server checks each save's header,
  skips the incomplete one with a line in the log (`Saves: skipped _lastexit_.dsv, incomplete ... Loading
  _autosave_0 instead`), and loads the newest complete save: the newest autosave, or `_lastexit_prev` when the
  server had not autosaved since (idle). The incomplete file is left where it is, so you can look at it; the next
  exit save writes over it.
- When `SAVE` is the id of a save whose file is incomplete, the server does not switch to it and starts the save that
  ran before. When it names an incomplete file in the Save folder, the server does not start, and the log says so; it
  never loads another one in its place. Clear `SAVE`: the newest complete save then loads, and you can restore a
  backup (see [Restore](#restore)).
- When no save in the folder is complete, the server does not start either: it never starts a new game over them.

## Backups

The server backs up the save it loaded when it starts, then the game's newest autosave every hour while it
runs, and the newest save before every update and before you roll the running save back. The newest 12 of each save
are kept, plus the newest one made before an update. *Backup settings* on the WebUI's *Backups* tab changes all of this (the
`BACKUP_*` variables only give the first values, see [Settings](#settings)); *Back up save now* on the
*Server* or *Backups* tab makes one at once.

- **Where:** the *Backups* path (`/mnt/user/appdata/dsp-nebula/backups` by default; with Compose
  `./dsp-nebula/backups`). Backups on the same disk protect against mistakes, a broken save or a bad update,
  not against a failed disk. For that, point *Backups* at a share on another disk.
- **Keep them off your SSD pool (recommended on Unraid).** Your saves belong on the fast pool with *Appdata*;
  their backups do not. A late-game save of 10 GB gives backups of very roughly 5 GB each, so 12 of them (plus up to 4
  extra) can take 60-80 GB. Set *Backups* to a share on the array, such as `/mnt/user/backups/dsp-nebula`. A share
  that writes to the pool first and lets the mover take the files to the array (*Primary storage*: your pool,
  *Secondary storage*: Array) also keeps the array disks from spinning up for every backup. Backups made before the
  change stay in the old folder: see *Moving old backups* below. The *Backups* tab shows where they are and how
  much space they take, and warns when they take a lot (50 GB, or a fifth of the disk) of the storage your saves are on. It
  cannot see whether another Unraid share is on the array or on a pool.
- **Moving old backups.** When *Backups* was at its default (the `backups` folder in *Appdata*): set the new path, press
  *Apply*, then open the *Backups* tab and press *Move them here*. Each backup is copied, read back and compared before
  the old one is deleted, at the lowest priority and at most 100 MB/s, and your saves are not touched. The server can keep
  running; a backup that is due waits for the one being moved. Restores, checks and *Back up save now* wait until the
  move ends. You can stop it (*Stop*, or a restart of the container) and go on later; no backup is lost. It
  leaves room for all the backups the running save still makes (as many as *Backups to keep* says, and the extra ones)
  and stops when there is no more, with the rest still in the old folder. New backups never delete those of other saves,
  so without that room they would stop once the disk is full. To move more, lower *Backups to keep* or free some space.
  *Backups to keep* counts the moved ones too, so the next backup deletes those over the limit; the page says how many
  before you start. A backup that cannot be moved, such as one whose name is taken by another backup in the new folder,
  stays, and the page says why. In the console: `dsp-backup world move-backups`.

  When the old *Backups* path was another folder, the container cannot see it anymore. Then stop the container and move
  what is in the old folder (the folders named after your saves, and any backup files next to them) into the new one
  yourself, whole folders and with their times (`cp -a`), as the server keeps the newest. Copy first, and delete the old
  folder once the WebUI shows the backups.
- **What:** one file per backup, such as `2026-12-19_05-30-12_hourly__autosave_0.tar.zst`: the time, why it was
  made (`start`, `hourly`, `activity`, `update`, `restore`, `manual`) and the save's name. It holds the save, Nebula's `.server` file
  for the players, and any file a mod keeps next to the save.
- **The game does not wait for it.** A backup only starts after the game has finished an autosave, reads files the
  game no longer writes, and runs at the lowest priority, with its disk reads limited and paused while the game
  saves. An idle server does not autosave, so it makes no new backups either. After the game has shown an error it
  names its autosaves `_autosave_errored`; those are backed up too.
- **Extra backup after big changes.** On by default (*Backups > Backup settings*). After an autosave the server makes one more
  backup when the game has run for 15 minutes since the last one and the save grew or shrank by 1 % or more (at least 1 MB,
  roughly 1,200 to 2,300 buildings or belt pieces). It is named `activity` and shown as *after big changes*. The newest 3 are
  kept on top of *Backups to keep*, so they never push out the timed ones. None while timed backups are off (`0`).
- **Compression threads.** *Auto* uses a quarter of the CPU threads the container may use, 1 to 8, at the lowest priority. With
  a CPU limit (`--cpus`, `cpus:` in Compose) it uses 1, because the game and the backup share the limit: pin the container to CPUs
  instead if you can. A fixed number works too; at most 16 run at compression `3` and 4 at `4`, which need a lot of memory.
- **What it costs the game.** With CPU to spare the game kept its full speed in our test with one compression thread. A server that is busy all the time ran
  6-11 % slower for about 12 seconds per backup of a 2 GB save ([measurements](docs/measurements.md#backups)).
- **Size:** how much smaller a backup is depends far more on the save than on the setting. Big late-game saves shrink least.

  | `BACKUP_COMPRESSION` | Smaller than the save | CPU time per GB of save |
  |---|---|---|
  | `0` off | not at all (a plain folder you can copy out) | none |
  | `1` fast | 35-75 % | about 2 s |
  | `2` balanced (default) | 40-80 % | about 5 s |
  | `3` strong | files 2-4 % smaller than at `2` | about 15 s |
  | `4` max | 45-82 % (files 9-16 % smaller than at `2`) | 3-8 minutes |

  Keep `2` unless the saves are small or the server has cores to spare: at `4` one backup of a large save can take longer than
  the hour between backups. An 860 MB save became about 530 MB at `2`, so 12 backups of it take about 6.5 GB.

  The log says at every start how many backups there are, and warns (also on the WebUI) when the kept ones
  would not fit on the disk. A backup is skipped rather than fill the disk the game saves to. Before that, the oldest extra
  backups after big changes go, when that makes enough room.
- **How many fit:** under *Backups to keep* the page shows what the shown save's backups take now and about what the
  number you type would take, at the size of the newest ones (and their growth, once four timed backups of different
  sizes exist), with the 3 extra ones and the one before an update counted, and the free space on that disk. The server
  never fills that disk: it keeps a tenth of it free (1 to 10 GB), and on the disk the game saves to at least 5 GB or
  twice the save, and skips a backup that would leave less. The line names that room, and turns amber when the backups
  would leave too little. A save that is not running gets no new backups, so it only shows what its backups take now.
- To open one outside the server: `tar --zstd -xf NAME.tar.zst` on Linux or macOS, 7-Zip or PeaZip on Windows.

### Restore

With the WebUI: *Backups*, pick the save, then on a backup (newest first, in your PC's own time; *12 h* / *24 h* picks
the clock):

- *Make a new save from it*: the backup becomes a separate save next to the current one, under the name you type or
  `<id>-restored-<time>`; nothing running changes. Good for looking at an old state, or for taking back one mistake
  without losing newer play. Load it from *Saves* when you like.
- *Roll back to this backup*: puts that save back to that moment. What came after is replaced. For the running save the newest
  progress is backed up first (not when backups are off or the disk is too full for one), and the server restarts for it, when nobody is connected or now,
  as you choose (*Now* asks again when players would be disconnected). For another save what it had goes to its
  `previous/` folder, which keeps only the last one: a second roll back, or a switch away from that save later, replaces it. To
  try several backups, use *Make a new save from it*. The backup you go back to is not deleted for the new one, so there can be one more than *Backups to keep* until the next backup.
- *Check backup* finds out if a backup is still good: it reads all of it, compares it with what was written when it was made, and
  changes nothing. *Good* means everything in it is exactly as it was then; *damaged* means it cannot be used. The disk your
  backups are on may then be failing: look at it, and check the other backups too. Both restores above do the same check before they
  change a save. A roll back of the running save does it only once the server has stopped, so press *Check backup* before that one.
- A backup, a check or a move of old backups that runs can be stopped (*Stop*).
- Restores and imports run at the lowest priority while the game runs, at most 100 MB/s, and pause while the game
  saves.

By hand, with `RESTORE` (Compose or `docker run`; the Unraid template does not have it, use the WebUI there):

1. Find the backup's name: the log names the newest at every start (`Backups: 12 kept in /backups, newest ...`).
   All of them: open the container's console and run `dsp-backup list`.
2. Set `RESTORE` to that name and start (or restart) the container.
3. The server first backs up the current save, then puts the backup in the Save folder as a new save named
   `restored-<date>_<time>`, and loads it. Nothing is overwritten.
4. Clear `RESTORE` again. While it stays set, later starts do not restore again, but setting it to another
   name does. `RESTORE` takes only backups of the running save (those from 1.0 only while `main` runs).

Backups are kept per save, in `backups/<id>/`; those from 1.0 stay where they are and count as `main`'s
(only those made before the move to 1.1; see *Going back to 1.0.0* above).
Another save's backup, or a backup as a save of its own: `dsp-backup world restore <id>/<name> --new` in the
console (or the WebUI's Backups tab). By hand: `dsp-backup extract NAME /data/restore-here` unpacks a backup.

## Memory (RAM)

Plan for what the server uses after loading, plus about 4 GB of room: that much memory free on the host (the
*Plan for* column below). Late-game saves of several GB need far more than small ones.

What the whole container used on test servers (Steam, Wine and the game together), with nobody on the
server and no game mods besides Nebula. "GB" here is the unit of a Docker memory limit (`8g` = 8 GiB). The last
column is the game's speed on a 16-thread desktop CPU (Ryzen 9 5950X or 5900XT) in ticks per second: 60 is full
speed, 30 means the game runs at half speed.

| Save | Save file | After loading | Highest seen | Plan for | Ticks per second |
|---|---|---|---|---|---|
| New game | - | 7.2 GB | 7.6 GB | 12 GB | 60 |
| Mid game, several planets | 310 MB | 8.1 GB | 8.5 GB | 12 GB | 60 |
| Mid game, Dark Fog battles | 660 MB | 9.6 GB | 9.9 GB | 14 GB | 57-60 |
| Large factory | 860 MB | 13.7 GB | 14.0 GB | 18 GB | 60 |
| Late game, Dark Fog | 2.1 GB | 13.4 GB | 13.6 GB | 18 GB | about 40 |
| Late game, large Dyson sphere | 8.7-9.8 GB | 34-38 GB | 35-39 GB | 40-45 GB | 14-26 |
| Very late game | 12.5 GB | 45.6 GB | 47.4 GB | 50-60 GB | about 7 |

- About 2.8 GB of this is the Steam client, whatever the save. A large part of that is its windows, which
  nobody sees. *Settings > Advanced > Close Steam's windows while the server runs* closes them once the save has loaded.
  It is new and off at first, and the table was measured with the windows open.
- The size of the save file is only a rough guide. Look at your own server once it has loaded your save.
- Large saves still grow for several minutes after loading, and memory grows slowly while the server runs. One test server with
  an 8 GB limit and an idle new game was ended after about 2 days.
- Game speed depends on the CPU and the factory, not on memory.
- Your Docker tab may show more than this table: file cache that the system can free.

More numbers: [measurements](docs/measurements.md#memory).

**The template sets no memory limit, and that is the safest choice for the game.** When a container reaches
its limit, the system ends the game at once, without saving: everything since the last save is lost. Without
a limit, make sure the host has that much memory free. If the whole machine runs out, Linux ends the largest
process, which may be a VM or another container.

If you want a limit anyway, take what your server uses after loading and add at least 4 GB: the *Plan for*
column above. Check again as your factory grows.

## CPU cores and pinning

*Settings > Game > CPU cores* sets which cores the server runs on. A change applies at the next restart.

- **Auto** (the default) uses every CPU thread the container may use, and follows CPU pinning. The page shows how many
  that is now.
- **Manual** shows a tile for each core, with a box for its CPU thread and one for its hyperthread, as Unraid does for a
  VM. The game, Steam and the regular backups then run on the ticked ones only. Not limited: the web page, what you start
  from it (such as *Back up save now*), and the first setup and game updates at a start.

Too few cores make a big factory slow, so keep at least 4 if you can. More than 6 to 8 helped little in our tests
([measurements](docs/measurements.md#cpu-cores)).

On a server that also runs other things (VMs, other containers), keep the game off their cores:

- **Choose them under *Manual***, or
- **pin the container** to cores that are free (Unraid: *Edit* the container > *CPU Pinning*, or *Settings > CPU
  Pinning*; Compose: `cpuset: "8-15"`; `docker run --cpuset-cpus=8-15`). *Auto* then uses those cores, and *Manual*
  shows only those.

If you use *CPU Isolation* in Unraid (*Settings > CPU Pinning*): do not pin this container to isolated cores. Linux does not
spread a program over them, so the whole game would run on one. *Manual* does not offer them.

As a variable it is `WORKERS`, for example `cpus:0-3,16-19`. The numbers differ from CPU to CPU: run `lscpu -e` on the host;
two CPU numbers with the same number under *CORE* belong together. The older values (`game`, or a number of worker threads)
still work; they limit no cores.

## Updating

The server keeps the game, Nebula and the mods up to date by itself. You do not need to do anything when the
game or Nebula is updated.

- **When:** at every start, and every 6 hours while it runs (*Settings > Updates*). A running server applies an
  update by saving and restarting once nobody has been connected for 5 minutes. It never removes a player:
  players whose game or Nebula has already updated cannot join the old server anyway, so it empties by itself.
- **How:** each Nebula release is made for exactly one game version. The server takes the newest Nebula and
  moves the game only to the version that Nebula is made for: Steam downloads it (signed in with the saved
  sign-in, online for a few minutes), and it replaces the old game when it is that version. Steam only offers its
  newest version: when that is a newer hotfix than the one Nebula names, the server tries it (players' games have
  it already) and goes back by itself if Nebula does not load. A Nebula update alone takes about a minute; a game
  update a few minutes more. The save is backed up first. A game update that cannot happen (no room, Steam needs a
  new sign-in) is tried again after 24 hours, or at once when you restart the container.
- **When Nebula is not ready yet:** after a game update, Nebula often needs a few days. Until then the server stays
  on the game version it has. On a new install that already gets the newer game from Steam, the server tries
  the newest Nebula; if Nebula does not load, the server waits and says so (on the setup page too):
  `The game was updated to ..., and Nebula does not support it yet (...). The server starts by itself once a
  Nebula release for ... is out.`
- **When an update does not load:** the previous game and mods come back by themselves (`game/.previous`,
  `mods/.previous`), the log says `Nebula ... did not load with game ...; went back to ...`, and that pair is not
  tried again (when the game just stopped or hung while loading, without Nebula's own error, it is tried again
  after 24 hours: that can be a one-off. When it hangs again, the next tries come after 3 days and then every 7 days; the log
  says when). The next Nebula release is tried by itself. The same goes for a mod you added or
  its new version: the server starts with the mods from before, and the log says which change is held back.
- **Pinning:** *Settings > Updates > Nebula version*: *Pinned* and a version to stay on it; the game then stays on
  the version that Nebula is made for. *Automatic updates* off turns all of this off (the server then never looks).
- **The image itself** (the server's own scripts): on Unraid use the Docker tab and *apply update*. That stops the
  server, so set the [stop time-out](#stopping-and-unraids-time-outs) first, or press *Save and stop* in the WebUI before it. With Compose:
  `docker compose pull && docker compose up -d` (with `docker-compose.headless.yml`: see
  [Without the WebUI](#without-the-webui); on Windows: see [Windows](#windows-docker-desktop)). With `docker run`: `docker pull` the image, `docker stop dsp-nebula` (it saves;
  `docker rm -f` would not), `docker rm dsp-nebula`, then the same `docker run` command again.

The log says at every start which versions run:

```
Versions: game 0.10.35.29659, Nebula 0.9.27 (made for game 0.10.35.29659: a matching pair; this image was tested with the same pair)
```

### Important updates

The container never updates itself, so from release 1.2.0 on it tells you when it should be updated. Twice a day
it reads one small file, [notices.json](notices.json), from this project's page on GitHub.

- **An update you need** (a critical fix): a banner on every tab and on the setup page says what it fixes and how to
  update, and the log has a `WARNING: Update needed` line at every start. *Hide for 7 days* hides the banner in that
  browser; the next notice shows again.
- **Any other newer release:** one quiet line on the *Server* tab and in *Settings > About*, and one in the log.
- With `WEBUI=off` only the log says so (and the setup page, while a sign-in needs it).
- **What GitHub sees:** a request for that file, with your server's IP address, as with any download. Nothing about
  you, your server or its version is sent.
- **What it can do:** show words, nothing else. It never updates, restarts or changes anything.
- **Turn it off:** *Settings > Updates > Show important notices here*, or start with `UPDATE_NOTICES=off` (a
  first value, as with the other settings; with `ENV_WINS=on` it counts at every start). Then
  nothing is asked and nothing is shown. It is separate from *Automatic updates*, which is about the game, Nebula
  and the mods.

Test images (`dev`) and images you build yourself never ask.

## Troubleshooting

| What you see | What to do |
|---|---|
| `Setup: open ... and sign in to Steam` | Open the WebUI and sign in. This is the first start, or the saved sign-in has run out (after some months, or after a password change). |
| The first start takes a long time before the Steam window appears, and the log has a line starting with `Storage:` | The appdata folder is on `/mnt/user` and goes through Unraid's share layer: about 23 min instead of about 1 min on our servers. It works; to make it faster, see [Storage on Unraid](#storage-on-unraid). |
| The container stops at once with `Storage: ... is in the server's memory (RAM)` | The *Appdata* or *Backups* path names a pool this server does not have. Fix the pool's name, or use `/mnt/user/appdata/dsp-nebula`; see [Storage on Unraid](#storage-on-unraid). |
| Signed in with the wrong Steam account, `Steam is not downloading the game`, or `Steam did not let the game start` | The account has to own the game. If it does not, press *Use another Steam account* on the setup page or under *Settings > Steam account*. If it does and the download does not begin, check the internet connection and start the container again. |
| `Could not download the mods from Thunderstore` | Check the internet connection and start again. |
| `WARNING: game ... does not match Nebula ...` | Nebula is made for another game version. With automatic updates this clears up by itself; see [Updating](#updating). |
| `Waiting for Nebula` / `Nebula does not support it yet` | The game was updated and no Nebula release supports it yet. Nothing to do: the server starts by itself once one is out. |
| `Steam needs a new sign-in before the game can be updated` | Restart the container and open the WebUI to sign in. Until then the server runs the game it has. |
| `Nebula ... did not load with game ...; went back to ...` | An update did not load. The previous game and mods are back; the next Nebula release is tried by itself. |
| `The server did not load with the changed mods ...; went back to the mods from before` | A mod you added, or a new version of one, ended the game while it loaded. The server runs with the mods from before. Take that mod out again, or set another version of it (*Settings > Game > Extra mods*). |
| `Backups: 12 backups ... need about ...` | The kept backups would not fit on the disk. Lower *Backups to keep* (WebUI, *Backups*), or point *Backups* at a bigger disk. |
| `Settings: BACKUP_KEEP=24 in the template is ignored` (or another variable) | The WebUI's value wins. Change it there, or press *Use template value* next to it. See [Environment variables](#environment-variables-compose--docker-run). |
| The WebUI says *Read-only* | Opened by a name that is not a home-network name, or a PIN is set and this browser has not entered it. See [WebUI](#webui). |
| The WebUI shows *No save could be loaded* | The save did not load and there was none to go back to. When the message says *the game refused it*, the save may be damaged: restore a backup of it. Otherwise *Try again*, or load another save on *Saves*. |
| An upload on the *Saves* tab stops with *the connection broke off* | The container log says why (often: not enough free disk space, or a file that is not a save). Large saves can also be copied into `saves/import/` over the network share. |
| `Backups: skipped a backup ...`, or the WebUI says *No backup could be made since ...* | The disk is nearly full. Free some space (the game's own saves need it), lower *Backups to keep* (the ones over it go at the next backup), or point *Backups* at a bigger disk. |
| The WebUI says *A backup does not end* | It has been running for more than two hours, and no other one is made meanwhile. Mostly the disk or the network share with the Backups folder does not answer. Once it does, restart the container. |
| `No game in /game` or `No mods in /mods`, with `read-only` | The folder must be writable for the first start. |
| The container stops while a save loads | Not enough memory. Raise or remove the memory limit, or free memory on the host; a late-game save of several GB can need 40-60 GB. See [Memory](#memory-ram). |
| The container stopped by itself, exit code 137, and `docker inspect` shows `"OOMKilled": true` | It ran out of memory. Raise or remove the limit, or free memory on the host; see [Memory](#memory-ram). Exit code 137 right after you stopped it means the stop time-out was too short: see [Stopping](#stopping-and-unraids-time-outs). |
| Players cannot connect | Check that TCP port 8469 is forwarded, and that Nebula and game versions match. |
| Progress is missing after a restart, or the WebUI says *The last stop was cut off* | The container was ended before the game had finished saving. On Unraid set *Settings > Docker > Docker stop timeout* to `150`, elsewhere use `docker stop -t 150` or `stop_grace_period: 150s`, or press *Save and stop* in the WebUI first; see [Stopping](#stopping-and-unraids-time-outs). |
| The WebUI says *No answer* | The page gets no answer from the container, and shows how things were before. A restart or an update of the container does this for a moment. If it stays, look whether the container runs. |
| The container runs, but the WebUI says *Stopped* | Somebody pressed *Save and stop*. Press *Start server*, or restart the container. |
| The log says `Saves: ERROR: SAVE names ...` or `no save in the Save folder is complete` and the server does not start | That save was cut short by a stop. If `SAVE` is set, clear it: the newest complete save then loads. If none is complete, restore a backup with `RESTORE`: see [Restore](#restore). |

When a setup step fails, the message is in the log and on the setup page. The container waits 5 minutes
before it stops (with Compose it then tries again).

Logs are in `data/logs/` (`server.log` is what the Server tab shows), and the game's own log is
`data/game/BepInEx/LogOutput.log`. To share them all at once: WebUI > Server > *Download logs*, and attach the file.
Do not post `LogOutput.log` itself: Nebula writes the join password into it, only encoded, when somebody joins.

The WebUI is not encrypted. Use it on your home network only, set a [PIN](#pin) if others share that network,
and prefer the QR code for the Steam sign-in.

## Support

Ask in the [support thread on the Unraid forum](https://forums.unraid.net/topic/201684-support-dsp-nebula-server-dyson-sphere-program-dedicated-multiplayer-server/), or open an issue at
https://github.com/matthewariel/dsp-nebula-server/issues. *Feedback* at the top of the WebUI has the links. Add the logs: WebUI > Server >
*Download logs*, and attach the file (passwords, the PIN and public IP addresses are removed from it; player names,
home network addresses and the names of your saves stay in). Without the WebUI: the image tag, the `Versions:` line from the log, and the last lines of the log.
Please do not ask the Nebula team about this container.

## Releases

The version is about the image itself: the game, Nebula and the mods update at run time. What a release changes, and whether
you have to do anything, is in its notes.

`latest` (the default, also in the Unraid template) follows the newest release. To stay on one version, set the image tag to
it, such as `1.2.1`. `1.2` and `1` follow the newest release whose number starts that way. A tag older than what you run is a
step back: read *Going back to 1.0.0* under [Saves](#saves) first.

The notes of each release on [GitHub](https://github.com/matthewariel/dsp-nebula-server/releases) start with the
Dyson Sphere Program and Nebula versions it was tested with (the container keeps both up to date by itself), then
the Wine version in the image and the changes.

`dev` is built from every change on the dev branch before it is released: for people who want to try what comes
next and report problems, not for a live server. `dev-<commit>` names one of those builds.

The older tags `0.9.27-r1` and `0.9.27-r2` (Nebula version and revision) stay valid but get no new releases.
How changes become releases: [CONTRIBUTING.md](CONTRIBUTING.md).

## Building it yourself

`scripts/build.sh` builds the image (tag `dsp-nebula-server:local`). The tests run offline; [CONTRIBUTING.md](CONTRIBUTING.md#checks)
lists them. `scripts/inspect-image.sh IMAGE` checks
a built image without starting it. Releases are built by the workflow in `.github/workflows/` from a version tag
like `v1.0.0` on main; the Wine version of each release is in its notes, its workflow summary and in
`/usr/share/doc/dsp-nebula-server/packages.txt` inside the image.
How the scripts work, and how to build an image on top of this one: [docs/how-it-works.md](docs/how-it-works.md).

## Credits

- [NebulaModTeam](https://github.com/NebulaModTeam/nebula) for the Nebula Multiplayer Mod and its
  headless server mode.
- [Plutainer](https://github.com/Ayymoss/Plutainer) by Ayymoss, a game server image that also runs
  Dyson Sphere Program with Nebula, for showing that it can be done in a container. No code from it is used here.
- [BepInEx](https://github.com/BepInEx/BepInEx), [Wine](https://www.winehq.org/), [noVNC](https://novnc.com/)
  and the mod authors on [Thunderstore](https://thunderstore.io/c/dyson-sphere-program/).
- The app icon (`assets/icon.png`, and the color versions in `assets/icons/`) was made by Matthew with Nano
  Banana; see `assets/ICON.md`.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). What the image contains and what it downloads at the first start, with their
licenses: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). The game and the Steam client are never in the
image; your own Steam account downloads them.

Dyson Sphere Program is a trademark of its owners.
