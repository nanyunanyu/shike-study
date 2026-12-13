import json

from ..db.codec import normalize_review
from ..db.repositories import metrics
from ..db.repositories.metrics import has_review_content as has_review_content


def list_reviews(
    db,
    uid: int,
    today: str,
    *,
    mood: str | None = None,
    issue: str | None = None,
    query: str | None = None,
    before: str | None = None,
    limit: int = 20,
) -> dict:
    # Summary spans the user's whole history, independent of filters and cursor.
    total_reviews = score_sum = score_count = 0
    mood_counts = {}
    for row in metrics.review_totals(db, uid, today):
        total_reviews += row['total']
        score_sum += row['score_sum']
        score_count += row['score_count']
        if row['mood']:
            mood_counts[row['mood']] = row['total']
    summary = dict(
        total_reviews=total_reviews,
        avg_focus_score=round(score_sum / score_count, 1) if score_count else None,
        mood_counts=mood_counts,
    )

    rows = metrics.review_page(
        db, uid, today, before=before, mood=mood, issue=issue,
        needle=(query or '').strip().lower(), limit=limit + 1,
    )
    page = []
    for row in rows[:limit]:
        total = row['task_count']
        completed = row['completed_count']
        page.append(dict(
            date=row['date'],
            checked_at=row['checked_at'],
            completed=completed,
            total=total,
            rate=completed / total if total else None,
            focus_seconds=row['focus_seconds'],
            review=normalize_review(json.loads(row['review'])),
        ))
    next_before = page[-1]['date'] if len(rows) > limit else None
    return dict(items=page, next_before=next_before, summary=summary)
