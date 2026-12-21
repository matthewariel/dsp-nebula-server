# App icon

`assets/icon.png` is the icon the Unraid template and `ca_profile.xml` point to (on `main`). Unraid shows it
small in the Docker tab and in Apps, so it should read well at 48-64 pixels.

- **The first icon** was drawn by `scripts/make-icon.py` (a star inside a tilted ring of panels). That script stays
  as the original and the fallback: `python3 scripts/make-icon.py` draws it into `assets/icon.png` again.
- **A new icon may replace it.** Scale it down first, then run `scripts/set-icon.sh NEW.png`. It checks the file
  (`scripts/check-icon.py`) and copies it to `assets/icon.png`.
- **What the checks want:** a still PNG (not animated), square, 256x256 or 512x512, under 200 KB.
  `tests/test-repo.sh` checks the committed icon the same way.
- Unraid caches icons: after a change on `main`, an installed container may show the old one until the template
  is read again.
