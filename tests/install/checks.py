"""What has to work after the server was installed, on Unraid and with plain Docker. run.py runs these.

A check gets `rig`: rig.box(...) gives a pretend Unraid, rig.image is the image to test, rig.another the same one as a newer build,
rig.old(VERSION) an older release. In all of them Steam is a stand-in (steam/), so each check ends at Steam's sign-in window:
nobody can sign in there, so no game is ever downloaded or started.
"""
import hashlib
import json
import pathlib
import re
import struct

import compose
from page import Page, expect, wait_for

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
FORM = REPO / "templates/dyson-sphere-program-nebula.xml"
LATEST, NAME = "ghcr.io/matthewariel/dsp-nebula-server:latest", "dsp-nebula"
HOME = "/home/owner"
ALL = {}


def check(promise, unraid=""):
    """`promise` is what an owner gets from it. `unraid`: "all" when the version of Unraid makes a difference, "one" when not."""
    def add(function):
        ALL[function.__name__.replace("_", "-")] = (function, promise, unraid)
        return function
    return add


# What most checks look at

def image_of(box, name=NAME):
    return box.docker("inspect", "-f", "{{.Image}}", name).strip()


def no_game(box, folder, name=NAME):
    """Nobody has signed in, so there must be no game, neither on the disk nor running."""
    expect("DSPGAME" not in box.docker("exec", name, "ps", "axo", "args"), "the game runs, although nobody has signed in")
    expect(not box.sh(f"find {folder}/game -name DSPGAME.exe").strip(), "the game is there, although nobody has signed in")


def belongs_to(box, folder, user, group):
    others = box.sh(f"find {folder} ! -type l \\( ! -user {user} -o ! -group {group} \\) -exec stat -c '%u:%g %n' {{}} + | head -5").strip()
    expect(not others, f"these do not belong to {user}:{group}:\n{others}")
    expect(box.sh(f"find {folder} -type f | wc -l").strip() != "0", f"{folder} is empty")


def has_time_to_stop(box, name=NAME):
    seen = box.docker("inspect", "-f", "{{.HostConfig.Init}} {{.Config.StopTimeout}}", name).strip()
    expect(seen == "true 150", f"the container has init and stop time {seen!r}, not 'true 150': the save at a stop could be cut short")


def shows_steam(box, page):
    """The sign-in page is up, and the view in it really leads to the screen with Steam's window."""
    state = page.sign_in()
    expect(page.window(), "the page asks for the sign-in, and the view of the Steam window does not open")
    return state


# Made-up saves: every field of the header that the game writes (GameSave.SaveCurrentGame, GameDesc), then filler.

def save_bytes(tick):
    def text(words):
        return bytes([len(words)]) + words.encode()
    account = struct.pack("<iiQ", 0, 1, 0) + text("someone")
    head = b"\0\0" + struct.pack("<4i", 0, 10, 35, 29659) + struct.pack("<qqi", tick, 638700000000000000, 0)  # flags, game, time, no picture
    head += account + struct.pack("<Qii", 1000, 4, 0) + account + text(f"Galaxy {tick}")
    head += struct.pack("<iq4i", 7, 638600000000000000, 0, 10, 35, 29659) + struct.pack("<iiii", 0, 12345, 64, 1)  # seed, 64 stars
    head += struct.pack("<fi2i", 1.5, 2, 1, 2) + b"\1\0\0"
    return (b"VFSAVE" + struct.pack("<qi", 20000, 7) + head + b"factory" * 3000)[:20000]


def put_save(box, folder, name, tick, user, group):
    """A save as the game leaves it: the game's file and Nebula's, a few minutes old."""
    for end, data in ((".dsv", save_bytes(tick)), (".server", b"players %d" % tick)):
        file = f"{folder}/{name}{end}"
        box.sh(f"mkdir -p '{folder}' && cat > '{file}' && touch -d '-300 seconds' '{file}'", stdin=data)
    box.sh(f"chown -R {user}:{group} '{folder}'")


