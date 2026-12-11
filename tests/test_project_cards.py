import re
import zlib
from pathlib import Path

import pytest
from fakes import FakeTracker

from app import Settings, create_app
from web.projects import ACCENT_COUNT, accents

CSS = (Path(__file__).resolve().parents[1] / 'static/style.css').read_text()


def project(id, created):
    return dict(id=id, created=created)


def many(count, prefix='p'):
    return [project(f'{prefix}{n:03d}', f'2026-01-01T00:00:{n:02d}') for n in range(count)]


# ---- the colour assignment -----------------------------------------------------------------------------------

def test_a_project_prefers_the_colour_its_id_hashes_to():
    only = accents([project('acme-corp-1a2b3c4d', '2026-01-01')])
    assert only == {'acme-corp-1a2b3c4d': zlib.crc32(b'acme-corp-1a2b3c4d') % ACCENT_COUNT}
    assert only['acme-corp-1a2b3c4d'] == 5                  # pinned: the same on every machine and every run


def test_any_eight_projects_in_a_row_have_eight_different_colours():
    colours = accents(many(24))
    ordered = [colours[p['id']] for p in many(24)]
    for start in range(0, 24, ACCENT_COUNT):
        assert len(set(ordered[start:start + ACCENT_COUNT])) == ACCENT_COUNT


def test_adding_newer_projects_never_changes_an_existing_colour():
    projects = many(12)
    before = accents(projects[:7])
    for count in range(8, 13):
        after = accents(projects[:count])
        assert {k: after[k] for k in before} == before


def test_deleting_the_newest_project_changes_nothing_else():
    projects = many(11)
    full = accents(projects)
    without = accents(projects[:-1])
    assert without == {k: full[k] for k in without}


def test_deleting_a_project_moves_at_most_the_ones_it_had_bumped():
    projects = many(8)
    full = accents(projects)
    for victim in range(len(projects)):
        rest = [p for i, p in enumerate(projects) if i != victim]
        after = accents(rest)
        for older in projects[:victim]:
            assert after[older['id']] == full[older['id']]                  # older projects are never touched
        moved = [p['id'] for p in rest if after[p['id']] != full[p['id']]]
        assert len(moved) <= len(rest)                                       # and nothing is lost or duplicated
        assert len(set(after.values())) == len(after)


def test_projects_created_at_the_same_moment_are_ordered_by_id():
    first = accents([project('b', 'same'), project('a', 'same')])
    second = accents([project('a', 'same'), project('b', 'same')])
    assert first == second


def test_no_projects_no_colours():
    assert accents([]) == {}


# ---- the stylesheet matches the code -----------------------------------------------------------------------------

def palette():
    """The accent colours, from standalone `.accent-N{--accent:#rrggbb}` rules, not ones under another selector."""
    found = re.findall(r'(?<![^\n}])\.accent-(\d+)\{--accent:(#[0-9a-fA-F]{6})\}', CSS)
    return {int(n): colour for n, colour in found}


def test_the_stylesheet_defines_exactly_the_colours_the_code_assigns():
    colours = palette()
    assert sorted(colours) == list(range(ACCENT_COUNT))
    assert len(set(colours.values())) == ACCENT_COUNT                      # every colour is different


def luminance(hex_colour):
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize('number, colour', sorted(palette().items()))
def test_every_outline_colour_is_visible_against_the_white_card(number, colour):
    contrast = 1.05 / (luminance(colour) + 0.05)
    assert contrast >= 3.0, f'accent-{number} {colour} has contrast {contrast:.2f}:1'


@pytest.mark.parametrize('rule', [
    r'article\.card\{[^}]*border:2px solid var\(--accent',
    r'\.card summary::-webkit-details-marker\{display:none\}',
    r'\.card details\[open\] summary::after\{transform:rotate',
    r'\.cardname\{position:absolute;[^}]*z-index:1',
    r'\.cards\{align-items:start\}',
    r'prefers-reduced-motion:reduce\)\{\.card summary::after\{transition:none',
])
def test_the_card_rules_are_really_in_the_stylesheet(rule):
    assert re.search(rule, CSS), rule


# ---- the Projects page ---------------------------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(tmp_path, background_sync=False), tracker=FakeTracker())
    app.testing = True
    return app.test_client()


