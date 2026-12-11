import asyncio
import fcntl
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock, Thread
from time import sleep, time
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from flask import Flask, current_app, redirect, render_template, request, send_from_directory, url_for
from markdown_it import MarkdownIt
from werkzeug.exceptions import HTTPException, default_exceptions
from werkzeug.utils import secure_filename

from bob_client import BobError, ask_bob
from errors import Conflict, DomainError, Forbidden, NotFound, TrackerUnavailable, ValidationError


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    sync_seconds: int = 300
    max_upload: int = 25 * 1024 * 1024

    @classmethod
    def from_env(cls):
        return cls(data_dir=Path(os.getenv('CHARTER_DATA', 'data')).resolve())


class Routes:
    """Collects views so they register on any app with stable, unprefixed endpoints."""

    def __init__(self):
        self._rules = []

    def route(self, rule, **options):
        def decorator(view):
            self._rules.append((rule, view, options))
            return view
        return decorator

    def get(self, rule, **options):
        return self.route(rule, methods=['GET'], **options)

    def post(self, rule, **options):
        return self.route(rule, methods=['POST'], **options)

    def register(self, app):
        for rule, view, options in self._rules:
            app.add_url_rule(rule, view_func=view, **options)


routes = Routes()


def root():
    return current_app.config['CHARTER'].data_dir


LINK_TEMPLATE = Path(__file__).parent / 'seed/links.json'
markdown = MarkdownIt('commonmark', {'html': False}).enable('table')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def read_json(path):
    return json.loads(path.read_text())


def atomic_write(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False, mode='w') as file:
        file.write(content)
    os.replace(file.name, path)


@contextmanager
def lock(path, filename='.lock'):
    with (path / filename).open('a') as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def field(key, limit):
    value = request.form.get(key, '').strip()
    if not value or len(value) > limit:
        raise ValidationError(f'Enter a {key} between 1 and {limit} characters.')
    return value


def bd(path, *args):
    result = subprocess.run(['bd', *args], cwd=path, capture_output=True, text=True,
                            timeout=90, env={**os.environ, 'BEADS_DIR': str(path / '.beads'),
                                            'GIT_CEILING_DIRECTORIES': str(path.parent)})
    if result.returncode:
        current_app.logger.error('Beads failed: %s', result.stderr)
        raise TrackerUnavailable('The issue tracker could not finish this operation. Please retry.')
    return result.stdout


_snapshot_file = '.charter-issues.json'


class SyncWorker:
    """Per-app issue reader pool and periodic sync thread."""

    def __init__(self, interval):
        self.interval = interval
        self.readers = ThreadPoolExecutor(max_workers=3)
        self._lock = Lock()
        self._thread = None

    def start(self, app):
        with self._lock:
            if self._thread is None:
                self._thread = Thread(target=periodic_sync, args=(app, self), name='charter-issue-sync', daemon=True)
                self._thread.start()


def sync_worker():
    return current_app.extensions['charter_sync']


def project_paths():
    return [p for p in root().iterdir() if not p.name.startswith('.') and not p.is_symlink()
            and (p / 'project.json').is_file()]


def issue_snapshot(path):
    try:
        return read_json(path / _snapshot_file)
    except (FileNotFoundError, ValueError):
        return dict(items=[], synced=None, attempted=0, failed=False)


def save_snapshot(path, items):
    snapshot = dict(items=items, synced=now(), attempted=time(), failed=False)
    atomic_write(path / _snapshot_file, json.dumps(snapshot))


def sync_tracker(path, requested):
    with lock(path, '.issue-sync.lock'):
        snapshot = issue_snapshot(path)
        if snapshot['attempted'] >= requested:
            return
        try:
            items = json.loads(bd(path/'tasks', 'list', '--all', '--limit', '0', '--json')) or []
        except (TrackerUnavailable, subprocess.TimeoutExpired, OSError, ValueError):
            current_app.logger.exception('Issue sync failed for %s', path.name)
            snapshot.update(attempted=time(), failed=True)
            atomic_write(path / _snapshot_file, json.dumps(snapshot))
        else:
            save_snapshot(path, items)


