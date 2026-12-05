"""Writes the product-update email for a release.

Gemini writes the words (one call, JSON output); a Jinja2 template lays them out as an
email-safe HTML draft, with each feature's GIF and a link to its narrated MP4.
"""

import json
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from . import config, git_reader, planner

PRODUCT = "Quiz App"
SENDER = "Quiz App Product Updates <product.updates@quizapp.example>"
RECIPIENT = "All Quiz App users"
GREETING = "Hi {{first_name}},"  # placeholder: the email tool fills in each user's name when sending
SIGNOFF = "Happy teaching,\nThe Quiz App team"
TEMPLATES = Path(__file__).parent / "templates"
NUMBER_WORDS = ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]

SYSTEM_PROMPT = """\
You write the monthly product-update email for Quiz App, a quiz web app.
The email goes to Quiz App's users: teachers and students. Reply with JSON only."""

TASK = """\
Write the text of the product-update email for these features. The readers are Quiz App
users (teachers and students): speak directly to them ("you can now..."), not about them.

Return JSON with exactly this shape:
{
  "subject": "...",
  "preheader": "...",
  "greeting": "...",
  "intro": "...",
  "summaries": [{"id": "<feature id>", "summary": "..."}],
  "sections": [{"heading": "...", "feature_ids": ["..."]}],
  "signoff": "..."
}

Style rules:
- subject: exactly "🚀 Product Updates: <MONTH> in <PRODUCT>".
- preheader: one short line (under 90 characters) shown after the subject in the inbox,
  naming the highlights.
- greeting: exactly "<GREETING>" (a placeholder: the email tool fills in each reader's
  name when sending, so keep it exactly as written).
- intro: one warm, conversational paragraph of 3-4 sentences that names the highlights in
  plain words, speaking directly to the reader. Open with a hook like "Another month, another
  drop". No hype words (such as exciting, amazing, game-changing, powerful, seamless,
  revolutionary) and no exclamation marks.
- summaries: one per feature. Rewrite the feature's summary above as 2-3 plain sentences
  speaking directly to the reader ("You can now..."): what it does and how to use it.
  Keep the facts, no hype words.
- Do NOT write "Let's get to it." anywhere: the template adds that line after the intro.
- sections: the "lead" features first, in one section with a heading like
  "<LEAD_WORD> features leading the drop" (there are <LEAD_COUNT> lead features; spell the
  number out). Any "more" features follow in one section with a short heading like
  "More in the quiz". Leave out a section that would be empty. Every feature id must appear
  in exactly one section.
- signoff: short, e.g. "Happy teaching,\\nThe Quiz App team"."""


def build_prompt(plan, month):
    features = [
        {key: f.get(key) for key in ("id", "emoji", "title", "tier", "summary")}
        for f in plan["features"]
    ]
    leads = sum(1 for f in features if f["tier"] == "lead")
    task = (
        TASK.replace("<MONTH>", month)
        .replace("<PRODUCT>", PRODUCT)
        .replace("<GREETING>", GREETING)
        .replace("<LEAD_COUNT>", str(leads))
        .replace("<LEAD_WORD>", NUMBER_WORDS[leads] if leads < len(NUMBER_WORDS) else str(leads))
    )
    return "\n".join([
        f"Product: {PRODUCT}",
        f"Release: {plan['release']['to']} ({month})",
        "",
        "Features in this release:",
        json.dumps(features, indent=2, ensure_ascii=False),
        "",
        task,
    ])


def fix_sections(sections, features):
    """Every feature id must be in exactly one section. Fix it here instead of asking again."""
    ids = [f["id"] for f in features]
    seen, fixed, fixes = set(), [], []
    for section in sections if isinstance(sections, list) else []:
        if not isinstance(section, dict):
            continue
        keep = []
        for fid in section.get("feature_ids") or []:
            if fid not in ids:
                fixes.append(f"removed unknown feature id {fid!r}")
            elif fid in seen:
                fixes.append(f"{fid} was in two sections; kept the first")
            else:
                seen.add(fid)
                keep.append(fid)
        if keep:
            fixed.append({"heading": section.get("heading") or "Updates", "feature_ids": keep})
    leftovers = [fid for fid in ids if fid not in seen]
    if leftovers:
        fixed.append({"heading": "More updates", "feature_ids": leftovers})
        fixes.append(f"put {', '.join(leftovers)} in a \"More updates\" section")
    return fixed, fixes


def check_text(text, month):
    """Fill in missing fields and check the style rules. Returns (text, fixes, warnings)."""
    fixes, warnings = [], []
    defaults = {
        "subject": f"🚀 Product Updates: {month} in {PRODUCT}",
        "preheader": "",
        "greeting": GREETING,
        "intro": "",
        "signoff": SIGNOFF,
    }
    for key, default in defaults.items():
        if not isinstance(text.get(key), str) or not text[key].strip():
            text[key] = default
            fixes.append(f"{key} was missing; used the default")

    if text["greeting"] != GREETING:  # the email tool needs the placeholder exactly as is
        fixes.append(f"greeting was {text['greeting']!r}; replaced with {GREETING!r}")
        text["greeting"] = GREETING

    without = re.sub(r"\s*Let['’]s get to it\.?", "", text["intro"], flags=re.IGNORECASE).strip()
    if without != text["intro"].strip():
        text["intro"] = without
        fixes.append("removed \"Let's get to it.\" from the intro (the template adds it)")
    if text["subject"] != defaults["subject"]:
        warnings.append(f"subject is not \"{defaults['subject']}\"")
    if "!" in text["intro"]:
        warnings.append("the intro has an exclamation mark")
    return text, fixes, warnings


