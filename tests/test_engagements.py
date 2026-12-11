from datetime import date, timedelta, timezone

import pytest

import engagements as eng

TODAY = date(2026, 12, 11)                         # a Friday
UTC = timezone.utc
EST = timezone(timedelta(hours=-5))
NZDT = timezone(timedelta(hours=13))


def task(id, status='open', due=None, closed=None, title=None, priority=2, **extra):
    issue = dict(id=id, status=status, title=title or id, priority=priority, **extra)
    if due:
        issue['due_at'] = due
    if closed:
        issue['closed_at'] = closed
    return issue


# ---- days and months ----------------------------------------------------------------------------------------

def test_local_day_follows_the_time_zone_beads_used_for_the_date():
    stamp = '2026-12-20T05:00:00Z'                      # "2026-12-20" entered on a machine in New York
    assert eng.local_day(stamp, EST) == date(2026, 12, 20)
    assert eng.local_day('2026-12-19T11:00:00Z', NZDT) == date(2026, 12, 20)      # entered in Auckland
    assert eng.local_day('2026-12-20T00:00:00Z', UTC) == date(2026, 12, 20)
    assert eng.local_day('2026-12-20T03:00:00Z', EST) == date(2026, 12, 19)    # a real instant, late the day before


def test_local_day_accepts_offsets_and_defaults_to_this_machine():
    assert eng.local_day('2026-12-20T05:00:00+00:00', UTC) == date(2026, 12, 20)
    assert isinstance(eng.local_day('2026-12-20T12:00:00Z'), date)


@pytest.mark.parametrize('bad', ['', 'x', '2026-13-01', '2026-02-30', None, 5, '2026/12/20', '2026-12-2', ' 2026-12-20',
                                 '2026-12-20 ', '1969-12-31', '2101-01-01', '٢٠٢٦-١٢-٢٠', '2026-12-20T00:00'])
def test_parse_day_rejects_everything_but_a_real_date_in_range(bad):
    assert eng.parse_day(bad) is None


def test_parse_day_accepts_dates():
    assert eng.parse_day('2026-12-20') == date(2026, 12, 20) and eng.parse_day('2028-02-29') == date(2028, 2, 29)
    assert eng.parse_day('1970-01-01') and eng.parse_day('2100-12-31')


@pytest.mark.parametrize('value, expected', [
    ('2026-12', date(2026, 12, 1)), ('1970-01', date(1970, 1, 1)), ('2100-12', date(2100, 12, 1)),
    ('2026-00', None), ('2026-13', None), ('1969-12', None), ('2101-01', None), ('26-12', None), ('2026-1', None),
    ('2026-12-01', None), ('', None), (None, None), (202612, None), ('2026-12 ', None), ('٢٠٢٦-١٢', None),
])
def test_parse_month(value, expected):
    assert eng.parse_month(value) == expected


def test_parse_month_returns_the_fallback_when_unusable():
    assert eng.parse_month('nope', fallback='x') == 'x'


def test_month_key_is_zero_padded():
    assert eng.month_key(date(2026, 3, 9)) == '2026-03'


@pytest.mark.parametrize('start, delta, expected', [
    (date(2026, 12, 1), 1, date(2027, 1, 1)), (date(2026, 1, 1), -1, date(2025, 12, 1)),
    (date(2026, 12, 1), 0, date(2026, 12, 1)), (date(2026, 3, 1), -14, date(2025, 1, 1)),
    (date(2026, 3, 1), 22, date(2028, 1, 1)),
])
def test_shift_month(start, delta, expected):
    assert eng.shift_month(start, delta) == expected


# ---- which tasks land where ---------------------------------------------------------------------------------------

