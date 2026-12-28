# Ryanair News Event Agent

Market-intelligence Slack bot for the Ryanair PR team.

**ChromaDB collections:** `brand_guidelines` (long-term, RAG) and `news_memory` (short-term, last 14 days).
The same incident reported by several papers becomes one card; the others are added to its thread.
Cards that fail to post are retried on the next run.

**Flow:** Google News RSS (Ryanair, easyJet, Wizz Air) → OpenAI analysis
(sentiment, threat level, reason, summary) → Supabase `news_events` →
colour-coded Slack card → **Draft PR Response** button → RAG over brand
guidelines (ChromaDB) → draft with cited sources, or a refusal when no
guideline covers the story → Approve / Regenerate.

## Structure

| Path | What it does |
|---|---|
| `frontend_app/slack/server.py` | **The one entry point.** Slack bot (cards, buttons) + background news watcher |
| `frontend_app/slack/blocks.py` | Block Kit cards (colours, statuses, draft message) |
| `frontend_app/backend_client.py` | The only place the Slack layer calls the backend |
| `backend/rss.py` | Reads Google News RSS feeds |
| `backend/analyzer.py` | OpenAI structured analysis (keyword fallback if the API fails) |
| `backend/pipeline.py` | RSS → analysis → Supabase → Slack, with dedup by URL |
| `backend/rag.py` | ChromaDB retrieval + drafting with sources / refusal |
| `backend/agent.py` | LangChain agent for `@bot <question>`: routes to news memory or brand guidelines, cites, refuses |
| `backend/memory.py` | ChromaDB short-term memory of recent stories (semantic dedup, search) |
| `knowledge/*.md` | Brand guidelines used by RAG (sample guidelines, not official) |
| `database.py`, `supabase_schema.sql` | Supabase access and table |
| `app.py` | Earlier Supabase test bot (not used in production) |
| `week1/` | Week 1 learning exercises |

Do not run `app.py` and the server at the same time: both handle the same Slack button.

## Setup (macOS)

Python **3.12** is required (ChromaDB does not support newer versions yet).

```bash
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in the real values - never commit .env
```

Run `supabase_schema.sql` once in the Supabase SQL Editor, then index the guidelines:

```bash
python -m backend.rag --rebuild
```

## Run

```bash
python -m frontend_app.slack.server
```

With `USE_MOCK_BACKEND=false` this single process also checks the news every
`POLL_MINUTES` and posts cards for `ALERT_MIN_LEVEL` and above.
Mention the bot with `demo` to post mock cards, or ask a question
(`@Ryanair News Agent what happened with easyJet this week?`).

Useful manual commands:

```bash
python -m backend.rss                 # print current headlines
python -m backend.analyzer            # analyse a few real articles
python -m backend.pipeline            # run the pipeline once
python -m backend.rag "ATC strike"    # see which guidelines are retrieved
python -m backend.agent "How should we respond to a strike?"
```

## Docker

```bash
docker build -t ryanair-news-agent .
docker run -d --restart unless-stopped --env-file .env ryanair-news-agent
```

The `.env` file must not contain inline comments. The container uses Socket
Mode, so it needs no public port.

## Tests

```bash
python -m pytest -q
```
