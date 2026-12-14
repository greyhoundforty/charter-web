import re
import time
from datetime import date
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes import FakeTracker

import engagements
from app import Settings, create_app

TODAY = date(2026, 12, 11)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    """Pin 'today' and the time zone so the calendar is the same wherever the tests run."""
    monkeypatch.setattr(engagements, 'today', lambda: TODAY)
    monkeypatch.setenv('TZ', 'UTC')
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def tracker():
    return FakeTracker()


@pytest.fixture
def app(tmp_path, tracker):
    app = create_app(Settings(tmp_path, background_sync=False), tracker=tracker)
    app.testing = True
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def pid(client):
    return client.post('/new', data={'name': 'Acme'}).location.rsplit('/', 1)[-1]


@pytest.fixture
def seed(app, pid, tracker):
    """Put tasks in the tracker and in the project's saved task list, as a sync would."""
    def put(*issues):
        tracker.issues = [dict(i) for i in issues]
        project = app.config['CHARTER'].data_dir / pid
        app.extensions['charter'].syncer.snapshots.save(project, [dict(i) for i in issues])
    return put


def issue(id, title=None, status='open', due=None, closed=None, priority=2):
    row = dict(id=id, title=title or id, status=status, priority=priority, created_at='2026-01-01')
    if due:
        row['due_at'] = f'{due}T12:00:00Z'
    if closed:
        row['closed_at'] = f'{closed}T12:00:00Z'
    return row


def calendar_page(client, pid, **query):
    response = client.get(f'/p/{pid}', query_string={'tab': 'engagements', **query})
    assert response.status_code == 200
    return response.get_data(as_text=True)


def strip_labels(page):
    return re.findall(r'<b aria-hidden="true">\d+</b><small aria-hidden="true">([^<]*)</small>', page)


def location(response):
    parts = urlsplit(response.location)
    return parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


# ---- the tab --------------------

def test_the_project_page_has_an_engagements_tab(client, pid):
    page = client.get(f'/p/{pid}').get_data(as_text=True)
    assert f'/p/{pid}?tab=engagements' in page and 'Engagements' in page


def test_the_tab_shows_the_month_the_strip_and_the_numbers(client, pid, seed):
    seed(issue('task-1', 'Kickoff call', 'closed', closed='2026-12-08'), issue('task-2', 'Workshop', due='2026-12-18'),
         issue('task-3', 'Send contract', due='2026-12-01'), issue('task-4', 'Unplanned idea'))
    page = calendar_page(client, pid)
    assert 'December 2026' in page and '<table class="calendar">' in page
    assert page.count('class="strip"') == 1 and page.count('<li>') >= 12
    assert 'Kickoff call' in page and 'Workshop' in page
    assert 'Dec 08, 2026' in page and '(3 days ago)' in page            # last engagement
    assert 'Dec 18, 2026' in page and '(in 7 days)' in page             # next scheduled
    assert re.search(r'<dt>Overdue</dt><dd class="alert">1</dd>', page)
    assert 'Unplanned idea' in page.split('Unscheduled tasks')[1]


def test_an_empty_project_still_renders(client, pid):
    page = calendar_page(client, pid)
    assert 'None yet' in page and 'Nothing scheduled' in page and 'Every open task has a date.' in page
    assert 'Select a day' in page


def test_opening_the_tab_never_calls_the_tracker(client, pid, seed, tracker):
    seed(issue('task-1', due='2026-12-18'))
    tracker.calls.clear()
    calendar_page(client, pid)
    calendar_page(client, pid, month='2026-05', day='2026-05-02')
    assert tracker.calls == []


def test_today_is_marked_and_chips_carry_their_state(client, pid, seed):
    seed(issue('task-1', 'Overdue thing', due='2026-12-02'),
         issue('task-2', 'Done thing', 'closed', closed='2026-12-03'),
         issue('task-3', 'Planned thing', due='2026-12-20'))
    page = calendar_page(client, pid)
    assert re.search(r'class="today "', page)
    assert re.search(r'class="chip planned overdue"[^>]*>Overdue thing', page)
    assert re.search(r'class="chip done"[^>]*>Done thing', page)
    assert re.search(r'class="chip planned"[^>]*>Planned thing', page)


