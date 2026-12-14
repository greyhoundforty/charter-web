import json
from pathlib import Path

import pytest
from export_bundle import EXPORT_DATE, project

import importer

FIXTURE = Path(__file__).parent / 'fixtures' / 'charter-app-export.json'


def mapped(raw=None, **overrides):
    raw = raw if raw is not None else project(**overrides)
    return importer.map_project(raw, 0, EXPORT_DATE)


def by_title(item, title):
    return next(t for t in item.tasks if t['title'] == title)


def test_maps_name_tags_and_links():
    item = mapped()
    assert item.name == 'Acme Corp' and item.index == 0 and not item.problems
    assert item.tags == ['powervs', 'vpc']
    assert item.links == {'IBM Sales Cloud': 'https://isc.example.org/opp/1001',
                          'GTM Navigator': 'https://gtm.example.org/acme',
                          'OneDrive folder': 'https://onedrive.example.org/acme'}


def test_tags_are_normalised_deduplicated_and_unusable_ones_reported():
    item = mapped(tags=['  PowerVS ', 'powervs', 'a  b', '', 'x' * 65, 5, None])
    assert item.tags == ['powervs', 'a b']
    assert any('tag' in w.lower() for w in item.warnings)


def test_unsafe_links_are_reported_not_kept():
    item = mapped(iscOpportunityLink='javascript:alert(1)', gtmNavAccountLink='', oneDriveFolderLink='not a url')
    assert item.links == {}
    assert any('IBM Sales Cloud' in w for w in item.warnings) and any('OneDrive folder' in w for w in item.warnings)
    assert not any('GTM Navigator' in w for w in item.warnings)          # an empty link is simply absent


def test_notes_keep_content_and_original_dates():
    first = mapped().notes[0]
    assert first == {'title': 'Kickoff call', 'body': 'Agreed scope.\n\n- Phase one covers two clusters',
                     'created': '2026-11-02T15:00:00.000000+00:00'}


def test_missing_note_title_becomes_imported_note():
    assert mapped().notes[1]['title'] == 'Imported note'
    assert mapped(notes=[dict(title='   ', content='x', createdAt=EXPORT_DATE)]).notes[0]['title'] == 'Imported note'


def test_open_and_completed_tasks():
    item = mapped()
    assert by_title(item, 'Collect inventory') == dict(
        title='Collect inventory', issue_type='task', priority=2, status='open', created_at='2026-11-02T08:00:00Z')
    done = by_title(item, 'Send SOW')
    assert done['status'] == 'closed' and done['closed_at'] == '2026-11-10T16:30:00Z'
    assert done['created_at'] == '2026-11-03T09:00:00Z'
    undated = mapped(tasks=[dict(title='x', isCompleted=True, createdAt='2026-11-03T09:00:00Z')]).tasks[0]
    assert undated['closed_at'] == '2026-11-03T09:00:00Z'


def test_section_name_goes_in_the_description():
    assert by_title(mapped(), 'Map workloads')['description'] == 'Section: Mapping'
    assert 'description' not in by_title(mapped(), 'Collect inventory')


def test_task_due_date_is_read_when_present():
    due = dict(title='x', isCompleted=False, createdAt=EXPORT_DATE, dueDate='2027-02-01T05:00:00Z')
    task = mapped(tasks=[due]).tasks[0]
    assert task['due_at'] == '2027-02-01T05:00:00Z'


def test_held_meeting_is_a_closed_task_on_its_date():
    task = by_title(mapped(), 'Design review')
    assert task['status'] == 'closed' and task['closed_at'] == '2026-11-12T18:00:00Z'
    assert 'Reviewed the design with the team.' in task['description'] and 'Sam Rivera' in task['description']


def test_scheduled_meeting_is_an_open_task_due_that_day():
    task = by_title(mapped(), 'Weekly status call')
    assert task['status'] == 'open' and task['due_at'] == '2027-01-12T15:00:00Z' and 'closed_at' not in task


def test_cancelled_meeting_is_counted_in_the_details_note_not_imported():
    item = mapped()
    assert not any(t['title'] == 'Sync' for t in item.tasks)
    assert 'Cancelled meetings' in item.details and 'Sync' in item.details and '2026-11-20' in item.details


def test_meeting_title_falls_back_to_the_summary_then_meeting():
    meetings = [dict(date=EXPORT_DATE, summary='First line of the summary\nsecond', status='held'),
                dict(date=EXPORT_DATE, summary='', status='held')]
    rows = mapped(tasks=[], engagements=meetings).tasks
    assert [r['title'] for r in rows] == ['First line of the summary', 'Meeting']


def test_counts_separate_tasks_from_meetings():
    assert mapped().counts == dict(notes=2, tasks=3, meetings=2)


def test_details_note_lists_the_deal_fields_and_contacts():
    text = mapped().details
    expected_parts = ('Stage:** Refine', 'Account:** Acme Corp', 'Opportunity ID:** OPP-1001',
                      'Proof of concept:** yes',
                      'Starred:** yes', '$125,000', '2027-03-31', 'Sam Rivera', 'CTO', 'sam@acme.example.org',
                      'Discovery done', 'Proposal delivered', 'vmware-exit', 'inventory, bom', '2026-12-14')
    for expected in expected_parts:
        assert expected in text, expected
    assert 'Client wants out' not in text                                   # the intake text is not copied


