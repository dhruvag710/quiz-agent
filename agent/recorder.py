"""Records a demo video of every feature in out/<tag>/plan.json.

The app runs exactly as released: the tag is checked out into a temporary git worktree and
served by uvicorn on a free port. Playwright (headless Chromium) plays each feature's steps
with a visible cursor. If a step fails, Gemini is asked once for corrected steps.
"""

import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from . import config, git_reader, media, planner

VIEWPORT = {"width": 960, "height": 540}
STEP_TIMEOUT_MS = 4000  # how long a step waits for its element before it fails
PAUSE_AFTER_ACTION_MS = 500  # let the viewer see what each click did
START_PAUSE_MS = 700  # show the start screen before the first action
TYPE_DELAY_MS = 80

# Headless recordings have no mouse cursor: draw a dot that follows the mouse, with a click ripple.
CURSOR_JS = """
(() => {
  const install = () => {
    if (document.getElementById('demo-cursor')) return;
    const style = document.createElement('style');
    style.textContent = `
      #demo-cursor { position: fixed; left: 0; top: 0; width: 20px; height: 20px;
        margin: -10px 0 0 -10px; border-radius: 50%; background: rgba(17, 24, 39, 0.55);
        border: 2px solid #fff; box-shadow: 0 1px 6px rgba(0, 0, 0, 0.35);
        pointer-events: none; z-index: 2147483647; transform: translate(-100px, -100px);
        transition: width .1s, height .1s, margin .1s; }
      #demo-cursor.down { width: 14px; height: 14px; margin: -7px 0 0 -7px; }
      .demo-ripple { position: fixed; width: 44px; height: 44px; margin: -22px 0 0 -22px;
        border-radius: 50%; border: 3px solid rgba(79, 70, 229, 0.8); pointer-events: none;
        z-index: 2147483646; animation: demo-ripple .5s ease-out forwards; }
      @keyframes demo-ripple { from { transform: scale(.3); opacity: 1; }
                               to { transform: scale(1.4); opacity: 0; } }`;
    document.head.appendChild(style);
    const dot = document.createElement('div');
    dot.id = 'demo-cursor';
    document.body.appendChild(dot);
    addEventListener('mousemove', (e) => {
      dot.style.transform = `translate(${e.clientX}px, ${e.clientY}px)`;
    }, true);
    addEventListener('mousedown', (e) => {
      dot.classList.add('down');
      const ripple = document.createElement('div');
      ripple.className = 'demo-ripple';
      ripple.style.left = e.clientX + 'px';
      ripple.style.top = e.clientY + 'px';
      document.body.appendChild(ripple);
      setTimeout(() => ripple.remove(), 600);
    }, true);
    addEventListener('mouseup', () => dot.classList.remove('down'), true);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install);
  else install();
})();
"""

# What is on screen right now: every visible data-testid, with its text (for the repair prompt).
# Containers that hold other testids get no text, so the page isn't repeated.
VISIBLE_TESTIDS_JS = """
() => [...document.querySelectorAll('[data-testid]')]
  .filter((el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden')
  .map((el) => {
    const container = el.querySelector('[data-testid]') !== null;
    const text = container ? '' : (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 60);
    return el.dataset.testid + (el.disabled ? ' (disabled)' : '') + (text ? `: "${text}"` : '');
  })
"""


class StepFailed(Exception):
    pass


# ---------- Running the released app ----------

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_health(url, server, log_path, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"The app server stopped:\n{log_path.read_text(errors='replace')[-1000:]}")
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if json.load(response).get("ok"):
                    return
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    raise RuntimeError(f"The app did not answer {url} within {timeout} s")


@contextmanager
def released_app(tag):
    """Serve quiz-app exactly as released at `tag`. Yields the base URL; always cleans up."""
    tmp = Path(tempfile.mkdtemp(prefix="quiz-release-"))
    worktree = tmp / "repo"
    log_path = tmp / "server.log"
    server = None
    log = None
    try:
        git_reader.git("worktree", "add", "--detach", str(worktree), tag)
        port = free_port()
        log = open(log_path, "w")
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server:app", "--port", str(port)],
            cwd=worktree / "quiz-app",
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        url = f"http://127.0.0.1:{port}/"
        wait_for_health(url + "api/health", server, log_path)
        print(f"Serving {tag} from a temporary worktree at {url}")
        yield url
    finally:
        if server:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
        if log:
            log.close()
        try:
            git_reader.git("worktree", "remove", "--force", str(worktree))
        except RuntimeError:
            git_reader.git("worktree", "prune")
        shutil.rmtree(tmp, ignore_errors=True)