def sync_projects(paths, requested):
    app = current_app._get_current_object()

    def in_context(path):
        with app.app_context():  # pool threads do not inherit the caller's app context
            sync_tracker(path, requested)

    futures = [sync_worker().readers.submit(in_context, path) for path in paths]
    for future in futures:
        future.result()


def periodic_sync(app, worker):
    with app.app_context():
        while True:
            try:
                sync_projects(project_paths(), time() - worker.interval)
            except Exception:
                current_app.logger.exception('Periodic issue sync could not finish')
            sleep(worker.interval)


def start_sync_worker():
    sync_worker().start(current_app._get_current_object())


def change_issue(path, *args):
    with lock(path, '.issue-sync.lock'):
        result = json.loads(bd(path/'tasks', *args, '--json'))
        snapshot = issue_snapshot(path)
        if snapshot['synced']:
            updates = result if isinstance(result, list) else [result]
            items = {i['id']: i for i in snapshot['items']}
            items.update((i['id'], i) for i in updates)
            snapshot['items'] = list(items.values())
            atomic_write(path / _snapshot_file, json.dumps(snapshot))
    if not snapshot['synced']:
        sync_tracker(path, time())


def create_issue(path):
    priority = request.form.get('priority', '2')
    if priority not in ('0', '1', '2', '3', '4'):
        raise ValidationError('Choose a priority from P0 through P4.')
    change_issue(path, 'create', '--type=task', '--priority='+priority, '--title='+field('title', 200))


def configure_tracker(path):
    # A nested Git repository keeps Beads configuration local to this project,
    # including when the host storage directory lives inside the Charter checkout.
    if not (path / '.git').exists():
        subprocess.run(['git', 'init', '--quiet'], cwd=path, check=True)
    role = subprocess.run(['git', 'config', '--local', '--get', 'beads.role'],
                          cwd=path, stdout=subprocess.DEVNULL)
    if role.returncode == 1:
        subprocess.run(['git', 'config', '--local', 'beads.role', 'maintainer'],
                       cwd=path, check=True)
    else:
        role.check_returncode()


def configure_trackers():
    """Set up project-local Git roles for existing Beads trackers."""
    for path in root().iterdir():
        if not path.name.startswith('.') and not path.is_symlink() and (path / 'tasks/.beads').is_dir():
            configure_tracker(path / 'tasks')


def project_dir(pid):
    path = root() / pid
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', pid) or path.is_symlink() or not (path / 'project.json').is_file():
        raise NotFound()
    return path


def summary(path):
    return dict(id=path.name, **read_json(path / 'project.json'), links=read_json(path / 'links.json'))


def http_url(value, label):
    try:
        parsed = urlsplit(value)
        valid = parsed.scheme in ('http', 'https') and parsed.hostname
    except ValueError:
        valid = False
    if not valid or any(c.isspace() or ord(c) < 32 or c == chr(92) for c in value):
        raise ValidationError(f'Enter a full HTTP or HTTPS address for {label}.')
    return value


def links_from_form(path):
    links = read_json(path)
    for key in links:
        value = request.form.get('href:' + key, request.form.get(key, links[key])).strip()
        links[key] = http_url(value, key) if value else ''
    atomic_write(path, json.dumps(links, indent=2) + '\n')


@routes.post('/p/<pid>/links/add')
def add_link(pid):
    path = project_dir(pid)
    label = field('label', 120)
    value = http_url(field('url', 4096), label)
    with lock(path):
        target = path / 'links.json'
        links = read_json(target)
        if label.casefold() in {key.casefold() for key in links}:
            raise Conflict('This link name already exists. Edit its URL in Project links.')
        links[label] = value
        atomic_write(target, json.dumps(links, indent=2) + '\n')
    return redirect(url_for('links', pid=pid))


def tag_directory():
    path = root() / 'tags.json'
    return read_json(path) if path.exists() else {}


def tag_name(value):
    name = ' '.join(value.split()).casefold()
    if not name or len(name) > 64:
        raise ValidationError('Enter a tag between 1 and 64 characters.')
    return name


def docs_search(name):
    return 'https://cloud.ibm.com/docs/search?' + urlencode({'q': name})


