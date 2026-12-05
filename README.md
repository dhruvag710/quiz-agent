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
