---
title: AI Summarize
sidebar_position: 6
---

# AI Summarize

Turn a YouTube video — or a whole playlist or channel — into a clean,
structured Markdown article. The **Summarize** page runs a three-step
pipeline:

1. **Transcript** — fetch captions with `youtube-transcript-api` (a single
   video, or every video in a collection, combined into one document).
2. **Review** — read the transcript in the app, or download it as `.md`.
3. **Summarize** — send it to an OpenAI-compatible endpoint, which returns a
   full article following an editable system prompt.

Everything runs server-side as plain subprocesses. There is **no hardcoded
endpoint, port, or API key** in the code — all of it comes from your saved
settings.

:::tip
The feature is designed around a **local** model server. A cloud
OpenAI-compatible URL works too if you prefer.
:::

## First run

After account creation, the home page shows a one-time, **optional** popup
asking for the AI endpoint, model, optional API key, and system prompt
(pre-filled with the default). It is skippable — **set up later** — and the
choice is remembered. AI can be configured any time from
**Settings → AI / summarize**.

## How it works

Two Python scripts in `yt_summarize/` are invoked by the backend with
`subprocess` (never imported):

| Script | Job |
|--------|-----|
| `yt-transcribe.py` | YouTube URL → transcript Markdown (via `youtube-transcript-api`) |
| `summarize.py` | Transcript + system prompt → AI article (via `POST /chat/completions`) |

`summarize.py` always receives `--endpoint` (required), `--system-prompt`
(passed from the database), and an optional `--api-key`. When a key is set it
is sent as `Authorization: Bearer <key>`; when blank, the request goes out
without auth — what a local server expects.

### System prompt

The prompt lives in the **database**, not a file. On first start it is seeded
with a sensible default (title, summary, key points, sectioned breakdown,
takeaway). It is editable in three places, all reading and writing the same
value:

- **Summarize page (step 3)** — inline editor that **auto-saves** shortly
  after you stop typing; every request sends exactly what is on screen.
- **First-run setup / config card** — pre-filled with the default.
- **Settings → AI / summarize** — the general settings field.

### Playlists and channels

The transcript step accepts a **type** — auto-detect, video, playlist, or
channel/user. For a collection, the app enumerates videos with
`yt-dlp -J --flat-playlist`, fetches each transcript, and combines them into
one document (one `##` section per video, plus a header with the source,
included count, and skipped count).

- **Count** — leave the videos field blank for all, or enter *N* for the
  first N videos.
- **Parallelism** — fetches run with 4 workers. Videos with no captions in
  the requested languages (or that time out) are **skipped and counted**; the
  rest still come back, so one bad video never blocks the collection.

## Configuration

Settings are saved from **Settings → AI / summarize** (or the home-page
popup) and stored in the SQLite database.

| Setting | Notes |
|---------|-------|
| **Endpoint** | OpenAI-compatible base URL, e.g. `http://localhost:8080/v1`. Required; no default. |
| **Model** | Model id; blank lets you pick from the loaded model list on the Summarize page. |
| **API key** | Optional. Blank = no auth (local); set for cloud endpoints needing a Bearer token. |
| **Temperature** | Sampling temperature (default `0.4`). |
| **Timeout** | Seconds for the summarize call (default `300`). |
| **Transcript languages** | Priority-ordered language codes (default `en`). |
| **Include timestamps** | Default for the timestamped transcript section (on). |
| **System prompt** | Seeded on first run; fully editable. |

### Local model servers

Anything speaking the OpenAI chat-completions API works:

- **Ollama** — `http://localhost:11434/v1`
- **llama.cpp** (`llama-server`) — `http://localhost:8080/v1`
- **vLLM** — `http://localhost:8000/v1`

Set the endpoint and model, then click **load models** to confirm
reachability and list what is available.

:::note
Many local servers serve the API under a `/v1` prefix. If the endpoint 404s
without it, Snag automatically retries once with the prefix — for both the
model list and the summarize call — so `http://localhost:8080` works even
though `http://localhost:8080/v1` is the proper form.
:::

## Using the page

1. Open the **Summarize** page.
2. Paste a YouTube URL (video, playlist, or channel) and set the options:
   type, video count, languages, timestamps.
3. Click **get transcript**; review it or click **download transcript .md**.
4. Pick a model, adjust temperature, optionally edit the **system prompt**
   (auto-saves), and click **summarize**.
5. The article renders in the app; use **copy markdown** or **download .md**.

Work survives a refresh: URL, transcript, article, and options are kept in
`localStorage`. **Clear** starts over. Transcripts and summaries are
in-app only — never written to the downloads folder.

## API

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/ai/settings` | Read settings (plus `has_endpoint`, `setup_done`) |
| `POST` | `/api/ai/settings` | Save settings; body: the setting keys |
| `POST` | `/api/ai/setup-done` | Mark the one-time setup prompt handled |
| `GET` | `/api/ai/models` | List models from the configured endpoint |
| `POST` | `/api/ai/transcript` | `{url, type?, count?, languages?, timestamps?}` → transcript |
| `POST` | `/api/ai/summarize` | `{transcript, model?, temperature?, system_prompt?}` → article |

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| "No endpoint configured" | Set the endpoint in Settings first |
| "No model selected" | Pick a model on the page or set `ai_model` |
| Model list is empty | Endpoint unreachable or not OpenAI-compatible; check the URL and the server |
| 404 from the endpoint | Model name unavailable on that server (check the exact id and that it is pulled/loaded). The `/v1` retry already happened, so a surviving 404 is almost always the model name |
| Timeout | Large transcripts on a slow local model; raise the timeout in Settings |
| Transcript not found | No captions in the requested languages; add more language codes |
| "No videos found" | The URL is not a playlist/channel, or it is empty |
| Many videos skipped | Those videos lack captions in the requested languages; add languages or accept the partial result |