def test_details_note_escapes_text_from_the_file():
    item = mapped(accountName='<script>alert(1)</script>', stage='[x](http://evil.example)',
                  contacts=[dict(name='![i](http://evil.example/p.png)', type='External')])
    assert '<script>' not in item.details and '](http://evil' not in item.details and '![' not in item.details


def test_blank_name_is_a_problem():
    for name in ('', '   ', None, 5):
        assert mapped(name=name).problems == ['The project has no name.']


def test_long_name_and_titles_are_cut_with_warnings():
    item = mapped(name='N' * 300, tasks=[dict(title='T' * 300, isCompleted=False, createdAt=EXPORT_DATE)],
                  notes=[dict(title='H' * 500, content='x', createdAt=EXPORT_DATE)])
    assert len(item.name) == 120 and len(item.tasks[0]['title']) == 200 and len(item.notes[0]['title']) <= 200
    assert len(item.warnings) >= 3


def test_over_limit_counts_are_a_problem():
    many = [dict(title='t', isCompleted=False, createdAt=EXPORT_DATE)] * 2001
    assert any('2000' in p for p in mapped(tasks=many).problems)
    assert not mapped(tasks=many[:2000]).problems


@pytest.mark.parametrize('field', ['accountName', 'opportunityID', 'stage', 'isPOC', 'isStarred', 'estimatedValueCents',
                                   'targetCloseDate', 'tags', 'iscOpportunityLink', 'gtmNavAccountLink',
                                   'oneDriveFolderLink', 'contacts', 'tasks', 'notes', 'engagements',
                                   'checkpoints', 'appliedPlaybooks'])
@pytest.mark.parametrize('value', [None, 5, [], {}, 'text', True, [None, 5, 'x', {}], [{}], -1.5])
def test_null_missing_and_wrongly_typed_fields_never_raise(field, value):
    item = mapped(**{field: value})
    assert item.name == 'Acme Corp'


@pytest.mark.parametrize('inner', ['tasks', 'notes', 'engagements', 'contacts', 'checkpoints', 'appliedPlaybooks'])
@pytest.mark.parametrize('entry', [{}, {'title': None}, {'title': 5, 'createdAt': 7}, {'date': None}, 'x', None, [],
                                   {'title': 'x', 'createdAt': {'a': 1}, 'isCompleted': 'yes'}])
def test_odd_entries_inside_lists_never_raise(inner, entry):
    mapped(**{inner: [entry, entry]})


@pytest.mark.parametrize('date', ['not a date', '', '2026-13-45T00:00:00Z', '0001-01-01T00:00:00Z',
                                  '9999-12-31T00:00:00Z', 5, None, '2026-11-02', '2026-11-02T08:00:00'])
def test_invalid_zoneless_and_out_of_range_dates_get_warnings(date):
    item = mapped(tasks=[dict(title='x', isCompleted=False, createdAt=date)])
    assert item.tasks[0]['created_at'].endswith('Z') and item.warnings


def test_dates_at_the_ends_of_the_calendar_are_kept():
    rows = mapped(engagements=[], tasks=[dict(title='a', isCompleted=False, createdAt='1970-01-01T00:00:00Z'),
                                         dict(title='b', isCompleted=False, createdAt='2100-12-31T00:00:00Z')]).tasks
    assert [r['created_at'] for r in rows] == ['1970-01-01T00:00:00Z', '2100-12-31T00:00:00Z']


def test_huge_text_is_cut_with_a_warning():
    item = mapped(notes=[dict(title='t', content='x' * 300000, createdAt=EXPORT_DATE)],
                  tasks=[dict(title='t', isCompleted=False, createdAt=EXPORT_DATE, sectionName='s' * 9000)])
    assert len(item.notes[0]['body']) == 200000 and len(item.tasks[0]['description']) <= 5000
    assert len(item.warnings) >= 2


def test_the_real_sample_export_maps_cleanly():
    raw = importer.load(FIXTURE.read_bytes()).projects[0]
    item = importer.map_project(raw, 0, '2026-12-14T14:34:30Z')
    assert item.name == 'Acme Corp — Migration Mapping (VMware Exit)' and not item.problems
    assert item.counts == dict(notes=0, tasks=7, meetings=1)          # seven tasks and one (summary-less) meeting
    meeting = next(t for t in item.tasks if t['title'] == 'Meeting')
    assert meeting['status'] == 'closed' and meeting['closed_at'] == '2026-12-02T18:00:00Z'
    assert 'Stage:** Refine' in item.details and 'Proposal delivered' in item.details
    assert by_title(item, 'Analyze RVTools / vCenter export')['status'] == 'open'
    json.dumps(item.tasks)


def test_a_project_with_nothing_to_record_has_no_details_note():
    assert mapped(raw=dict(name='Bare')).details == ''