def test_open_tasks_sit_on_their_due_date_and_closed_ones_on_the_day_closed():
    items = eng.build_items([
        task('a', due='2026-12-20T12:00:00Z'),
        task('b', 'closed', due='2026-12-01T12:00:00Z', closed='2026-12-08T15:00:00Z'),
        task('c', 'in_progress', due='2026-12-12T12:00:00Z'),
    ], TODAY, UTC)
    placed = {i['id']: (i['day'], i['kind']) for i in items}
    assert placed == {'a': (date(2026, 12, 20), 'planned'), 'b': (date(2026, 12, 8), 'done'),
                      'c': (date(2026, 12, 12), 'planned')}


def test_overdue_means_open_and_before_today():
    items = {i['id']: i for i in eng.build_items([
        task('past', due='2026-12-10T12:00:00Z'), task('today', due='2026-12-11T12:00:00Z'),
        task('future', due='2026-12-12T12:00:00Z'), task('done', 'closed', due='2026-01-01T12:00:00Z',
                                                          closed='2026-12-01T12:00:00Z')], TODAY, UTC)}
    assert [items[k]['overdue'] for k in ('past', 'today', 'future', 'done')] == [True, False, False, False]


def test_tasks_without_a_usable_date_are_not_placed():
    assert eng.build_items([
        task('none'), task('closed-no-stamp', 'closed'), task('junk', due='tomorrow-ish'), task('empty', due=''),
        task('tomb', 'tombstone', due='2026-12-20T12:00:00Z'), 'not a dict', None, 7, {},
        dict(status='open', due_at='2026-12-20T12:00:00Z'),                                 # no id
        dict(id='num', status='open', due_at=12345),
    ], TODAY, UTC) == []


def test_items_default_missing_fields():
    [item] = eng.build_items([dict(id='x', status='open', due_at='2026-12-20T12:00:00Z')], TODAY, UTC)
    assert item['title'] == 'x' and item['priority'] == 2


def test_unscheduled_lists_open_undated_tasks_most_important_first():
    rows = eng.unscheduled([
        task('late', priority=3, created_at='2026-01-01'), task('urgent', priority=0, created_at='2026-03-01'),
        task('older', priority=3, created_at='2025-01-01'), task('dated', due='2026-12-20T12:00:00Z'),
        task('closed', 'closed'), task('tomb', 'tombstone'), task('garbage-date', due='soon', priority=1),
        'junk', dict(status='open'),
    ])
    assert [r['id'] for r in rows] == ['urgent', 'garbage-date', 'older', 'late']
    assert rows[0].keys() == {'id', 'title', 'status', 'priority'}


# ---- the month grid ------------------------------------------------------------------------------------------------

def days(weeks):
    return [cell['day'] for week in weeks for cell in week]


def test_grid_is_sunday_first_and_pads_with_neighbouring_days():
    weeks = eng.month_grid(date(2026, 12, 1), [], TODAY)                 # 1 Dec 2026 is a Tuesday
    assert eng.weekday_names() == ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
    assert len(weeks) == 5 and all(len(w) == 7 for w in weeks)
    assert weeks[0][0]['day'] == date(2026, 11, 29) and weeks[-1][-1]['day'] == date(2027, 1, 2)
    assert [c['in_month'] for c in weeks[0]] == [False, False, True, True, True, True, True]
    assert len(set(days(weeks))) == 35 and days(weeks) == sorted(days(weeks))


@pytest.mark.parametrize('first, rows', [
    (date(2026, 8, 1), 6),        # a 31-day month starting on Saturday needs six weeks
    (date(2026, 2, 1), 4),        # exactly four weeks, Sunday to Saturday
    (date(2028, 2, 1), 5),        # leap February
    (date(2026, 12, 1), 5),
])
def test_grid_has_as_many_weeks_as_the_month_needs(first, rows):
    weeks = eng.month_grid(first, [], TODAY)
    following = eng.shift_month(first, 1)
    assert len(weeks) == rows
    assert sum(c['in_month'] for w in weeks for c in w) == (following - first).days


def test_grid_flags_today_and_the_selected_day():
    weeks = eng.month_grid(date(2026, 12, 1), [], TODAY, selected=date(2026, 12, 25))
    flat = [c for w in weeks for c in w]
    assert [c['day'] for c in flat if c['today']] == [TODAY]
    assert [c['day'] for c in flat if c['selected']] == [date(2026, 12, 25)]


