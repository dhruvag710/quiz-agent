"""Asks Gemini which user-facing features a release contains, and how to demo each one.

One Gemini call with JSON output. The reply is then validated: every demo step must use
an allowed action and a data-testid that really exists in the released app.
"""

import json
import re

from google import genai
from google.genai import errors, types

from . import config
from .git_reader import testid_checker

ALLOWED_ACTIONS = {"click", "type", "wait"}
MAX_STEPS = 25
MAX_NARRATION_WORDS = 45
MAX_LEAD_FEATURES = 3
WORDS_PER_SECOND = 2.5  # speaking speed of the voice-over
SECONDS_PER_ACTION = 1.2  # a recorded click or type step: cursor move + pause (see recorder.py)
START_SECONDS = 0.7  # the recording shows the start screen briefly before the first step
FEATURE_FIELDS = ["id", "emoji", "title", "tier", "summary", "narration", "source_commits", "steps"]

SYSTEM_PROMPT = """\
You help write the product-update email for a small quiz web app used by teachers.
For each release you get the git commits (with diffs), the data-testid attributes in the app,
and the app's source code. You decide which changes are user-facing features and plan a short
browser demo for each one. Reply with JSON only."""

TASK = """\
List the user-facing features in this release and plan a demo for each one.

Return JSON with exactly this shape:
{
  "features": [
    {
      "id": "short-kebab-case-id",
      "emoji": "one emoji",
      "title": "Short title, at most 6 words",
      "tier": "lead" or "more",
      "summary": "...",
      "narration": "...",
      "source_commits": ["<short sha>"],
      "steps": [ ... ]
    }
  ],
  "skipped": [{"commit": "<short sha>", "reason": "..."}]
}

Rules:
- Only user-facing changes become features. Refactors and internal changes go in "skipped"
  with a one-line reason. Every commit listed above must appear exactly once: either in a
  feature's "source_commits" or in "skipped".
- tier: "lead" for the most visible features (at most <MAX_LEAD_FEATURES>); "more" for the rest.
- summary: 2-3 plain sentences for teachers: what it does and how to use it.
  No technical words (testid, commit, JSON, refactor, API, ...).
- narration: voice-over for the demo video. Describe only what the steps actually show, in the
  same order. Do not mention anything the steps don't do. Match its length to the demo: aim for
  about <WORDS_PER_SECOND> words per second of demo. The demo takes about <SECONDS_PER_ACTION>
  seconds per click or type step, plus its waits. So a demo of a few steps gets one short
  sentence, and a long demo (20 steps or so) gets a longer narration of 35-44 words.
  Always under <MAX_NARRATION_WORDS> words.
- steps: how to demo the feature in the browser, following the step rules below.

"""

# Shared by the planning prompt and the repair prompt.
STEP_RULES = """\
Step rules:
- Allowed actions only:
    {"action": "click", "target": "<testid>", "nth": 0}
    {"action": "type", "target": "<testid>", "text": "..."}
    {"action": "wait", "ms": 1000}
- "target" must be a data-testid from the list above, spelled exactly. For a pattern such as
  option-${i}, use a concrete value (option-0, option-1, ...).
- "nth" is optional. Use it only for a testid that appears more than once on the page
  (0 = the first one).
- Every recording starts from a fresh page load on the start screen. Include every step
  needed to reach the feature (e.g. pick a subject, press Start, answer each question and
  press Next). Use the source code to get this right: what is on each screen, when buttons
  appear, and how many questions a round has.
- Answer buttons depend on the question type. A multiple-choice question (no "type", or
  "type": "mcq") has option-0 to option-3. A True/False question ("type": "truefalse") has
  only option-true and option-false: option-0 does not exist on it.
- A round asks the chosen subject's questions in the same order as in questions.json.
  Walk through that subject's list one question at a time: click a button that exists for
  that question's type, then click next-btn (it only appears after an answer is picked).
- The demo must END by showing the feature's result. For example: for a new question type,
  answer one such question and wait on the feedback; for a new screen, open it and wait on
  it; for a new choice, make it and show where it takes effect.
- Take the shortest path to that result, at most <MAX_STEPS> steps. Only add a wait where
  the viewer needs time to see something.
- The last step must always be a wait (1000-2000 ms) on the result."""