def test_a_closed_task_sits_on_the_day_it_was_closed_not_the_day_it_was_due(client, pid, seed):
    seed(issue('task-1', 'Finished early', 'closed', due='2026-12-28', closed='2026-12-04'))
    closed_day = calendar_page(client, pid, day='2026-12-04')
    assert re.search(r'class="chip done"[^>]*>Finished early', closed_day.split('day-panel')[0])
    assert 'Finished early' in closed_day.split('day-panel')[1] and 'Completed' in closed_day.split('day-panel')[1]
    due_day = calendar_page(client, pid, day='2026-12-28')
    assert 'Finished early' not in due_day.split('day-panel')[1]
    cell_28 = re.search(r'<td class="[^"]*">\s*<a class="daynum"[^>]*>28</a>.*?</td>', due_day, re.S).group(0)
    assert 'Finished early' not in cell_28


def test_a_reopened_task_goes_back_to_its_due_date(client, pid, seed):
    seed(dict(issue('task-1', 'Reopened', due='2026-12-22'), closed_at='2026-12-02T12:00:00Z'))
    page = calendar_page(client, pid, day='2026-12-22')
    assert 'Reopened' in page.split('day-panel')[1] and 'Completed' not in page.split('day-panel')[1]
    assert 'Reopened' not in calendar_page(client, pid, day='2026-12-02').split('day-panel')[1]


def test_a_crowded_day_shows_three_chips_and_a_count_of_the_rest(client, pid, seed):
    seed(*[issue(f'task-{n}', f'Item {n}', due='2026-12-15', priority=n) for n in range(6)])
    page = calendar_page(client, pid)
    assert page.count('class="chip planned"') == 3 and '+3 more' in page
    assert 'Item 0' in page and 'Item 3' not in page.split('Unscheduled')[0]


def test_long_titles_are_cut_in_the_chip_but_complete_in_its_tooltip(client, pid, seed):
    title = 'A very long task title that will not fit inside one calendar cell'
    seed(issue('task-1', title, due='2026-12-15'))
    page = calendar_page(client, pid)
    assert f'title="{title}"' in page and '>A very long task title...<' in page
    assert page.count(title) == 1                                              # shown in full only in the tooltip


def test_titles_are_escaped_everywhere_on_the_tab(client, pid, seed):
    bad = '<script>alert(1)</script>'
    seed(issue('task-1', bad, due='2026-12-15'), issue('task-2', bad, 'closed', closed='2026-12-09'),
         issue('task-3', bad))
    for query in ({}, dict(day='2026-12-15'), dict(day='2026-12-09')):
        assert '<script>alert' not in calendar_page(client, pid, **query)


# ---- navigating --------------------

def test_previous_and_next_month_links_and_the_return_link(client, pid):
    page = calendar_page(client, pid, month='2026-11')
    assert 'November 2026' in page and 'month=2026-10' in page and 'month=2026-12' in page
    assert 'Back to this month' in page
    assert 'Back to this month' not in calendar_page(client, pid)


def test_months_roll_over_the_year(client, pid):
    assert 'January 2027' in calendar_page(client, pid, month='2027-01')
    jan = calendar_page(client, pid, month='2027-01')
    assert 'month=2026-12' in jan and 'month=2027-02' in jan


@pytest.mark.parametrize('month', ['garbage', '2026-13', '0000-01', '9999-12', '', '2026-12-01'])
def test_a_bad_month_shows_this_month(client, pid, month):
    assert 'December 2026' in calendar_page(client, pid, month=month)