def saves_kept(box, folder, ticks, when):
    """Every save is somewhere below the folder, byte for byte, with the file of its players beside it. An import leaves the
    first file in saves/import/done, and that one does not count."""
    found = box.sh(f"find {folder} -name '*.dsv' ! -path '*/saves/import/*' -exec sha256sum {{}} +")
    for tick in ticks:
        line = next((line for line in found.splitlines() if line.startswith(hashlib.sha256(save_bytes(tick)).hexdigest())), None)
        expect(line, f"{when} a save is gone or changed. There are:\n{found}")
        beside = line.split(None, 1)[1].removesuffix(".dsv") + ".server"
        expect(box.sh(f"cat '{beside}'", check=False) == f"players {tick}", f"{when} the players' file of a save is not beside it any more")


@check("A new install from the form: Unraid runs the approved command, WebUI in the menu leads to the Steam sign-in page, the files belong to Unraid's own user, "
       "and Stop, Start and Edit keep it that way", unraid="all")
def unraid_install(rig):
    with rig.box({LATEST: rig.image}) as box:
        command = "\n".join(box.apply(FORM)) + "\n"
        approved = HERE / "approved/unraid.txt"
        if rig.approve:
            approved.write_text(command)
        expect(command == approved.read_text(), f"Unraid {box.version} runs another command than approved/unraid.txt has. If that is meant: run.py --approve. It runs:\n{command}")
        has_time_to_stop(box)
        address = box.web_address(NAME)
        expect(address == f"http://{box.ip}:8479/", f"WebUI in the menu leads to {address!r}, and the page is at http://{box.ip}:8479/")
        page = Page(box.ip, 8479)
        shows_steam(box, page)
        appdata = "/mnt/user/appdata/dsp-nebula"
        belongs_to(box, appdata, 99, 100)
        no_game(box, appdata)
        healthy = box.docker("exec", NAME, "/usr/local/bin/entrypoint.sh", "health").strip()
        expect(healthy == "first-run setup: waiting-for-sign-in", f"the health check says {healthy!r}")
        expect("ERROR" not in box.log(NAME), "the log has an error")

        code = box.stop(NAME)
        expect(code == 0, f"Unraid's Stop ended the container with {code}. 137 means that it was killed after 10 seconds")
        box.start(NAME)
        shows_steam(box, page)
        # Another port and another place for the backups, typed into the form later.
        box.edit(NAME, {"WebUI port": "9000", "Backups": "/mnt/user/backups/dsp-nebula"})
        shows_steam(box, Page(box.ip, 9000))
        expect(box.web_address(NAME) == f"http://{box.ip}:9000/", "WebUI in the menu does not follow the port on the form")
        expect(box.sh("stat -c %u:%g /mnt/user/backups/dsp-nebula").strip() == "99:100", "the new folder for the backups does not belong to Unraid's own user")
        expect(box.log(NAME).count("Creating Wine prefix") == 0, "after Edit everything is installed once more")


