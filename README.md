# quiz-agent

An agent that turns every product release into a product-update email with GIF demos and a voice-over, automatically.

Demo video: https://drive.google.com/file/d/1zKXn89dSQuiLASUMn45LhEEmlXLmQMwG/view?usp=sharing

## What it does

- **Watches for releases:** a new git tag (v1.1, v1.2...) starts the pipeline.
- **Reads the code diff:** commits and diffs inside `quiz-app/` between the previous tag and the new one.
- **Plans the demos:** Gemini picks the user-facing features, skips internal changes, and plans the clicks to demo each feature.
- **Records each demo:** Playwright clicks through the released app. If a step fails, Gemini repairs the steps and the demo is recorded again.
- **Makes the media:** FFmpeg turns each recording into a GIF, plus an MP4 with an edge-tts voice-over.
- **Writes the email:** Gemini writes the text, and a fixed HTML template lays it out as an email draft.
- **Sends it (optional):** through Gmail SMTP, with the GIFs embedded inline. By default the agent stops at the draft, so a person approves it first.

## Example output

- [examples/monthly-roundup-v1.0-to-v1.2/email.html](examples/monthly-roundup-v1.0-to-v1.2/email.html):
  a monthly roundup of v1.0 → v1.2 with 4 features.
- [examples/v1.2-single-release/email.html](examples/v1.2-single-release/email.html):
  one release (v1.1 → v1.2, the Hint button), as in the video.

Each folder also has the GIFs and MP4s (`media/`), the plan (`plan.json`), and every Gemini
prompt and raw reply (`llm/`). GitHub shows HTML as source, so open `email.html` in a browser
after cloning.

## Quick start (Windows PowerShell)

Tested with Python 3.10. From the project root:

```powershell
pip install -r requirements.txt
python -m playwright install chromium
winget install --id Gyan.FFmpeg -e
```

After installing FFmpeg, open a new terminal so `ffmpeg` is on the PATH.

Create a `.env` file in the project root:

```
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-3.1-flash-lite
SMTP_USER=you@gmail.com
SMTP_APP_PASSWORD=your-app-password
```

The two `SMTP_` keys are only needed for sending. `SMTP_APP_PASSWORD` is a Google App Password,
not the account password; App Passwords need 2-Step Verification on the Google account.

Run the quiz app, then open http://127.0.0.1:8000:

```powershell
cd quiz-app
uvicorn server:app --reload
```

The agent doesn't need the app running, because it serves each release itself.

## Commands

Run these from the project root.

| Command | What it does |
| --- | --- |
| `python -m agent watch` | **Main command.** Checks the git tags every 30 s (`--interval` to change). Runs the full pipeline for each new tag. |
| `python -m agent run` | Full pipeline for the latest release: the newest tag compared with the tag before it. |
| `python -m agent run --from v1.0 --to v1.2` | Monthly roundup: every feature across several releases in one email. |
| `python -m agent plan` | Step 1 only: Gemini's plan → `plan.json`. |
| `python -m agent record` | Step 2 only: records the plan's demos → GIFs and MP4s in `media/`. |
| `python -m agent email` | Step 3 only: writes `email.html` from `plan.json`. |
| `python -m agent send <folder> --to <email> [--name <first name>] [--asset-base-url <url>]` | Sends a finished email through Gmail, e.g. `send examples/v1.2-single-release --to someone@example.com --name Sam`. |

`plan`, `record` and `email` take `--to <tag>`, and `plan` also takes `--from <tag>`.
Output goes to `out/<to-tag>/`, so a roundup and a single release with the same `--to` share
that folder. `watch` keeps the last processed tag in `out/state.json`.

**Sending.** By default `run` and `watch` stop at the draft. Add `--send-to <email>` to send each
finished draft automatically. `send` builds the email from the folder's `email.html`, then:
- removes the draft header;
- fills in `{{first_name}}` with `--name` (or "there");
- embeds the GIFs inline (`cid:` images in a `multipart/related` part). With `--asset-base-url <url>`,
  it links them as `<url>/<file>.gif` instead, for example from a GitHub raw URL of the folder's
  `media/`;
- adds a plain-text version;
- handles the voice-over MP4s in one of three ways:
  - **under 15 MB together:** they're attached, with one line before the sign-off pointing to them;
  - **with `--asset-base-url`:** they're not attached, and each feature keeps a
    "▶ Watch with voice-over" link to `<url>/<file>.mp4`;
  - **too large:** they're left out, with no video lines.

The From address is `Quiz App Product Updates <SMTP_USER>`, and the subject is the one from that
run.

## How it works

```
new git tag              (watch checks every 30 s)
  │
  ├─ git_reader     commits + diffs in quiz-app/, data-testids and source at the tag
  ├─ planner        Gemini → features, skipped commits, click steps, narration → plan.json
  ├─ recorder       worktree of the tag + uvicorn + Playwright → one video per feature
  │                 (a step fails → Gemini repairs the steps → recorded once more)
  ├─ media          FFmpeg → GIF (opens on the result) · edge-tts voice-over → MP4
  ├─ email_writer   Gemini → email text → Jinja2 template → out/<tag>/email.html (draft)
  └─ sender         only with --send-to (or `send`): Gmail SMTP, GIFs inline, MP4s attached
```