@routes.route('/tags', methods=['GET', 'POST'])
def tags():
    if request.method == 'POST':
        name = tag_name(request.form.get('tag', ''))
        value = request.form.get('url', '').strip()
        url = http_url(value, name) if value else docs_search(name)
        with lock(root()):
            directory = tag_directory()
            if name in directory and request.form.get('action') != 'edit':
                raise Conflict('This tag already exists. Use its documentation URL field to edit it.')
            directory[name] = url
            atomic_write(root() / 'tags.json', json.dumps(directory, indent=2) + '\n')
        return redirect(url_for('tags'))
    return render_template('tags.html', directory=tag_directory())


def selected_tags():
    names = [tag_name(n) for n in request.form.getlist('tag')]
    if request.form.get('new_tag', '').strip():
        names.append(tag_name(request.form['new_tag']))
    names = sorted(set(names))
    if names:
        with lock(root()):
            directory = tag_directory()
            if any(name not in directory for name in names):
                for name in names:
                    directory.setdefault(name, docs_search(name))
                atomic_write(root() / 'tags.json', json.dumps(directory, indent=2) + '\n')
    return names


@routes.route('/p/<pid>/tags', methods=['GET', 'POST'])
def project_tags(pid):
    path = project_dir(pid)
    if request.method == 'POST':
        names = selected_tags()
        with lock(path):
            target = path / 'project.json'
            meta = read_json(target)
            meta['tags'] = names
            atomic_write(target, json.dumps(meta, indent=2) + '\n')
        return redirect(url_for('project', pid=pid))
    return render_template('project_tags.html', p=summary(path), directory=tag_directory())


@routes.get('/')
def index():
    projects = [summary(p) for p in project_paths()]
    projects.sort(key=lambda p: p['created'], reverse=True)
    query = request.args.get('q', '').strip()
    shown = [p for p in projects if query.casefold() in p['name'].casefold()]
    return render_template('index.html', projects=shown, total=len(projects), query=query,
                           directory=tag_directory())


@routes.route('/new', methods=['GET', 'POST'])
def new():
    if request.method == 'GET':
        return render_template('form.html', links=read_json(LINK_TEMPLATE), directory=tag_directory())
    name = field('name', 120)
    slug = secure_filename(name).lower().replace('_', '-')
    slug = re.sub('[^a-z0-9-]', '', slug)[:48].strip('-') or 'project'
    pid = f'{slug}-{uuid4().hex[:8]}'
    with TemporaryDirectory(dir=root(), prefix='.onboard-') as scratch:
        path = Path(scratch) / pid
        path.mkdir()
        for folder in ['docs', 'notes', 'tasks', 'conversations']:
            (path / folder).mkdir()
        shutil.copyfile(LINK_TEMPLATE, path / 'links.json')
        links_from_form(path / 'links.json')
        configure_tracker(path / 'tasks')
        bd(path / 'tasks', 'init', '--quiet', '--non-interactive', '--skip-hooks', '--skip-agents', '-p', 'task')
        atomic_write(path / 'project.json', json.dumps(dict(name=name, created=now(), tags=selected_tags())))
        save_snapshot(path, [])
        path.rename(root() / pid)
    return redirect(url_for('project', pid=pid))


@routes.route('/p/<pid>/links', methods=['GET','POST'])
def links(pid):
    path = project_dir(pid)
    if request.method == 'POST':
        with lock(path):
            links_from_form(path / 'links.json')
        return redirect(url_for('project', pid=pid))
    p = summary(path)
    return render_template('form.html', p=p, links=p['links'])


def read_note(path):
    header, body = path.read_text().split('\n\n', 1)
    return dict(**json.loads(header.removeprefix('<!-- ').removesuffix(' -->')), body=body, id=path.stem)


@routes.get('/p/<pid>')
def project(pid):
    path = project_dir(pid)
    tab = request.args.get('tab', 'notes')
    data = []
    snapshot = None
    if tab == 'notes':
        notes = (read_note(f) for f in (path/'notes').glob('*.md') if not f.is_symlink())
        data = sorted(notes, key=lambda n: n['updated'], reverse=True)
    elif tab == 'documents':
        data = sorted(f.name for f in (path/'docs').iterdir()
                      if not f.name.startswith('.') and f.is_file() and not f.is_symlink())
    elif tab == 'tasks':
        start_sync_worker()
        snapshot = issue_snapshot(path)
        data = snapshot['items']
    else:
        raise NotFound()
    return render_template('project.html', p=summary(path), tab=tab, items=data, snapshot=snapshot,
                           directory=tag_directory())


