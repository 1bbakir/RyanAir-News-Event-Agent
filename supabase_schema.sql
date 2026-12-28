create extension if not exists pgcrypto;

create table if not exists public.news_events (
  id uuid primary key default gen_random_uuid(),
  title text not null,
  summary text,
  article_url text not null unique,
  source_name text,
  published_at timestamptz,
  company text not null default 'Ryanair',
  threat_level text not null check (threat_level in ('low', 'medium', 'high', 'critical')),
  threat_reason text,
  sentiment text check (sentiment in ('positive', 'neutral', 'negative')),
  is_competitor boolean not null default false,
  duplicate_of uuid references public.news_events(id) on delete set null,
  pr_draft text,
  pr_citation text,
  pr_draft_generated_at timestamptz,
  draft_version integer not null default 0,
  pr_status text check (pr_status in ('draft', 'approved')),
  approved_by text,
  approved_at timestamptz,
  approved_draft text,
  slack_channel_id text,
  slack_message_ts text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.news_events enable row level security;

create or replace function public.set_news_events_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists set_news_events_updated_at on public.news_events;
create trigger set_news_events_updated_at
before update on public.news_events
for each row execute function public.set_news_events_updated_at();

-- Migration for an existing table (safe to run more than once):
alter table public.news_events add column if not exists sentiment text
  check (sentiment in ('positive', 'neutral', 'negative'));
alter table public.news_events add column if not exists is_competitor boolean not null default false;
alter table public.news_events add column if not exists duplicate_of uuid
  references public.news_events(id) on delete set null;
-- Approval workflow
alter table public.news_events add column if not exists draft_version integer not null default 0;
alter table public.news_events add column if not exists pr_status text
  check (pr_status in ('draft', 'approved'));
alter table public.news_events add column if not exists approved_by text;
alter table public.news_events add column if not exists approved_at timestamptz;
alter table public.news_events add column if not exists approved_draft text;