def test_grid_places_items_and_orders_each_day_planned_first_then_by_priority():
    later = date(2026, 12, 31)
    items = eng.build_items([
        task('z-done', 'closed', closed='2026-12-15T12:00:00Z'),
        task('b-low', priority=3, due='2026-12-15T12:00:00Z'),
        task('a-high', priority=0, due='2026-12-15T12:00:00Z'),
        task('B-low', priority=3, due='2026-12-15T12:00:00Z'),
        task('other', due='2026-12-16T12:00:00Z'), task('outside', due='2027-02-15T12:00:00Z'),
    ], later, UTC)
    cells = {c['day']: c for w in eng.month_grid(date(2026, 12, 1), items, later) for c in w}
    assert [i['id'] for i in cells[date(2026, 12, 15)]['tasks']] == ['a-high', 'b-low', 'B-low', 'z-done']
    assert [i['id'] for i in cells[date(2026, 12, 16)]['tasks']] == ['other']
    assert 'outside' not in [i['id'] for c in cells.values() for i in c['tasks']]


def test_a_neighbouring_months_item_shows_in_the_padding_cells():
    items = eng.build_items([task('dec31', due='2026-12-31T12:00:00Z')], TODAY, UTC)
    cells = {c['day']: c for w in eng.month_grid(date(2027, 1, 1), items, TODAY) for c in w}
    cell = cells[date(2026, 12, 31)]
    assert [i['id'] for i in cell['tasks']] == ['dec31'] and not cell['in_month']


# ---- the 12-month strip --------------------------------------------------------------------------------------------

def test_strip_covers_twelve_months_ending_now_oldest_first():
    strip = eng.month_strip([], TODAY)
    assert [m['first'] for m in strip][0] == date(2026, 1, 1) and strip[-1]['first'] == date(2026, 12, 1)
    assert len(strip) == 12 and all(m['total'] == 0 and m['done_pct'] == 0 for m in strip)


def test_strip_counts_done_and_planned_per_month_and_ignores_older_months():
    items = eng.build_items([
        task('1', 'closed', closed='2026-12-02T12:00:00Z'), task('2', 'closed', closed='2026-12-09T12:00:00Z'),
        task('3', due='2026-12-28T12:00:00Z'), task('4', 'closed', closed='2026-01-05T12:00:00Z'),
        task('5', 'closed', closed='2025-12-31T12:00:00Z'), task('6', due='2027-01-02T12:00:00Z'),
    ], TODAY, UTC)
    strip = {m['first']: m for m in eng.month_strip(items, TODAY)}
    assert (strip[date(2026, 12, 1)]['done'], strip[date(2026, 12, 1)]['planned']) == (2, 1)
    assert (strip[date(2026, 1, 1)]['done'], strip[date(2026, 1, 1)]['total']) == (1, 1)
    assert sum(m['total'] for m in strip.values()) == 4                  # 2025-12 and 2027-01 are outside the window


def test_strip_bar_heights_are_relative_to_the_busiest_month():
    issues = [task(str(n), 'closed', closed='2026-12-0%dT12:00:00Z' % (n + 1)) for n in range(4)]
    issues += [task('p', due='2026-12-20T12:00:00Z'), task('h', 'closed', closed='2026-06-01T12:00:00Z')]
    items = eng.build_items(issues, TODAY, UTC)
    strip = {m['first']: m for m in eng.month_strip(items, TODAY)}
    assert (strip[date(2026, 12, 1)]['done_pct'], strip[date(2026, 12, 1)]['planned_pct']) == (80, 20)
    assert strip[date(2026, 6, 1)]['done_pct'] == 20


def test_strip_across_a_year_boundary():
    strip = eng.month_strip([], date(2027, 2, 14))
    assert strip[0]['first'] == date(2026, 3, 1) and strip[-1]['first'] == date(2027, 2, 1)


# ---- the headline numbers -----------------------------------------------------------------------------------------