REPAIR_SYSTEM_PROMPT = """\
You fix browser demo scripts for a small quiz web app. A demo failed while it was being
recorded. You get the steps, the error, and what was on screen at that moment.
Reply with JSON only."""


def fill_limits(text):
    return (
        text.replace("<MAX_STEPS>", str(MAX_STEPS))
        .replace("<MAX_NARRATION_WORDS>", str(MAX_NARRATION_WORDS))
        .replace("<WORDS_PER_SECOND>", str(WORDS_PER_SECOND))
        .replace("<SECONDS_PER_ACTION>", str(SECONDS_PER_ACTION))
        .replace("<MAX_LEAD_FEATURES>", str(MAX_LEAD_FEATURES))
    )


def format_testids(release):
    lines = [
        f"## data-testids in the app at {release['to']}",
        "Format: testid | file:line | the line it appears on. [NEW] = added in this release.",
        "",
    ]
    for t in release["testids"]:
        new = "[NEW] " if t["new"] else ""
        lines.append(f"- {new}{t['testid']} | {t['file']}:{t['line']} | {t['snippet']}")
    return lines + [""]


def format_source(release):
    lines = [f"## Source at {release['to']}", ""]
    for path, text in release["source"].items():
        lines += [f"### {path}", "```", text.rstrip(), "```", ""]
    return lines


def build_prompt(release):
    """The user prompt: commits + diffs, the testid list, the source, then the task."""
    parts = [f"# Release {release['from']} -> {release['to']}", ""]

    parts += ["## Commits in this release (oldest first, only changes inside quiz-app/)", ""]
    for c in release["commits"]:
        parts += [
            f"### Commit {c['sha']}: {c['subject']}",
            c["body"] or "(no description)",
            "",
            "```diff",
            c["diff"],
            "```",
            "",
        ]

    parts += format_testids(release)
    parts += format_source(release)
    parts += ["## Your task", "", fill_limits(TASK + STEP_RULES)]
    return "\n".join(parts)


def build_repair_prompt(release, feature, steps, failed_index, error, visible):
    """Prompt asking for corrected steps after a step failed during recording."""
    parts = [
        f"# Fix a demo of the quiz app at {release['to']}",
        "",
        f"Feature: {feature.get('title')} ({feature.get('id')})",
        f"Narration spoken over the video: {feature.get('narration')}",
        "",
        "## Steps that were played",
    ]
    parts += [f"{n}. {json.dumps(s)}" for n, s in enumerate(steps, start=1)]
    parts += [
        "",
        "## What went wrong",
        f"Step {failed_index + 1} failed: {json.dumps(steps[failed_index])}",
        f"Error: {error}",
        "",
        "## data-testids visible on screen when it failed (with their text)",
    ]
    parts += [f"- {v}" for v in visible] or ["(none)"]
    parts.append("")
    parts += format_testids(release)
    parts += format_source(release)
    parts += [
        "## Your task",
        "",
        "Return corrected steps for the same demo, so they work from a fresh page load and still",
        "match the narration. Work out why the step failed (where was the app at that point?).",
        'Return JSON with exactly this shape: {"steps": [ ... ]}',
        "",
        fill_limits(STEP_RULES),
    ]
    return "\n".join(parts)


def parse_json(raw):
    """Parse the reply, tolerating a ```json fence around it."""
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    plan = json.loads(text)
    if not isinstance(plan, dict):
        raise ValueError("the reply is JSON but not an object")
    return plan


