import json
from pathlib import Path

import pytest
from export_bundle import EXPORT_DATE, bundle, project

import importer
from errors import ValidationError
from urls import http_url

FIXTURE = Path(__file__).parent / 'fixtures' / 'charter-app-export.json'


def test_loads_a_valid_bundle():
    loaded = importer.load(bundle(project('A'), project('B')))
    assert loaded.exported == EXPORT_DATE and [p['name'] for p in loaded.projects] == ['A', 'B']


def test_the_real_sample_export_loads():
    loaded = importer.load(FIXTURE.read_bytes())
    assert len(loaded.projects) == 1 and loaded.projects[0]['name'].startswith('Acme Corp')


def test_a_utf8_bom_is_accepted():
    assert len(importer.load(b'\xef\xbb\xbf' + bundle(project())).projects) == 1


@pytest.mark.parametrize('data, message', [
    (b'\xff\xfe\x00bad', 'UTF-8'),
    (b'{not json', 'valid JSON'),
    (b'', 'valid JSON'),
    (b'[' * 100000, 'nested too deeply'),
    (b'{"a":' * 100000, 'nested too deeply'),
])
def test_refuses_non_json_non_utf8_and_deeply_nested_files(data, message):
    with pytest.raises(ValidationError, match=message):
        importer.load(data)


@pytest.mark.parametrize('version', ['2', '', None, 1, '1.0'])
def test_refuses_a_wrong_or_missing_version(version):
    with pytest.raises(ValidationError, match='version'):
        importer.load(json.dumps(dict(exportVersion=version, projects=[])).encode())
    doc = dict(projects=[])
    with pytest.raises(ValidationError, match='version'):
        importer.load(json.dumps(doc).encode())


@pytest.mark.parametrize('doc', [[], 'text', 5, None, dict(exportVersion='1', projects='nope'),
                                 dict(exportVersion='1', projects={'a': 1}), dict(exportVersion='1')])
def test_refuses_wrong_shapes(doc):
    with pytest.raises(ValidationError):
        importer.load(json.dumps(doc).encode())


def test_refuses_more_than_500_projects():
    ok = importer.load(bundle(*[project(f'P{n}') for n in range(500)]))
    assert len(ok.projects) == 500
    with pytest.raises(ValidationError, match='500'):
        importer.load(bundle(*[project(f'P{n}') for n in range(501)]))


def test_drops_projects_that_are_not_objects():
    loaded = importer.load(bundle(project('A'), 'junk', 7, None, ['x'], project('B')))
    assert [p['name'] for p in loaded.projects] == ['A', 'B']


@pytest.mark.parametrize('exported', ['', None, 5])
def test_a_missing_or_odd_export_date_is_blank(exported):
    doc = dict(exportVersion='1', projects=[], exportDate=exported)
    assert importer.load(json.dumps(doc).encode()).exported == ''


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'data:text/html,x', 'ftp://example.org/', '//example.org/',
                                 '/relative', 'https://', 'https://a b.example.org/',
                                 'https://x.example.org/\nHost: x'])
def test_http_url_still_rejects_unsafe_addresses(url):
    with pytest.raises(ValidationError):
        http_url(url, 'Link')


def test_http_url_keeps_good_addresses():
    assert http_url('https://w3.example.org/a?b=1&c=2', 'Link') == 'https://w3.example.org/a?b=1&c=2'