def test_summary_of_nothing():
    assert eng.summary([], TODAY) == dict(last_done=None, days_since=None, next_planned=None, days_until=None,
                                          overdue=0, done_recent=0, recent_days=90)


def test_summary_last_next_overdue_and_recent():
    items = eng.build_items([
        task('d1', 'closed', closed='2026-12-08T12:00:00Z'), task('d0', 'closed', closed='2026-10-01T12:00:00Z'),
        task('late', due='2026-12-01T12:00:00Z'), task('late2', due='2026-12-10T12:00:00Z'),
        task('soon', due='2026-12-14T12:00:00Z'), task('later', due='2027-03-01T12:00:00Z'),
    ], TODAY, UTC)
    s = eng.summary(items, TODAY)
    assert (s['last_done'], s['days_since']) == (date(2026, 12, 8), 3)
    assert (s['next_planned'], s['days_until']) == (date(2026, 12, 14), 3)
    assert s['overdue'] == 2 and s['done_recent'] == 2


def test_summary_treats_today_as_both_past_and_upcoming_edges():
    items = eng.build_items([task('now', 'closed', closed='2026-12-11T09:00:00Z'),
                             task('same', due='2026-12-11T12:00:00Z')], TODAY, UTC)
    s = eng.summary(items, TODAY)
    assert (s['days_since'], s['days_until'], s['overdue']) == (0, 0, 0)


def test_recent_window_is_exactly_ninety_days():
    edge = TODAY - timedelta(days=90)
    inside = TODAY - timedelta(days=89)
    items = eng.build_items([task('edge', 'closed', closed=f'{edge}T12:00:00Z'),
                             task('in', 'closed', closed=f'{inside}T12:00:00Z')], TODAY, UTC)
    assert eng.summary(items, TODAY)['done_recent'] == 1


# ---- the whole page's data ------------------------------------------------------------------------------------------

@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(eng, 'today', lambda: TODAY)


def test_context_defaults_to_the_current_month(today):
    ctx = eng.calendar_context([task('a', due='2026-12-20T12:00:00Z')], tz=UTC)
    assert ctx['first'] == date(2026, 12, 1)
    assert (ctx['previous'], ctx['next']) == (date(2026, 11, 1), date(2027, 1, 1))
    assert ctx['today'] == TODAY and ctx['this_month'] == date(2026, 12, 1) and ctx['selected'] is None
    assert ctx['month_count'] == 1 and ctx['day_items'] == [] and ctx['weekdays'][0] == 'Sun'


def test_context_month_and_day_parameters(today):
    issues = [task('nov', due='2026-11-05T12:00:00Z'), task('dec', due='2026-12-20T12:00:00Z')]
    assert eng.calendar_context(issues, month='2026-11', tz=UTC)['month_count'] == 1
    picked = eng.calendar_context(issues, day='2026-11-05', tz=UTC)
    assert picked['first'] == date(2026, 11, 1) and [i['id'] for i in picked['day_items']] == ['nov']
    both = eng.calendar_context(issues, month='2026-12', day='2026-11-05', tz=UTC)
    assert both['first'] == date(2026, 12, 1) and [i['id'] for i in both['day_items']] == ['nov']


@pytest.mark.parametrize('month, day', [('garbage', 'garbage'), ('2026-13', '2026-02-30'), ('0000-01', '9999-12-31'),
                                        ('', ''), (None, None), ('2026-12\n', '2026-12-20\n')])
def test_context_falls_back_to_this_month_on_bad_input(today, month, day):
    ctx = eng.calendar_context([], month=month, day=day, tz=UTC)
    assert ctx['first'] == date(2026, 12, 1) and ctx['selected'] is None


