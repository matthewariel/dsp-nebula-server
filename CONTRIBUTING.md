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

- **patch** (1.0.0 → 1.0.1): fixes only; users have nothing to do.
- **minor** (1.0.1 → 1.1.0): new features; users have nothing to change.
- **major** (1.1.0 → 2.0.0): users may need to act (a setting, a path, a behaviour that changed); the release notes
  say what.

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
python3 tests/torture_backup.py
```

The last one tries for one minute to make `bin/dsp-backup` lose a backup or a save: random scenarios, several at once,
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
that gets through means the runner is blind there. When it says that a step "does not fit this dsp-backup any more",
the code it takes out was changed: correct the text in `WITHOUT`.

The runner is one file and needs nothing else of this repository, so it also runs inside the image, with the image's
Python and its `dsp-backup`. Put it in a folder on the disk to test, mount that folder, and give it a time limit:

```
python3 /test/torture_backup.py --dir /test --dsp-backup /usr/local/bin/dsp-backup --seconds 600
```

It writes only in a new folder in `--dir`, which the user it runs as must be able to write. The small disks need
`unshare` and a mount, which Docker does not allow by default; those are left out then, and it says so.

`scripts/build.sh` builds the image and `scripts/inspect-image.sh IMAGE` checks it without starting it.
How the scripts work: [docs/how-it-works.md](docs/how-it-works.md).

## Licence

Contributions are under the licence of the repository, GPL-3.0-or-later ([LICENSE](LICENSE)).
