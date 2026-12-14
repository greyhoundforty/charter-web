"""Signing in with OpenID Connect, and the guard that keeps signed-out visitors out. Hosted mode only."""
import time

from flask import Blueprint, Response, current_app, g, redirect, render_template, request, session, url_for

from auth import SESSION_HOURS, identity_from_claims, safe_next
from errors import Forbidden, ServiceUnavailable, Unauthorized, ValidationError
from workspaces import USER_ID, ensure_workspace

bp = Blueprint('auth', __name__)

# Pages anyone may open. Everything else needs a session, including URLs that do not exist, so a visitor learns
# nothing about what is here.
EXEMPT = frozenset({'static', 'auth.login', 'auth.callback', 'auth.signed_out', 'auth.healthz'})


def settings():
    return current_app.config['CHARTER']


def require_login():
    """Let a signed-in person through (and say whose workspace this request is), send everyone else to sign in.

    The allow-list is checked on every request, so removing an address ends that person's access at once instead of
    when their session runs out.
    """
    if request.endpoint in EXEMPT:
        return None
    uid, email, signed_in = session.get('uid'), session.get('email'), session.get('iat')
    now = time.time()
    fresh = isinstance(signed_in, int) and not isinstance(signed_in, bool) and 0 < signed_in <= now + 60 \
        and now - signed_in <= SESSION_HOURS * 3600                # an absolute limit: activity does not extend it
    allowed = fresh and isinstance(uid, str) and USER_ID.fullmatch(uid) and isinstance(email, str) \
        and email.strip().lower() in settings().hosted.allowed_emails
    if allowed:
        g.uid = uid
        return None
    session.clear()
    if request.method in ('GET', 'HEAD'):
        here = request.path + ('?' + request.query_string.decode('latin-1') if request.query_string else '')
        return redirect(url_for('auth.login', next=safe_next(here)))
    raise Unauthorized('You are not signed in, or your session has ended. Sign in and try again.')


@bp.get('/login')
def login():
    session['next'] = safe_next(request.args.get('next'))
    try:
        return current_app.extensions['charter'].oidc.start(url_for('auth.callback', _external=True))
    except Exception:
        current_app.logger.warning('The sign-in provider could not be reached', exc_info=True)
        raise ServiceUnavailable('The sign-in service could not be reached. Please try again in a moment.') from None


@bp.get('/auth/callback')
def callback():
    try:
        claims = current_app.extensions['charter'].oidc.finish()
    except Exception:
        current_app.logger.warning('Sign-in could not be completed', exc_info=True)
        session.clear()
        raise ValidationError('Sign-in could not be completed. Please try again.') from None
    try:
        who = identity_from_claims(claims, settings().hosted.allowed_emails)
    except Forbidden:
        session.clear()
        raise
    target = safe_next(session.get('next'))
    session.clear()
    session.update(uid=who.uid, email=who.email, name=who.name, iat=int(time.time()))
    session.permanent = True
    ensure_workspace(settings().data_dir, who.uid, who.email, who.name)
    return redirect(target)


@bp.post('/logout')
def logout():
    session.clear()
    return redirect(url_for('auth.signed_out'))


@bp.get('/signed-out')
def signed_out():
    return render_template('signed_out.html')


@bp.get('/healthz')
def healthz():
    return Response('ok', mimetype='text/plain')
