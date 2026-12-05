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
- narration: voice-over for the demo video, under <MAX_NARRATION_WORDS> words, describing
  what happens in the steps, in the same order.
- steps: how to demo the feature in the browser. Allowed actions only:
    {"action": "click", "target": "<testid>", "nth": 0}
    {"action": "type", "target": "<testid>", "text": "..."}
    {"action": "wait", "ms": 1000}
  - "target" must be a data-testid from section 2, spelled exactly. For a pattern such as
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
    To show a particular question, answer the ones before it and stop on it.
  - Take the shortest path to the feature, at most <MAX_STEPS> steps. Only add a wait where
    the viewer needs time to see something.
  - The last step must always be a wait (1000-2000 ms) on the result."""


def build_prompt(release):
    """The user prompt: commits + diffs, the testid list, the source, then the task."""
    parts = [f"# Release {release['from']} -> {release['to']}", ""]

    parts += ["## 1. Commits in this release (oldest first, only changes inside quiz-app/)", ""]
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

    parts += [
        f"## 2. data-testids in the app at {release['to']}",
        "Format: testid | file:line | the line it appears on. [NEW] = added in this release.",
        "",
    ]
    for t in release["testids"]:
        new = "[NEW] " if t["new"] else ""
        parts.append(f"- {new}{t['testid']} | {t['file']}:{t['line']} | {t['snippet']}")
    parts.append("")

    parts += [f"## 3. Source at {release['to']}", ""]
    for path, text in release["source"].items():
        parts += [f"### {path}", "```", text.rstrip(), "```", ""]

    task = (
        TASK.replace("<MAX_STEPS>", str(MAX_STEPS))
        .replace("<MAX_NARRATION_WORDS>", str(MAX_NARRATION_WORDS))
        .replace("<MAX_LEAD_FEATURES>", str(MAX_LEAD_FEATURES))
    )
    parts += ["## 4. Your task", "", task]
    return "\n".join(parts)


def parse_json(raw):
    """Parse the reply, tolerating a ```json fence around it."""
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    plan = json.loads(text)
    if not isinstance(plan, dict):
        raise ValueError("the reply is JSON but not an object")
    return plan


def ask_gemini(prompt, llm_dir):
    """Call Gemini (JSON output). If the reply is not valid JSON, retry once."""
    if not config.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set. Add it to the .env file in the project root.")
    client = genai.Client(api_key=config.GEMINI_API_KEY)

    for attempt in (1, 2):
        print(f"Asking {config.GEMINI_MODEL} (attempt {attempt})...")
        try:
            response = client.models.generate_content(
                model=config.GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                ),
            )
        except errors.APIError as e:
            raise RuntimeError(f"Gemini API error {e.code}: {e.message}")

        raw = response.text or ""
        (llm_dir / f"reply-{attempt}.txt").write_text(raw, encoding="utf-8")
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
        if words >= MAX_NARRATION_WORDS:
            problems.append(f"narration has {words} words (must be under {MAX_NARRATION_WORDS})")
        for sha in f.get("source_commits") or []:
            match = find_commit(sha, commits)
            if match:
                accounted.add(match)
            else:
                problems.append(f"source commit {sha!r} is not in this release")

        steps = f.get("steps")
        if not isinstance(steps, list) or not steps:
            problems.append("has no steps")
            steps = []
        if len(steps) > MAX_STEPS:
            problems.append(f"has {len(steps)} steps (max {MAX_STEPS})")
        for n, step in enumerate(steps, start=1):
            problems += [f"step {n}: {p}" for p in check_step(step, is_testid)]
        if steps and isinstance(steps[-1], dict) and steps[-1].get("action") != "wait":
            problems.append("last step should be a wait on the result")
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

    prompt = build_prompt(release)
    (llm_dir / "prompt.txt").write_text(
        f"=== SYSTEM ===\n{SYSTEM_PROMPT}\n\n=== USER ===\n{prompt}\n", encoding="utf-8"
    )

    reply = ask_gemini(prompt, llm_dir)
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
