# Ryanair News Event Agent

Market-intelligence Slack bot for the Ryanair PR team.

**Flow:** Google News RSS (Ryanair, easyJet, Wizz Air) → OpenAI analysis
(sentiment, threat level, reason, summary) → Supabase `news_events` →
colour-coded Slack card → **Draft PR Response** → RAG over brand guidelines
(ChromaDB) → draft with cited sources, or a refusal when no guideline covers
the story → **Approve** (stored in Supabase) / **Regenerate**.

Ask the bot directly: `@Ryanair News Agent what happened with easyJet this week?`
A LangChain agent decides whether to search the recent-news memory or the
brand guidelines, cites what it used, and refuses when nothing relevant is found.

**ChromaDB collections:** `brand_guidelines` (long-term, RAG) and
`news_memory` (short-term, last 14 days). The same incident reported by several
papers becomes one card; the others are added to its thread. Cards that fail to
post are retried on the next run.

## Structure

```
backend/                 news pipeline, AI, database
  rss.py                 reads Google News RSS feeds
  analyzer.py            OpenAI structured analysis (keyword fallback)
  pipeline.py            RSS -> analysis -> Supabase -> Slack (dedup, retries)
  memory.py              ChromaDB short-term memory of recent stories
  rag.py                 ChromaDB brand-guideline retrieval + drafting with sources
  agent.py               LangChain agent for @mention questions
  database.py            Supabase access (news_events table)
  schemas.py             shared data contract (Alert, DraftResult)
  supabase_schema.sql    table definition + migrations
  knowledge/             brand guidelines (sample documents, not official)
frontend/                everything Slack
  slack/server.py        THE entry point: Slack bot + background news watcher
  slack/blocks.py        Block Kit cards and messages
  slack/notify.py        posting alerts and thread notes
  backend_client.py      the only place Slack calls the backend
  mock_backend.py        sample data for `@bot demo`
tests/                   backend/, frontend/, week1/
week1/                   Week 1 learning exercises
slack_manifest.yml       Slack app configuration
Dockerfile
```

## Setup (macOS)

Python **3.12** is required (ChromaDB does not support newer versions yet).

```bash
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in the real values - never commit .env
```

Run `backend/supabase_schema.sql` once in the Supabase SQL Editor, then index the guidelines:

```bash
python -m backend.rag --rebuild
```

## Run

```bash
python -m frontend.slack.server
```

With `USE_MOCK_BACKEND=false` this single process also checks the news every
`POLL_MINUTES` and posts cards for `ALERT_MIN_LEVEL` and above.
`@Ryanair News Agent demo` posts sample cards; `@Ryanair News Agent help` shows usage.

Useful manual commands:

```bash
python -m backend.rss                 # print current headlines
python -m backend.analyzer            # analyse a few real articles
python -m backend.pipeline            # run the pipeline once
python -m backend.rag "ATC strike"    # see which guidelines are retrieved
python -m backend.agent "How should we respond to a strike?"
```

Run only one copy of the bot per Slack workspace (local or cloud, not both).

## Docker

```bash
docker build -t ryanair-news-agent .
docker run -d --restart unless-stopped --env-file .env \
  -v ryanair-chroma:/app/chroma_db ryanair-news-agent
```

The volume keeps the ChromaDB memory across restarts. The container uses
Socket Mode, so it needs no public port.

## Tests

```bash
python -m pytest -q
```

## Comparing media coverage

Ask “Compare Ryanair with its competitors over the last two weeks.” The bot
uses dated Supabase reports (up to 14 days), excluding marked duplicates.
Sentiment measures coverage tone, not PR performance. Percentages exclude
unrated rows. Different outlets may still cover the same event.

The same headline rules screen each airline for safety, security, crew conduct,
disruption and regulatory signals. These are review prompts, not confirmed
incidents. Ryanair alert priority is separate and still controls notifications.
Comparisons calculate statistics from stored ratings and use at most one model
call for a short recommendation. The figures remain available if that call fails.

To label historical gaps, run `python -m backend.backfill_sentiment --apply`
with server credentials. This processes up to 100 missing ratings per run;
omit `--apply` for a preview. Both modes use one model request per report
before retries. Existing ratings are never overwritten.

## Deployment and production monitoring

See the [EC2 runbook](ops/README.md) for GitHub Actions checks, automatic rollout,
rollback, and monitoring.