**Reading code at the tag.** Everything is read from git at the release tag (`git show <tag>:<path>`),
never from the working folder. Uncommitted changes therefore never end up in the email. Gemini gets:
- each commit's message and diff (up to 15,000 characters per commit);
- every data-testid in the app, with the new ones marked;
- the full `index.html`, `app.js` and `questions.json`, so it knows the app's flow and the right answers.

Demos are recorded from a temporary git worktree of the same tag.

**Step validation.** The plan is checked against the code:
- **Steps:** each must be a `click`, `type` or `wait`, and every target must be a data-testid that
  exists at the tag. A demo has at most 25 steps and ends with a wait on the result.
- **Narration:** it must fit the demo length (about 2.5 words per second).
- **Commits:** every commit must be either a feature or explicitly skipped, with a reason.
- **Lead features:** at most 3.

Problems are saved in `plan.json` and printed in the run summary. A reply that isn't valid JSON
is retried once.

**Self-repair.** Each step waits up to 4 s for its element. If a step fails, Gemini gets the
steps, the failed step, the error, and the data-testids visible on screen with their text. It
returns corrected steps, which are validated again, and the demo is recorded once more. Each
feature ends up `recorded`, `repaired` or `failed`, and a failed feature appears in the email as
text only. You can see a real repair in the roundup example (`llm/repair-review-answers-*`).

**GIF cover frame.** Each GIF opens on the demo's final frame (the result) for 1.2 s, then plays
the demo from the start. An email client that only shows a GIF's first frame (such as older
desktop Outlook) still shows the feature. GIFs are 960 px wide, about 12 fps and kept under 4 MB.
If a GIF is too big, it's remade with fewer frames per second and fewer colours. The MP4 holds
its last frame if the voice-over runs longer than the demo.

**The email template.** Gemini writes only the words: subject, preheader, intro, a summary per
feature, section headings and sign-off. All layout lives in `agent/templates/email.html.j2`
(Jinja2, tables and inline styles), so every email has the same email-safe layout. The code also:
- keeps the `{{first_name}}` greeting exactly as written;
- puts every feature in exactly one section;
- uses the plan's summary if Gemini leaves one out.

The draft shows From, To and Subject at the top. Media links are relative, so the folder can be
opened as it is.

## Project structure

```
quiz-app/
  server.py                   FastAPI: the page, /api/questions and /api/health
  questions.json              24 questions, 8 each for gk, maths, science (multiple choice + True/False)
  static/index.html           the four screens: start, quiz, score, review
  static/app.js               quiz logic in plain JS (a state object + render functions)
  static/style.css            styles; every screen fits a 960×540 window
agent/
  __main__.py                 command line: watch, run, plan, record, email
  config.py                   reads .env (GEMINI_API_KEY, GEMINI_MODEL)
  watcher.py                  polls git tags, runs the pipeline, remembers out/state.json
  git_reader.py               reads a release: commits, diffs, data-testids, source at the tag
  planner.py                  Gemini plan → plan.json, validation, step repair
  recorder.py                 git worktree + uvicorn + Playwright recording with self-repair
  media.py                    FFmpeg GIFs and MP4s, edge-tts voice-over
  email_writer.py             Gemini email text → rendered HTML draft
  sender.py                   sends a finished email through Gmail SMTP
  templates/email.html.j2     the email layout
examples/                     two finished runs (see Example output)
```

## Releases in this repo

| Tag | What's in it |
| --- | --- |
| v1.0 | Base quiz: multiple-choice questions, right/wrong feedback, score screen. |
| v1.1 | Subject picker, True/False questions, answer review. Also an internal refactor, which the agent correctly skips. |
| v1.2 | Hint button: removes two wrong options on a multiple-choice question. |

The agent's own commits sit between the tags too. They don't touch `quiz-app/`, so the agent
ignores them.

## Known limitations

- **Narration length can be off by a few seconds for very short demos.** Gemini is asked for
  about 2.5 words per second of demo, but it doesn't always manage it on demos of only a few
  steps. When the voice-over runs longer than the demo, the MP4 holds the last frame until the
  voice finishes. Validation flags these narrations but doesn't rewrite them.
- **Results vary between runs.** Gemini's lead/more split and its wording (titles, summaries,
  narration and the email text) can change from one run to the next for the same release.
  Feature ids can change too, so `record` clears `out/<tag>/media/` before each run.
- **Sending is basic.** By default it still stops at a draft for a person to approve. When it
  does send (with `send` or `--send-to`), it sends one email to one address through Gmail SMTP,
  so Gmail's daily sending limits apply. The Unsubscribe link is still a placeholder.
- **Watch mode polls local tags.** It doesn't fetch tags from the remote. "Newest" means the
  highest version name, so release tags should look like `vX.Y`. A release that fails isn't
  retried automatically; the watcher prints the command to retry it.

## At scale

Today `send` emails one address through Gmail. To send to many users, a person would approve the
draft first. Approval would put one send job per recipient on a queue. Workers would send in batches through an email provider, within its rate
limits, and retry failures with backoff. A per-user idempotency key (release + user id) would make
sure nobody gets the email twice. The GIFs and MP4s would be hosted on a CDN with absolute URLs,
and `{{first_name}}` would be filled in for each user at send time.

## Decisions

See [DECISIONS.md](DECISIONS.md) for the reasoning behind each choice.
