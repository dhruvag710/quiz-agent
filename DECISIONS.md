# Decisions

- Product: a small quiz app. Quiz features (subjects, question types, review) are easy to see in a short GIF.
- Stack: FastAPI + plain HTML/JS, no database. The app is kept small on purpose; the agent is the real project.
- data-testid on every element, so the agent can click through the app reliably.
- One repo: quiz-app/ and agent/ side by side. The agent only reads changes inside quiz-app/.
- Releases are git tags (v1.0, v1.1...). A new tag is the signal for the agent.
- .gitattributes forces LF line endings so diffs stay clean for the agent.

- Gemini (free tier) plans the demos; it only outputs JSON steps that are validated against the real testids before anything runs.
- The agent reads code at the release tag (git show), not the working folder, so it always describes what was actually released.
- Demos are recorded from a git worktree of the release tag, so the video shows exactly what shipped.
- Self-repair: if a step fails in the browser, Gemini gets the error + the testids visible on screen and returns fixed steps (one retry).
- GIF in the email (no audio, like Teachmint's), plus an MP4 with an edge-tts voice-over.
- The email copies the structure of Teachmint's real product-update email (emoji subject, warm intro, "leading the drop" sections, GIF per feature). Their email isn't in the repo since it's internal.
- Gemini writes the text; a fixed HTML template does the layout, so the email always renders correctly.
- The email is addressed to users, with a {{first_name}} placeholder so a sending tool can personalise it for each recipient.
- Trigger: watch mode polls git tags; a new tag runs plan → record → email automatically. Failed releases aren't retried in a loop, to avoid burning API calls.