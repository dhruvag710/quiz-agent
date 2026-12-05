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
From the project root:

```powershell
python -m agent plan
```

This compares the newest git tag with the tag before it (or pass `--from v1.0 --to v1.1`),
asks Gemini which user-facing features the release contains plus click steps to demo each one,
and saves the result to `out/<tag>/plan.json` (the prompt and raw reply go to `out/<tag>/llm/`).

Then record a demo of every feature in the plan:

```powershell
python -m agent record
```

This serves the app exactly as released (the tag is checked out into a temporary git worktree),
plays each feature's steps in headless Chromium, and writes `out/<tag>/media/<feature>.gif` and
`.mp4` (with an edge-tts voice-over). If a step fails, Gemini is asked once for corrected steps.
One-time setup: `python -m playwright install chromium`, and ffmpeg must be on the PATH.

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
