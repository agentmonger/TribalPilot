# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""TribalPilot demo recorder — drives the live UI on :8200 via Playwright
and records the viewport to demo-take/*.webm.

Run with the container up (docker compose up -d):
    python scripts/record_demo.py

Captions are injected as a bottom bar (like PokerPilot); each one is
timestamped into demo-take/captions.json so finish_demo.py can lay a
TTS narration track over the take. Blocking LLM waits are bracketed
with dead() → cuts.json → trimmed out by finish_demo.py.

TRIBALPILOT_DEMO_URL overrides the base (default http://localhost:8200).
The demo app (cart-svc) is deleted via the API after the take so the
registry stays clean.
"""
import json
import os
import subprocess
import time
import urllib.request
from contextlib import contextmanager

from playwright.sync_api import sync_playwright

BASE = os.environ.get("TRIBALPILOT_DEMO_URL", "http://localhost:8200")
OUT = "demo-take"
W, H = 1280, 720
DEMO_USER = "demo@tribalpilot.local"
DEMO_PW = "demo-pass-123"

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


# amber ring — re-queries the SELECTOR every frame, so re-rendered
# elements (map redraws, answer streaming, chat auto-scroll) can't
# strand it on stale coordinates; takes the last match so `.ans`
# pulses land on the newest answer
FOCUS_JS = """([sel, ms]) => {
  const ring = document.createElement('div');
  ring.style.cssText = 'position:fixed;z-index:99998;pointer-events:none;'
    + 'border-radius:12px;'
    + 'box-shadow:0 0 0 3px rgba(251,191,36,.95),0 0 22px rgba(251,191,36,.5);'
    + 'opacity:0;transition:opacity .2s ease-out';
  document.body.appendChild(ring);
  let alive = true;
  const place = () => {
    if (!alive) return;
    const els = document.querySelectorAll(sel);
    const el = els.length ? els[els.length - 1] : null;
    if (el) {
      const r = el.getBoundingClientRect();
      if (r.width || r.height) {
        ring.style.left = (r.left - 5) + 'px';
        ring.style.top = (r.top - 5) + 'px';
        ring.style.width = (r.width + 10) + 'px';
        ring.style.height = (r.height + 10) + 'px';
      }
    }
    requestAnimationFrame(place);
  };
  requestAnimationFrame(place);
  requestAnimationFrame(() => { ring.style.opacity = '1'; });
  setTimeout(() => {
    alive = false;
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


def pulse(page, sel, ms=1600):
    try:
        page.evaluate(FOCUS_JS, [sel, ms])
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


def _seed(code):
    """Run a Store snippet inside the container — there is no
    public signup, so demo state can only be created server-side."""
    subprocess.run(["docker", "compose", "exec", "-T", "tribalpilot",
                    "python", "-c", code], check=True)


def seed():
    """Provision the demo account as the *editor* of cart-svc under
    the payments project — matching the story the take narrates.
    Forced-change flag cleared so the login isn't blocked."""
    _seed("from tribalpilot.store import Store\n"
          "s=Store('/data/tribalpilot.db')\n"
          f"s.provision_user({DEMO_USER!r})\n"
          f"s.set_password({DEMO_USER!r},{DEMO_PW!r})\n"
          "s.add_app('cart-svc',project='payments')\n"
          f"s.set_member('cart-svc',{DEMO_USER!r},'editor')\n")


def cleanup():
    """Delete the demo app + account so the registry stays clean —
    straight SQL, since an editor can't delete via the API."""
    try:
        _seed("from tribalpilot.store import Store\n"
              "s=Store('/data/tribalpilot.db')\n"
              "s.delete_app('cart-svc')\n"
              "s.db.execute('DELETE FROM app_members WHERE username=?'"
              f",({DEMO_USER!r},))\n"
              "s.db.execute('DELETE FROM users WHERE username=?'"
              f",({DEMO_USER!r},))\n")
        print("cleaned up cart-svc + demo account")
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
    seed()

    try:
        # ---- title ----
        page.goto(BASE)
        beat(page, "TribalPilot — an ops assistant that learns your apps, "
                   "on the LLM you choose — Ollama, OpenAI, or Claude", 4)

        # ---- the structure, narrated over the map ----
        beat(page, "It starts with structure — the admin creates "
                   "projects and assigns an owner", 3.5)
        pulse(page, "#psel-ask", 1800)
        page.locator("#psel-ask").select_option("payments")
        time.sleep(2)
        beat(page, "Apps group into project neighborhoods — pick one "
                   "and its cluster lights up", 3.5)
        page.locator("#psel-ask").select_option("")
        time.sleep(1.5)
        beat(page, "The owner registers apps under the project and "
                   "assigns editors — they're the ones who teach", 3.5)

        # ---- teach ----
        beat(page, "The editor logs in — Teach shows the apps "
                   "allocated to them", 2)
        page.click("#tab-feed")                       # nav link → /teach
        page.locator("#userbox .ubtn").click()        # 'log in'
        page.fill("#lu", DEMO_USER)
        page.fill("#lp", DEMO_PW)
        page.locator("#authov button.primary").click()
        node = page.locator('.mapnode[data-app="cart-svc"]').first
        node.wait_for(timeout=15000)
        node.click()
        page.locator("#nmenu button").first.click()   # 💬 teach cart-svc
        # #tchat starts empty (zero-size → "hidden" to playwright);
        # the overlay itself is the reliable signal it opened
        page.locator("#chatov-feed:not(.hidden)").wait_for(timeout=15000)
        pulse(page, "#chatov-feed .panel", 1800)
        time.sleep(1)

        beat(page, "Chat, attach a file, or paste a link — a "
                   "Confluence page, a GitHub repo — it reads "
                   "those too", 3.5)
        pulse(page, "#tattach-btn", 1800)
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
        pulse(page, "#tchat .ans", 2000)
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
        pulse(page, "#stagebar", 1800)
        page.locator("#stagebar button.primary").click()   # apply
        time.sleep(1.5)

        # ---- ask ----
        beat(page, "Once it's trained, anyone asks on the Ask tab — "
                   "no login needed", 2.5)
        page.keyboard.press("Escape")               # close the teach
        page.locator("#chatov-feed").wait_for(state="hidden",
                                               timeout=5000)      #  overlay
        page.click("#tab-ask")                        # nav link → /
        node = page.locator('.mapnode[data-app="cart-svc"]').first
        node.wait_for(timeout=15000)
        pulse(page, '.mapnode[data-app="cart-svc"]', 1600)
        node.click()
        page.locator("#nmenu button").first.click()   # 💬 ask cart-svc
        page.locator("#chatov-ask:not(.hidden)").wait_for(timeout=10000)
        time.sleep(0.8)

        beat(page, "Recorded knowledge answers straight — "
                   "commands stay verbatim and copyable", 3)
        page.fill("#q", "how do I restart cart-svc")
        page.press("#q", "Enter")
        wait_answer(page, "#chat", "#q")
        pulse(page, "#chat .ans", 2200)
        time.sleep(2.5)

        beat(page, "Ask about relationships — mentions, shared "
                   "infra, indirect paths", 3)
        page.fill("#q", "is cart-svc connected to app1?")
        page.press("#q", "Enter")
        wait_answer(page, "#chat", "#q")
        badge = page.locator(".infer-badge").last
        try:
            badge.wait_for(timeout=8000)
            pulse(page, ".infer-badge", 2200)
        except Exception:
            pulse(page, "#chat .ans", 2000)
        time.sleep(2.5)

        beat(page, "Thin record? It reasons from org convention — "
                   "always marked amber, never dressed as fact", 3.5)
        page.fill("#q", "where do its logs live")
        page.press("#q", "Enter")
        wait_answer(page, "#chat", "#q")
        inf = page.locator(".inferred").last
        try:
            inf.wait_for(timeout=8000)
            pulse(page, ".inferred", 2400)
        except Exception:
            pulse(page, "#chat .ans", 2000)
        time.sleep(3)

        # ---- knowledge ----
        beat(page, "The Knowledge tab shows the raw record "
                   "behind every answer", 2.5)
        page.keyboard.press("Escape")               # close ask overlay
        page.locator("#chatov-ask").wait_for(state="hidden",
                                             timeout=5000)
        page.click("#tab-know")                       # → /knowledge
        page.locator("#ksel").wait_for(timeout=15000)
        page.locator("#ksel").select_option("cart-svc")
        time.sleep(2)

        beat(page, "docker compose up — every knob is a TRIBALPILOT_* "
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
