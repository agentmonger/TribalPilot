"""gonna demo recorder — drives the live UI on :8200 via Playwright
and records the viewport to demo-take/*.webm.

Run with the container up (docker compose up -d):
    python scripts/record_demo.py

Captions are injected as a bottom bar (like PokerPilot); each one is
timestamped into demo-take/captions.json so finish_demo.py can lay a
TTS narration track over the take. Blocking LLM waits are bracketed
with dead() → cuts.json → trimmed out by finish_demo.py.

GONNA_DEMO_URL overrides the base (default http://localhost:8200).
The demo app (cart-svc) is deleted via the API after the take so the
registry stays clean.
"""
import json
import os
import time
import urllib.request
from contextlib import contextmanager

from playwright.sync_api import sync_playwright

BASE = os.environ.get("GONNA_DEMO_URL", "http://localhost:8200")
OUT = "demo-take"
W, H = 1280, 720

CAPTION_JS = """(text) => {
  let el = document.getElementById('__cap');
  if (!el) {
    el = document.createElement('div');
    el.id = '__cap';
    el.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:99999;'
      + 'background:rgba(13,17,23,.94);color:#e6edf3;'
      + 'font:600 17px/1.4 system-ui,sans-serif;padding:12px 24px;'
      + 'text-align:center;border-top:1px solid #4ea1ff;pointer-events:none';
    document.body.appendChild(el);
  }
  el.textContent = text;
}"""

CAPTIONS = []          # [video_seconds, text] — narration track source
T0 = 0.0


def cap(page, text):
    CAPTIONS.append([round(time.monotonic() - T0, 2), text])
    page.evaluate(CAPTION_JS, text)


def beat(page, text, secs=2.5):
    cap(page, text)
    time.sleep(secs)


# amber ring over an element's bounding rect — draws on document.body
# so re-renders can't wipe it mid-pulse
FOCUS_JS = """(el, ms) => {
  const r = el.getBoundingClientRect();
  if (!r.width && !r.height) return;
  const ring = document.createElement('div');
  ring.style.cssText = `position:fixed;left:${r.left - 5}px;top:${r.top - 5}px;`
    + `width:${r.width + 10}px;height:${r.height + 10}px;z-index:99998;`
    + 'pointer-events:none;border-radius:12px;'
    + 'box-shadow:0 0 0 3px rgba(251,191,36,.95),0 0 22px rgba(251,191,36,.5);'
    + 'opacity:0;transition:opacity .2s ease-out';
  document.body.appendChild(ring);
  requestAnimationFrame(() => { ring.style.opacity = '1'; });
  setTimeout(() => {
    ring.style.opacity = '0';
    setTimeout(() => ring.remove(), 250);
  }, ms);
}"""

CUTS = []              # [start, end] dead-time spans cut in post


@contextmanager
def dead():
    t0 = time.monotonic() - T0
    yield
    CUTS.append([round(t0, 2), round(time.monotonic() - T0, 2)])


def pulse(loc, ms=1600):
    try:
        loc.first.evaluate(FOCUS_JS, ms)
    except Exception:
        pass


def wait_answer(page, pane, inp, timeout=100000):
    """Block until the newest .ans in pane stops showing '…' AND the
    input unlocks — a zero-tool answer triggers a second re-check
    pass that still holds the lock."""
    with dead():
        page.wait_for_function(
            """sel => {
              const a = document.querySelectorAll(sel + ' .ans');
              return a.length && a[a.length-1].textContent.trim() !== '…';
            }""",
            arg=pane, timeout=timeout)
        page.wait_for_selector(
            f"{inp}:not([disabled])", timeout=timeout)
    time.sleep(0.5)


def cleanup():
    """Delete the demo app so the registry stays clean."""
    try:
        req = urllib.request.Request(BASE + "/api/auth/demo",
                                     data=b"{}", method="POST")
        tok = json.loads(urllib.request.urlopen(req).read())["token"]
        req = urllib.request.Request(
            BASE + "/api/apps/cart-svc", method="DELETE",
            headers={"X-Gonna-Token": tok})
        urllib.request.urlopen(req)
        print("cleaned up cart-svc")
    except Exception as e:
        print("cleanup skipped:", e)