def update_from(rig, version):
    """Installs an older release with its own form, gives it saves, a backup and settings, then does Unraid's update."""
    new_style = version != "1.0.0"  # 1.0.0 had no WebUI: its settings were fields of the form, and it knew one save
    appdata = "/mnt/user/appdata/dsp-nebula" if new_style else "/mnt/user/appdata/dyson-sphere-program-nebula"
    name = NAME if new_style else "Dyson-Sphere-Program-Nebula"
    with rig.box({LATEST: rig.old(version)}) as box:
        box.apply(HERE / f"forms/{version}.xml", {} if new_style else {"Backups to keep": "30", "Stop wait": "100", "Steam offline mode": "0"})
        page = Page(box.ip, 8479)
        page.sign_in()
        ticks = [1000]
        put_save(box, f"{appdata}/data/docs/Dyson Sphere Program/Save", "_autosave_0", 1000, 99, 100)
        box.docker("exec", "-u", "99:100", name, "dsp-backup", "now", "hourly")
        if new_style:
            put_save(box, f"{appdata}/saves/import", "Old friends", 2000, 99, 100)
            box.docker("exec", "-u", "99:100", name, "dsp-backup", "world", "import", "Old friends", "--id", "old-friends", "--name", "Old friends")
            ticks.append(2000)
            page.post("/api/settings", {"set": {"backup_keep": 30, "stop_wait": 100, "steam_offline": False}})
            page.post("/api/multiplayer", {"set": {"join_password": "galaxy brain"}})
            page.post("/api/pin", {"new": "246810"})
        saves_kept(box, appdata, ticks, "before the update, in the test itself,")
        sums = box.sh(f"find {appdata}/backups -type f -name '*hourly*' -exec sha256sum {{}} +")
        expect(sums, "the test itself made no backup")
        # Made by nobody else, so a prefix that was made again would not have it.
        box.sh(f"touch {appdata}/steam/prefix/kept-by-the-test && chown 99:100 {appdata}/steam/prefix/kept-by-the-test")
        before = image_of(box, name)

        box.offer({LATEST: rig.image})
        box.update(name)
        expect(image_of(box, name) != before, "the container still has the old image after the update")
        has_time_to_stop(box, name)
        when = f"after the update from {version}"
        state = page.sign_in()
        # With a PIN nobody gets at the Steam window without it.
        expect(page.window() != new_style, f"{when} the view of the Steam window " + ("opens without the PIN" if new_style else "does not open"))
        expect(state.get("webui") == "on", f"{when} the WebUI is not on")
        saves_kept(box, appdata, ticks, when)
        listed = [world for world in page.get("/api/worlds")["worlds"] if world["has_save"]]
        expect(len(listed) == len(ticks), f"{when} the WebUI lists {[world['name'] for world in listed]}")
        expect(any(world["running"] for world in listed), f"{when} another save than the one in use would load next")
        now = box.sh(f"find {appdata}/backups -type f -name '*hourly*' -exec sha256sum {{}} +")
        expect(sorted(line.split()[0] for line in now.splitlines()) == sorted(line.split()[0] for line in sums.splitlines()), f"{when} the backups are others:\n{now}")
        shown = page.get("/api/backups")["backups"]
        expect(len(shown) == 1, f"{when} the WebUI lists {len(shown)} backups, and there is one")
        settings = page.get("/api/settings")
        want = {"backup_keep": 30, "stop_wait": 100, "steam_offline": False}
        got = {key: settings["values"][key] for key in want}
        expect(got == want, f"{when} the settings are {got}, and the owner had set {want}")
        if new_style:
            expect(settings["multiplayer"]["passwords"]["join_password"], f"{when} there is no join password any more")
            expect(state["auth"]["pin_set"], f"{when} the WebUI asks for no PIN any more")
        expect(box.sh(f"ls {appdata}/steam/prefix/kept-by-the-test", check=False).startswith("/mnt"), f"{when} Steam's folder was made again, so the sign-in would be gone")
        belongs_to(box, appdata, 99, 100)
        no_game(box, appdata, name)


@check("A container of 1.0.0 with the form of then gets the update and keeps its save, its backup and what was typed into the form", unraid="one")
def update_from_1_0_0(rig):
    update_from(rig, "1.0.0")


@check("A container of 1.1.0 with the form of then gets the update and keeps its saves, backup, settings, join password and PIN", unraid="one")
def update_from_1_1_0(rig):
    update_from(rig, "1.1.0")


@check("The same for 1.2.0", unraid="one")
def update_from_1_2_0(rig):
    update_from(rig, "1.2.0")


def readme_steps(heading, count):
    lines = compose.commands(compose.section((REPO / "README.md").read_text(), heading))
    expect(len(lines) == count, f"the README has other steps under {heading!r} than this check knows: {lines}")
    return lines


def follow_the_log(box, line, folder, needed):
    """`logs -f` shows the log until Ctrl+C, here for five seconds."""
    line = line.partition("  #")[0]
    said = box.types(f"timeout 5 {line} || [ $? = 124 ] || [ $? = 143 ]", folder, "owner")
    expect(needed in said, f"the log on the screen does not say {needed!r}:\n{said[-600:]}")


def only_from_here(box):
    """The page is open on this machine and closed for others, as the README promises."""
    code, said = Page(box.ip, 8479).ask("/api/state")
    expect(code == -1, f"the page answers from another machine ({code} {said[:80]})")


