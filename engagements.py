"""The engagement calendar: a project's tasks placed on days. Pure functions over its saved task list.

An open task sits on its due date ("planned"). A closed task sits on the day it was closed ("done"), so the
calendar shows both what is scheduled and how often work has actually happened. Tasks with neither are "unscheduled".

Days are calendar days in the machine's own time zone. Beads reads a date-only due date in that same zone,
so a task due ``2026-12-20`` is shown on the 20th wherever the server runs.
"""
import calendar
import re
from datetime import date, datetime, timedelta

WEEK_START = calendar.SUNDAY
MIN_YEAR, MAX_YEAR = 1970, 2100
STRIP_MONTHS = 12
RECENT_DAYS = 90
_MONTH = re.compile(r'(\d{4})-(\d{2})')
_DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
_HIDDEN = ('tombstone',)


def _priority(issue):
    value = issue.get('priority')
    return value if isinstance(value, int) and not isinstance(value, bool) else 2


def _title(issue):
    return str(issue.get('title') or issue['id'])


def _usable(issue):
    """A task record we can place or list: a dict with a text id that is not a deleted task."""
    return isinstance(issue, dict) and isinstance(issue.get('id'), str) and bool(issue['id']) \
        and issue.get('status') not in _HIDDEN


def today():
    return datetime.now().astimezone().date()


def local_day(stamp, tz=None):
    """The calendar day of an ISO timestamp, in ``tz`` or this machine's time zone."""
    moment = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    try:
        return moment.astimezone(tz).date()
    except OverflowError as exc:                   # an instant near year 1 or 9999 has no day in this zone
        raise ValueError(f'{stamp} is outside the supported range') from exc


def parse_day(value):
    """A date from ``YYYY-MM-DD`` or None. Never raises."""
    if not isinstance(value, str) or not _DAY.fullmatch(value) or not value.isascii():
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if MIN_YEAR <= parsed.year <= MAX_YEAR else None


def parse_month(value, fallback=None):
    """The first day of the month named by ``YYYY-MM``, or ``fallback``."""
    match = _MONTH.fullmatch(value) if isinstance(value, str) and value.isascii() else None
    if match:
        year, month = int(match.group(1)), int(match.group(2))
        if MIN_YEAR <= year <= MAX_YEAR and 1 <= month <= 12:
            return date(year, month, 1)
    return fallback


def month_key(day):
    return f'{day.year:04d}-{day.month:02d}'


def shift_month(first, delta):
    index = first.year * 12 + (first.month - 1) + delta
    return date(index // 12, index % 12 + 1, 1)


def build_items(issues, current, tz=None):
    """Tasks that belong on the calendar, each with its day and whether it is done, planned or overdue."""
    items = []
    for issue in issues:
        if not _usable(issue):
            continue
        done = issue.get('status') == 'closed'
        stamp = issue.get('closed_at') if done else issue.get('due_at')
        if not stamp:
            continue
        try:
            day = local_day(stamp, tz)
        except (ValueError, TypeError, AttributeError):
            continue
        if done and day > current:
            day = current                          # clock skew: it was closed by now, whatever the stamp says
        items.append(dict(id=issue['id'], title=_title(issue), status=issue.get('status'), priority=_priority(issue),
                          day=day, kind='done' if done else 'planned', overdue=not done and day < current))
    return items


def unscheduled(issues, tz=None):
    """Open tasks with no usable due date, most important first."""
    dated = {item['id'] for item in build_items(issues, date.min, tz)}
    rows = [i for i in issues if _usable(i) and i.get('status') != 'closed' and i['id'] not in dated]
    rows.sort(key=lambda i: (_priority(i), str(i.get('created_at') or '')))
    return [dict(id=i['id'], title=_title(i), status=i.get('status'), priority=_priority(i)) for i in rows]


def _in_month(day, first):
    return (day.year, day.month) == (first.year, first.month)


def _order(item):
    return (item['kind'] == 'done', item['priority'], item['title'].casefold())


def month_grid(first, items, current, selected=None):
    """Weeks of day cells for the month starting at ``first``, padded with days of the neighbouring months."""
    by_day = {}
    for item in items:
        by_day.setdefault(item['day'], []).append(item)
    weeks = []
    for week in calendar.Calendar(WEEK_START).monthdatescalendar(first.year, first.month):
        weeks.append([dict(day=day, in_month=day.month == first.month, today=day == current,
                           selected=day == selected, tasks=sorted(by_day.get(day, []), key=_order))
                      for day in week])
    return weeks


def weekday_names():
    return [calendar.day_abbr[(WEEK_START + offset) % 7] for offset in range(7)]


def month_strip(items, current, months=STRIP_MONTHS):
    """Per-month counts for the ``months`` months ending with the current one, oldest first."""
    newest = current.replace(day=1)
    strip = []
    for back in range(months - 1, -1, -1):
        first = shift_month(newest, -back)
        in_month = [i for i in items if _in_month(i['day'], first)]
        done = sum(1 for i in in_month if i['kind'] == 'done')
        planned = sum(1 for i in in_month if i['kind'] == 'planned')
        strip.append(dict(first=first, done=done, planned=planned, total=done + planned))
    peak = max((m['total'] for m in strip), default=0) or 1
    for month in strip:
        month['done_pct'] = round(100 * month['done'] / peak)
        month['planned_pct'] = round(100 * month['planned'] / peak)
    return strip


def summary(items, current):
    """The headline numbers: when we last and next engage, what is overdue, and recent activity."""
    done = [i['day'] for i in items if i['kind'] == 'done' and i['day'] <= current]
    upcoming = [i['day'] for i in items if i['kind'] == 'planned' and i['day'] >= current]
    cutoff = current - timedelta(days=RECENT_DAYS)
    last = max(done, default=None)
    following = min(upcoming, default=None)
    return dict(last_done=last, days_since=(current - last).days if last else None,
                next_planned=following, days_until=(following - current).days if following else None,
                overdue=sum(1 for i in items if i['overdue']),
                done_recent=sum(1 for d in done if d > cutoff), recent_days=RECENT_DAYS)


def calendar_context(issues, month=None, day=None, tz=None):
    """Everything the Engagements tab shows, for the month and selected day asked for (both optional)."""
    current = today()
    items = build_items(issues, current, tz)
    selected = parse_day(day)
    first = parse_month(month) or (selected or current).replace(day=1)
    earliest, latest = date(MIN_YEAR, 1, 1), date(MAX_YEAR, 12, 1)
    return dict(today=current, first=first, previous=shift_month(first, -1) if first > earliest else None,
                next=shift_month(first, 1) if first < latest else None,
                min_day=date(MIN_YEAR, 1, 1).isoformat(), max_day=date(MAX_YEAR, 12, 31).isoformat(),
                this_month=current.replace(day=1), selected=selected, weekdays=weekday_names(),
                weeks=month_grid(first, items, current, selected), strip=month_strip(items, current),
                summary=summary(items, current), unscheduled=unscheduled(issues, tz),
                day_items=sorted((i for i in items if selected and i['day'] == selected), key=_order),
                month_count=sum(1 for i in items if _in_month(i['day'], first)))
