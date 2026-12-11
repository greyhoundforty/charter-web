"""Uploaded project documents."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from flask import Blueprint, redirect, request, send_from_directory, url_for
from werkzeug.utils import secure_filename

from errors import Conflict, NotFound, ValidationError
from storage import lock
from web.common import project_dir

bp = Blueprint('docs', __name__)


@bp.post('/p/<slug:pid>/docs')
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
    return redirect(url_for('projects.show', pid=pid, tab='documents'))


@bp.get('/p/<slug:pid>/docs/<name>')
def download(pid, name):
    path = project_dir(pid)/'docs'
    if name.startswith('.') or (path/name).is_symlink():
        raise NotFound()
    return send_from_directory(path, name, as_attachment=True)