@check("The steps of the README for Docker Compose, typed as they stand there by an ordinary user: the Steam sign-in page is up, and after an update, a down and an up everything is still there")
def docker_compose(rig):
    fetch, up, log = readme_steps("Docker Compose", 3)
    update = compose.in_line(compose.section((REPO / "README.md").read_text(), "Updating"), "With Compose:")
    with rig.box({LATEST: rig.image}, mounts=(f"{REPO}:/repo:ro",)) as box:
        pretend_curl(box)
        page = Page("localhost", 8479, box)

        def types(line):
            return box.types(line, HOME, "owner")
        types(fetch)
        types(up)
        shows_steam(box, page)
        follow_the_log(box, log, HOME, "Setup: open http://localhost:8479/ and sign in to Steam")
        only_from_here(box)
        has_time_to_stop(box)
        belongs_to(box, f"{HOME}/dsp-nebula", 1000, 1000)
        no_game(box, f"{HOME}/dsp-nebula")
        put_save(box, f"{HOME}/dsp-nebula/data/docs/Dyson Sphere Program/Save", "_autosave_0", 3000, 1000, 1000)
        page.post("/api/settings", {"set": {"backup_keep": 30}})
        box.offer({LATEST: rig.another})
        first = image_of(box)
        for line in (update, "docker compose down", "docker compose up -d"):
            types(line)
            if line.endswith("down"):
                expect(not box.docker("ps", "-aq").strip(), "down left a container")
                continue
            expect(image_of(box) != first, f"after {line!r} the container has the old image")
            shows_steam(box, page)
            saves_kept(box, f"{HOME}/dsp-nebula", [3000], f"after {line!r}")
            expect(page.get("/api/settings")["values"]["backup_keep"] == 30, f"after {line!r} the settings are gone")


@check("The README's docker run, typed by an ordinary user: the Steam sign-in page is up, and its steps for an update keep everything")
def docker_run(rig):
    folder, start, log = readme_steps("docker run", 3)
    told = compose.section((REPO / "README.md").read_text(), "Updating")
    for words in ("With `docker run`: `docker pull` the image", "`docker stop dsp-nebula`", "`docker rm dsp-nebula`", "the same `docker run` command again"):
        expect(words in " ".join(told.split()), f"the README's steps for an update do not have {words!r}")
    with rig.box({LATEST: rig.image}) as box:
        page = Page("localhost", 8479, box)

        def types(line):
            return box.types(line, HOME, "owner")
        types(folder)
        types(start)
        shows_steam(box, page)
        follow_the_log(box, log, HOME, "Setup: open http://localhost:8479/ and sign in to Steam")
        only_from_here(box)
        has_time_to_stop(box)
        expect(box.docker("inspect", "-f", "{{.HostConfig.RestartPolicy.Name}}", NAME).strip() == "unless-stopped", "the server would not come back after a restart of the machine")
        belongs_to(box, f"{HOME}/dsp-nebula", 1000, 1000)
        put_save(box, f"{HOME}/dsp-nebula/data/docs/Dyson Sphere Program/Save", "_autosave_0", 4000, 1000, 1000)
        page.post("/api/settings", {"set": {"backup_keep": 30}})
        box.offer({LATEST: rig.another})
        first = image_of(box)
        for line in (f"docker pull {LATEST}", "docker stop dsp-nebula", "docker rm dsp-nebula", start):
            types(line)
        expect(image_of(box) != first, "after the steps for an update the container has the old image")
        shows_steam(box, page)
        saves_kept(box, f"{HOME}/dsp-nebula", [4000], "after the update")
        expect(page.get("/api/settings")["values"]["backup_keep"] == 30, "after the update the settings are gone")


