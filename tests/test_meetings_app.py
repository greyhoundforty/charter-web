import json
import time

import meetings
from app import Settings, create_app
from web.common import meeting_store


def day_file(folder, ident='m1'):
    item = dict(id=ident, title='Acme sync', start='2026-12-14T14:00:00')
    (folder / 'meetings-2026-12-14.json').write_text(json.dumps(dict(version=1, meetings=[item])))


def make(tmp_path, folder, **over):
    app = create_app(Settings(tmp_path / 'data', meetings_dir=folder, **over))
    app.testing = True
    return app


def test_feature_off_without_setting(tmp_path):
    app = create_app(Settings(tmp_path))
    with app.test_request_context():
        assert meeting_store() is None
    assert app.extensions['charter'].importer is None


def test_import_runs_at_startup(tmp_path):
    folder = tmp_path / 'od'
    folder.mkdir()
    day_file(folder)
    app = make(tmp_path, folder)
    assert len(app.extensions['charter'].meetings.all()) == 1


def test_startup_survives_missing_folder(tmp_path):
    app = make(tmp_path, tmp_path / 'never-synced')
    assert app.extensions['charter'].meetings.all() == {}


def test_importer_thread_imports_and_stops(tmp_path):
    folder = tmp_path / 'od'
    folder.mkdir()
    store = meetings.MeetingStore(tmp_path)
    importer = meetings.MeetingImporter(store, folder, interval=0.05)
    importer.start()
    importer.start()                                    # idempotent
    day_file(folder)
    deadline = time.time() + 5
    while not store.all() and time.time() < deadline:
        time.sleep(0.05)
    importer.stop()
    assert len(store.all()) == 1
    assert importer._thread is None


def test_import_once_never_raises(tmp_path, monkeypatch):
    importer = meetings.MeetingImporter(meetings.MeetingStore(tmp_path), tmp_path)
    monkeypatch.setattr(importer.store, 'import_folder', lambda *a: 1 / 0)
    assert importer.import_once() == 0


def test_background_sync_starts_importer(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(meetings.MeetingImporter, 'start', lambda self: started.append(self))
    make(tmp_path, tmp_path, background_sync=True).extensions['charter'].syncer.stop()
    assert len(started) == 1
