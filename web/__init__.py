"""The web layer: one blueprint per capability, plus request hooks, template filters and error pages."""
from datetime import datetime

from flask import render_template, request
from markdown_it import MarkdownIt
from werkzeug.exceptions import HTTPException, default_exceptions

from errors import DomainError, Forbidden
from web import conversations, docs, issues, notes, projects, tags

markdown = MarkdownIt('commonmark', {'html': False}).enable('table')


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


def domain_error(exc):
    return error(default_exceptions[exc.status](description=exc.message))


def register(app):
    for module in (projects, tags, notes, docs, issues, conversations):
        app.register_blueprint(module.bp)
    app.before_request(check_origin)
    app.add_template_filter(render_markdown, 'md')
    app.add_template_filter(date, 'date')
    app.register_error_handler(HTTPException, error)
    app.register_error_handler(DomainError, domain_error)