@check("The README's steps without the WebUI: only the sign-in page opens, the values come from the file, and the password is neither in the log nor in docker inspect")
def headless(rig):
    fetch, secret, up, log = readme_steps("Without the WebUI", 4)
    text = " ".join(compose.section((REPO / "README.md").read_text(), "Without the WebUI").split())
    pull = compose.in_line(text, "The image itself updates with")
    with rig.box({LATEST: rig.image}, mounts=(f"{REPO}:/repo:ro",)) as box:
        pretend_curl(box)
        page = Page("localhost", 8479, box)

        def types(line):
            return box.types(line, HOME, "owner")
        for line in (fetch, secret, up):
            types(line)
        state = shows_steam(box, page)
        expect(state["webui"] == "setup-only", f"the page is {state['webui']!r}, and it should be the sign-in only")
        follow_the_log(box, log, HOME, "Setup: open http://localhost:8479/ and sign in to Steam")
        only_from_here(box)
        has_time_to_stop(box)
        belongs_to(box, f"{HOME}/dsp-nebula", 1000, 1000)
        expect("your join password" not in box.log(NAME) + box.docker("inspect", NAME), "the join password can be read in the log or with docker inspect")
        expect(box.docker("exec", "-u", "1000:1000", NAME, "cat", "/run/secrets/join_password") == "your join password", "the server cannot read the join password")
        # A value changed in the file counts after the same command again.
        types("sed -i 's/BACKUP_KEEP: \"12\"/BACKUP_KEEP: \"31\"/' docker-compose.headless.yml && grep -q 'BACKUP_KEEP: \"31\"' docker-compose.headless.yml")
        box.offer({LATEST: rig.another})
        first = image_of(box)
        types(pull)
        types(up)
        expect(image_of(box) != first, "after the steps for an update the container has the old image")
        shows_steam(box, page)
        settings = json.loads(box.docker("exec", "-u", "1000:1000", NAME, "dsp-backup", "settings", "show", "--json"))
        expect(settings["values"]["backup_keep"] == 31, f"BACKUP_KEEP is 31 in the file, and {settings['values']['backup_keep']} counts")


@check("The README's steps for Windows with their own compose file, here on Linux: sign-in page, update, and the saves are still there when the file moves to another folder")
def windows_file(rig):
    fetch, up, log = readme_steps("Windows (Docker Desktop)", 3)
    pull = compose.in_line(compose.section((REPO / "README.md").read_text(), "Windows (Docker Desktop)"), "Update with")
    with rig.box({LATEST: rig.image}, mounts=(f"{REPO}:/repo:ro",)) as box:
        pretend_curl(box)
        box.sh("ln -s curl /usr/local/bin/curl.exe")
        page = Page("localhost", 8479, box)
        for line in (fetch, up):
            box.types(line, HOME, "owner")
        shows_steam(box, page)
        follow_the_log(box, log, HOME, "Setup: open http://localhost:8479/ and sign in to Steam")
        only_from_here(box)
        has_time_to_stop(box)
        volume = box.docker("volume", "inspect", "-f", "{{.Mountpoint}}", "dsp-nebula", check=False).strip()
        expect(volume.startswith("/"), f"there is no volume dsp-nebula, and the README says that the files are in it: {volume}")
        belongs_to(box, volume, 1000, 1000)
        no_game(box, volume)
        put_save(box, f"{volume}/data/docs/Dyson Sphere Program/Save", "_autosave_0", 5000, 1000, 1000)
        page.post("/api/settings", {"set": {"backup_keep": 30}})
        box.offer({LATEST: rig.another})
        first = image_of(box)
        box.types(pull, HOME, "owner")
        box.types(up, HOME, "owner")
        expect(image_of(box) != first, "after the steps for an update the container has the old image")
        shows_steam(box, page)
        box.types("docker compose -f docker-compose.windows.yml down && mkdir games && mv docker-compose.windows.yml games/", HOME, "owner")
        box.types(up, f"{HOME}/games", "owner")
        shows_steam(box, page)
        saves_kept(box, volume, [5000], "after the update and the move")
        expect(page.get("/api/settings")["values"]["backup_keep"] == 30, "after the update and the move the settings are gone")