def ask_gemini(system, prompt, llm_dir, prefix=""):
    """Call Gemini (JSON output). If the reply is not valid JSON, retry once.

    Saves <prefix>prompt.txt and <prefix>reply-<attempt>.txt in llm_dir.
    """
    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set. Add it to the .env file in the project root.")
    client = genai.Client(api_key=config.GEMINI_API_KEY)
    (llm_dir / f"{prefix}prompt.txt").write_text(
        f"=== SYSTEM ===\n{system}\n\n=== USER ===\n{prompt}\n", encoding="utf-8"
    )

    for attempt in (1, 2):
        print(f"Asking {config.GEMINI_MODEL} (attempt {attempt})...")
        try:
            response = client.models.generate_content(
                model=config.GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                ),
            )
        except errors.APIError as e:
            raise RuntimeError(f"Gemini API error {e.code}: {e.message}")
        except Exception as e:  # network problems: no internet, DNS, timeouts
            raise RuntimeError(f"Could not reach Gemini: {type(e).__name__}: {e}")

        raw = response.text or ""
        (llm_dir / f"{prefix}reply-{attempt}.txt").write_text(raw, encoding="utf-8")
        usage = response.usage_metadata
        if usage:
            print(f"  {usage.prompt_token_count} prompt tokens, {usage.candidates_token_count} reply tokens")

        try:
            return parse_json(raw)
        except ValueError as e:  # json.JSONDecodeError is a ValueError too
            print(f"  The reply was not valid JSON: {e}")
            if attempt == 1:
                print("  Retrying once.")

    raise RuntimeError(f"Gemini did not return valid JSON after 2 tries. Raw replies are in {llm_dir}")


def find_commit(sha, commits):
    """Match a sha from the reply to a commit in the release (by prefix)."""
    sha = str(sha).strip()
    if len(sha) < 4:
        return None
    return next((c["sha"] for c in commits if c["sha"].startswith(sha) or sha.startswith(c["sha"])), None)


def check_step(step, is_testid):
    """Problems with one demo step (empty list = OK)."""
    if not isinstance(step, dict):
        return ["is not an object"]
    action = step.get("action")
    if action not in ALLOWED_ACTIONS:
        return [f"action {action!r} is not allowed (use click, type or wait)"]

    problems = []
    if action in ("click", "type"):
        target = step.get("target")
        if not is_testid(target):
            problems.append(f"target {target!r} is not a real data-testid")
        nth = step.get("nth", 0)
        if not isinstance(nth, int) or isinstance(nth, bool) or nth < 0:
            problems.append(f"nth must be a whole number >= 0, got {nth!r}")
    if action == "type" and not isinstance(step.get("text"), str):
        problems.append('a "type" step needs "text"')
    if action == "wait":
        ms = step.get("ms")
        if not isinstance(ms, (int, float)) or isinstance(ms, bool) or not 0 < ms <= 10_000:
            problems.append(f"ms must be between 1 and 10000, got {ms!r}")
    return problems


def validate_steps(steps, is_testid):
    """Problems with a whole steps list (empty list = OK)."""
    if not isinstance(steps, list) or not steps:
        return ["has no steps"]
    problems = []
    if len(steps) > MAX_STEPS:
        problems.append(f"has {len(steps)} steps (max {MAX_STEPS})")
    for n, step in enumerate(steps, start=1):
        problems += [f"step {n}: {p}" for p in check_step(step, is_testid)]
    if isinstance(steps[-1], dict) and steps[-1].get("action") != "wait":
        problems.append("last step should be a wait on the result")
    return problems


def demo_seconds(steps):
    """Rough length of the recorded demo, to check the narration fits."""
    seconds = START_SECONDS
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict):
            continue
        if step.get("action") == "wait":
            ms = step.get("ms")
            seconds += ms / 1000 if isinstance(ms, (int, float)) else 0
        else:
            seconds += SECONDS_PER_ACTION
    return seconds


def validate(plan, release):
    """Adds a "problems" list to each feature, and release-level "problems" to the plan."""
    is_testid = testid_checker(release["testids"])
    commits = release["commits"]
    accounted = set()

    for f in plan["features"]:
        problems = []
        missing = [k for k in FEATURE_FIELDS if k not in f]
        if missing:
            problems.append(f"missing fields: {', '.join(missing)}")
        if f.get("tier") not in ("lead", "more"):
            problems.append(f'tier must be "lead" or "more", got {f.get("tier")!r}')
        words = len(str(f.get("narration", "")).split())
        seconds = demo_seconds(f.get("steps"))
        fit = round(WORDS_PER_SECOND * seconds)
        target = min(fit, MAX_NARRATION_WORDS - 1)
        if words >= MAX_NARRATION_WORDS:
            problems.append(f"narration has {words} words (must be under {MAX_NARRATION_WORDS})")
        elif words > fit + 3:  # a little slack: the estimate is rough
            problems.append(f"narration has {words} words, but the demo is about {seconds:.0f} s (~{fit} words fit)")
        elif words < target / 2:
            problems.append(f"narration has only {words} words for a demo of about {seconds:.0f} s (aim for ~{target})")
        for sha in f.get("source_commits") or []:
            match = find_commit(sha, commits)
            if match:
                accounted.add(match)
            else:
                problems.append(f"source commit {sha!r} is not in this release")

        problems += validate_steps(f.get("steps"), is_testid)
        f["problems"] = problems

    release_problems = []
    leads = sum(1 for f in plan["features"] if f.get("tier") == "lead")
    if leads > MAX_LEAD_FEATURES:
        release_problems.append(f"{leads} features are \"lead\" (max {MAX_LEAD_FEATURES})")
    for s in plan["skipped"]:
        match = find_commit(s.get("commit"), commits)
        if match:
            accounted.add(match)
        else:
            release_problems.append(f"skipped commit {s.get('commit')!r} is not in this release")
    for c in commits:
        if c["sha"] not in accounted:
            release_problems.append(f"commit {c['sha']} ({c['subject']}) is neither a feature nor skipped")
    plan["problems"] = release_problems


