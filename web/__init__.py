"""The web layer: one blueprint per capability, plus request hooks, template filters and error pages."""
from urllib.parse import urlsplit

from flask import current_app, render_template, request
from markdown_it import MarkdownIt
from werkzeug.exceptions import HTTPException, default_exceptions

from engagements import local_day
from errors import DomainError, Forbidden
from storage import display_time
from web import docs, imports, issues, meetings, notes, projects, tags
from web.common import quick_links

markdown = MarkdownIt('commonmark', {'html': False}).enable('table')

# Sent on every response. Charter never appears inside another page, so framing is refused outright: otherwise a page on
# another site could frame the delete confirmation and trick a click on its button. Referrers stay on this site so
# project URLs are not leaked to the documentation sites that tags link to.
SECURITY_HEADERS = {
    'X-Frame-Options': 'DENY',
    'Content-Security-Policy': "frame-ancestors 'none'",
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'same-origin',
}


def add_security_headers(response):
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


def check_host():
    """Refuse requests whose Host header is not one of ours, which blocks DNS-rebinding attacks.

    A rebinding page sends a matching Host and Origin of its own domain, so the Origin check alone cannot see it.
    """
    host = urlsplit('//' + request.host).hostname or ''
    if host.lower() not in current_app.config['CHARTER'].allowed_hosts:
        raise Forbidden('This host name is not allowed. To use it, add it to CHARTER_ALLOWED_HOSTS.')


def check_origin():
    origin = request.headers.get('Origin')
    if request.method == 'POST' and origin and origin != request.host_url.rstrip('/'):
        raise Forbidden()


def render_markdown(body):
    return markdown.render(body)


def date(value):
    """A timestamp as shown to people; blank for a missing or unreadable one, so a damaged note cannot break a page."""
    try:
        return display_time(value)
    except (ValueError, TypeError, AttributeError):
        return ''


def day(value):
    """A task's due date as shown to people, in this machine's time zone. Blank for anything unreadable."""
    try:
        return local_day(value).strftime('%b %d, %Y')
    except (ValueError, TypeError, AttributeError):
        return ''


def error(exc):
    return render_template('error.html', exc=exc), exc.code


def domain_error(exc):
    return error(default_exceptions[exc.status](description=exc.message))


def preload_templates(app):
    """Compile every template now, so this process keeps serving the templates it started with.

    Otherwise each template is read from disk the first time its page renders. A server left running through an
    update then mixes its old code with newer templates and fails with a 500 on the first page it had not shown
    before. A template that does not compile also fails here, at startup, instead of on a request.
    """
    for name in app.jinja_env.list_templates():
        app.jinja_env.get_template(name)


def register(app):
    for module in (projects, tags, notes, docs, issues, meetings, imports):
        app.register_blueprint(module.bp)
    hosted = app.config['CHARTER'].hosted is not None
    if hosted:
        from web import auth as web_auth
        app.register_blueprint(web_auth.bp)
    app.before_request(check_host)
    app.before_request(check_origin)
    if hosted:
        app.before_request(web_auth.require_login)       # after the host and origin checks
    app.after_request(add_security_headers)
    app.context_processor(lambda: dict(meetings_on=current_app.extensions['charter'].meetings is not None,
                                       quick_links=quick_links()))
    app.add_template_filter(render_markdown, 'md')
    app.add_template_filter(date, 'date')
    app.add_template_filter(day, 'day')
    app.register_error_handler(HTTPException, error)
    app.register_error_handler(DomainError, domain_error)