def test_strip_labels_show_the_year_only_where_it_is_not_obvious(client, pid):
    page = calendar_page(client, pid)                      # Jan to Dec 2026: the year appears once, on the first column
    labels = strip_labels(page)
    assert labels[0] == 'Jan ’26'
    assert labels[1:] == ['Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


def test_strip_labels_mark_each_new_year(client, pid, monkeypatch):
    monkeypatch.setattr(engagements, 'today', lambda: date(2027, 2, 14))
    labels = strip_labels(calendar_page(client, pid))
    assert labels[0] == 'Mar ’26' and 'Jan ’27' in labels and labels[-1] == 'Feb'
    assert [label for label in labels if '’' in label] == ['Mar ’26', 'Jan ’27']


def test_the_strip_links_to_each_month_and_marks_the_one_shown(client, pid, seed):
    seed(issue('task-1', due='2026-12-18'))
    page = calendar_page(client, pid, month='2026-09')
    assert 'month=2026-01' in page and 'month=2026-12' in page
    assert page.count('aria-current="true"') == 1 and 'September 2026' in page


def test_selecting_a_day_shows_its_tasks_and_an_add_form_with_the_date_filled_in(client, pid, seed):
    seed(issue('task-1', 'Workshop', due='2026-12-18'), issue('task-2', 'Wrap-up', 'closed', closed='2026-12-08'))
    panel = calendar_page(client, pid, day='2026-12-18').split('class="day-panel"')[1].split('Unscheduled tasks')[0]
    assert 'Friday, December 18, 2026' in panel and 'Workshop' in panel
    assert 'name="due" value="2026-12-18"' in panel and 'New task on this day' in panel
    assert panel.count('Remove from calendar') == 1
    done_page = calendar_page(client, pid, day='2026-12-08')
    done_panel = done_page.split('class="day-panel"')[1].split('Unscheduled tasks')[0]
    assert 'Wrap-up' in done_panel and 'Completed' in done_panel and 'Remove from calendar' not in done_panel


def test_a_selected_day_picks_its_own_month_unless_one_is_given(client, pid):
    assert 'February 2027' in calendar_page(client, pid, day='2027-02-10')
    assert 'December 2026' in calendar_page(client, pid, month='2026-12', day='2027-02-10')


def test_a_bad_day_is_ignored(client, pid):
    page = calendar_page(client, pid, day='2026-02-30')
    assert 'Select a day' in page and 'December 2026' in page


# ---- putting tasks on days --------------------

def test_adding_a_task_from_a_day_puts_it_on_that_day(client, pid, seed, tracker):
    seed()
    data = dict(title='Architecture review', due='2026-12-22', view='engagements', month='2026-12', day='2026-12-18')
    response = client.post(f'/p/{pid}/tasks', data=data)
    assert response.status_code == 302
    path, query = location(response)
    assert path == f'/p/{pid}' and query == dict(tab='engagements', month='2026-12', day='2026-12-22')
    assert tracker.issues[0]['due_at'].startswith('2026-12-22')
    page = calendar_page(client, pid, **query)
    assert 'Architecture review' in page.split('day-panel')[1]


def test_adding_a_task_dated_in_another_month_follows_it_there(client, pid, seed):
    seed()
    response = client.post(f'/p/{pid}/tasks', data=dict(title='Next year', due='2027-02-03', view='engagements',
                                                         month='2026-12', day='2026-12-18'))
    assert location(response)[1] == dict(tab='engagements', month='2027-02', day='2027-02-03')


def test_the_tasks_tab_form_still_adds_undated_tasks_and_returns_to_tasks(client, pid, seed, tracker):
    seed()
    response = client.post(f'/p/{pid}/tasks', data=dict(title='Plain task'))
    assert location(response) == (f'/p/{pid}', dict(tab='tasks'))
    assert 'due_at' not in tracker.issues[0]


def test_a_blank_date_on_create_means_no_date(client, pid, seed, tracker):
    seed()
    client.post(f'/p/{pid}/tasks', data=dict(title='No date', due='  '))
    assert 'due_at' not in tracker.issues[0]


@pytest.mark.parametrize('due', ['2026-02-30', 'tomorrow', '12/20/2026', '2026-12-20T10:00', '1969-12-31', '2101-01-01',
                                 '<script>', '2026-12-2'])
def test_a_bad_date_on_create_is_a_400_and_creates_nothing(client, pid, seed, tracker, due):
    seed()
    response = client.post(f'/p/{pid}/tasks', data=dict(title='Bad date', due=due, view='engagements'))
    assert response.status_code == 400 and 'Choose a valid date.' in response.get_data(as_text=True)
    assert tracker.issues == []


def test_moving_a_task_follows_it_to_its_new_day(client, pid, seed, tracker):
    seed(issue('task-1', 'Workshop', due='2026-12-18'))
    response = client.post(f'/p/{pid}/tasks/schedule', data=dict(task='task-1', due='2026-12-30', month='2026-12',
                                                                  day='2026-12-18'))
    assert response.status_code == 302
    assert location(response)[1] == dict(tab='engagements', month='2026-12', day='2026-12-30')
    assert tracker.issues[0]['due_at'].startswith('2026-12-30')
    page = calendar_page(client, pid, day='2026-12-30')
    assert 'Workshop' in page.split('day-panel')[1] and 'Nothing on this day' not in page.split('day-panel')[1]
    assert 'Nothing on this day' in calendar_page(client, pid, day='2026-12-18')


def test_scheduling_an_unscheduled_task(client, pid, seed, tracker):
    seed(issue('task-1', 'Idea'))
    assert 'Idea' in calendar_page(client, pid).split('Unscheduled tasks')[1]
    client.post(f'/p/{pid}/tasks/schedule', data=dict(task='task-1', due='2026-12-24'))
    page = calendar_page(client, pid)
    assert 'Every open task has a date.' in page and 'class="chip planned"' in page and 'Idea' in page


def test_removing_a_task_from_the_calendar_keeps_the_task(client, pid, seed, tracker):
    seed(issue('task-1', 'Workshop', due='2026-12-18'))
    response = client.post(f'/p/{pid}/tasks/schedule', data=dict(task='task-1', action='clear', due='2026-12-18',
                                                                  month='2026-12', day='2026-12-18'))
    assert location(response)[1] == dict(tab='engagements', month='2026-12', day='2026-12-18')
    assert 'due_at' not in tracker.issues[0]
    page = calendar_page(client, pid)
    assert 'class="chip' not in page and 'Workshop' in page.split('Unscheduled tasks')[1]


def test_the_clear_button_works_without_a_valid_date_field(client, pid, seed, tracker):
    seed(issue('task-1', due='2026-12-18'))
    assert client.post(f'/p/{pid}/tasks/schedule', data=dict(task='task-1', action='clear', due='')).status_code == 302
    assert 'due_at' not in tracker.issues[0]


@pytest.mark.parametrize('data', [
    dict(task='task-1'), dict(task='task-1', due=''), dict(task='task-1', due='2026-02-30'),
    dict(task='task-1', due='soon'), dict(task='nope', due='2026-12-20'), dict(task='', due='2026-12-20'),
    dict(due='2026-12-20'), dict(task='task-1; rm -rf', due='2026-12-20'), dict(task='../task-1', due='2026-12-20'),
])
def test_bad_scheduling_requests_are_400s_and_change_nothing(client, pid, seed, tracker, data):
    seed(issue('task-1', due='2026-12-18'))
    tracker.calls.clear()
    assert client.post(f'/p/{pid}/tasks/schedule', data=data).status_code == 400
    assert tracker.calls == [] and tracker.issues[0]['due_at'].startswith('2026-12-18')


def test_the_redirect_only_ever_uses_validated_dates(client, pid, seed):
    seed(issue('task-1', due='2026-12-18'))
    hostile = dict(task='task-1', action='clear', month='https://evil.example/', day='javascript:alert(1)')
    response = client.post(f'/p/{pid}/tasks/schedule', data=hostile)
    assert location(response) == (f'/p/{pid}', dict(tab='engagements'))
    assert 'evil' not in response.location and 'javascript' not in response.location


def test_unknown_projects_and_a_tracker_failure(client, pid, seed, tracker):
    assert client.post('/p/nope/tasks/schedule', data=dict(task='task-1', due='2026-12-20')).status_code == 404
    seed(issue('task-1', due='2026-12-18'))
    tracker.fail = True
    response = client.post(f'/p/{pid}/tasks/schedule', data=dict(task='task-1', due='2026-12-20'))
    assert response.status_code == 503 and 'down' in response.get_data(as_text=True)
    assert tracker.issues[0]['due_at'].startswith('2026-12-18')


def test_a_foreign_origin_cannot_schedule(client, pid, seed, tracker):
    seed(issue('task-1', due='2026-12-18'))
    response = client.post(f'/p/{pid}/tasks/schedule', data=dict(task='task-1', due='2026-12-20'),
                           headers={'Origin': 'https://evil.example'})
    assert response.status_code == 403 and tracker.issues[0]['due_at'].startswith('2026-12-18')


# ---- the Tasks tab and time zones --------------------

def test_the_tasks_tab_shows_due_dates(client, pid, seed):
    seed(issue('task-1', 'Dated', due='2026-12-18'), issue('task-2', 'Undated'))
    page = client.get(f'/p/{pid}', query_string=dict(tab='tasks')).get_data(as_text=True)
    assert 'due Dec 18, 2026' in page and page.count(' · due ') == 1


def test_days_follow_the_servers_time_zone(client, pid, seed, monkeypatch):
    seed(dict(issue('task-1', 'Late evening'), due_at='2026-12-21T03:00:00Z'))          # 22:00 on the 20th in UTC-5
    assert 'class="chip planned"' in calendar_page(client, pid, day='2026-12-21')
    monkeypatch.setenv('TZ', 'Etc/GMT+5')
    time.tzset()
    page = calendar_page(client, pid, day='2026-12-20')
    assert 'Late evening' in page.split('day-panel')[1]
    assert 'due Dec 20, 2026' in client.get(f'/p/{pid}', query_string=dict(tab='tasks')).get_data(as_text=True)


def test_unreadable_task_data_never_breaks_the_page(client, pid, seed):
    seed(dict(id='task-1', status='open', title='Bad stamp', due_at='not a date'), dict(id='task-2', status='closed'),
         dict(id='task-3', status='open', title=None, due_at='2026-12-15T12:00:00Z'))
    page = calendar_page(client, pid)
    assert page.count('class="chip') == 1 and 'Bad stamp' in page.split('Unscheduled tasks')[1]
    assert client.get(f'/p/{pid}', query_string=dict(tab='tasks')).status_code == 200


def test_odd_task_records_render_a_page_not_a_500(client, pid, app):
    odd = [dict(id='task-1', status='open', title=5, priority=None, due_at='2026-12-15T12:00:00Z'),
           dict(id='task-2', status='open', title=['x'], priority='high', created_at=7),
           dict(id=7, status='open'), 'junk', None]
    app.extensions['charter'].syncer.snapshots.save(app.config['CHARTER'].data_dir / pid, odd)
    page = calendar_page(client, pid, day='2026-12-15')
    assert '>5<' in page.split('day-panel')[1] and 'task-2' in page.split('Unscheduled tasks')[1]


def test_deleting_a_project_with_a_calendar_is_unaffected(client, pid, seed):
    seed(issue('task-1', due='2026-12-18'))
    assert client.post(f'/p/{pid}/delete').status_code == 302


# ---- the real Beads CLI --------------------

@pytest.mark.integration
@pytest.mark.parametrize('zone', ['UTC', 'America/New_York', 'Pacific/Auckland'])
def test_a_date_survives_the_real_beads_cli_in_any_time_zone(tmp_path, monkeypatch, zone):
    monkeypatch.setenv('TZ', zone)
    time.tzset()
    app = create_app(Settings(tmp_path, background_sync=False))                       # the real BeadsCLI
    app.testing = True
    client = app.test_client()
    real_pid = client.post('/new', data={'name': 'Real tracker'}).location.rsplit('/', 1)[-1]

    client.post(f'/p/{real_pid}/tasks', data=dict(title='Dated', due='2026-12-20', view='engagements'))
    page = calendar_page(client, real_pid, day='2026-12-20')
    panel = page.split('day-panel')[1]
    assert 'Dated' in panel and 'Nothing on this day' not in panel
    tasks_tab = client.get(f'/p/{real_pid}', query_string=dict(tab='tasks')).get_data(as_text=True)
    assert 'due Dec 20, 2026' in tasks_tab

    task_id = re.search(r'name="task" value="(task-[a-z0-9.]+)"', panel).group(1)
    client.post(f'/p/{real_pid}/tasks/schedule', data=dict(task=task_id, due='2027-01-05'))
    assert 'Dated' in calendar_page(client, real_pid, day='2027-01-05').split('day-panel')[1]
    assert 'Nothing on this day' in calendar_page(client, real_pid, day='2026-12-20')

    client.post(f'/p/{real_pid}/tasks/schedule', data=dict(task=task_id, action='clear'))
    assert 'Dated' in calendar_page(client, real_pid).split('Unscheduled tasks')[1]

    client.post(f'/p/{real_pid}/tasks/schedule', data=dict(task=task_id, due='2026-12-24'))
    client.post(f'/p/{real_pid}/tasks', data=dict(close=task_id))
    closed_today = calendar_page(client, real_pid, day=engagements.today().isoformat())
    assert re.search(r'class="chip done"[^>]*>Dated', closed_today)          # a closed task sits on the day closed


# ---- review findings: limits, unreadable instants, accessibility ----------------------------------------------------

def test_navigation_links_stop_at_the_supported_years(client, pid):
    early = calendar_page(client, pid, month='1970-01')
    assert 'month=1969-12' not in early and 'month=1970-02' in early and 'January 1970' in early
    late = calendar_page(client, pid, month='2100-12')
    assert 'month=2101-01' not in late and 'month=2100-11' in late and 'December 2100' in late


def test_date_fields_carry_the_supported_range(client, pid, seed):
    seed(issue('task-1', due='2026-12-18'), issue('task-2'))
    page = calendar_page(client, pid, day='2026-12-18')
    dates = re.findall(r'<input type="date"[^>]*>', page)
    assert len(dates) == 3 and all('min="1970-01-01"' in d and 'max="2100-12-31"' in d for d in dates)


@pytest.mark.parametrize('zone, stamps', [('America/New_York', ('0001-01-01T00:00:00Z',)),
                                          ('Pacific/Auckland', ('9999-12-31T23:59:59Z',))])
def test_unreadable_instants_never_500_either_tab(client, pid, app, monkeypatch, zone, stamps):
    monkeypatch.setenv('TZ', zone)
    time.tzset()
    odd = [dict(id='task-1', status='open', title='Ancient', due_at=stamps[0], priority=2),
           dict(id='task-2', status='closed', title='Far future', closed_at=stamps[0], priority=2),
           dict(id='task-3', status='open', title='Fine', due_at='2026-12-15T12:00:00Z', priority=2)]
    app.extensions['charter'].syncer.snapshots.save(app.config['CHARTER'].data_dir / pid, odd)
    page = calendar_page(client, pid)
    assert 'Fine' in page and 'Ancient' in page.split('Unscheduled tasks')[1]
    tasks = client.get(f'/p/{pid}', query_string=dict(tab='tasks'))
    assert tasks.status_code == 200 and re.search(r'due Dec 1[56], 2026', tasks.get_data(as_text=True))


def test_a_closed_stamp_in_the_future_counts_as_done_today_everywhere(client, pid, seed):
    seed(dict(issue('task-1', 'Skewed', 'closed'), closed_at='2026-12-20T12:00:00Z'))
    page = calendar_page(client, pid)
    assert re.search(r'class="chip done"[^>]*>Skewed', page) and '(today)' in page
    assert re.search(r'Engagements <b class="count">1</b>', page)


def test_the_calendar_is_usable_by_assistive_tech(client, pid, seed):
    seed(issue('task-1', 'Workshop', due='2026-12-18'), issue('task-2', 'Wrap-up', 'closed', closed='2026-12-08'))
    page = calendar_page(client, pid, day='2026-12-18')
    assert page.count('aria-current="date"') == 1
    today_link = re.search(r'<a class="daynum" aria-current="date"[^>]*>11</a>', page)
    assert today_link and 'aria-label="Friday, December 11"' in today_link.group(0)
    selected = re.search(r'<a class="daynum"[^>]*aria-label="Friday, December 18, 1 task, selected"', page)
    assert selected
    assert re.search(r'<a class="chip[^>]*aria-hidden="true" tabindex="-1"', page)
    strip = page.split('class="strip"')[1].split('</ol>')[0]
    assert 'aria-hidden="true"' in strip and 'sr-only' in strip and strip.count('December 2026: 1 done, 1 planned') >= 1
    assert '<caption class="sr-only">Tasks in December 2026</caption>' in page


# ---- the same tasks as the board --------------------

def test_a_task_added_from_a_day_can_carry_a_priority(client, pid, tracker):
    client.post(f'/p/{pid}/tasks', data=dict(title='Urgent', due='2026-12-22', priority='0', view='engagements'))
    assert str(tracker.issues[0]['priority']) == '0'


def test_an_unscheduled_task_can_be_added_from_the_tab(client, pid, tracker):
    response = client.post(f'/p/{pid}/tasks', data=dict(title='Someday', priority='3', view='engagements',
                                                         month='2026-12'))
    assert location(response)[1] == dict(tab='engagements', month='2026-12')
    assert tracker.issues[0]['title'] == 'Someday' and not tracker.issues[0].get('due_at')


def test_the_tab_shows_priority_and_links_to_the_board(client, pid, seed):
    seed(issue('task-1', 'Workshop', due='2026-12-18', priority=1), issue('task-2', 'Idea', priority=3))
    page = calendar_page(client, pid, day='2026-12-18')
    assert 'P1' in page and 'P3' in page
    assert f'/tasks?project={pid}&amp;status=open' in page
    assert 'name="priority"' in page


def test_a_task_closes_from_the_calendar_and_returns_to_the_same_day(client, pid, seed, tracker):
    seed(issue('task-1', 'Workshop', due='2026-12-18'), issue('task-2', 'Idea'))
    page = calendar_page(client, pid, day='2026-12-18')
    assert page.count('name="close"') == 2
    response = client.post(f'/p/{pid}/tasks', data=dict(close='task-1', view='engagements', month='2026-12',
                                                         day='2026-12-18'))
    assert location(response)[1] == dict(tab='engagements', month='2026-12', day='2026-12-18')
    assert [i['status'] for i in tracker.issues] == ['closed', 'open']
