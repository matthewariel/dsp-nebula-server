#!/usr/bin/env python3
"""Shows that the install checks can fail: plants one mistake at a time in a copy of the project, and the check has to find it.

    python3 tests/install/prove.py --image REF      all mistakes, by hand: every one takes a box of its own, about a minute each
    python3 tests/install/prove.py --image REF --only docker-run
    python3 tests/install/prove.py --fits           only whether each mistake still fits the text it changes (in test-repo.sh)

A mistake that is not found is an error here: then the check is worth nothing. Exit 0 when every one was found.
"""
import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
FORM, OLD_110 = "templates/dyson-sphere-program-nebula.xml", "tests/install/forms/1.1.0.xml"
ENTRY, WEB, SETUP = "/usr/local/bin/entrypoint.sh", "/usr/local/bin/dsp-web", "/usr/local/bin/firstrun.sh"
WIN = "docker-compose.windows.yml"

# What is wrong, the check that has to find it and a piece of what it has to say, the file, and the words to change in it.
# A file that starts with / is one in the image, and the change is made in all images but the old releases.
FAULTS = [
    ("the form loses its stop time, so a big save is cut short", "unraid-install", "another command", FORM, " --stop-timeout=150", ""),
    ("the files belong to another user than Unraid's own", "unraid-install", "another command", FORM, 'Mask="false">99</Config>', 'Mask="false">98</Config>'),
    ("the container hands its files over to PUID, and forgets PGID", "unraid-install", "do not belong to 99:100", ENTRY, 'then chown -R "$PUID:$PGID" "$d/."; fi', 'then chown -R "$PUID" "$d/."; fi'),
    ("the view of the Steam window is closed", "unraid-install", "does not open", WEB, '"/websockify"', '"/websockify-gone"'),
    ("a stop does not end Steam in time, so Unraid kills the container", "unraid-install", "ended the container with", SETUP, """trap 'log "Stop requested: closing Steam"; steam_shutdown; exit 0' TERM INT""", "trap '' TERM INT"),
    ("the update makes a Steam folder of its own, so the sign-in is gone", "update-from-1-0-0", "Steam's folder was made again", ENTRY, '    cd /data\n', '    rm -rf /steam/prefix\n    cd /data\n'),
    ("the update forgets what was on the form of 1.0.0", "update-from-1-0-0", "the settings are", "/usr/local/bin/dsp-backup", '"backup_keep": "BACKUP_KEEP", "backup_every"', '"backup_keep": "BACKUP_KEEP_GONE", "backup_every"'),
    ("the update loses a save", "update-from-1-1-0", "a save is gone or changed", ENTRY, '    cd /data\n', '    rm -rf /appdata/saves/worlds\n    cd /data\n'),
    ("the update deletes the backups", "update-from-1-2-0", "the backups are others", ENTRY, '    cd /data\n', '    find /appdata/backups -name "*hourly*" -delete\n    cd /data\n'),
    ("the file of the README has another name", "docker-compose", "ended with an error", "README.md", "main/docker-compose.yml\n", "main/compose.yml\n"),
    ("the compose file opens the page for everybody", "docker-compose", "answers from another machine", "docker-compose.yml", '"127.0.0.1:8479:6080/tcp"', '"8479:6080/tcp"'),
    ("the saves are not in the folder but in the container", "docker-compose", "", "docker-compose.yml", "./dsp-nebula:/appdata ", "./dsp-nebula:/appdate "),
    ("the README's command has no time to stop", "docker-run", "init and stop time", "README.md", " --stop-timeout 150 \\\n", " \\\n"),
    ("the README's steps for an update leave the container there", "docker-run", "steps for an update", "README.md", "`docker rm dsp-nebula`, then", "then"),
    ("the join password is in the compose file", "headless", "can be read", "docker-compose.headless.yml", 'WEBUI: "off" ', 'WEBUI: "off"\n      JOIN_PASSWORD: "your join password" '),
    ("the variables do not win over the WebUI", "headless", "counts", "docker-compose.headless.yml", 'ENV_WINS: "on" ', 'ENV_WINS: "off" '),
    ("the volume has no fixed name", "windows-file", "", WIN, "    name: dsp-nebula ", "    labels: [dsp-nebula] "),
    ("the wrong PUID is taken as it is", "mistakes", "", ENTRY, '"${PUID:-}" =~ ^[1-9][0-9]*$ &&', '"${PUID:-}" =~ ^[0-9]*$ &&'),
    ("nobody hears that there can be no backups", "mistakes", "no backups can be made", ENTRY, "! -w /backups/. ]]; then\n  log", "! -w /backups/. ]]; then\n  : log"),
    ("a read-only folder gives only mkdir's own words", "mistakes", "mounted at /appdata is read-only", ENTRY, '--target "$d" 2>/dev/null)" =~ ^ro(,|$)', '--target "$d" 2>/dev/null)" =~ ^r-only$'),
    ("a folder that only the user may write to counts as read-only", "folders-of-the-user", "the server stops", ENTRY, '[[ "$(findmnt -n -o OPTIONS --target "$d" 2>/dev/null)" =~ ^ro(,|$) ]] ||', '[[ ! -w "$d/." ]] ||'),
    ("nobody hears that the user may not write", "folders-of-the-user", "a warning about folders", ENTRY, '--init-groups test -w "$d/." ||', '--init-groups true ||'),
]


