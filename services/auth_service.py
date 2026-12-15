import hashlib
from datetime import timedelta
from functools import wraps

from flask import abort, g, redirect, request, url_for
from sqlalchemy import case
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from models import AuthRateLimit, db, utcnow_naive


def student_profile_complete(user):
    """Return True when a student has filled out all required profile fields."""
    return all((
        user.full_name and user.full_name.strip(),
        user.usn and user.usn.strip(),
        user.branch and user.branch.strip(),
        user.semester in range(1, 9),
    ))


def is_student(user):
    """Return True when the user account is a student (neither teacher nor admin)."""
    return not user.is_teacher and not user.is_admin


def rate_limit_key(scope):
    remote_addr = request.remote_addr or 'unknown'
    return hashlib.sha256(f'{scope}:{remote_addr}'.encode('utf-8')).hexdigest()


def auth_rate_limited(scope, limit=8, window_minutes=15):
    bucket = db.session.get(AuthRateLimit, rate_limit_key(scope))
    if bucket is None:
        return False
    if bucket.window_started_at <= utcnow_naive() - timedelta(minutes=window_minutes):
        return False
    return bucket.attempts >= limit


def record_auth_attempt(scope, succeeded=False, window_minutes=15):
    key = rate_limit_key(scope)
    if succeeded:
        bucket = db.session.get(AuthRateLimit, key)
        if bucket is not None:
            db.session.delete(bucket)
            db.session.commit()
        return

    now = utcnow_naive()
    window_cutoff = now - timedelta(minutes=window_minutes)
    statement = sqlite_insert(AuthRateLimit).values(
        key=key,
        attempts=1,
        window_started_at=now,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[AuthRateLimit.key],
        set_={
            'attempts': case(
                (AuthRateLimit.window_started_at <= window_cutoff, 1),
                else_=AuthRateLimit.attempts + 1,
            ),
            'window_started_at': case(
                (AuthRateLimit.window_started_at <= window_cutoff, now),
                else_=AuthRateLimit.window_started_at,
            ),
        },
    )
    db.session.execute(statement)
    db.session.commit()


def student_access_exempt_endpoints():
    return {
        'auth.account_settings',
        'student.student_profile',
        'student.student_access_status',
        'auth.logout',
        'static',
    }


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.user is None:
            return redirect(url_for('auth.login'))
        return view(*args, **kwargs)

    return wrapped_view


def teacher_required(view):
    @wraps(view)
    @login_required
    def wrapped_view(*args, **kwargs):
        if not g.user.is_teacher:
            abort(403)
        return view(*args, **kwargs)

    return wrapped_view


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped_view(*args, **kwargs):
        if not g.user.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapped_view
