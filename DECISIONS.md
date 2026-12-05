# Decisions

- Product: a small quiz app. Quiz features (subjects, question types, review) are easy to see in a short GIF.
- Stack: FastAPI + plain HTML/JS, no database. The app is kept small on purpose; the agent is the real project.
- data-testid on every element, so the agent can click through the app reliably.
- One repo: quiz-app/ and agent/ side by side. The agent only reads changes inside quiz-app/.
- Releases are git tags (v1.0, v1.1...). A new tag is the signal for the agent.
- .gitattributes forces LF line endings so diffs stay clean for the agent.