def pick_summaries(summaries, features):
    """The email's (reader-facing) summary per feature id; falls back to the plan's summary."""
    given = {}
    for item in summaries if isinstance(summaries, list) else []:
        if isinstance(item, dict) and isinstance(item.get("summary"), str) and item["summary"].strip():
            given[item.get("id")] = item["summary"].strip()
    picked, fixes = {}, []
    for f in features:
        if f["id"] in given:
            picked[f["id"]] = given[f["id"]]
        else:
            picked[f["id"]] = f.get("summary", "")
            fixes.append(f"no email summary for {f['id']}; used the plan's summary")
    return picked, fixes


def media_link(path, out_dir):
    """Path of a media file relative to email.html, or None if it doesn't exist."""
    if not path or not (config.ROOT / path).exists():
        return None
    return (config.ROOT / path).relative_to(out_dir).as_posix()


def render(text, sections, summaries, plan, out_dir):
    features = {f["id"]: f for f in plan["features"]}
    rendered = []
    for section in sections:
        items = []
        for fid in section["feature_ids"]:
            f = features[fid]
            recorded = f.get("status") in ("recorded", "repaired")
            items.append({
                "emoji": f.get("emoji", ""),
                "title": f.get("title", fid),
                "summary": summaries[fid],
                "gif": media_link(f.get("gif"), out_dir) if recorded else None,
                "mp4": media_link(f.get("mp4"), out_dir) if recorded else None,
                "mp4_seconds": round(f.get("mp4_seconds") or 0),
                "voiceover": f.get("voiceover", False),
            })
        rendered.append({"heading": section["heading"], "features": items})

    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True)
    return env.get_template("email.html.j2").render(
        sender=SENDER,
        recipient=RECIPIENT,
        subject=text["subject"],
        preheader=text["preheader"],
        greeting=text["greeting"],
        intro=text["intro"],
        sections=rendered,
        signoff_lines=text["signoff"].splitlines(),
        tag=plan["release"]["to"],
    )


def write_email(to_ref):
    """Write out/<to_ref>/email.html from out/<to_ref>/plan.json."""
    out_dir = config.OUT_DIR / to_ref.replace("/", "-")
    plan_path = out_dir / "plan.json"
    if not plan_path.exists():
        raise RuntimeError(f"{plan_path} not found. Run `python -m agent plan --to {to_ref}` first.")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if not plan["features"]:
        raise RuntimeError("The plan has no features, so there is nothing to announce.")
    month = git_reader.tag_date(plan["release"]["to"]).strftime("%B")

    llm_dir = out_dir / "llm"
    llm_dir.mkdir(parents=True, exist_ok=True)
    for old in llm_dir.glob("email-*.txt"):  # don't mix replies from an earlier run
        old.unlink()
    text = planner.ask_gemini(SYSTEM_PROMPT, build_prompt(plan, month), llm_dir, prefix="email-")

    text, fixes, warnings = check_text(text, month)
    sections, section_fixes = fix_sections(text.get("sections"), plan["features"])
    summaries, summary_fixes = pick_summaries(text.get("summaries"), plan["features"])
    fixes += section_fixes + summary_fixes

    email_path = out_dir / "email.html"
    email_path.write_text(render(text, sections, summaries, plan, out_dir), encoding="utf-8")
    return {
        "path": email_path,
        "text": text,
        "sections": sections,
        "summaries": summaries,
        "features": {f["id"]: f for f in plan["features"]},
        "fixes": fixes,
        "warnings": warnings,
    }


def print_summary(email):
    text = email["text"]
    print(f"\nTo:        {RECIPIENT}")
    print(f"Subject:   {text['subject']}")
    print(f"Preheader: {text['preheader']}")
    print(f"Greeting:  {text['greeting']}")
    print(f"Intro:     {text['intro']}")
    for section in email["sections"]:
        print(f"\n  {section['heading']}")
        for fid in section["feature_ids"]:
            f = email["features"][fid]
            media = "GIF + MP4" if f.get("status") in ("recorded", "repaired") else "text only (not recorded)"
            print(f"    {f.get('emoji', '')}  {f.get('title', fid)}  [{media}]")
            print(f"        {email['summaries'][fid]}")
    for fix in email["fixes"]:
        print(f"  fixed: {fix}")
    for warning in email["warnings"]:
        print(f"  ⚠ {warning}")
    print(f"\nSaved {email['path'].relative_to(config.ROOT).as_posix()} (open it in a browser)")
