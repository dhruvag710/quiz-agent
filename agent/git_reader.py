"""Reads one release from git.

A release is the range between two tags. We collect:
- the commits in that range that touch quiz-app/, each with its diff,
- every data-testid in the app at the release tag (and which ones are new),
- a few source files at the release tag, so the LLM can see how the app flows.

Everything is read with git at the tags (git show <tag>:<path>), never from the
working folder, so we always describe exactly what was released.
"""

import re
import subprocess
from datetime import datetime

from .config import ROOT

APP_DIR = "quiz-app/"
SOURCE_FILES = [
    "quiz-app/static/index.html",
    "quiz-app/static/app.js",
    "quiz-app/questions.json",  # how many questions a round has, and the right answers
]
MAX_DIFF_CHARS = 15_000  # per commit

# A data-testid written as a string literal, in HTML (data-testid="x") or in JS
# (el.dataset.testid = "x", setAttribute("data-testid", "x"), { testid: "x" }).
# Template literals like `option-${i}` are kept as they are and treated as a pattern.
TESTID_RE = re.compile(
    r"""(?:data-testid=|\.testid\s*=\s*|\btestid\s*:\s*|["']data-testid["']\s*,\s*)(["'`])(.+?)\1"""
)


def git(*args):
    """Run a git command in the repo and return its output."""
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def tags():
    """Every tag, newest version first."""
    return git("tag", "--sort=-v:refname").split()


def newest_tag():
    all_tags = tags()
    if not all_tags:
        raise RuntimeError("No git tags found. Tag a release first, e.g. `git tag v1.0`.")
    return all_tags[0]


def resolve_range(from_ref=None, to_ref=None):
    """Default: --to is the newest tag and --from is the tag before it."""
    if to_ref is None:
        to_ref = newest_tag()
    if from_ref is None:
        try:
            from_ref = git("describe", "--tags", "--abbrev=0", f"{to_ref}^").strip()
        except RuntimeError:
            raise RuntimeError(f"There is no tag before {to_ref}. Pass --from explicitly.")
    for ref in (from_ref, to_ref):
        try:
            git("rev-parse", "--verify", f"{ref}^{{commit}}")
        except RuntimeError:
            raise RuntimeError(f"Unknown git ref: {ref}")
    return from_ref, to_ref


def tag_date(ref):
    """When the release was tagged (for a lightweight tag or a commit: the commit date)."""
    date = git("for-each-ref", f"refs/tags/{ref}", "--format=%(creatordate:iso-strict)").strip()
    if not date:
        date = git("log", "-1", "--format=%cI", ref).strip()
    return datetime.fromisoformat(date)


def truncate(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [diff truncated: {len(text) - limit} more characters]"


def read_commits(from_ref, to_ref):
    """Commits in from..to that touch quiz-app/, oldest first, each with its diff."""
    # %x1f separates fields, %x1e separates commits (bodies can contain anything else).
    log = git("log", "--reverse", "--format=%h%x1f%s%x1f%b%x1e", f"{from_ref}..{to_ref}", "--", APP_DIR)
    commits = []
    for record in log.split("\x1e"):
        record = record.strip("\r\n")  # not .strip(): Python counts \x1f as whitespace
        if not record:
            continue
        sha, subject, body = record.split("\x1f", 2)
        diff = git("show", "--format=", "--no-color", sha, "--", APP_DIR).strip()
        commits.append({
            "sha": sha,
            "subject": subject,
            "body": body.strip(),
            "diff": truncate(diff, MAX_DIFF_CHARS),
        })
    return commits


def find_testids(ref):
    """Every data-testid in quiz-app/ at `ref`, with the line where it first appears."""
    files = git("ls-tree", "-r", "--name-only", ref, "--", APP_DIR).splitlines()
    files = [f for f in files if f.endswith((".html", ".js"))]
    files.sort(key=lambda f: not f.endswith(".html"))  # HTML first: it reads like the page

    found = {}
    for path in files:
        for line_no, line in enumerate(git("show", f"{ref}:{path}").splitlines(), start=1):
            for match in TESTID_RE.finditer(line):
                testid = match.group(2)
                found.setdefault(testid, {
                    "testid": testid,
                    "file": path,
                    "line": line_no,
                    "snippet": line.strip()[:160],
                })
    return list(found.values())


def testid_checker(testids):
    """Returns a function that tells whether a target is a real testid.

    A pattern such as `option-${i}` accepts concrete values like option-0 or option-true.
    """
    exact = set()
    patterns = []
    for t in testids:
        name = t["testid"]
        if "${" in name:
            parts = re.split(r"\$\{.*?\}", name)
            patterns.append(re.compile(r"\w+".join(map(re.escape, parts))))
        else:
            exact.add(name)

    def is_testid(target):
        if not isinstance(target, str):
            return False
        return target in exact or any(p.fullmatch(target) for p in patterns)

    return is_testid


def read_release(from_ref, to_ref):
    """Everything the planner needs to know about the release from_ref..to_ref."""
    old_ids = {t["testid"] for t in find_testids(from_ref)}
    testids = find_testids(to_ref)
    for t in testids:
        t["new"] = t["testid"] not in old_ids

    source = {}
    for path in SOURCE_FILES:
        try:
            source[path] = git("show", f"{to_ref}:{path}")
        except RuntimeError:
            pass  # file does not exist at this tag

    return {
        "from": from_ref,
        "to": to_ref,
        "commits": read_commits(from_ref, to_ref),
        "testids": testids,
        "source": source,
    }
