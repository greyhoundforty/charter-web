"""The shared tag directory: tag name to documentation URL."""
from urllib.parse import urlencode

from flask import Blueprint, redirect, render_template, request, url_for

from errors import Conflict, ValidationError
from storage import JsonDoc
from web.common import http_url, root

bp = Blueprint('tags', __name__)


def tag_doc():
    return JsonDoc(root() / 'tags.json', default={})


def tag_directory():
    return tag_doc().read()


def tag_name(value):
    name = ' '.join(value.split()).casefold()
    if not name or len(name) > 64:
        raise ValidationError('Enter a tag between 1 and 64 characters.')
    return name


def docs_search(name):
    return 'https://cloud.ibm.com/docs/search?' + urlencode({'q': name})


def remember_tags(names):
    """Add tags the directory does not know yet, each with the usual documentation-search address."""
    names = list(names)
    if names:
        with tag_doc().edit() as directory:
            for name in names:
                directory.setdefault(name, docs_search(name))


def selected_tags():
    """Tag names chosen in the current form; unknown ones are added to the directory."""
    names = [tag_name(n) for n in request.form.getlist('tag')]
    if request.form.get('new_tag', '').strip():
        names.append(tag_name(request.form['new_tag']))
    names = sorted(set(names))
    remember_tags(names)
    return names


@bp.route('/tags', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        name = tag_name(request.form.get('tag', ''))
        value = request.form.get('url', '').strip()
        url = http_url(value, name) if value else docs_search(name)
        with tag_doc().edit() as directory:
            if name in directory and request.form.get('action') != 'edit':
                raise Conflict('This tag already exists. Use its documentation URL field to edit it.')
            directory[name] = url
        return redirect(url_for('tags.index'))
    return render_template('tags.html', directory=tag_directory())
