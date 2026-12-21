# Contributing

Thanks for helping. Bug reports and pull requests are welcome on
[GitHub](https://github.com/matthewariel/dsp-nebula-server).

## Branches

- **main** holds released code only. Community Applications reads the Unraid template from main, so whatever is on
  main is what Unraid users install. Nothing is committed to main directly.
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
```

`scripts/build.sh` builds the image and `scripts/inspect-image.sh IMAGE` checks it without starting it.
How the scripts work: [docs/how-it-works.md](docs/how-it-works.md).

## Licence

Contributions are under the licence of the repository, GPL-3.0-or-later ([LICENSE](LICENSE)).