def fits():
    """Each mistake changes exactly one place. Files of the image are looked up in bin/."""
    wrong = 0
    for what, _, _, file, old, new in FAULTS:
        source = REPO / ("bin/" + pathlib.Path(file).name if file.startswith("/") else file)
        if source.read_text().count(old) != 1 or old == new:
            wrong += 1
            print(f"does not fit any more, adjust it in prove.py: {what} ({file})")
    return wrong


def prove(fault, image, unraid):
    what, check, says, file, old, new = fault
    place = pathlib.Path(tempfile.mkdtemp(prefix="dsp-nebula-install-", dir="/var/tmp"))
    tag = f"dsp-nebula-install:fault-run-{os.getpid()}"
    try:
        for part in ("README.md", "templates", "docker-compose.yml", "docker-compose.headless.yml", WIN, "tests/install"):
            source, target = REPO / part, place / "repo" / part
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target) if source.is_dir() else shutil.copy(source, target)
        if file.startswith("/"):
            (place / "image").mkdir()
            (place / "image/file").write_text((REPO / "bin" / pathlib.Path(file).name).read_text().replace(old, new))
            (place / "image/Dockerfile").write_text(f"FROM {image}\nCOPY --chmod=755 file {file}\n" if has_buildkit() else f"FROM {image}\nCOPY file {file}\nRUN chmod 755 {file}\n")
            subprocess.run(["docker", "build", "-q", "-t", tag, place / "image"], check=True, capture_output=True)
            image = tag
        else:
            target = place / "repo" / file
            target.write_text(target.read_text().replace(old, new))
        done = subprocess.run([sys.executable, place / "repo/tests/install/run.py", "--image", image, "--unraid", unraid, "--only", check], capture_output=True, text=True)
        said = [line for line in done.stdout.splitlines() if line.strip()]
        start = next((number for number, line in enumerate(said) if line.startswith("FAIL  ")), None)
        found = done.returncode == 1 and start is not None and says in "\n".join(said[start:])
        print(f"{'found' if found else 'NOT FOUND'}  {what} ({check})", flush=True)
        print("\n".join("        " + line.strip()[:200] for line in (said[start + 1:start + 3] if found else said[-20:] + done.stderr.splitlines()[-5:])), flush=True)
        return found
    finally:
        subprocess.run(["docker", "rmi", tag], capture_output=True)
        shutil.rmtree(place, ignore_errors=True)


def has_buildkit():
    return subprocess.run(["docker", "buildx", "version"], capture_output=True).returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--image", help="the good image")
    parser.add_argument("--unraid", default="7.4.1")
    parser.add_argument("--only", action="append", help="only the mistakes of this check. May be repeated")
    parser.add_argument("--fits", action="store_true")
    options = parser.parse_args()
    if options.fits or fits():
        return 1 if fits() else 0
    if not options.image:
        parser.error("--image is missing")
    todo = [fault for fault in FAULTS if not options.only or fault[1] in options.only]
    results = [prove(fault, options.image, options.unraid) for fault in todo]
    print(f"\n{sum(results)} of {len(results)} mistakes were found")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
