# Decisions

## Product

- **App:** a small quiz app. Quiz features (subjects, question types, review) are easy to see in a short GIF.
- **Stack:** FastAPI + plain HTML/JS, no database. The app is kept small on purpose; the agent is the real project.
- **Test ids:** data-testid on every element, so the agent can click through the app reliably.
- **One repo:** quiz-app/ and agent/ side by side. The agent only reads changes inside quiz-app/.

## Agent design

- **Planning:** Gemini (free tier) plans the demos as JSON steps, validated against the real testids. Problems are recorded in plan.json and printed, but don't block recording: a bad step fails in the browser and triggers the repair, and repaired steps are validated before they're used.
- **Read at the tag:** the agent reads code at the release tag (`git show`), not the working folder, so it always describes what was actually released.
- **Record the release:** demos are recorded from a git worktree of the release tag, so the video shows exactly what shipped.
- **Self-repair:** if a step fails in the browser, Gemini gets the error and the testids visible on screen, and returns fixed steps (one retry).
- **Clean diffs:** .gitattributes forces LF line endings so diffs stay clean for the agent.

## Media

- **GIF + MP4:** a GIF in the email (no audio, like Teachmint's), plus an MP4 with an edge-tts voice-over.

## Email

- **Structure:** the email copies the structure of Teachmint's real product-update email (emoji subject, warm intro, "leading the drop" sections, a GIF per feature). Their email isn't in the repo since it's internal.
- **Text vs layout:** Gemini writes the text; a fixed HTML template does the layout, so the email always renders correctly.
- **Audience:** the email is addressed to users, with a `{{first_name}}` placeholder so a sending tool can personalise it for each recipient.
- **Sending:** Gmail SMTP with an App Password, opt-in only (`send` or `--send-to`), so a human still approves by default. GIFs are embedded inline (cid) so they show without linking to hosted files, and MP4s are attached only under 15 MB to stay well inside Gmail's 25 MB limit.

## Automation

- **Releases are tags:** v1.0, v1.1... A new tag is the signal for the agent.
- **Watch mode:** polls git tags; a new tag runs plan → record → email automatically. Failed releases aren't retried in a loop, to avoid burning API calls.
