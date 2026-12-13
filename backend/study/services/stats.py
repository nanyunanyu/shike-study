import json
from datetime import date, timedelta

from ..core.exceptions import ValidationDomainError
from ..db.codec import normalize_preferences
from ..db.repositories import days as days_repo, focus as focus_repo, metrics, users as users_repo
from .achievements import compute_achievements
from .milestones import list_milestones

MAX_RANGE_DAYS = 1095


def _streaks(db, uid: int, today: str, *, current_only: bool = False) -> tuple[int, int, int]:
    # A run ending yesterday still counts until today's check-in deadline.
    end = date.fromisoformat(today).toordinal()
    current = longest = run = count = 0
    previous = None
    in_current_run = True
    for (day,) in metrics.checked_dates(db, uid, today):
        ordinal = date.fromisoformat(day).toordinal()
        if previous is None:
            in_current_run = ordinal >= end - 1
        elif previous - ordinal != 1:
            run = 0
            in_current_run = False
        if current_only and not in_current_run:
            break
        run += 1
        count += 1
        if in_current_run:
            current = run
        longest = max(longest, run)
        previous = ordinal
    return current, longest, count


def _pinned(milestones):
    return [item for item in milestones if item['pinned'] and not item['completed']][:3]


def get_today_summary(db, user, today: str) -> dict:
    uid = user['id']
    streak, _, _ = _streaks(db, uid, today, current_only=True)
    return dict(
        today=today,
        focus_seconds=focus_repo.sum_for_day(db, uid, today),
        streak=streak,
        categories=json.loads(user['categories']),
        pinned_milestones=_pinned(list_milestones(db, uid, today)),
    )


def _calendar(db, uid: int, start: date, end: date, daily_focus: dict[str, int]) -> list[dict]:
    days = {}
    for day, completed, total, checked in metrics.calendar_days(db, uid, start.isoformat(), end.isoformat()):
        days[day] = dict(
            date=day, completed=completed, total=total, rate=completed / total if total else None,
            seconds=daily_focus.get(day, 0), checked=bool(checked),
        )
    result = []
    for offset in range((end - start).days + 1):
        day = (start + timedelta(days=offset)).isoformat()
        result.append(days.get(day) or dict(date=day, completed=None, total=None, rate=None, seconds=None, checked=False))
    return result


def get_statistics(db, uid: int, today: str, start_date: date | None = None, end_date: date | None = None) -> dict:
    user = users_repo.get_preferences(db, uid)
    prefs = normalize_preferences(json.loads(user['preferences']) if user else {})
    end = date.fromisoformat(today)
    first = end - timedelta(days=364)

    if (start_date is None) != (end_date is None):
        raise ValidationDomainError('请同时提供开始和结束日期')
    if start_date is not None and end_date is not None:
        if start_date.year < 1970:
            raise ValidationDomainError('开始日期不能早于 1970 年')
        if start_date > end_date:
            raise ValidationDomainError('结束日期不能早于开始日期')
        if end_date > end:
            raise ValidationDomainError('结束日期不能晚于今天')
        custom_span = (end_date - start_date).days + 1
        if custom_span > MAX_RANGE_DAYS:
            raise ValidationDomainError(f'自定义日期范围最多支持 {MAX_RANGE_DAYS} 天')
        cat_start, cat_end = start_date.isoformat(), end_date.isoformat()
        prev_start = (start_date - timedelta(days=custom_span)).isoformat()
        prev_end = (start_date - timedelta(days=1)).isoformat()
    else:
        cat_start = (end - timedelta(days=29)).isoformat()
        cat_end = today
        prev_start = prev_end = None

    streak, longest_streak, checkins = _streaks(db, uid, today)
    perfect_days, reviews_count = metrics.lifetime_counts(db, uid, today)
    goal_threshold = prefs['daily_focus_goal_minutes'] * 60
    seconds = sessions_count = goal_days = prev_seconds = 0
    daily_focus = {}
    for day, total, sessions in focus_repo.daily_totals(db, uid, today):
        seconds += total
        sessions_count += sessions
        goal_days += int(total >= goal_threshold)
        daily_focus[day] = total
        if prev_start is not None and prev_start <= day <= prev_end:
            prev_seconds += total

    calendar = _calendar(db, uid, first, end, daily_focus)
    custom_range = None
    if start_date is not None and end_date is not None:
        custom_range = dict(
            start=cat_start,
            end=cat_end,
            days=_calendar(db, uid, start_date, end_date, daily_focus),
            previous_seconds=prev_seconds,
            has_previous=metrics.has_days(db, uid, prev_start, prev_end),
        )

    # Only category breakdowns need the original task snapshots and historical names.
    categories: dict[str, dict] = {}

    def bucket(item):
        return categories.setdefault(
            item['category'],
            dict(id=item['category'], name=item['category_name'], completed=0, total=0, seconds=0, named_on=''),
        )

    for day, tasks_json in days_repo.tasks_in_range(db, uid, cat_start, cat_end):
        for item in json.loads(tasks_json):
            group = bucket(item)
            group['name'], group['named_on'] = item['category_name'], day
            group['completed'] += int(item.get('done', False))
            group['total'] += 1

    for day, duration, task_json in focus_repo.category_sessions(db, uid, cat_start, cat_end):
        item = json.loads(task_json) if task_json else dict(category='@unbound', category_name='未绑定任务')
        group = bucket(item)
        if day > group['named_on']:
            group['name'], group['named_on'] = item['category_name'], day
        group['seconds'] += duration

    for group in categories.values():
        group.pop('named_on')
        group['rate'] = group['completed'] / group['total'] if group['total'] else None

    milestones = list_milestones(db, uid, today)
    completed_milestones = sum(1 for item in milestones if item['completed'])
    achievements = compute_achievements(
        checkins=checkins,
        streak=streak,
        longest_streak=longest_streak,
        total_seconds=seconds,
        perfect_days=perfect_days,
        reviews_count=reviews_count,
        sessions_count=sessions_count,
        goal_days=goal_days,
        completed_milestones=completed_milestones,
    )

    result = dict(
        today=today,
        streak=streak,
        longest_streak=longest_streak,
        checkins=checkins,
        seconds=seconds,
        today_focus_seconds=daily_focus.get(today, 0),
        daily_focus_goal_minutes=prefs['daily_focus_goal_minutes'],
        reviews_count=reviews_count,
        calendar=calendar,
        categories=sorted(categories.values(), key=lambda row: (-row['total'], -row['seconds'], row['name'])),
        achievements=achievements,
        pinned_milestones=_pinned(milestones),
    )
    if custom_range is not None:
        result['custom_range'] = custom_range
    return result