# ---------- Playing the steps ----------

class Cursor:
    """Moves the mouse smoothly, so the cursor dot glides like a person's hand."""

    def __init__(self, page, x=480, y=470):
        self.page, self.x, self.y = page, x, y
        page.mouse.move(x, y)

    def move_to(self, x, y):
        distance = ((x - self.x) ** 2 + (y - self.y) ** 2) ** 0.5
        frames = int(min(36, max(12, distance / 15)))  # roughly 0.25 to 0.7 s
        for i in range(1, frames + 1):
            t = i / frames
            ease = t * t * (3 - 2 * t)  # smoothstep: slow start, slow stop
            self.page.mouse.move(self.x + (x - self.x) * ease, self.y + (y - self.y) * ease)
            self.page.wait_for_timeout(16)
        self.x, self.y = x, y


def play_step(page, cursor, step):
    action = step.get("action")
    if action == "wait":
        page.wait_for_timeout(step.get("ms", 1000))
        return
    if action not in ("click", "type"):
        raise StepFailed(f"action {action!r} is not allowed")

    target, nth = step.get("target"), step.get("nth", 0)
    element = page.locator(f'[data-testid="{target}"]').nth(nth)
    try:
        element.wait_for(state="visible", timeout=STEP_TIMEOUT_MS)
    except PlaywrightError:
        raise StepFailed(f'"{target}" (nth={nth}) was not visible within {STEP_TIMEOUT_MS // 1000} s')
    if element.is_disabled():
        raise StepFailed(f'"{target}" (nth={nth}) is visible but disabled')

    element.scroll_into_view_if_needed()
    box = element.bounding_box()
    cursor.move_to(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    element.click(timeout=STEP_TIMEOUT_MS)
    if action == "type":
        element.press_sequentially(step.get("text", ""), delay=TYPE_DELAY_MS)
    page.wait_for_timeout(PAUSE_AFTER_ACTION_MS)


def record_attempt(browser, url, steps, video_dir):
    """Play the steps once with video on. Returns (video path, seconds to trim, error or None)."""
    context = browser.new_context(
        viewport=VIEWPORT, record_video_dir=str(video_dir), record_video_size=VIEWPORT
    )
    context.add_init_script(CURSOR_JS)
    page = context.new_page()
    started = time.monotonic()  # the video starts when the page is created
    error = None
    try:
        page.goto(url, wait_until="load")
        cursor = Cursor(page)
        trim_start = time.monotonic() - started  # everything before this is page loading
        page.wait_for_timeout(START_PAUSE_MS)
        for index, step in enumerate(steps):
            try:
                play_step(page, cursor, step)
            except (StepFailed, PlaywrightError) as e:
                message = str(e).splitlines()[0]
                error = {"index": index, "message": message, "visible": page.evaluate(VISIBLE_TESTIDS_JS)}
                break
    finally:
        context.close()  # finishes writing the video file
    return Path(page.video.path()), trim_start, error


def record_feature(browser, url, feature, release, video_dir, llm_dir):
    """Record one feature. If a step fails, repair the steps once with Gemini and retry.

    Returns (status, video path, seconds to trim, error message).
    """
    steps = feature.get("steps") or []
    video, trim_start, error = record_attempt(browser, url, steps, video_dir)
    if not error:
        return "recorded", video, trim_start, None

    failed = f"step {error['index'] + 1} failed: {error['message']}"
    print(f"  {failed}")
    print(f"  On screen: {', '.join(v.split(':')[0] for v in error['visible'])}")
    print("  Asking Gemini for corrected steps.")
    new_steps = planner.repair_steps(
        release, feature, steps, error["index"], error["message"], error["visible"], llm_dir
    )
    if not new_steps:
        return "failed", None, None, f"{failed} (no valid repair)"

    feature["original_steps"] = steps
    feature["steps"] = new_steps
    print(f"  Retrying with {len(new_steps)} repaired steps...")
    video, trim_start, error = record_attempt(browser, url, new_steps, video_dir)
    if error:
        return "failed", None, None, f"after repair, step {error['index'] + 1} failed: {error['message']}"
    return "repaired", video, trim_start, None


# ---------- The whole release ----------

def relative(path):
    return Path(path).relative_to(config.ROOT).as_posix()


def record_release(to_ref):
    """Record every feature in out/<to_ref>/plan.json, make GIF + MP4, update plan.json."""
    out_dir = config.OUT_DIR / to_ref.replace("/", "-")
    plan_path = out_dir / "plan.json"
    if not plan_path.exists():
        raise RuntimeError(f"{relative(plan_path)} not found. Run `python -m agent plan --to {to_ref}` first.")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    release = git_reader.read_release(plan["release"]["from"], plan["release"]["to"])

    llm_dir = out_dir / "llm"
    media_dir = out_dir / "media"
    llm_dir.mkdir(parents=True, exist_ok=True)
    media_dir.mkdir(parents=True, exist_ok=True)
    for old in llm_dir.glob("repair-*.txt"):  # don't mix repairs from an earlier run
        old.unlink()
    # Feature ids can change between runs, so clear the old GIFs/MP4s instead of overwriting.
    if not media_dir.resolve().is_relative_to(config.OUT_DIR.resolve()):
        raise RuntimeError(f"Refusing to clear {media_dir}: it is not inside {config.OUT_DIR}")
    for old in media_dir.iterdir():
        if old.is_file():
            old.unlink()

    with tempfile.TemporaryDirectory(prefix="quiz-videos-", ignore_cleanup_errors=True) as work:
        work = Path(work)
        recordings = {}
        with released_app(plan["release"]["to"]) as url, sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for feature in plan["features"]:
                    print(f"\nRecording {feature['id']} ({len(feature.get('steps') or [])} steps)...")
                    recordings[feature["id"]] = record_feature(browser, url, feature, release, work, llm_dir)
                    print(f"  -> {recordings[feature['id']][0]}")
            finally:
                browser.close()

        for feature in plan["features"]:
            status, video, trim_start, error = recordings[feature["id"]]
            feature.update(status=status, error=error, gif=None, mp4=None, video_seconds=None)
            if status == "failed":
                continue
            print(f"\nMaking GIF and MP4 for {feature['id']}...")
            name = re.sub(r"[^\w-]", "-", feature["id"])
            try:
                result = media.make_media(video, trim_start, feature.get("narration", ""), media_dir, name, work)
            except RuntimeError as e:
                feature.update(status="failed", error=f"media: {e}")
                continue
            feature.update(
                gif=relative(result["gif"]),
                mp4=relative(result["mp4"]),
                video_seconds=round(result["video_seconds"], 1),
                mp4_seconds=round(result["mp4_seconds"], 1),
                gif_mb=round(result["gif_bytes"] / 1024 / 1024, 2),
                gif_fps=result["gif_fps"],
                voiceover=result["voice_error"] is None,
            )
            if result["voice_error"]:
                feature["voiceover_error"] = result["voice_error"]
                print(f"  No voice-over (edge-tts failed: {result['voice_error']}); MP4 has no audio.")

    plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return plan


def print_summary(plan):
    print(f"\nResults for {plan['release']['to']}")
    for f in plan["features"]:
        print(f"  {f.get('emoji', '')}  {f.get('title', f['id'])}")
        if f["status"] == "failed":
            print(f"      failed: {f['error']}")
            continue
        voice = "with voice-over" if f.get("voiceover") else "WITHOUT voice-over"
        print(
            f"      {f['status']} · video {f['video_seconds']} s · GIF {f['gif_mb']} MB ({f['gif_fps']} fps)"
            f" · MP4 {f['mp4_seconds']} s {voice}"
        )
    media_dir = config.OUT_DIR / plan["release"]["to"].replace("/", "-") / "media"
    print(f"\nFiles in {relative(media_dir)}/, plan.json updated.")
