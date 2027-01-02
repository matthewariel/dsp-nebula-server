#!/usr/bin/env python3
"""Installs the server the way people do, and looks whether it works: on a pretend Unraid, with an update from each older release,
and with the steps of the README for plain Docker.

    python3 tests/install/run.py --image REF [--unraid 7.4.1] [--only NAME] [--jobs 2] [--approve]
    python3 tests/install/run.py --image REF --newest       with the newest Unraid there is, known here or not
    python3 tests/install/run.py --list

Each check has a box of its own (unraid/box.py), without a way to the internet, and Steam is a stand-in there (steam/). So nobody
can sign in and no game starts. The first run fetches Unraid's code and the older releases.
--approve takes the command that Unraid runs now as the right one, after you have looked at the difference.
It leaves nothing behind but its images (docker images dsp-nebula-install), which make the next run quick. --clean removes those too.
Exit 0 pass, 1 a check failed, 2 the tests themselves could not work.
"""
import argparse
import concurrent.futures
import os
import pathlib
import signal
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "unraid")]

import box as unraid  # noqa: E402
import checks  # noqa: E402
from page import Failed  # noqa: E402

SCOPE = "dsp-nebula-install"
RELEASE = "ghcr.io/matthewariel/dsp-nebula-server:"
OLD = [name.removeprefix("update-from-").replace("-", ".") for name in checks.ALL if name.startswith("update-from-")]


class Rig:
    lock = threading.Lock()

    def __init__(self, options, version):
        self.version, self.approve = version, options.approve
        self.shelf, self.image, self.another = options.shelf, options.ready, options.another

    def box(self, images, **more):
        return unraid.Box(self.version, images, SCOPE, self.shelf, **more)

    def old(self, version):
        with self.lock:
            return with_pretend_steam(RELEASE + version, f"steam-{version}")


def with_pretend_steam(image, tag):
    """The image plus the stand-in for Steam's installer, see steam/Dockerfile. An image that is not here is fetched first."""
    if not unraid.run("docker", "images", "-q", image).strip():
        unraid.run("docker", "pull", "-q", image, timeout=900)
    unraid.run("docker", "build", "-q", "--label", f"scope={SCOPE}", "--build-arg", f"IMAGE={image}", "-t", f"{SCOPE}:{tag}", HERE / "steam", timeout=900)
    return f"{SCOPE}:{tag}"


def attempt(name, version, options):
    began = time.monotonic()
    try:
        checks.ALL[name][0](Rig(options, version))
        result, said = "pass", ""
    except (Failed, unraid.Refused) as problem:
        result, said = "FAIL", "\n".join([str(problem), *getattr(problem, "__notes__", [])])
    except Exception as problem:  # the box, Docker, or a mistake in the check: never a pass
        result, said = "BROKEN", "\n".join([f"{type(problem).__name__}: {problem}", *getattr(problem, "__notes__", [])])
    where = f" on Unraid {version}" if checks.ALL[name][2] else ""
    print(f"{result}  {name}{where}, {time.monotonic() - began:.0f} s" + "".join(f"\n        {line}" for line in said[:4000].splitlines()), flush=True)
    return result


def own_images():
    return unraid.run("docker", "images", SCOPE, "--format", "{{.Tag}}").split()


def clean(everything=False):
    """Takes away what a killed run has left: its boxes, and the images with its process number at the end."""
    unraid.sweep(SCOPE)
    for tag in own_images():
        maker = tag.rpartition("-run-")[2] if "-run-" in tag else ""
        gone = maker and not pathlib.Path("/proc", maker).exists()
        if gone or maker == str(os.getpid()) or (everything and not maker):
            unraid.run("docker", "rmi", f"{SCOPE}:{tag}", check=False)


def stopped(number, _):
    """Ctrl+C, or the machine wants the run to end: the boxes go too. Without this they would run on, with all their rights."""
    unraid.close_all()
    os._exit(128 + number)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--image", help="the image to test")
    parser.add_argument("--unraid", action="append", choices=list(unraid.VERSIONS), help="only this version. May be repeated")
    parser.add_argument("--newest", action="store_true", help="the newest version of Unraid instead of the known ones")
    parser.add_argument("--only", action="append", choices=list(checks.ALL), help="only this check. May be repeated")
    parser.add_argument("--jobs", type=int, default=1, help="how many boxes at a time, each takes up to 3 GB")
    parser.add_argument("--part", default="1/1", help="1/2 is the first half of the checks, 2/2 the other one: two machines need half the time")
    parser.add_argument("--approve", action="store_true")
    parser.add_argument("--clean", action="store_true", help="remove the images of these tests, also those that make the next run quick")
    parser.add_argument("--list", action="store_true")
    options = parser.parse_args()
    if options.list:
        for name, (_, promise, _) in checks.ALL.items():
            print(f"{name}: {promise}")
        return 0
    if not options.image and not options.clean:
        parser.error("--image is missing")
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, stopped)
    began = time.monotonic()
    try:
        clean(options.clean)
        if not options.image:
            return 0
        versions = [unraid.newest()] if options.newest else options.unraid or list(unraid.VERSIONS)
        todo = [(name, version) for name in options.only or checks.ALL for version in (versions if checks.ALL[name][2] == "all" else versions[-1:])]
        part, parts = map(int, options.part.split("/"))
        todo = todo[part - 1::parts]
        for version in dict.fromkeys(version for _, version in todo):
            unraid.build(version, SCOPE)
        options.ready = with_pretend_steam(options.image, f"ready-run-{os.getpid()}")
        # The same image once more with another label. To Docker it is a newer one.
        options.another = f"{SCOPE}:another-run-{os.getpid()}"
        unraid.run("docker", "build", "-q", "-t", options.another, "-", stdin=f"FROM {options.ready}\nLABEL scope={SCOPE} build=another\n".encode())
        options.shelf = unraid.Shelf(SCOPE, versions[-1])
    except unraid.BoxError as problem:
        unraid.close_all()
        print(f"BROKEN  {problem}", file=sys.stderr)
        return 2
    print(f"The images are ready after {time.monotonic() - began:.0f} s", flush=True)
    with concurrent.futures.ThreadPoolExecutor(options.jobs) as pool:
        results = list(pool.map(lambda item: attempt(*item, options), todo))
    unraid.close_all()
    clean()
    print(f"\n{results.count('pass')} of {len(results)} passed in {time.monotonic() - began:.0f} s")
    return 1 if "FAIL" in results else 2 if "BROKEN" in results else 0


if __name__ == "__main__":
    sys.exit(main())
