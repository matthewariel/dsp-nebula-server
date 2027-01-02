# Contributing

Thanks for helping. Bug reports and pull requests are welcome on
[GitHub](https://github.com/matthewariel/dsp-nebula-server).

## Branches

- **main** holds released code only. Community Applications reads the Unraid template from main, so whatever is on
  main is what Unraid users install. Nothing is committed to main directly, except `notices.json`
  ([Update notices](#update-notices)).
- **dev** is where changes come together before a release. Every push to dev builds and pushes the image
  `ghcr.io/matthewariel/dsp-nebula-server:dev` (and `:dev-<commit>`), for testers only.
- **Feature branches** start from dev, for anything bigger than a small fix: `feat/...`, `fix/...`.

Pull requests target **dev**, not main. Each one runs the tests and builds the image; nothing is pushed from a pull
request.

## Releases

A release is a merge of dev into main, then a tag `vMAJOR.MINOR.PATCH` on main:

- **patch** (1.0.0 → 1.0.1) for fixes,
- **minor** (1.0.1 → 1.1.0) for new features,
- **major** (1.1.0 → 2.0.0) when an update needs users to change something (a setting, a path).

The release notes say what an update asks of users, if anything.

The tag starts the release job in `.github/workflows/build.yml`. It refuses a tag that is not on main or a version
that is already released (a rerun of the same tag on the same commit is let through: it pushes nothing new as
`X.Y.Z` and only finishes the moving tags and the GitHub release), writes the release notes before any push, pushes the image as `X.Y.Z` (and moves `X.Y`, `X` and `latest` when it is the newest
release of that line), and makes the GitHub release. Its notes start with the game and Nebula versions pinned in the
`Dockerfile` (`DSP_GAME_VERSION`, `NEBULA_VERSION`), so update those pins to what the release was tested with
before tagging. Then come the Wine version and the changes: the tag's message when it is an annotated tag
(`git tag -a v1.0.1`), otherwise the commit subjects since the previous release (`scripts/release-notes.sh`).

**After** the image is published, never before, set `latest` in `notices.json` on main to the new version.

### Update notices

`notices.json` on main is what running servers (1.2.0 and later) read to tell their owner about a release.
**Every change of it on main reaches all servers within about 12 hours**, so treat it like a release: a pull request, checked by
`tests/test-repo.sh`. Make the same change on dev, so the next merge does not undo it.

```json
{
  "v": 1,
  "latest": "1.2.1",
  "notices": [
    {
      "id": "2027-01-save-loss",
      "level": "critical",
      "below": "1.2.1",
      "title": "saves could be lost at a stop",
      "text": "Releases before 1.2.1 can lose the last save when the container stops. Release 1.2.1 fixes it."
    }
  ]
}
```

- `latest`: the newest published release. Servers on an older one get a quiet line.
- `level`: `critical` puts a banner on every page and a warning in the log, so keep it for lost saves, a server that
  does not start, or a security hole. `info` is a quiet line.
- `below`: the release that has the fix. Every older release shows the notice, and it goes away by itself after
  the update. It cannot be newer than `latest`: people must be able to get it.
- `id`: new for every notice. *Hide for 7 days* goes by it, so a new `id` shows again to everyone.
- `title` (80 characters at most, no full stop at the end; the page puts "Update needed:" before it) and `text` (400): plain words, no
  links or formatting. The page adds how to update and a link to the releases.
- At most 5 notices. Remove old ones when hardly anybody can still run those releases. To take a notice back, remove it.

The older tags `0.9.27-r1` and `0.9.27-r2` stay as they are; no new tags of that form are made.

## Checks

These run offline and in CI; run them before a pull request:

```
tests/test-repo.sh
tests/test-lib.sh
python3 tests/test_backup.py
python3 tests/test_mods.py
node tests/test-tracker.mjs
node tests/test-views.mjs
python3 tests/test_web.py
python3 tests/test_notice.py
node tests/test-demo.mjs
python3 tests/test_demo.py
python3 tests/torture_backup.py
```

How people install and update the server is tested with a built image. It needs Docker, 3 GB of memory for each of `--jobs` and about 20 GB of
disk space, and the first run downloads the older releases:

```
scripts/build.sh dsp-nebula-server:test
python3 tests/install/run.py --image dsp-nebula-server:test --jobs 2     # --list names the checks, --only NAME runs one
python3 tests/install/run.py --clean                                     # remove the images it keeps for the next run
```

`torture_backup.py` tries for one minute to make `bin/dsp-backup` lose a backup or a save: random scenarios, several at once,
with small made-up saves in a temporary folder. Commands are killed halfway, the disk fills up, files are damaged and
two things happen at the same time; after each step it checks that every backup and every save is still there and whole.
Each scenario has a number. When one fails, the line it prints runs that scenario again, and its folder is kept
(`steps.txt` in it says what was done). A number from GitHub's checks needs the `--plain` of that line: there is no
compression on that machine. Only the keeper, and what runs next to a command that is held, go by the clock, so a failure
after `keeper:` or `is held` in `steps.txt` may need a few tries.

After a change to anything that writes, moves, restores or deletes backups or saves, run a few thousand, on a real
disk rather than a RAM disk (10 to 20 a minute for each of `--jobs`):

```
TMPDIR=/some/disk nice -n 19 python3 tests/torture_backup.py --count 5000 --jobs 8
python3 tests/torture_backup.py --only restore,over --seconds 300    # only these actions (--list names them)
python3 tests/torture_backup.py --seed 12345 --count 1               # scenario 12345 again
python3 tests/torture_backup.py --count 500 --reached                # and what was killed or held where, how often
python3 tests/torture_prove.py                                       # after a change to the runner itself
```

The last one takes one safety step at a time out of a copy of `dsp-backup` and runs scenarios until one fails; a copy
that gets through means the runner is blind there. When it says that a step "does not fit this dsp-backup anymore",
the code it takes out was changed: correct the text in `WITHOUT`.

The runner is one file and needs nothing else of this repository, so it also runs inside the image, with the image's
Python and its `dsp-backup`. Put it in a folder on the disk to test, mount that folder, and give it a time limit:

```
python3 /test/torture_backup.py --dir /test --dsp-backup /usr/local/bin/dsp-backup --seconds 600
```

It writes only in a new folder in `--dir`, which the user it runs as must be able to write. The small disks need
`unshare` and a mount, which Docker does not allow by default; those are left out then, and it says so.

An Unraid user share treats open files in its own way (FUSE). GitHub's checks run the scenarios for a minute on such a file
system too: `scripts/test-user-share.sh IMAGE SECONDS`.

`scripts/build.sh` builds the image and `scripts/inspect-image.sh IMAGE` checks it without starting it.
How the scripts work: [docs/how-it-works.md](docs/how-it-works.md).

## The demo

`scripts/build-demo.sh OUTDIR` builds a demo of the WebUI: the page from `web/`, unchanged, with a pretend server from
`demo/` that runs in the visitor's browser. It needs no container, so it is also a quick way to see a change of the page:

```
scripts/build-demo.sh /tmp/demo
python3 -m http.server -b 127.0.0.1 -d /tmp/demo 8000    # then open http://127.0.0.1:8000/
```

The demo is in the folder `demo/` of the result, and the page above it only sends people on to it: its public address is
https://matthewariel.github.io/dsp-nebula-server/demo/, and GitHub Pages publishes everything below `dsp-nebula-server/`.
It is only files with relative paths: any web server can serve it, from any folder. For another address, set `DEMO_URL`
(with the `demo/` at its end) when building, so that links to it show their picture.

The header shows the newest release in `notices.json`. When the branch has things that release does not have, build with
`DEMO_VERSION` set to the release they will be in (`DEMO_VERSION=1.2.0 scripts/build-demo.sh /tmp/demo`).

- **A new route or a new key in an answer of `bin/dsp-web`** makes `tests/test_demo.py` or `tests/test-demo.mjs` fail until
  `demo/server.js` has it too. The failure names what is missing.
- **A renamed id or class** that the demo's notes are placed by (`demo/places.js`, `demo/page.css`) stops the build.
- `demo/moments.js` holds what is in the *Other moments* menu. Everything in there is made up: no real names, addresses
  or saves.
- The demo never shows a place to type a Steam name, password or code.
- `demo/preview.png` is the picture of a link to the demo. Take it again when the top of the Server tab changes:
  `chromium --headless --hide-scrollbars --window-size=1200,630 --screenshot=demo/preview.png http://127.0.0.1:8000/demo/`.

### The pictures in `docs/screenshots/`

`scripts/screenshots.py` takes them from the demo, without its bar and notes, always with the same made-up evening. Run it when
the page looks different, look at the five pictures, and commit them:

```
uv run --with playwright==1.66.1 playwright install chromium    # once
uv run scripts/screenshots.py                                   # or only some: ... server saves
```

- **Never change their names or their size (1280x900).** A forum post shows them from the main branch and keeps the width and
  height they had when it was written. `tests/test-repo.sh` checks it.
- On the same PC only what changed on the page is different. Another version of the browser draws letters slightly
  differently, which changes all five files.
- The script stops when the edge of a picture cuts through a line of text: give that picture another window width in `PICTURES`.
  `backups` and `settings` have no width there but the parts of the page they show; the script measures the width itself, and
  stops when it gets so wide that the letters are too small. Then let that picture show less of the page.
- The version in the header is `VERSION` in the script.

### Publishing it

The public demo is always the newest release, so visitors see what they can install. A release publishes it by itself, as its
last step, once the image is out (`.github/workflows/demo.yml`, called by `build.yml`). What is only on `dev` or `main` never
gets there. If that step failed: *Actions > demo > Run workflow* publishes the newest release once more. Nothing is
published until Pages is switched on; the steps are at the top of `demo.yml`.

## License

Contributions are under the license of the repository, GPL-3.0-or-later ([LICENSE](LICENSE)).
