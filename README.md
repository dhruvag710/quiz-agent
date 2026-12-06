# quiz-agent

Two parts:

- `quiz-app/`: a small quiz web app (FastAPI + plain HTML/JS/CSS). This is the product.
- `agent/`: a release agent that reads git changes and writes a product-update email (coming later).

## Run the quiz app (Windows PowerShell)

One-time setup, from the project root:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Start the server:

```powershell
cd quiz-app
```

```powershell
uvicorn server:app --reload
```

Then open http://127.0.0.1:8000 in your browser.

## Release agent

Needs a `.env` file in the project root with `GEMINI_API_KEY` and `GEMINI_MODEL`.
One-time setup: `python -m playwright install chromium`, and ffmpeg must be on the PATH.
From the project root, the main command is:

```powershell
python -m agent run
```

It runs the three steps below for the newest git tag compared with the tag before it
(or pass `--from v1.0 --to v1.1`), and ends with the email draft in `out/<tag>/email.html`.
Each step can also be run on its own:

- `python -m agent plan`: asks Gemini which user-facing features the release contains, plus
  click steps to demo each one. Saves `out/<tag>/plan.json`.
- `python -m agent record`: serves the app exactly as released (the tag is checked out into a
  temporary git worktree), plays each feature's steps in headless Chromium, and writes
  `out/<tag>/media/<feature>.gif` and `.mp4` (with an edge-tts voice-over). If a step fails,
  Gemini is asked once for corrected steps.
- `python -m agent email`: asks Gemini for the email text and writes `out/<tag>/email.html`
  (open it in a browser).

To run it automatically, `python -m agent watch` checks the local git tags every 30 seconds
(`--interval` to change that) and runs the whole pipeline when a new tag appears. The last
processed tag is kept in `out/state.json`, so a restart doesn't redo old releases; on the
first start, the newest tag counts as already processed. Ctrl+C stops it.

Every prompt and raw Gemini reply is saved in `out/<tag>/llm/`.

## Known limitations

- **Narration length can be off by a few seconds for very short demos.** Gemini is asked for
  about 2.5 words per second of demo, but it doesn't always manage it on demos of only a few
  steps. When the voice-over runs longer than the demo, the MP4 holds the last frame until the
  voice finishes. The plan's validation flags these narrations, but doesn't rewrite them.
- **Results vary between runs.** Gemini's lead/more split and its wording (titles, summaries,
  narration and the email text) can change from one run to the next for the same release.
  Feature ids can change too, so `record` clears `out/<tag>/media/` before each run.

## API

| Method | Path             | Returns                  |
| ------ | ---------------- | ------------------------ |
| GET    | `/`              | The quiz page            |
| GET    | `/api/questions` | List of quiz questions   |
| GET    | `/api/health`    | `{"ok": true}`           |

Questions live in `quiz-app/questions.json`, each shaped like
`{"id", "subject", "question", "options": [4 strings], "answer": <index of correct option>}`,
where `subject` is one of `gk`, `maths` or `science`.

True/False questions add `"type": "truefalse"`, have no `options`, and store `"answer"` as `true` or `false`.
A question without `type` is treated as multiple choice (`"mcq"`).