def test_context_includes_unscheduled_and_the_selected_days_items_in_order(today):
    issues = [task('u', priority=1), task('a', priority=3, due='2026-12-08T12:00:00Z'),
              task('b', priority=0, due='2026-12-08T12:00:00Z'), task('c', 'closed', closed='2026-12-08T09:00:00Z')]
    ctx = eng.calendar_context(issues, day='2026-12-08', tz=UTC)
    assert [i['id'] for i in ctx['day_items']] == ['b', 'a', 'c'] and [u['id'] for u in ctx['unscheduled']] == ['u']


# ---- odd task records never break the page ----------------------------------------------------------------------

ODD = [
    dict(id='odd-1', status='open', title=5, priority=None, due_at='2026-12-15T12:00:00Z', created_at=7),
    dict(id='odd-2', status='open', title=['x'], priority='high', due_at='2026-12-15T12:00:00Z'),
    dict(id='odd-3', status='open', title=None, priority=True, due_at='2026-12-15T12:00:00Z'),
    dict(id='odd-4', status='open', title=5, priority=None, created_at=7),
    dict(id='odd-5', status='open', priority=1.5, created_at=None),
    dict(id=7, status='open', due_at='2026-12-15T12:00:00Z'),
    dict(id=['a'], status='open'),
]


def test_odd_titles_priorities_and_ids_are_coerced_not_fatal(today):
    ctx = eng.calendar_context(ODD, day='2026-12-15', tz=UTC)
    assert sorted(i['id'] for i in ctx['day_items']) == ['odd-1', 'odd-2', 'odd-3']
    assert all(isinstance(i['title'], str) and i['priority'] == 2 for i in ctx['day_items'])
    assert sorted(u['id'] for u in ctx['unscheduled']) == ['odd-4', 'odd-5']
    assert all(isinstance(u['title'], str) for u in ctx['unscheduled'])


# ---- range limits, clock skew and unreadable instants -------------------------------------------------------------

@pytest.mark.parametrize('stamp, tz', [('0001-01-01T00:00:00Z', EST), ('9999-12-31T23:59:59Z', NZDT),
                                       ('0001-01-01T00:00:00+00:00', EST)])
def test_instants_with_no_day_in_this_zone_are_a_value_error_not_an_overflow(stamp, tz):
    with pytest.raises(ValueError):
        eng.local_day(stamp, tz)


def test_such_tasks_are_skipped_instead_of_breaking_everything():
    issues = [task('ok', due='2026-12-15T12:00:00Z'), task('ancient', due='0001-01-01T00:00:00Z'),
              task('far', 'closed', closed='9999-12-31T23:59:59Z')]
    # Which instants overflow depends on the zone: year 1 west of UTC, year 9999 east of it.
    assert sorted(i['id'] for i in eng.build_items(issues, TODAY, NZDT)) == ['ancient', 'ok']
    assert sorted(i['id'] for i in eng.build_items(issues, TODAY, EST)) == ['far', 'ok']
    assert [u['id'] for u in eng.unscheduled(issues, NZDT)] == []              # both open tasks are dated there
    assert [u['id'] for u in eng.unscheduled(issues, EST)] == ['ancient']      # year 1 has no day in this zone


def test_a_task_cannot_have_been_closed_in_the_future():
    [item] = eng.build_items([task('skewed', 'closed', closed='2026-12-20T12:00:00Z')], TODAY, UTC)
    assert item['day'] == TODAY and item['kind'] == 'done' and not item['overdue']
    s = eng.summary([item], TODAY)
    strip = eng.month_strip([item], TODAY)
    assert s['last_done'] == TODAY and s['done_recent'] == 1 and strip[-1]['done'] == 1     # every number agrees


def test_navigation_stops_at_the_supported_years(today):
    first = eng.calendar_context([], month='1970-01', tz=UTC)
    assert first['previous'] is None and first['next'] == date(1970, 2, 1)
    last = eng.calendar_context([], month='2100-12', tz=UTC)
    assert last['next'] is None
    assert last['previous'] == date(2100, 11, 1)
    middle = eng.calendar_context([], month='2026-06', tz=UTC)
    assert middle['previous'] and middle['next']
    assert (middle['min_day'], middle['max_day']) == ('1970-01-01', '2100-12-31')