def conversation_dir(path):
    folder = path / 'conversations'
    if folder.is_symlink():
        raise ValidationError('The conversations folder must be inside the project.')
    folder.mkdir(exist_ok=True)
    return folder


@routes.get('/p/<pid>/conversations')
def conversations(pid):
    path = project_dir(pid)
    query = request.args.get('q', '').strip()
    chats = []
    for file in conversation_dir(path).glob('*.json'):
        if file.is_symlink() or not re.fullmatch('[a-f0-9]{32}', file.stem):
            continue
        chat = read_json(file)
        questions = [t['question'] for t in chat['turns']]
        match = next((q for q in questions if query.casefold() in q.casefold()), None)
        if match is not None:
            chats.append(dict(id=file.stem, title=questions[0], match=match, updated=chat['updated']))
    chats.sort(key=lambda chat:chat['updated'], reverse=True)
    return render_template('conversations.html', p=summary(path), chats=chats, query=query,
                           new_id=uuid4().hex)


@routes.route('/p/<pid>/conversations/<cid>', methods=['GET', 'POST'])
def conversation(pid, cid):
    path = project_dir(pid)
    if not re.fullmatch('[a-f0-9]{32}', cid):
        raise NotFound()
    folder = conversation_dir(path)
    target = folder / (cid + '.json')
    if target.is_symlink():
        raise NotFound()
    if request.method == 'POST':
        question = field('question', 12000)
        with (folder / ('.' + cid + '.lock')).open('a') as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Conflict('Bob is answering this conversation. '
                               'Reopen it before sending another question.') from None
            chat = read_json(target) if target.exists() else dict(turns=[])
            if request.form.get('version') != str(len(chat['turns'])):
                raise Conflict('This conversation has changed. Reopen it to see the saved messages.')
            stamp = now()
            turn = dict(question=question, asked=stamp)
            chat['turns'].append(turn)
            chat['updated'] = stamp
            atomic_write(target, json.dumps(chat, indent=2))
            try:
                turn['reply'] = asyncio.run(ask_bob(path, chat['turns']))
            except BobError as exc:
                turn['error'] = str(exc)
            turn['finished'] = chat['updated'] = now()
            atomic_write(target, json.dumps(chat, indent=2))
        return redirect(url_for('conversation', pid=pid, cid=cid))
    if not target.exists():
        raise NotFound()
    return render_template('conversation.html', p=summary(path), chat=read_json(target), cid=cid)


@routes.post('/issues/ask-bob')
def dashboard_bob():
    pid = project_dir(field('project', 120)).name
    return conversation(pid, field('cid', 32))


@routes.route('/p/<pid>/note', defaults={'nid':None}, methods=['GET','POST'])
@routes.route('/p/<pid>/note/<nid>', methods=['GET','POST'])
def note(pid, nid):
    path = project_dir(pid)
    target = path/'notes'/f'{nid or uuid4().hex}.md'
    if nid and (not re.fullmatch('[0-9a-f]{32}', nid) or not target.is_file() or target.is_symlink()):
        raise NotFound()
    with lock(path):
        item = read_note(target) if nid else {}
        if request.method == 'POST':
            if nid and request.form.get('version') != item['updated']:
                raise Conflict('This note changed while you were editing. Reopen it to see the latest version.')
            stamp = now()
            meta = dict(title=field('title', 200), created=item.get('created', stamp), updated=stamp)
            body = request.form.get('body', '').replace('\r\n','\n')
            atomic_write(target, '<!-- '+json.dumps(meta).replace('-->', r'--\u003e')+' -->\n\n'+body)
            return redirect(url_for('project', pid=pid))
    return render_template('note.html', p=summary(path), item=item)


