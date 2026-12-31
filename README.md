# Agentic AI Personal Assistant

Jarvis grown into an always-on personal assistant: chat from **Telegram** or the **web UI**, with temporary and permanent memory, context sized to the active model, and a real headless **browser** it can drive. It is built from [JARVIS](https://github.com/kparth01/jarvis-my-personal-ai-assistant) and deploys to **Railway**.

```
 Telegram ──webhook──┐                        ┌── web_search / web_fetch (pages, PDFs)
                     ▼                        ├── browser_* (headless Chromium, Playwright)
 Web UI (React) ──► FastAPI ──► Agent harness ├── remember / recall / forget_memory   (permanent)
                                  │           ├── scratchpad_write / scratchpad_read  (temporary)
                                  │           └── calculate, current_time, files (sandboxed)
                                  ▼
                      OpenAI (default) or Claude / Ollama
                                  │
                              PostgreSQL: chats, summaries, scratchpad, memories
```

## The harness (`backend/app/harness`)

One turn: **load memory → size the context → tool loop → save → learn.**

| Piece | File | What it does |
|---|---|---|
| Agent loop | `agent.py` | Calls the model with tools until it answers. Stops at `MAX_AGENT_STEPS` or when the turn's context budget runs out, then asks for a final answer. One turn at a time per chat. A failed turn is never saved. |
| Context management | `context.py`, `model_registry.py` | Each model has its context window and output limit. Budget = `min(window − output, CONTEXT_MAX_INPUT_TOKENS) × 0.9`, split between system and tools (fixed), memories (~10%), the current tool loop (~35%) and history. Old turns are **summarised, not dropped**, by the small model. Tool results are cut to a size that scales with the budget, so a 32k Ollama model and 1M-token Claude both work. Token estimates are corrected using the counts the API reports. |
| Temporary memory | `memory.py` · `ShortTermMemory` | Per chat: transcript, rolling summary, and a **scratchpad** of working notes that expire after `SCRATCHPAD_TTL_HOURS`. Active sessions are cached in memory and evicted after `SESSION_IDLE_MINUTES` idle. |
| Permanent memory | `memory.py` · `LongTermMemory` | Durable facts shared by every chat and channel. Saved by the `remember` tool or extracted automatically after each turn (`MEMORY_AUTO_EXTRACT`). Duplicates are merged. Core memories (importance ≥ 4) plus the best keyword matches are added to every turn within the memory budget. |
| Prompt stability | `agent.py` | The system prompt and tool list never change, so the cached prefix stays warm. Everything per-turn (time, memories, summary, notes) goes in a `<context>` block on the latest message. The transcript stores only what you typed. |

Models: OpenAI by default (`gpt-4.1-mini` answers, `SMALL_MODEL` defaults to the same model for titles, summaries and memory), through `llm/openai_llm.py`, which also serves Ollama. Set `LLM_PROVIDER=anthropic` for Claude. Claude-specific details (`llm/anthropic_llm.py`): official `anthropic` SDK; within a turn, Claude's blocks (including thinking) are replayed unchanged and the history is append-only; prompt caching is on; `output_config.effort` comes from `ANTHROPIC_EFFORT`; the **server-side refusal fallback** (`fallbacks: "default"`) is on by default for Opus 5.5, Sonnet 5.5 and Fable. Turn it off with `ANTHROPIC_REFUSAL_FALLBACK=false`.

## Web search, web fetch, streaming, sources and tokens

- **`web_search`** finds links: title, URL and snippet for each result (DuckDuckGo, or your SearXNG via `SEARXNG_URL`).
- **`web_fetch`** gets the full text of a page or a **PDF** (text extracted with pypdf, up to 150 pages and 20 MB). Every redirect hop is checked, so it can't reach private or internal hosts.
- **Streaming:** `POST /chat/stream` sends server-sent events: `status` (e.g. "Searching the web: …", "Reading …"), `text` deltas, `reset` (discard a preamble before a tool call), and a final `done`. The web UI fills the reply in as it streams. Telegram does the same by editing its message about once a second. `POST /chat` still returns the whole reply in one go.
- **Sources:** every reply lists the pages and PDFs actually read (web_fetch and browser pages), each with roughly how many tokens it added. If nothing was read, it lists the search results instead.
- **Tokens:** every reply shows input tokens (and how many were cached), output tokens, the number of model calls (including chat titles and summaries), web searches with the tokens their results added, and pages read with their tokens. Web content is billed as input on each later model call; those calls are included in the input total. The same numbers are saved with each reply, so they show again after a reload. Automatic memory extraction runs after the reply, so its tokens appear in the logs only.

### Lookups stay programmatic (v7)

- Lookups go through `web_search` and then `web_fetch`. `web_fetch` makes plain HTTP requests and reads pages, PDFs, JSON APIs and RSS feeds.
- The browser is only for tasks that need interaction (forms, multi-step flows, screenshots) or when you ask for it.
- Pages that are bot checks or CAPTCHAs ("confirm you are human", Cloudflare "Just a moment", HTTP 429) are reported to the model as errors. They are never listed as sources.
- Once a site blocks a chat, both `web_fetch` and the browser refuse that site for the rest of the chat. The model is told to read another search result instead. It never tries to get past a CAPTCHA.

## Browser (`backend/app/tools/browser.py`)

A headless Chromium the agent drives step by step: `browser_open` returns the page text plus numbered interactive elements; then `browser_click`, `browser_type` (optionally press Enter), `browser_scroll`, `browser_find`, `browser_back`, `browser_screenshot` (sent to you on Telegram and in the UI) and `browser_close`. Each chat gets its own browser context. The browser starts on first use and stops after `BROWSER_IDLE_SECONDS` idle, so it uses no RAM while unused. Navigation to localhost, private IPs and `*.railway.internal` is blocked. The system prompt tells it not to enter passwords or payment details, or to submit anything on your behalf, without your go-ahead.

## Telegram

1. Create a bot with [@BotFather](https://t.me/BotFather) and put the token in `TELEGRAM_BOT_TOKEN`.
2. Message the bot `/whoami` and put the ID it returns in `TELEGRAM_ALLOWED_USER_IDS`. **Everyone else is refused**, and with an empty list nobody is answered.
3. On Railway the webhook registers itself at `https://$RAILWAY_PUBLIC_DOMAIN/telegram/webhook` (set `TELEGRAM_WEBHOOK_SECRET` so only Telegram can call it). Locally the bot uses long polling, so no public URL is needed.

Commands: `/new` (fresh chat; temporary memory reset), `/memories`, `/forget <n>`, `/whoami`. Voice notes are transcribed when `OPENAI_API_KEY` is set. Telegram chats also appear in the web UI sidebar.

## Run locally (light on the Mac)

```bash
cp .env.example .env              # add OPENAI_API_KEY (or Claude / Ollama settings)
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
playwright install chromium       # only if you want the browser tools locally; else BROWSER_ENABLED=false
set -a; source ../.env; set +a
uvicorn app.main:app --reload     # API on :8000, SQLite in backend/data/ unless DATABASE_URL is set

cd ../frontend && npm install && npm run dev   # UI on :5173
```

Tests (no API keys needed, the LLM is faked): `cd backend && pytest`. The whole stack in Docker: `docker compose up -d --build` (heavier, since it builds Chromium into the image).

## Deploy to Railway

One project with three services, deployed from this repo:

| Service | Source | Root directory | Variables |
|---|---|---|---|
| `Postgres` | Railway Postgres template | — | — |
| `assistant-api` | this repo | `backend` | `DATABASE_URL=${{Postgres.DATABASE_URL}}`, `LLM_PROVIDER=openai`, `OPENAI_API_KEY`, `APP_ACCESS_KEY`, `ALLOWED_ORIGINS=https://<ui domain>`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_IDS`, `TELEGRAM_WEBHOOK_SECRET` |
| `assistant-ui` | this repo | `frontend` | `VITE_API_URL=https://<api domain>` (used at build time) |

Generate a public domain for both app services. Each service's `railway.json` sets the Dockerfile build, the health check, a single replica (the agent keeps per-chat locks in memory) and watch paths, so a push only rebuilds what changed.

Cost notes: the API idles at roughly 150–250 MB of RAM, and Chromium adds about 300 MB only while a browsing task runs. Set `BROWSER_ENABLED=false` to never start it. `CONTEXT_MAX_INPUT_TOKENS` caps model spend per call; `SMALL_MODEL` handles housekeeping cheaply.

## API

Same routes as the JARVIS UI (`/chat`, plus the streaming `/chat/stream`, `/add-new`, `/delete-chat`, `/chat-history`, `/chat-history-messages`, `DELETE /context`), plus `GET/POST /memories`, `DELETE /memories/{id}`, `GET /status`, `GET /auth/check`, `POST /telegram/webhook` and `GET /health`. Everything except health and the webhook needs the `X-Access-Key` header when `APP_ACCESS_KEY` is set.

### v6 web app routes

- `GET/POST /chats`, `GET/PATCH/DELETE /chats/{id}`: chat list with titles, opening a chat, renaming it, moving it into or out of a project, or picking its model.
- `GET /chats/search?q=`: searches chat titles and messages, and returns a snippet for each hit.
- `GET/POST /projects`, `PATCH/DELETE /projects/{id}`: projects group chats, and their instructions apply to every chat inside. Deleting a project keeps its chats.
- `GET /models`: the models offered in the picker. These are `MAIN_MODEL` plus `AVAILABLE_MODELS`, a comma-separated list that defaults to the provider's main models.
- `GET/PUT /settings`: your name, custom instructions (used on web and Telegram) and the default model.
- `POST /attachments`: takes `{name, mime, data: base64}`. It accepts text and code files, PDFs and images, up to `MAX_UPLOAD_MB` (default 10). Text is extracted once. Images go to vision models.
- `/chat/stream` also takes `model`, `projectId`, `attachments` (ids) and `disabledTools` (`web`, `browser`), and starts with a `session` event.

## Web UI (v6)

- Floating sidebar: new chat, new project, chat search, Memory, Settings, projects and recent chats.
- Model picker, a centred empty state, and an input card with file attachments, tool switches, voice dictation (in the browser) and send/stop.
- Replies stream with Markdown. Sources and the token line appear under each reply.
- Shortcuts: ⌘/Ctrl+K to search, ⌘/Ctrl+Shift+O for a new chat, ⌘/Ctrl+Shift+E for a new project.

## Web search (v8)

`web_search` tries each backend in turn and uses the first one that returns results:

1. **Exa** (default) through its hosted MCP endpoint `https://mcp.exa.ai/mcp`. Works with no key;
   set `EXA_API_KEY` to lift the free rate limit.
2. **SearXNG**, the fallback, if `SEARXNG_URL` points at an instance (none is set up by default).
3. Brave Search API (`BRAVE_SEARCH_API_KEY`) and Tavily (`TAVILY_API_KEY`), if their keys are set.
4. Bing, scraped, as a last resort. DuckDuckGo is not used: it answers servers with a bot check.

A search that returns no results is an error, not an empty success. After an empty search the
agent must read one or two likely pages with `web_fetch` before telling you it found nothing.

## Documents (RAG) and code downloads (v9)

- **Documents.** Every text, code or PDF file attached in a web chat is split into passages of about
  1,500 characters, tagged with its section (Markdown heading and/or PDF page), embedded with OpenAI
  `text-embedding-3-small` at 512 dimensions (`EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`), and stored in
  the app's own database (`documents` and `document_chunks` tables). No vector service is added: search
  is cosine similarity in numpy. The assistant's `search_documents` tool answers from them in any chat
  and cites the document and section; `list_documents` shows what's indexed.
- **90-day retention.** Documents, passages and vectors are deleted `RAG_RETENTION_DAYS` (90) days after
  they were added: at startup, once a day, and before every search. The Documents page in the web app
  lists each file with its deletion date and can delete one now (`GET /documents`,
  `DELETE /documents/{id}`).
- **Code as a zip.** For multi-file code the assistant calls `create_zip`; the zip is stored in the
  database and shown as a download button under the reply (`GET /files/{id}`), and sent as a document on
  Telegram. Limits: 300 files, 10 MB.
- Embeddings use `OPENAI_API_KEY` even when the chat model is Anthropic; without it, uploads still work
  in the chat but aren't indexed.

## Scheduled tasks (v10)

- Ask in the web app or on Telegram, e.g. "every weekday at 9 send me AI news". The assistant saves a
  5-field cron schedule in `OWNER_TIMEZONE` (Asia/Singapore) in the `schedules` table. At each time it
  runs the task with all its tools in the schedule's own chat and posts the reply to Telegram: the chat
  the schedule was made from, the first ID in `TELEGRAM_ALLOWED_USER_IDS`, or a channel (`@name` or
  `-100...`) where the bot is an admin. Manage them in chat (list / pause / resume / delete) or on the
  Scheduled page.
- **Waking a sleeping API.** While the API is awake it checks every minute. When it sleeps, the
  `assistant-cron` Railway service (same image, start command `python -m app.cron_tick`, cron
  `*/5 * * * *`) reads the schedules table and calls `POST /cron/tick` only if something is due, so the
  API isn't woken for nothing. `/cron/tick` takes no input and only starts due occurrences, each once.
  It needs `DATABASE_URL` (reference to Postgres) and `API_URL` (the API's public URL).
- Runs missed by more than 2 hours (service stopped) are skipped, not run late.

## Mobile app for iPhone and Android (v11)

`mobile/` is a React Native app built with Expo (SDK 58). It uses the web UI's theme and covers
Chats (with streaming replies, attachments and file downloads), Documents, Scheduled and Settings.
It talks to the same Railway API using the same access key, which it keeps in the phone's secure
storage (Keychain on iPhone, Keystore on Android). It needs no new Railway service.

Run it in Expo Go (free, no developer account needed):

1. Install **Expo Go** from the App Store or Play Store.
2. On a computer: `cd mobile && npm install && npx expo start --tunnel`.
3. On an iPhone, scan the QR code with the Camera app. On Android, scan it from inside Expo Go.
   Or open the printed `exp://` link on the phone.
4. Enter your access key. The server URL defaults to the Railway API.

The computer has to keep running `expo start` while you use the app this way. If you want a
link that works without the computer, publish with EAS Update (`npx eas-cli@latest update`).
That needs a free Expo account.

To publish to the app stores:
- **iPhone:** an Apple Developer account ($99/year). Then run `npx eas-cli@latest build -p ios` and
  `npx eas-cli@latest submit -p ios`. App Store review is required, or use TestFlight for personal use.
- **Android:** a Google Play developer account ($25 once). Then run `npx eas-cli@latest build -p android`
  and `submit -p android`. You can also sideload the APK that a `preview` build produces, with no account.

Check the code: `cd mobile && npx tsc --noEmit`.

## Not carried over from JARVIS

- Local Whisper and Coqui TTS: too heavy for a small Railway service. Telegram voice notes use OpenAI transcription instead.
- The `run_command` shell tool: unsafe on an internet-facing server. File tools are confined to `WORKSPACE_DIR`.
- SearXNG as a required service: it is optional now (`SEARXNG_URL`), with DuckDuckGo as the default.
