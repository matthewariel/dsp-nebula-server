#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright==1.66.1"]
# ///
"""Takes the five pictures in docs/screenshots/ from the demo (scripts/build-demo.sh), without the demo's own bar and notes.
The data, the evening they show and the clock (12 hours) are always the same, so after a change of the page only what
really changed is different. The names and the size must stay: see SIZE.

  uv run scripts/screenshots.py [NAME ...]      all five, or some: setup server saves backups settings
  uv run --with playwright==1.66.1 playwright install chromium      once, before the first run
OUT=DIR: another folder than docs/screenshots."""
import functools
import http.server
import math
import os
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("OUT") or ROOT / "docs" / "screenshots")
# A forum post links to the pictures on the main branch and keeps the width and height they had on its first day:
# another size would be shown squeezed, another name not at all. tests/test-repo.sh checks both.
SIZE = (1280, 900)
LIMIT = 300_000
VERSION = "1.2.1"                     # the release in the page's header
EVENING = "2026-12-19T20:41:00Z"      # with the time zone UTC: 8:41 PM on a Saturday
# The demo's own parts go, and the page's own list of steps, which the demo hides, is back.
CSS = "#demo-bar, #demo-foot, #demo-steam, .demo-hint { display: none !important; } #setup-view .steps { display: block !important; }"


def serve(folder):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=folder))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/demo/"


def play(page, seconds):
    """Lets the page's own clock go on; it stands still otherwise."""
    for _ in range(round(seconds * 10)):
        page.clock.run_for(100)
        page.evaluate("new Promise((ok) => { const c = new MessageChannel(); c.port1.onmessage = ok; c.port2.postMessage(0); })")


def setup(page):
    """The middle of the game download. The demo plays it faster than its speed and time say, so the clock is put on."""
    for _ in range(120):
        play(page, 0.5)
        go = page.get_by_role("button", name="Go on")
        if go.is_visible():
            go.click()
        if "42% of" in page.inner_text("#track"):
            page.clock.set_system_time(page.evaluate("Date.now()") / 1000 + 18)
            play(page, 1)
            break
    if not all(x in page.inner_text("#track") for x in ("42% of", "Mbps", "s left", "\n27 s")):
        sys.exit(f"setup: not the middle of the download: {page.inner_text('#track')}")


def evening(page):
    play(page, 6)


def cores(page):
    """CPU cores on Manual, with the first two cores left free; nothing is saved. Auto would show no core at all."""
    evening(page)
    page.get_by_label("CPU cores", exact=True).select_option("manual")
    for n in (0, 1):
        page.get_by_role("button", name=f"Both: CPU {n} ").click()
    page.evaluate("document.activeElement.blur()")
    page.mouse.move(0, 0)
    play(page, 1)
    if "12 of 16 CPU threads" not in page.inner_text("#tab-settings"):
        sys.exit("settings: not 12 of 16 CPU threads ticked")


# name: (moment of the demo, tab, browser window, what to do before the picture). The window is somewhat bigger than SIZE,
# and the picture scaled down to it, so that it ends between two parts of the page and not in one. It is a width, or the
# first and the last part of the page to show ("" = from the top of the page): the width is then measured, see measured().
PICTURES = {
    "setup": ("first-start", "", 1552, setup),
    "server": ("evening", "server", 1472, evening),
    "saves": ("evening", "saves", 1666, evening),
    "backups": ("evening", "backups", ("#tab-backups > .row-head", "#tab-backups > .backups"), evening),
    "settings": ("evening", "settings", ("", "#tab-settings .card"), cores),
}
GAP = 9                               # space above the first and below the last part
WIDEST = 1800                         # with a wider window the letters get too small to read
# Lines of text and fields that the edge of the window, or of a part that scrolls, cuts through.
CUT = """() => {
  const boxes = (el) => { const out = [{ top: 0, bottom: innerHeight }];
    for (; el && el !== document.body; el = el.parentElement) if (getComputedStyle(el).overflowY !== 'visible' && el.offsetHeight > 2) out.push(el.getBoundingClientRect());
    return out; };
  const found = [], look = (el, rects, text) => { for (const r of rects) if (r.height && boxes(el).some((b) => [b.top, b.bottom].some((y) => r.top < y - 1 && r.bottom > y + 1))) found.push(text); };
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const n = walk.currentNode, range = document.createRange();
    if (!n.data.trim() || n.parentElement.closest('.sr-only, dialog, select, details:not([open]) > :not(summary)')) continue;
    range.selectNodeContents(n);
    look(n.parentElement, range.getClientRects(), n.data.slice(0, 60));
  }
  for (const el of document.querySelectorAll('button, input, select, textarea')) look(el.parentElement, el.getClientRects(), el.textContent || el.tagName);
  return found;
}"""


def measured(page, name, first, last):
    """The width of the window that shows the page from FIRST to LAST. From 1280 on the page itself gets no wider, only its margins."""
    top = page.locator(first).first.bounding_box()["y"] - GAP if first else page.evaluate("-scrollY")
    box = page.locator(last).first.bounding_box()
    width = math.ceil((box["y"] + box["height"] + GAP - top) * SIZE[0] / SIZE[1])
    if width > WIDEST:
        sys.exit(f"{name}: needs a window of {width}, more than {WIDEST}; show less of the page, see PICTURES")
    return max(width, SIZE[0])


def main(names):
    if set(names) - set(PICTURES):
        sys.exit(__doc__)
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as site, sync_playwright() as pw:
        subprocess.run([ROOT / "scripts" / "build-demo.sh", site], check=True, stdout=subprocess.DEVNULL, env={**os.environ, "DEMO_VERSION": VERSION})
        base, browser = serve(site), pw.chromium.launch(args=["--font-render-hinting=none"])     # letters evenly spaced at any scale
        for name in names or PICTURES:
            moment, tab, width, before = PICTURES[name]

            def ready(width):       # the scale of a window is fixed when it opens
                context = browser.new_context(viewport={"width": width, "height": round(width * SIZE[1] / SIZE[0])}, device_scale_factor=SIZE[0] / width,
                                              locale="en-US", timezone_id="UTC", color_scheme="dark")
                page = context.new_page()
                page.clock.install(time=EVENING.replace("T20:", "T19:"))    # an hour before: it goes on until it is stopped, on a slow PC for some seconds
                page.clock.pause_at(EVENING.replace(":00Z", ":01Z"))
                page.goto(f"{base}?moment={moment}#{tab}")
                page.add_style_tag(content=CSS)
                page.evaluate("document.fonts.ready")
                before(page)
                return page

            first = ""
            if not isinstance(width, int):
                first, last = width
                page = ready(SIZE[0])
                width = measured(page, name, first, last)
                page.context.close()
            page = ready(width)
            if first:
                page.evaluate("([first, gap]) => window.scrollBy(0, document.querySelector(first).getBoundingClientRect().top - gap)", [first, GAP])
            if cut := page.evaluate(CUT):
                sys.exit(f"{name}: the edge of the picture cuts through {cut}; see PICTURES")
            file = OUT / f"{name}.png"
            page.screenshot(path=file, animations="disabled")
            page.context.close()
            data = file.read_bytes()
            size, pixels = len(data), struct.unpack(">II", data[16:24])
            print(f"{file}: {size // 1000} kB")
            if pixels != SIZE or size >= LIMIT:
                sys.exit(f"{file} is {pixels[0]}x{pixels[1]}, {size} bytes; it must be {SIZE[0]}x{SIZE[1]} and below {LIMIT}")
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])