@routes.post('/p/<pid>/docs')
def upload(pid):
    path = project_dir(pid)/'docs'
    file = request.files.get('file')
    name = secure_filename(file.filename or '') if file else ''
    if not name:
        raise ValidationError('Choose a file with a valid name.')
    with lock(path):
        if (path/name).exists():
            raise Conflict('A document already has this name. Rename the file and upload again.')
        with NamedTemporaryFile(dir=path, prefix='.upload-', delete=False) as temp:
            try:
                file.save(temp)
                temp.flush()
                os.replace(temp.name, path/name)
            finally:
                Path(temp.name).unlink(missing_ok=True)
    return redirect(url_for('project', pid=pid, tab='documents'))


@routes.get('/p/<pid>/docs/<name>')
def download(pid, name):
    path = project_dir(pid)/'docs'
    if name.startswith('.') or (path/name).is_symlink():
        raise NotFound()
    return send_from_directory(path, name, as_attachment=True)


@routes.post('/p/<pid>/tasks')
def task(pid):
    path = project_dir(pid)
    tid = request.form.get('close')
    if tid:
        if not re.fullmatch(r'task-[a-z0-9.]+', tid):
            raise ValidationError()
        change_issue(path, 'close', tid)
    else:
        create_issue(path)
    return redirect(url_for('project', pid=pid, tab='tasks'))


def check_origin():
    origin = request.headers.get('Origin')
    if request.method == 'POST' and origin and origin != request.host_url.rstrip('/'):
        raise Forbidden()


def render_markdown(body):
    return markdown.render(body)


def date(value):
    return datetime.fromisoformat(value).strftime('%b %d, %Y · %H:%M:%S UTC')


def error(exc):
    return render_template('error.html', exc=exc), exc.code


@routes.post('/issues/new')
def new_issue():
    path = project_dir(field('project', 120))
    create_issue(path)
    return redirect(url_for('issues', project=path.name, status='open'))


@routes.post('/issues/sync')
def sync_issues():
    selected = request.form.get('project', '')
    paths = [project_dir(selected)] if selected else project_paths()
    sync_projects(paths, time())
    if selected and request.form.get('view') == 'tasks':
        return redirect(url_for('project', pid=selected, tab='tasks'))
    return redirect(url_for('issues', project=selected, status=request.form.get('status', '')))


@routes.get('/issues')
def issues():
    start_sync_worker()
    rows, failed, pending, stamps = [], [], [], []
    projects = sorted((summary(p) for p in project_paths()), key=lambda p:p['name'].casefold())
    selected = request.args.get('project', '')
    status = request.args.get('status', '')
    statuses = {'open', 'in_progress', 'blocked', 'deferred', 'closed'}
    for p in projects:
        if selected and selected != p['id']:
            continue
        snapshot = issue_snapshot(root() / p['id'])
        if snapshot['failed']:
            failed.append(p['name'])
        elif not snapshot['synced']:
            pending.append(p['name'])
        if snapshot['synced']:
            stamps.append(snapshot['synced'])
        for issue in snapshot['items']:
            if issue['status'] == 'tombstone':
                continue
            statuses.add(issue['status'])
            if not status or issue['status'] == status:
                rows.append(dict(issue=issue, project=p))
    rows.sort(key=lambda r:(r['issue']['priority'], r['project']['name'].casefold(), r['issue']['created_at']))
    return render_template('issues.html', projects=projects, rows=rows, selected=selected, failed=failed,
                           new_chat_id=uuid4().hex,
                           pending=pending, oldest_sync=min(stamps, default=None), status=status,
                           statuses=['open', 'in_progress', *sorted(statuses - {'open', 'in_progress'})])


def domain_error(exc):
    return error(default_exceptions[exc.status](description=exc.message))


def create_app(settings=None):
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = settings.max_upload
    app.config['CHARTER'] = settings
    app.extensions['charter_sync'] = SyncWorker(settings.sync_seconds)
    routes.register(app)
    app.before_request(check_origin)
    app.add_template_filter(render_markdown, 'md')
    app.add_template_filter(date, 'date')
    app.register_error_handler(HTTPException, error)
    app.register_error_handler(DomainError, domain_error)
    app.cli.command('configure-trackers')(configure_trackers)
    return app