def add(client, name, **extra):
    return client.post('/new', data=dict(name=name, **extra)).location.rsplit('/', 1)[-1]


def cards(page):
    return re.findall(r'<article class="card accent-(\d+)">(.*?)</article>', page, re.S)


def colours_by_name(page):
    return {re.search(r'<span>([^<]*)</span>', html).group(1): int(accent) for accent, html in cards(page)}


def test_every_project_is_a_collapsed_card_with_its_details_inside(client):
    pid = add(client, 'Acme', tag=['powervs'], **{'IBM Sales Cloud': 'https://example.org/acme'})
    [(accent, html)] = cards(client.get('/').get_data(as_text=True))
    assert '<details>' in html and '<details open' not in html and ' open' not in html.split('<summary>')[0]
    summary = html.split('<summary>')[1].split('</summary>')[0]
    body = html.split('</summary>')[1]
    assert 'Created' not in summary and 'powervs' not in summary
    assert 'Created' in body and 'powervs' in body and 'https://example.org/acme' in body
    assert 'Open project' in body and body.count(f'href="/p/{pid}"') == 1


def test_nothing_interactive_is_nested_inside_the_summary(client):
    pid = add(client, 'Acme')
    [(_, html)] = cards(client.get('/').get_data(as_text=True))
    summary = html.split('<summary>')[1].split('</summary>')[0]
    assert not re.search(r'<(a|button|input|select|textarea)\b', summary)
    assert '<span class="sr-only">Details for Acme</span>' in summary          # the toggle has an accessible name
    name_link = re.search(r'<a class="cardname" href="([^"]*)" title="([^"]*)">', html)
    assert name_link.groups() == (f'/p/{pid}', 'Acme')
    assert html.index('class="cardname"') < html.index('<details>')            # the name comes first in tab order


def test_long_names_keep_their_full_text_in_the_tooltip(client):
    name = 'A very long client name ' * 5
    add(client, name.strip())
    [(_, html)] = cards(client.get('/').get_data(as_text=True))
    assert f'title="{name.strip()}"' in html


def test_colours_are_assigned_and_there_are_no_inline_styles(client):
    for n in range(5):
        add(client, f'Client {n}')
    page = client.get('/').get_data(as_text=True)
    found = [int(a) for a, _ in cards(page)]
    assert len(found) == 5 and len(set(found)) == 5
    assert not re.search(r'<article class="card[^>]*style=', page)


def test_newest_card_comes_first_and_a_clients_colour_never_changes(client):
    for name in ('First', 'Second', 'Third'):
        add(client, name)
    page = client.get('/').get_data(as_text=True)
    names = [re.search(r'<span>([^<]*)</span>', html).group(1) for _, html in cards(page)]
    assert names == ['Third', 'Second', 'First']
    before = colours_by_name(page)
    add(client, 'Fourth')
    after = colours_by_name(client.get('/').get_data(as_text=True))
    assert {k: after[k] for k in before} == before and len(set(after.values())) == 4


def test_searching_does_not_change_anyones_colour(client):
    for name in ('Alpha', 'Beta', 'Gamma'):
        add(client, name)
    everyone = colours_by_name(client.get('/').get_data(as_text=True))
    found = cards(client.get('/', query_string=dict(q='gam')).get_data(as_text=True))
    assert len(found) == 1 and int(found[0][0]) == everyone['Gamma']


def test_nine_projects_use_all_eight_colours(client):
    for n in range(9):
        add(client, f'Client {n}')
    colours = colours_by_name(client.get('/').get_data(as_text=True))
    assert len(colours) == 9 and len(set(colours.values())) == 8


def test_names_are_escaped_in_the_card(client):
    add(client, '<img src=x onerror=alert(1)> & Co')
    page = client.get('/').get_data(as_text=True)
    assert '<img src=x' not in page and '&lt;img src=x onerror=alert(1)&gt; &amp; Co' in page


def test_empty_states_are_unchanged_and_show_no_cards(client):
    first = client.get('/').get_data(as_text=True)
    assert 'Create your first project' in first and 'class="card' not in first
    add(client, 'Acme')
    page = client.get('/', query_string=dict(q='zzz')).get_data(as_text=True)
    assert 'No matching projects' in page and 'class="card' not in page