def run():
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True)
    ctx = browser.new_context(
        viewport={"width": W, "height": H},
        record_video_dir=OUT,
        record_video_size={"width": W, "height": H})
    page = ctx.new_page()
    global T0
    T0 = time.monotonic()

    try:
        # ---- title ----
        page.goto(BASE)
        beat(page, "gonna — an ops assistant that learns your apps, "
                   "running fully local on Llama", 4)

        # ---- teach ----
        beat(page, "The expert teaches on the Teach tab — "
                   "demo login, one click", 2)
        page.click("#tab-feed")
        page.get_by_text("continue as demo user").click()
        page.locator("#teachbox").wait_for(timeout=15000)
        pulse(page.locator("#teachbox"), 1800)
        time.sleep(1)

        beat(page, "Just describe the app in plain words — "
                   "the agent structures it", 2.5)
        page.fill("#tq",
                  "cart-svc is the shopping cart service for checkout. "
                  "it runs on cart-01.internal. start it with "
                  "/opt/cart-svc/bin/cartctl start and stop with "
                  "/opt/cart-svc/bin/cartctl stop. it talks to app1 "
                  "for order placement and reads from cassdb_h1.")
        page.click("#send-btn")
        wait_answer(page, "#tchat", "#tq")
        pulse(page.locator("#tchat .ans").last, 2000)
        time.sleep(2)

        beat(page, "Facts are staged for review — nothing lands "
                   "until the expert applies", 2.5)
        try:                                    # 8b may need a retry
            with dead():
                page.locator("#stagebar").wait_for(timeout=60000)
        except Exception:
            # nothing staged first try — nudge and retry once
            page.fill("#tq", "save what I described about cart-svc "
                             "as facts now")
            page.click("#send-btn")
            wait_answer(page, "#tchat", "#tq")
            page.locator("#stagebar").wait_for(timeout=60000)
        pulse(page.locator("#stagebar"), 1800)
        page.locator("#stagebar button.primary").click()   # apply
        time.sleep(1.5)

        # ---- ask ----
        beat(page, "Users ask on the Ask tab — pick the app "
                   "on the rail", 2.5)
        page.click("#tab-ask")
        node = page.locator('.anode[data-app="cart-svc"]').first
        node.wait_for(timeout=15000)
        pulse(node, 1600)
        node.click()
        # picking a node opens the switch-focus modal — confirm it
        page.locator("#m-yes").wait_for(timeout=10000)
        page.locator("#m-yes").click()
        time.sleep(0.8)

        beat(page, "Recorded knowledge answers straight — "
                   "commands stay verbatim and copyable", 3)
        page.fill("#q", "how do I restart cart-svc")
        page.press("#q", "Enter")
        wait_answer(page, "#chat", "#q")
        pulse(page.locator("#chat .ans").last, 2200)
        time.sleep(2.5)

        beat(page, "Ask about relationships — mentions, shared "
                   "infra, indirect paths", 3)
        page.fill("#q", "is cart-svc connected to app1?")
        page.press("#q", "Enter")
        wait_answer(page, "#chat", "#q")
        badge = page.locator(".infer-badge").last
        try:
            badge.wait_for(timeout=8000)
            pulse(badge, 2200)
        except Exception:
            pulse(page.locator("#chat .ans").last, 2000)
        time.sleep(2.5)

        beat(page, "Thin record? It reasons from org convention — "
                   "always marked amber, never dressed as fact", 3.5)
        page.fill("#q", "where do its logs live")
        page.press("#q", "Enter")
        wait_answer(page, "#chat", "#q")
        inf = page.locator(".inferred").last
        try:
            inf.wait_for(timeout=8000)
            pulse(inf, 2400)
        except Exception:
            pulse(page.locator("#chat .ans").last, 2000)
        time.sleep(3)

        # ---- knowledge ----
        beat(page, "The Knowledge tab shows the raw record "
                   "behind every answer", 2.5)
        page.click("#tab-know")
        time.sleep(2.5)

        beat(page, "docker compose up — every knob is a GONNA_* "
                   "env var; facts vs inference is always visible",
             4)
    finally:
        json.dump(CUTS, open(f"{OUT}/cuts.json", "w"))
        json.dump(CAPTIONS, open(f"{OUT}/captions.json", "w"))
        ctx.close()
        browser.close()
        pw.stop()
    cleanup()


if __name__ == "__main__":
    run()
