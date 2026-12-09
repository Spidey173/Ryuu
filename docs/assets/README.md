# Ryuu Visual Demonstration Assets

Real application screenshots are captured against a running local Ryuu stack (`http://localhost:5173` + `http://localhost:8000`). No mockups or fabricated screenshots are committed.

## Expected Assets

1. `01-markdown-editor.png` — CodeMirror 6 Markdown editor with live preview and AI Catalyst panel.
2. `02-vault-copilot-citations.png` — Vault Copilot drawer showing inline `[Chunk: id]` citations, rank badges (`#1`, `#2`), and semantic similarity scores.
3. `03-unsupported-claim-warning.png` — Claim verification banner flagging an unsupported statement in the UI.
4. `04-occ-conflict-resolution.png` — Optimistic Concurrency Control `HTTP 409 Conflict` three-way resolution modal (`Discard`, `Merge`, `Overwrite`).
5. `ryuu-demo.gif` *(optional)* — Short screen recording generated from the running app.

## How to Capture Screenshots Locally

```bash
# 1. Start PostgreSQL, Redis, and FastAPI backend
docker compose up -d --build

# 2. Start Vite frontend in another terminal
cd frontend && npm ci && npm run dev

# 3. Run Playwright E2E suite (or capture screenshots against http://localhost:5173)
cd e2e && npm ci && npx playwright install chromium && npm test
```

To convert a recorded `.webm` walkthrough from Playwright into an optimized GIF:

```bash
ffmpeg -i demo.webm -vf "fps=12,scale=1280:-1:flags=lanczos" docs/assets/ryuu-demo.gif
```