def make_plan(release):
    """Ask Gemini, validate the reply, and save everything under out/<to-tag>/."""
    out_dir = config.OUT_DIR / release["to"].replace("/", "-")
    llm_dir = out_dir / "llm"
    llm_dir.mkdir(parents=True, exist_ok=True)
    for old in llm_dir.glob("reply-*.txt"):  # don't mix replies from an earlier run
        old.unlink()

    reply = ask_gemini(SYSTEM_PROMPT, build_prompt(release), llm_dir)
    features = reply.get("features")
    skipped = reply.get("skipped")
    plan = {
        "release": {
            "from": release["from"],
            "to": release["to"],
            "commits": [{"sha": c["sha"], "subject": c["subject"]} for c in release["commits"]],
        },
        "model": config.GEMINI_MODEL,
        "features": [f for f in features if isinstance(f, dict)] if isinstance(features, list) else [],
        "skipped": [s for s in skipped if isinstance(s, dict)] if isinstance(skipped, list) else [],
    }
    validate(plan, release)

    plan_path = out_dir / "plan.json"
    plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    plan["saved_to"] = plan_path
    return plan


def repair_steps(release, feature, steps, failed_index, error, visible, llm_dir):
    """Ask Gemini for corrected steps after a recording failed. Returns them, or None."""
    prompt = build_repair_prompt(release, feature, steps, failed_index, error, visible)
    try:
        reply = ask_gemini(REPAIR_SYSTEM_PROMPT, prompt, llm_dir, prefix=f"repair-{feature['id']}-")
    except RuntimeError as e:
        print(f"  Repair failed: {e}")
        return None
    new_steps = reply.get("steps")
    problems = validate_steps(new_steps, testid_checker(release["testids"]))
    if problems:
        print("  The repaired steps are not valid:")
        for p in problems:
            print(f"    ✗ {p}")
        return None
    return new_steps


def print_summary(plan):
    subjects = {c["sha"]: c["subject"] for c in plan["release"]["commits"]}

    print(f"\nFeatures ({len(plan['features'])})")
    for f in plan["features"]:
        commits = ", ".join(map(str, f.get("source_commits") or []))
        print(f"  {f.get('emoji', '')}  {f.get('title', '(no title)')}")
        print(f"      tier: {f.get('tier')}   steps: {len(f.get('steps') or [])}   commits: {commits}")

    print(f"\nSkipped ({len(plan['skipped'])})")
    for s in plan["skipped"]:
        sha = s.get("commit")
        subject = subjects.get(find_commit(sha, plan["release"]["commits"]) or "", "")
        print(f"  {sha}  {subject}")
        print(f"      reason: {s.get('reason')}")

    problems = [f"{f.get('id', '?')}: {p}" for f in plan["features"] for p in f["problems"]]
    problems += plan["problems"]
    if problems:
        print(f"\nValidation: {len(problems)} problem(s)")
        for p in problems:
            print(f"  ✗ {p}")
    else:
        print("\nValidation: OK. Every step uses an allowed action and a real data-testid.")

    print(f"\nSaved {plan['saved_to'].relative_to(config.ROOT)} (prompt and raw reply in llm/)")