@check("A mistake on the form or in the command ends with one plain line that says what to do, before anything is downloaded", unraid="one")
def mistakes(rig):
    with rig.box({LATEST: rig.image}) as box:
        # On Unraid, as the owner sees it: Apply works, the container stops, its log says why, and the corrected form works.
        box.apply(FORM, {"PUID": "0"})
        ended(box, "Both must be numbers above 0: 99 and 100 on Unraid")
        box.edit(NAME, {"PUID": "99"})
        Page(box.ip, 8479).sign_in()
        box.docker("rm", "-f", NAME)
        box.sh("mkdir -p /srv/a /srv/b")
        for options, needed in (
            (["-e", "PUID=nobody"], "PUID is 'nobody'"),
            (["-e", "PGID="], "PGID is ''"),
            (["-v", "/srv/a:/appdata:ro"], "The folder mounted at /appdata is read-only"),
            (["-v", "/srv/a:/appdata", "-v", "/srv/b:/data:ro"], "The folder mounted at /data is read-only"),
            (["-v", "/srv/a:/steam:ro"], "The folder mounted at /steam is read-only"),
            (["-v", "/srv/a:/appdata", "-v", "/srv/b:/game:ro"], "No game in /game, and the folder is read-only"),
            (["--tmpfs", "/appdata"], "/appdata is in the server's memory (RAM), not on a disk"),
            (["--user", "1000", "-v", "/srv/a:/appdata"], "needs the container to start as root"),
        ):
            box.docker("run", "-d", "--name", NAME, "--init", *options, LATEST)
            ended(box, needed)
            box.docker("rm", "-f", NAME)
        # Without a place for backups the server runs, and says so.
        box.docker("run", "-d", "--name", NAME, "--init", "-v", "/srv/a:/appdata", "-v", "/srv/b:/backups:ro", LATEST)
        wait_for(lambda: "Creating Wine prefix" in box.log(NAME), 60, "a start with read-only backups")
        expect("WARNING: The folder mounted at /backups cannot be written to" in box.log(NAME), "nothing in the log says that no backups can be made")


def ended(box, needed):
    """The container stops by itself, and its log ends with the reason. Docker may swap lines of output and errors, so the last three count."""
    wait_for(lambda: box.docker("inspect", "-f", "{{.State.Running}}", NAME).strip() == "false", 60, f"an end because of {needed!r}")
    lines = box.log(NAME).strip().splitlines()
    expect(needed in "\n".join(lines[-3:]), f"the log should end with a line that says {needed!r}. It ends with:\n" + "\n".join(lines[-3:]))
    expect(box.docker("inspect", "-f", "{{.State.ExitCode}}", NAME).strip() != "0", f"{needed!r} counts as a clean end")


@check("A server keeps running where only its own user may write, as on a network share, and where the read-only folder is one it does not use", unraid="one")
def folders_of_the_user(rig):
    # Root without these two rights is to other people's files what a network share with root_squash makes of it: anybody.
    squashed = ["--cap-drop", "DAC_OVERRIDE", "--cap-drop", "FOWNER"]
    with rig.box({LATEST: rig.image}) as box:
        def start(*options, owner=1000, mode=755):
            box.docker("rm", "-f", NAME, check=False)
            box.sh("rm -rf /srv/a /srv/b; for d in steam game mods data backups; do mkdir -p /srv/a/$d /srv/b/$d; done;"
                   f" chown -R {owner}:{owner} /srv/a /srv/b && chmod -R {mode} /srv/a /srv/b")
            box.docker("run", "-d", "--name", NAME, "--init", *options, LATEST)

        def runs(case):
            def waiting():
                expect(box.docker("inspect", "-f", "{{.State.Running}}", NAME).strip() == "true", f"{case} the server stops")
                return "waiting-for-sign-in" in box.docker("exec", NAME, "/usr/local/bin/entrypoint.sh", "health", check=False)
            wait_for(waiting, 180, f"the sign-in {case}")

        start("-v", "/srv/a:/appdata", *squashed)
        runs("with a folder that root may not write to")
        expect("WARNING: PUID" not in box.log(NAME), "the log warns about a folder that the user can write to")
        start("-v", "/srv/a:/appdata", owner=1234, mode=700)
        runs("with a folder of another user")
        belongs_to(box, "/srv/a/data", 1000, 1000)
        start("-v", "/srv/b:/appdata:ro", *(part for name in ("steam", "game", "mods", "data", "backups") for part in ("-v", f"/srv/a/{name}:/{name}")))
        runs("with a read-only /appdata beside four folders of their own")
        # Nobody can help here, and the log names the folder and the owner before the first thing goes wrong.
        start("-v", "/srv/a:/appdata", *squashed, owner=1234)
        wait_for(lambda: "WARNING: PUID 1000 and PGID 1000 may not write to /appdata/data, and the server has to." in box.log(NAME), 30, "a warning about folders that the user may not write to")
        expect("is read-only" not in box.log(NAME), "a folder of another user counts as read-only")


def pretend_curl(box):
    box.write("/usr/local/bin/curl", compose.CURL.replace("@PROJECT@", "matthewariel/dsp-nebula-server"))
    box.sh("chmod +x /usr/local/bin/curl")
