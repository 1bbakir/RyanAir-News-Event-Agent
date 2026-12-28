"""Preview missing sentiment labels; pass --apply to fill nulls only."""
import argparse
from collections import Counter

from backend.analyzer import analyze_with_llm
from backend.database import create_supabase_client
from backend.rss import Article


def backfill(db, apply=False, limit=100):
    rows = (db.table("news_events").select("id,company,title,summary,article_url,source_name,published_at")
            .is_("sentiment", "null").order("id").limit(limit).execute().data)
    counts = Counter()
    for row in rows:
        article = Article(title=row["title"], company=row["company"], summary=row["summary"] or "",
                          url=row["article_url"], source=row["source_name"] or "",
                          published_at=row["published_at"])
        # Don't persist guesses from the keyword fallback during an outage.
        label = analyze_with_llm(article).sentiment
        if apply:
            updated = (db.table("news_events").update({"sentiment": label})
                       .eq("id", row["id"]).is_("sentiment", "null").execute().data)
            if not updated:
                continue
        counts[label] += 1
    return dict(counts)


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print("Updated" if args.apply else "Preview", backfill(create_supabase_client(), args.apply))
