import io
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from functools import wraps
import smtplib
from urllib.parse import quote, urljoin

from flask import Flask, abort, flash, g, jsonify, render_template, request, redirect, session, url_for
from sqlalchemy import case, func, inspect, or_, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from database import (
    db,
    AdminActivity,
    AuthRateLimit,
    Doubt,
    LearningFeedback,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    TeacherAnnouncement,
    TeacherInvitation,
    TeacherNote,
    TeacherSubject,
    User,
)
from nlp_engine import DoubtClassifier

app = Flask(__name__)
is_production = os.environ.get('APP_ENV', '').strip().lower() == 'production'
secret_key = os.environ.get('FLASK_SECRET_KEY')
if is_production and not secret_key:
    raise RuntimeError('Set FLASK_SECRET_KEY to a persistent secret before production startup.')
app.config['SECRET_KEY'] = secret_key or secrets.token_hex(32)
database_uri = os.environ.get(
    'DATABASE_URL',
    'sqlite:///academic_doubts.db',
)
if not database_uri.startswith('sqlite'):
    raise RuntimeError('This application currently supports SQLite database URLs only.')
app.config['SQLALCHEMY_DATABASE_URI'] = database_uri
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024
app.config['PUBLIC_BASE_URL'] = os.environ.get('PUBLIC_BASE_URL', '').strip().rstrip('/')
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = is_production
if is_production:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

db.init_app(app)
classifier = DoubtClassifier()
AVAILABLE_SUBJECTS = sorted(set(classifier.subjects))


def student_profile_complete(user):
    return all((
        user.full_name and user.full_name.strip(),
        user.usn and user.usn.strip(),
        user.branch and user.branch.strip(),
        user.semester in range(1, 9),
    ))


def is_student(user):
    return not user.is_teacher and not user.is_admin


def assigned_subjects(teacher_id):
    return [
        assignment.subject
        for assignment in TeacherSubject.query.filter_by(teacher_id=teacher_id).all()
    ]


def utcnow_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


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


def email_is_verified(user):
    return bool(user.email and user.email_verified_at)


def email_verification_exempt_endpoints():
    return {
        'account_settings',
        'student_profile',
        'student_access_status',
        'verify_email',
        'resend_email_verification',
        'logout',
        'static',
    }


def teacher_invitation_url(token):
    base_url = app.config['PUBLIC_BASE_URL']
    if not base_url:
        raise RuntimeError('Set PUBLIC_BASE_URL to the site URL before sending teacher invitations.')
    return urljoin(
        f'{base_url}/',
        url_for('activate_teacher_invitation', token=token).lstrip('/'),
    )


def verify_email_otp(user, otp):
    if (
        not user.email_verification_token_hash
        or not user.email_verification_expires_at
    ):
        flash('There is no active verification code. Request a new one.', 'warning')
        return False
    if user.email_verification_expires_at < utcnow_naive():
        user.email_verification_token_hash = None
        user.email_verification_expires_at = None
        user.email_verification_attempts = 0
        db.session.commit()
        flash('That verification code has expired. Request a new one.', 'warning')
        return False
    if user.email_verification_attempts >= 5:
        user.email_verification_token_hash = None
        user.email_verification_expires_at = None
        user.email_verification_attempts = 0
        db.session.commit()
        flash('Too many incorrect codes. Request a new verification code.', 'danger')
        return False

    if re.fullmatch(r'[0-9]{6}', otp) is None:
        user.email_verification_attempts += 1
        db.session.commit()
        flash('Enter the six-digit code sent to your email.', 'danger')
        return False

    provided_digest = hmac.new(
        app.config['SECRET_KEY'].encode('utf-8'),
        f'{user.id}:{otp}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(
        user.email_verification_token_hash,
        provided_digest,
    ):
        user.email_verification_attempts += 1
        if user.email_verification_attempts >= 5:
            user.email_verification_token_hash = None
            user.email_verification_expires_at = None
            user.email_verification_attempts = 0
        db.session.commit()
        if user.email_verification_token_hash is None:
            flash('Too many incorrect codes. Request a new verification code.', 'danger')
        else:
            flash('That code is incorrect. Please try again.', 'danger')
        return False

    user.email_verified_at = utcnow_naive()
    user.email_verification_token_hash = None
    user.email_verification_expires_at = None
    user.email_verification_attempts = 0
    db.session.commit()
    flash('Your email address is verified.', 'success')
    return True


def create_email_verification(user):
    otp = f'{secrets.randbelow(1_000_000):06d}'
    now = utcnow_naive()
    otp_digest = hmac.new(
        app.config['SECRET_KEY'].encode('utf-8'),
        f'{user.id}:{otp}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    user.email_verification_token_hash = otp_digest
    user.email_verification_expires_at = now + timedelta(minutes=5)
    user.email_verification_sent_at = now
    user.email_verification_attempts = 0
    return otp


def send_email_verification(user, otp):
    smtp_host = os.environ.get('SMTP_HOST', '').strip()
    sender = os.environ.get('SMTP_FROM', '').strip()
    if not smtp_host or not sender:
        raise RuntimeError(
            'Email delivery is not configured. Set SMTP_HOST and SMTP_FROM, then resend verification.'
        )

    smtp_port = int(os.environ.get('SMTP_PORT', '587'))
    message = EmailMessage()
    message['Subject'] = 'Your DoubtTrend email verification code'
    message['From'] = sender
    message['To'] = user.email
    message.set_content(
        'Use this one-time password (OTP) to verify your DoubtTrend email address:\n\n'
        f'{otp}\n\n'
        'The OTP expires in 5 minutes. If you did not request this, you can ignore this email.'
    )

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as smtp:
            smtp_login(smtp)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp_login(smtp)
            smtp.send_message(message)


def send_account_email(to_address, subject, body):
    smtp_host = os.environ.get('SMTP_HOST', '').strip()
    sender = os.environ.get('SMTP_FROM', '').strip()
    if not smtp_host or not sender:
        raise RuntimeError('Email delivery is not configured. Set SMTP_HOST and SMTP_FROM.')

    smtp_port = int(os.environ.get('SMTP_PORT', '587'))
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = to_address
    message.set_content(body)

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as smtp:
            smtp_login(smtp)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp_login(smtp)
            smtp.send_message(message)


def create_account_email_change(user, email):
    otp = f'{secrets.randbelow(1_000_000):06d}'
    digest = hmac.new(
        app.config['SECRET_KEY'].encode('utf-8'),
        f'{user.id}:{email}:{otp}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    user.pending_email = email
    user.email_change_token_hash = digest
    user.email_change_expires_at = utcnow_naive() + timedelta(minutes=10)
    user.email_change_attempts = 0
    return otp


def password_reset_url(token):
    base_url = app.config['PUBLIC_BASE_URL']
    if not base_url:
        raise RuntimeError('Set PUBLIC_BASE_URL before sending password reset links.')
    return urljoin(
        f'{base_url}/',
        url_for('reset_password', token=token).lstrip('/'),
    )


def send_announcement_notifications(announcement):
    recipients_query = User.query.filter(
        User.is_teacher.is_(False),
        User.is_admin.is_(False),
        User.approval_status == 'approved',
        User.email.is_not(None),
        User.email_verified_at.is_not(None),
        User.email_notifications.is_(True),
    )
    if announcement.target_branch:
        recipients_query = recipients_query.filter(
            func.lower(User.branch) == announcement.target_branch.casefold()
        )
    if announcement.target_semester:
        recipients_query = recipients_query.filter(
            User.semester == announcement.target_semester
        )
    recipients = recipients_query.order_by(User.id.asc()).all()
    if not recipients:
        return 0

    smtp_host = os.environ.get('SMTP_HOST', '').strip()
    sender = os.environ.get('SMTP_FROM', '').strip()
    if not smtp_host or not sender:
        raise RuntimeError('Email delivery is not configured. Set SMTP_HOST and SMTP_FROM.')

    smtp_port = int(os.environ.get('SMTP_PORT', '587'))
    smtp_context = (
        smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15)
        if smtp_port == 465
        else smtplib.SMTP(smtp_host, smtp_port, timeout=15)
    )
    with smtp_context as smtp:
        if smtp_port != 465:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
        smtp_login(smtp)
        for recipient in recipients:
            message = EmailMessage()
            message['Subject'] = f'New {announcement.subject} announcement: {announcement.title}'
            message['From'] = sender
            message['To'] = recipient.email
            message.set_content(
                f'Hello {recipient.full_name or recipient.username},\n\n'
                f'{announcement.title}\n'
                f'Subject: {announcement.subject}\n\n'
                f'{announcement.body}\n\n'
                'You received this because email notifications are enabled in your account settings.'
            )
            smtp.send_message(message)
    return len(recipients)


def create_admin_activity(action, details):
    return AdminActivity(
        admin_id=g.user.id,
        actor_username=g.user.username,
        action=action,
        details=details[:255],
    )


def smtp_login(smtp):
    username = os.environ.get('SMTP_USERNAME', '')
    password = os.environ.get('SMTP_PASSWORD', '')
    if username:
        smtp.login(username, password)


def send_teacher_invitation(invitation, token):
    smtp_host = os.environ.get('SMTP_HOST', '').strip()
    sender = os.environ.get('SMTP_FROM', '').strip()
    if not smtp_host or not sender:
        raise RuntimeError(
            'Email delivery is not configured. Set SMTP_HOST and SMTP_FROM, then resend the invitation.'
        )

    activation_url = teacher_invitation_url(token)
    smtp_port = int(os.environ.get('SMTP_PORT', '587'))
    message = EmailMessage()
    message['Subject'] = 'Activate your DoubtTrend teacher account'
    message['From'] = sender
    message['To'] = invitation.email
    message.set_content(
        f'Hello {invitation.full_name},\n\n'
        'An administrator invited you to join DoubtTrend as a teacher. '
        'Use the link below within 48 hours to choose your username and password. '
        'You can sign in as a teacher as soon as you finish setting up your account.\n\n'
        f'{activation_url}\n\n'
        'If you were not expecting this invitation, you can ignore this email.'
    )

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as smtp:
            smtp_login(smtp)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp_login(smtp)
            smtp.send_message(message)


def student_scope_filter(query, model, student):
    return query.filter(
        or_(
            model.target_branch.is_(None),
            func.lower(model.target_branch) == student.branch.strip().lower(),
        ),
        or_(
            model.target_semester.is_(None),
            model.target_semester == student.semester,
        ),
    )


def requested_resource_scope():
    branch = request.form.get('target_branch', '').strip()
    semester_value = request.form.get('target_semester', '').strip()
    if len(branch) > 100:
        return None, None, 'Branch must be no longer than 100 characters.'
    if semester_value and not branch:
        return None, None, 'Choose a branch before selecting a semester.'
    if semester_value not in {'', *(str(value) for value in range(1, 9))}:
        return None, None, 'Choose a semester from 1 to 8.'
    return branch or None, int(semester_value) if semester_value else None, None


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.user is None:
            return redirect(url_for('login'))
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


@app.before_request
def load_user_and_check_csrf():
    user_id = session.get('user_id')
    g.user = db.session.get(User, user_id) if user_id is not None else None
    if user_id is not None and g.user is None:
        session.clear()
    elif (
        user_id is not None
        and session.get('session_version') != g.user.session_version
    ):
        session.clear()
        g.user = None

    if request.method == 'POST':
        submitted_token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token', '')
        session_token = session.get('_csrf_token', '')
        if not session_token or not secrets.compare_digest(submitted_token, session_token):
            abort(400, description='The form expired. Please reload the page and try again.')

    if g.user is not None and g.user.is_teacher and not g.user.is_active:
        session.clear()
        g.user = None
        flash('This teacher account has been deactivated.', 'warning')
        return redirect(url_for('login'))

    if (
        g.user is not None
        and is_student(g.user)
        and not student_profile_complete(g.user)
        and request.endpoint not in email_verification_exempt_endpoints()
    ):
        return redirect(url_for('student_profile'))
    if (
        g.user is not None
        and is_student(g.user)
        and student_profile_complete(g.user)
        and not email_is_verified(g.user)
        and request.endpoint not in email_verification_exempt_endpoints()
    ):
        return redirect(url_for('student_access_status'))
    if (
        g.user is not None
        and is_student(g.user)
        and student_profile_complete(g.user)
        and email_is_verified(g.user)
        and g.user.approval_status != 'approved'
        and request.endpoint not in email_verification_exempt_endpoints()
    ):
        return redirect(url_for('student_access_status'))


@app.context_processor
def inject_template_values():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)
    user = g.get('user')
    return {
        'csrf_token': session['_csrf_token'],
        'current_user': user,
        'student_profile_complete': user is not None and (
            not is_student(user) or student_profile_complete(user)
        ),
        'student_approved': user is not None and (
            not is_student(user) or user.approval_status == 'approved'
        ),
    }


with app.app_context():
    db.create_all()
    with db.engine.begin() as connection:
        doubt_columns = {column['name'] for column in inspect(connection).get_columns('doubt')}
        if 'student_id' not in doubt_columns:
            connection.execute(text('ALTER TABLE doubt ADD COLUMN student_id INTEGER'))
        connection.execute(text(
            'CREATE INDEX IF NOT EXISTS ix_doubt_student_id ON doubt (student_id)'
        ))
        user_columns = {column['name'] for column in inspect(connection).get_columns('user')}
        profile_columns = {
            'full_name': 'VARCHAR(120)',
            'usn': 'VARCHAR(50)',
            'branch': 'VARCHAR(100)',
            'semester': 'INTEGER',
            'email': 'VARCHAR(254)',
            'email_verified_at': 'DATETIME',
            'email_verification_token_hash': 'VARCHAR(64)',
            'email_verification_expires_at': 'DATETIME',
            'email_verification_sent_at': 'DATETIME',
            'email_verification_attempts': 'INTEGER NOT NULL DEFAULT 0',
            'pending_email': 'VARCHAR(254)',
            'email_change_token_hash': 'VARCHAR(64)',
            'email_change_expires_at': 'DATETIME',
            'email_change_attempts': 'INTEGER NOT NULL DEFAULT 0',
            'password_reset_token_hash': 'VARCHAR(64)',
            'password_reset_expires_at': 'DATETIME',
            'theme_preference': "VARCHAR(10) NOT NULL DEFAULT 'light'",
            'email_notifications': 'BOOLEAN NOT NULL DEFAULT 1',
            'session_version': 'INTEGER NOT NULL DEFAULT 0',
        }
        for column_name, column_type in profile_columns.items():
            if column_name not in user_columns:
                connection.execute(text(
                    f'ALTER TABLE user ADD COLUMN {column_name} {column_type}'
                ))
        if 'is_admin' not in user_columns:
            connection.execute(text(
                'ALTER TABLE user ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0'
            ))
        if 'is_active' not in user_columns:
            connection.execute(text(
                'ALTER TABLE user ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1'
            ))
            if 'approval_status' in user_columns:
                connection.execute(text(
                    "UPDATE user SET approval_status = 'approved' "
                    "WHERE is_teacher = 1 AND approval_status = 'pending'"
                ))
        if 'approval_status' not in user_columns:
            connection.execute(text(
                "ALTER TABLE user ADD COLUMN approval_status VARCHAR(20) "
                "NOT NULL DEFAULT 'approved'"
            ))
            connection.execute(text(
                "UPDATE user SET approval_status = 'pending' "
                "WHERE is_teacher = 0 AND ("
                "full_name IS NULL OR TRIM(full_name) = '' OR "
                "usn IS NULL OR TRIM(usn) = '' OR "
                "branch IS NULL OR TRIM(branch) = '' OR "
                "semester IS NULL OR semester < 1 OR semester > 8)"
            ))
        connection.execute(text(
            "UPDATE user SET approval_status = 'approved', is_active = 1 "
            "WHERE is_teacher = 1 AND approval_status = 'pending' AND is_active = 0"
        ))
        connection.execute(text(
            'CREATE UNIQUE INDEX IF NOT EXISTS ix_user_usn ON user (usn)'
        ))
        connection.execute(text(
            'CREATE UNIQUE INDEX IF NOT EXISTS ix_user_email_lower '
            'ON user (lower(email)) WHERE email IS NOT NULL'
        ))
        scoped_tables = {
            TeacherNote.__tablename__: (
                'subject VARCHAR(100)',
                'target_branch VARCHAR(100)',
                'target_semester INTEGER',
            ),
            'quiz': (
                'subject VARCHAR(100)',
                'target_branch VARCHAR(100)',
                'target_semester INTEGER',
            ),
            TeacherAnnouncement.__tablename__: (
                'target_branch VARCHAR(100)',
                'target_semester INTEGER',
            ),
            LearningFeedback.__tablename__: ('subject VARCHAR(100)',),
        }
        for table_name, column_definitions in scoped_tables.items():
            table_columns = {
                column['name']
                for column in inspect(connection).get_columns(table_name)
            }
            for column_definition in column_definitions:
                column_name = column_definition.split()[0]
                if column_name not in table_columns:
                    connection.execute(text(
                        f'ALTER TABLE {table_name} ADD COLUMN {column_definition}'
                    ))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if g.user is not None:
        return redirect(url_for('index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip().casefold()
        email = request.form.get('email', '').strip().casefold()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not username or not email or not password:
            flash('Username, email, and password are required.', 'danger')
        elif len(email) > 254 or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) is None:
            flash('Enter a valid email address.', 'danger')
        elif len(password) < 12:
            flash('Your password must be at least 12 characters long.', 'danger')
        elif password != confirm_password:
            flash('The passwords do not match.', 'danger')
        elif User.query.filter_by(username=username).first() is not None:
            flash('That username is already taken.', 'danger')
        elif User.query.filter(func.lower(User.email) == email).first() is not None:
            flash('That email address is already linked to another account.', 'danger')
        else:
            user = User(
                username=username,
                email=email,
                password_hash=generate_password_hash(password),
                is_teacher=False,
                is_admin=False,
            )
            db.session.add(user)
            db.session.commit()
            otp = create_email_verification(user)
            db.session.commit()
            try:
                send_email_verification(user, otp)
            except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
                app.logger.exception('Unable to send student email verification after registration')
                email_sent = False
            else:
                email_sent = True
            session.clear()
            session['user_id'] = user.id
            session['session_version'] = user.session_version
            flash('Your account has been created.', 'success')
            if email_sent:
                flash('A six-digit verification code was sent to your email. Enter it in your student profile.', 'success')
            else:
                flash('Your account was created, but the verification code could not be sent. Please contact support.', 'danger')
            response = redirect(url_for('student_profile'))
            response.set_cookie(
                'doubttrend_returning',
                quote(username, safe=''),
                max_age=60 * 60 * 24 * 365,
                secure=request.is_secure,
                samesite='Lax',
            )
            return response

    return render_template(
        'auth.html',
        is_register=True,
    )


@app.route('/login', methods=['GET', 'POST'])
def login():
    if g.user is not None:
        return redirect(url_for('index'))

    if request.method == 'POST':
        if auth_rate_limited('login'):
            flash('Too many sign-in attempts. Please wait 15 minutes and try again.', 'warning')
            return render_template('auth.html', is_register=False), 429

        username = request.form.get('username', '').strip().casefold()
        password = request.form.get('password', '')
        user = User.query.filter_by(username=username).first()

        if user is None or not check_password_hash(user.password_hash, password):
            record_auth_attempt('login')
            flash('Invalid username or password.', 'danger')
        elif user.is_teacher and not user.is_active:
            record_auth_attempt('login')
            flash('Your teacher account has been deactivated. Contact an administrator.', 'danger')
        elif not user.is_active:
            record_auth_attempt('login')
            flash('This account is currently inactive. Contact an administrator.', 'danger')
        else:
            record_auth_attempt('login', succeeded=True)
            session.clear()
            session['user_id'] = user.id
            session['session_version'] = user.session_version
            destination = 'admin_dashboard' if user.is_admin else (
                'student_profile'
                if is_student(user) and not student_profile_complete(user)
                else (
                    'student_access_status'
                    if is_student(user) and user.approval_status != 'approved'
                    else 'index'
                )
            )
            response = redirect(url_for(destination))
            response.set_cookie(
                'doubttrend_returning',
                quote(username, safe=''),
                max_age=60 * 60 * 24 * 365,
                secure=request.is_secure,
                samesite='Lax',
            )
            return response

    return render_template(
        'auth.html',
        is_register=False,
    )


@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if g.user is not None:
        return redirect(url_for('index'))

    if request.method == 'POST':
        if auth_rate_limited('password-reset-request', limit=5):
            flash(
                'If an account with that verified email exists, a reset link will be sent.',
                'info',
            )
            return render_template('forgot_password.html')

        identifier = request.form.get('identifier', '').strip().casefold()
        user = User.query.filter(
            or_(
                func.lower(User.username) == identifier,
                func.lower(User.email) == identifier,
            ),
            User.email.is_not(None),
            User.email_verified_at.is_not(None),
            User.is_active.is_(True),
        ).first()
        record_auth_attempt('password-reset-request')
        if user is not None:
            token = secrets.token_urlsafe(32)
            user.password_reset_token_hash = hashlib.sha256(
                token.encode('utf-8')
            ).hexdigest()
            user.password_reset_expires_at = utcnow_naive() + timedelta(minutes=30)
            db.session.commit()
            try:
                send_account_email(
                    user.email,
                    'Reset your DoubtTrend password',
                    'Use this one-time link within 30 minutes to reset your password:\n\n'
                    f'{password_reset_url(token)}\n\n'
                    'If you did not request this, you can ignore this email.',
                )
            except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
                app.logger.exception('Unable to send a password reset email')
        flash(
            'If an account with that verified email exists, a reset link will be sent.',
            'info',
        )

    return render_template('forgot_password.html')


@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
    user = User.query.filter_by(password_reset_token_hash=token_hash).first()
    if (
        user is None
        or user.password_reset_expires_at is None
        or user.password_reset_expires_at < utcnow_naive()
    ):
        if user is not None:
            user.password_reset_token_hash = None
            user.password_reset_expires_at = None
            db.session.commit()
        flash('That password reset link is invalid or expired. Request a new one.', 'warning')
        return redirect(url_for('forgot_password'))

    if request.method == 'POST':
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        if len(password) < 12:
            flash('Choose a password with at least 12 characters.', 'danger')
        elif password != confirm_password:
            flash('The passwords do not match.', 'danger')
        else:
            user.password_hash = generate_password_hash(password)
            user.password_reset_token_hash = None
            user.password_reset_expires_at = None
            user.session_version += 1
            db.session.commit()
            session.clear()
            flash('Your password has been reset. Sign in with your new password.', 'success')
            return redirect(url_for('login'))

    return render_template('reset_password.html')


@app.route('/student/profile', methods=['GET', 'POST'])
@login_required
def student_profile():
    if not is_student(g.user):
        return redirect(url_for('index'))

    change_email = request.values.get('change_email') == '1'

    if request.method == 'POST':
        action = request.form.get('action', '')
        if action == 'verify_email':
            email = request.form.get('email', '').strip().casefold()
            if len(email) > 254 or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) is None:
                flash('Enter a valid email address that you can access.', 'danger')
                return render_template(
                    'student_profile.html',
                    profile=g.user,
                    change_email=change_email,
                )
            if User.query.filter(
                func.lower(User.email) == email,
                User.id != g.user.id,
            ).first() is not None:
                flash('That email address is already linked to another account.', 'danger')
                return render_template(
                    'student_profile.html',
                    profile=g.user,
                    change_email=change_email,
                )
            if email == g.user.email and email_is_verified(g.user):
                flash('This email address is already verified.', 'info')
                return render_template(
                    'student_profile.html',
                    profile=g.user,
                    change_email=change_email,
                )

            g.user.email = email
            g.user.email_verified_at = None
            g.user.email_verification_token_hash = None
            g.user.email_verification_expires_at = None
            g.user.email_verification_sent_at = None
            g.user.email_verification_attempts = 0
            g.user.approval_status = 'pending'
            otp = create_email_verification(g.user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash('That email address is already linked to another account.', 'danger')
                return render_template(
                    'student_profile.html',
                    profile=g.user,
                    change_email=change_email,
                )
            try:
                send_email_verification(g.user, otp)
            except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
                app.logger.exception('Unable to send student email verification')
                flash(
                    'Your email was saved, but the verification code could not be sent. '
                    'Check the mail settings or try again shortly.',
                    'danger',
                )
            else:
                flash(
                    'A six-digit verification code was sent to your email.',
                    'success',
                )
            return render_template(
                'student_profile.html',
                profile=g.user,
                change_email=True,
            )

        if action == 'confirm_email':
            if not email_is_verified(g.user):
                email_verified = verify_email_otp(
                    g.user,
                    request.form.get('otp', '').strip(),
                )
            else:
                email_verified = True
                flash('This email address is already verified.', 'info')
            return render_template(
                'student_profile.html',
                profile=g.user,
                change_email=change_email and not email_verified,
            )

        if action == 'resend_email':
            if not g.user.email or email_is_verified(g.user):
                flash('Enter and verify an email address first.', 'warning')
            elif (
                g.user.email_verification_sent_at is not None
                and g.user.email_verification_sent_at > utcnow_naive() - timedelta(minutes=1)
            ):
                flash('Please wait a minute before requesting another verification email.', 'warning')
            else:
                otp = create_email_verification(g.user)
                db.session.commit()
                try:
                    send_email_verification(g.user, otp)
                except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
                    app.logger.exception('Unable to resend student email verification')
                    flash(
                        'The verification email could not be sent. Check the mail settings and try again.',
                        'danger',
                    )
                else:
                    flash('A new six-digit verification code was sent to your email.', 'success')
            return render_template(
                'student_profile.html',
                profile=g.user,
                change_email=change_email,
            )

        if action == 'save_profile' and not email_is_verified(g.user):
            flash('Verify your email before entering your student details.', 'warning')
            return render_template(
                'student_profile.html',
                profile=g.user,
                change_email=change_email,
            )
        if action != 'save_profile':
            return render_template(
                'student_profile.html',
                profile=g.user,
                change_email=change_email,
            )

        full_name = request.form.get('full_name', '').strip()
        usn = request.form.get('usn', '').strip().upper()
        branch = request.form.get('branch', '').strip()
        semester_value = request.form.get('semester', '').strip()

        if not full_name or len(full_name) > 120:
            flash('Enter your full name (up to 120 characters).', 'danger')
        elif re.fullmatch(r'[A-Z0-9]{10}', usn) is None:
            flash('USN must contain exactly 10 letters and numbers only.', 'danger')
        elif not branch or len(branch) > 100:
            flash('Enter your branch (up to 100 characters).', 'danger')
        elif semester_value not in {str(value) for value in range(1, 9)}:
            flash('Choose a semester from 1 to 8.', 'danger')
        elif User.query.filter(
            User.usn == usn,
            User.id != g.user.id,
        ).first() is not None:
            flash('That USN is already linked to another account.', 'danger')
        else:
            g.user.full_name = full_name
            g.user.usn = usn
            g.user.branch = branch
            g.user.semester = int(semester_value)
            g.user.approval_status = 'pending'
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash('That USN is already linked to another account.', 'danger')
            else:
                flash(
                    'Your verified email and student details are waiting for teacher approval.',
                    'success',
                )
                return redirect(url_for('student_access_status'))

    return render_template(
        'student_profile.html',
        profile=g.user,
        change_email=change_email,
    )


@app.route('/student/access-status')
@login_required
def student_access_status():
    if not is_student(g.user):
        return redirect(url_for('index'))
    if not email_is_verified(g.user):
        return redirect(url_for('student_profile'))
    if not student_profile_complete(g.user):
        return redirect(url_for('student_profile'))
    if g.user.approval_status == 'approved':
        return redirect(url_for('index'))
    return render_template(
        'student_access_status.html',
        approval_status=g.user.approval_status,
    )


@app.route('/student/verify-email', methods=['POST'])
@login_required
def verify_email():
    if not is_student(g.user):
        abort(404)
    if email_is_verified(g.user):
        return redirect(url_for(
            'student_access_status' if student_profile_complete(g.user) else 'student_profile'
        ))

    verify_email_otp(g.user, request.form.get('otp', '').strip())
    if student_profile_complete(g.user) and email_is_verified(g.user):
        return redirect(url_for('student_access_status'))
    return redirect(url_for('student_profile'))


@app.route('/student/resend-email-verification', methods=['POST'])
@login_required
def resend_email_verification():
    if not is_student(g.user):
        abort(404)
    if not g.user.email or email_is_verified(g.user):
        return redirect(url_for(
            'student_access_status' if student_profile_complete(g.user) else 'student_profile'
        ))
    if (
        g.user.email_verification_sent_at is not None
        and g.user.email_verification_sent_at > utcnow_naive() - timedelta(minutes=1)
    ):
        flash('Please wait a minute before requesting another verification email.', 'warning')
        return redirect(url_for('student_profile'))

    otp = create_email_verification(g.user)
    db.session.commit()
    try:
        send_email_verification(g.user, otp)
    except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
        app.logger.exception('Unable to resend student email verification')
        flash(
            'The verification email could not be sent. Check the mail settings and try again.',
            'danger',
        )
    else:
        flash('A new six-digit verification code was sent to your email.', 'success')
    return redirect(url_for('student_profile'))


@app.route('/admin/student-approvals')
@admin_required
def student_approvals():
    pending_students = User.query.filter_by(
        is_teacher=False,
        is_admin=False,
        approval_status='pending',
    ).filter(
        User.email_verified_at.is_not(None),
        func.trim(User.full_name) != '',
        func.trim(User.usn) != '',
        func.trim(User.branch) != '',
        User.semester.between(1, 8),
    ).order_by(User.id.asc()).all()
    return render_template('student_approvals.html', students=pending_students)


@app.route('/admin/student-approvals/<int:student_id>/<action>', methods=['POST'])
@admin_required
def review_student_access(student_id, action):
    if action not in {'approve', 'reject'}:
        abort(404)
    student = User.query.filter_by(
        is_teacher=False,
        is_admin=False,
        id=student_id,
    ).filter(
        User.email_verified_at.is_not(None),
        func.trim(User.full_name) != '',
        func.trim(User.usn) != '',
        func.trim(User.branch) != '',
        User.semester.between(1, 8),
    ).first_or_404()
    if student.approval_status != 'pending':
        flash('This student request has already been reviewed.', 'warning')
        return redirect(url_for('student_approvals'))

    student.approval_status = 'approved' if action == 'approve' else 'rejected'
    db.session.add(create_admin_activity(
        f'student_{action}',
        f'{action.capitalize()} access for {student.username}.',
    ))
    db.session.commit()
    if action == 'approve':
        flash(f'Access approved for {student.username}.', 'success')
    else:
        flash(f'Access declined for {student.username}. They can update their details and resubmit.', 'info')
    return redirect(url_for('student_approvals'))


@app.route('/admin/teachers/invite', methods=['POST'])
@admin_required
def invite_teacher():
    full_name = request.form.get('full_name', '').strip()
    email = request.form.get('email', '').strip().casefold()
    if not full_name or len(full_name) > 120:
        flash('Enter the teacher’s name (up to 120 characters).', 'danger')
        return redirect(url_for('admin_dashboard'))
    if len(email) > 254 or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) is None:
        flash('Enter a valid teacher email address.', 'danger')
        return redirect(url_for('admin_dashboard'))
    if User.query.filter(func.lower(User.email) == email).first() is not None:
        flash('That email address is already associated with an account.', 'danger')
        return redirect(url_for('admin_dashboard'))

    existing_invitation = TeacherInvitation.query.filter(
        func.lower(TeacherInvitation.email) == email,
        TeacherInvitation.status == 'pending',
    ).first()
    if existing_invitation is not None:
        flash('An invitation already exists for that email. Resend it from Teacher Management.', 'warning')
        return redirect(url_for('admin_dashboard'))

    token = secrets.token_urlsafe(32)
    now = utcnow_naive()
    invitation = TeacherInvitation(
        full_name=full_name,
        email=email,
        token_hash=hashlib.sha256(token.encode('utf-8')).hexdigest(),
        expires_at=now + timedelta(hours=48),
        sent_at=now,
        status='pending',
        invited_by=g.user.id,
    )
    db.session.add(invitation)
    db.session.add(create_admin_activity(
        'teacher_invited',
        f'Created an invitation for {full_name} ({email}).',
    ))
    db.session.commit()
    try:
        send_teacher_invitation(invitation, token)
    except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
        app.logger.exception('Unable to send teacher invitation')
        flash(
            'The invitation was created but could not be emailed. Check SMTP and PUBLIC_BASE_URL, then resend it.',
            'danger',
        )
    else:
        flash(f'Teacher invitation sent to {email}.', 'success')
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/teachers/invitations/<int:invitation_id>/resend', methods=['POST'])
@admin_required
def resend_teacher_invitation(invitation_id):
    invitation = TeacherInvitation.query.filter_by(
        id=invitation_id,
        status='pending',
    ).first_or_404()
    token = secrets.token_urlsafe(32)
    now = utcnow_naive()
    invitation.token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
    invitation.expires_at = now + timedelta(hours=48)
    invitation.sent_at = now
    db.session.add(create_admin_activity(
        'teacher_invitation_resent',
        f'Resent an invitation to {invitation.email}.',
    ))
    db.session.commit()
    try:
        send_teacher_invitation(invitation, token)
    except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
        app.logger.exception('Unable to resend teacher invitation')
        flash('The invitation could not be emailed. Check SMTP and PUBLIC_BASE_URL, then try again.', 'danger')
    else:
        flash(f'A new invitation link was sent to {invitation.email}.', 'success')
    return redirect(url_for('admin_dashboard'))


@app.route('/teacher/activate/<token>', methods=['GET', 'POST'])
def activate_teacher_invitation(token):
    token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
    invitation = TeacherInvitation.query.filter_by(
        token_hash=token_hash,
        status='pending',
    ).first()
    if invitation is None:
        flash('This invitation link is invalid or has already been used.', 'danger')
        return redirect(url_for('login'))
    if invitation.expires_at is None or invitation.expires_at < utcnow_naive():
        invitation.status = 'expired'
        invitation.token_hash = None
        db.session.commit()
        flash('This invitation link has expired. Ask an administrator to resend it.', 'warning')
        return redirect(url_for('login'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip().casefold()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        if not username or len(username) > 80:
            flash('Choose a username no longer than 80 characters.', 'danger')
        elif User.query.filter_by(username=username).first() is not None:
            flash('That username is already taken. Choose another.', 'danger')
        elif len(password) < 12:
            flash('Your password must be at least 12 characters long.', 'danger')
        elif password != confirm_password:
            flash('The passwords do not match.', 'danger')
        else:
            teacher = User(
                username=username,
                password_hash=generate_password_hash(password),
                is_teacher=True,
                is_admin=False,
                is_active=True,
                full_name=invitation.full_name,
                email=invitation.email,
                email_verified_at=utcnow_naive(),
                approval_status='approved',
            )
            invitation.status = 'accepted'
            invitation.token_hash = None
            invitation.expires_at = None
            invitation.accepted_at = utcnow_naive()
            db.session.add(teacher)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash('That username or email is already in use. Ask an administrator for help.', 'danger')
            else:
                flash('Your teacher account is ready. Sign in with your new username and password.', 'success')
                return redirect(url_for('login'))

    return render_template('teacher_activation.html', invitation=invitation)


@app.route('/admin/teachers/<int:teacher_id>/<action>', methods=['POST'])
@admin_required
def review_teacher_access(teacher_id, action):
    if action not in {'deactivate', 'reactivate'}:
        abort(404)
    teacher = User.query.filter_by(
        id=teacher_id,
        is_teacher=True,
        is_admin=False,
    ).first_or_404()

    if action == 'deactivate':
        if not teacher.is_active:
            flash('This teacher account is already inactive.', 'warning')
        else:
            teacher.is_active = False
            db.session.add(create_admin_activity(
                'teacher_deactivated',
                f'Deactivated access for {teacher.username}.',
            ))
            db.session.commit()
            flash(f'Access deactivated for {teacher.full_name or teacher.username}.', 'success')
    else:
        if teacher.is_active:
            flash('This teacher account is already active.', 'warning')
        else:
            teacher.is_active = True
            db.session.add(create_admin_activity(
                'teacher_reactivated',
                f'Reactivated access for {teacher.username}.',
            ))
            db.session.commit()
            flash(f'Access reactivated for {teacher.full_name or teacher.username}.', 'success')
    return redirect(url_for('admin_dashboard'))


@app.route('/logout', methods=['POST'])
@login_required
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('login'))


@app.route('/account/settings', methods=['GET', 'POST'])
@login_required
def account_settings():
    if request.method == 'POST':
        action = request.form.get('action', '')
        if action == 'save_preferences':
            full_name = request.form.get('full_name', '').strip() if not is_student(g.user) else g.user.full_name
            theme = request.form.get('theme_preference', '')
            if not is_student(g.user) and (not full_name or len(full_name) > 120):
                flash('Enter a full name no longer than 120 characters.', 'danger')
            elif theme not in {'light', 'dark'}:
                flash('Choose a valid appearance theme.', 'danger')
            else:
                g.user.full_name = full_name
                g.user.theme_preference = theme
                g.user.email_notifications = request.form.get('email_notifications') == 'on'
                db.session.commit()
                flash('Account settings saved.', 'success')
                return redirect(url_for('account_settings'))
        elif action == 'request_email_change':
            email = request.form.get('email', '').strip().casefold()
            current_password = request.form.get('email_current_password', '')
            if not check_password_hash(g.user.password_hash, current_password):
                flash('Enter your current password to change your email address.', 'danger')
            elif len(email) > 254 or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) is None:
                flash('Enter a valid email address.', 'danger')
            elif User.query.filter(
                func.lower(User.email) == email,
                User.id != g.user.id,
            ).first() is not None:
                flash('That email address is already linked to another account.', 'danger')
            elif email == g.user.email and email_is_verified(g.user):
                flash('That email address is already verified for this account.', 'info')
            else:
                otp = create_account_email_change(g.user, email)
                db.session.commit()
                try:
                    send_account_email(
                        email,
                        'Verify your new DoubtTrend email address',
                        'Use this six-digit code within 10 minutes to confirm your new email address:\n\n'
                        f'{otp}\n\n'
                        'If you did not request this change, you can ignore this email.',
                    )
                except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
                    app.logger.exception('Unable to send an account email change code')
                    flash(
                        'The new email is pending, but its verification code could not be sent. '
                        'Check the mail settings and request a new code.',
                        'danger',
                    )
                else:
                    flash('A verification code was sent to the new email address.', 'success')
                return redirect(url_for('account_settings'))
        elif action == 'confirm_email_change':
            if (
                not g.user.pending_email
                or not g.user.email_change_token_hash
                or not g.user.email_change_expires_at
            ):
                flash('There is no active email change to verify.', 'warning')
            elif g.user.email_change_expires_at < utcnow_naive():
                g.user.pending_email = None
                g.user.email_change_token_hash = None
                g.user.email_change_expires_at = None
                g.user.email_change_attempts = 0
                db.session.commit()
                flash('That verification code expired. Request the email change again.', 'warning')
            elif g.user.email_change_attempts >= 5:
                g.user.pending_email = None
                g.user.email_change_token_hash = None
                g.user.email_change_expires_at = None
                g.user.email_change_attempts = 0
                db.session.commit()
                flash('Too many incorrect codes. Request the email change again.', 'danger')
            else:
                otp = request.form.get('otp', '').strip()
                if re.fullmatch(r'[0-9]{6}', otp) is None:
                    g.user.email_change_attempts += 1
                    if g.user.email_change_attempts >= 5:
                        g.user.pending_email = None
                        g.user.email_change_token_hash = None
                        g.user.email_change_expires_at = None
                        g.user.email_change_attempts = 0
                    db.session.commit()
                    if g.user.email_change_token_hash is None:
                        flash('Too many incorrect codes. Request the email change again.', 'danger')
                    else:
                        flash('Enter the six-digit verification code.', 'danger')
                else:
                    digest = hmac.new(
                        app.config['SECRET_KEY'].encode('utf-8'),
                        f'{g.user.id}:{g.user.pending_email}:{otp}'.encode('utf-8'),
                        hashlib.sha256,
                    ).hexdigest()
                    if not hmac.compare_digest(g.user.email_change_token_hash, digest):
                        g.user.email_change_attempts += 1
                        if g.user.email_change_attempts >= 5:
                            g.user.pending_email = None
                            g.user.email_change_token_hash = None
                            g.user.email_change_expires_at = None
                            g.user.email_change_attempts = 0
                        db.session.commit()
                        if g.user.email_change_token_hash is None:
                            flash('Too many incorrect codes. Request the email change again.', 'danger')
                        else:
                            flash('That verification code is incorrect.', 'danger')
                    else:
                        g.user.email = g.user.pending_email
                        g.user.email_verified_at = utcnow_naive()
                        if is_student(g.user):
                            g.user.approval_status = 'pending'
                        g.user.pending_email = None
                        g.user.email_change_token_hash = None
                        g.user.email_change_expires_at = None
                        g.user.email_change_attempts = 0
                        try:
                            db.session.commit()
                        except IntegrityError:
                            db.session.rollback()
                            flash('That email address is already linked to another account.', 'danger')
                        else:
                            flash('Your email address has been updated and verified.', 'success')
                            return redirect(url_for('account_settings'))
        elif action == 'change_password':
            current_password = request.form.get('current_password', '')
            new_password = request.form.get('new_password', '')
            confirm_password = request.form.get('confirm_password', '')
            if not check_password_hash(g.user.password_hash, current_password):
                flash('Your current password is incorrect.', 'danger')
            elif len(new_password) < 12:
                flash('Choose a new password with at least 12 characters.', 'danger')
            elif new_password != confirm_password:
                flash('The new passwords do not match.', 'danger')
            else:
                g.user.password_hash = generate_password_hash(new_password)
                g.user.session_version += 1
                db.session.commit()
                session.clear()
                flash('Your password has been changed. Sign in again with your new password.', 'success')
                return redirect(url_for('login'))
        else:
            abort(400, description='Unknown account settings action.')

    return render_template('account_settings.html')


@app.route('/')
@login_required
def index():
    if g.user.is_admin:
        return redirect(url_for('admin_dashboard'))
    return render_template('index.html')


@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    users = User.query.order_by(User.id.desc()).limit(10).all()
    teachers = User.query.filter_by(is_teacher=True, is_admin=False).order_by(User.username).all()
    teacher_invitations = TeacherInvitation.query.filter_by(
        status='pending',
    ).order_by(TeacherInvitation.sent_at.desc()).all()
    subject_assignments = TeacherSubject.query.filter(
        TeacherSubject.teacher_id.in_([teacher.id for teacher in teachers])
    ).all() if teachers else []
    teacher_subject_map = {teacher.id: set() for teacher in teachers}
    for assignment in subject_assignments:
        teacher_subject_map[assignment.teacher_id].add(assignment.subject)
    return render_template(
        'admin_dashboard.html',
        total_users=User.query.count(),
        total_students=User.query.filter_by(is_teacher=False, is_admin=False).count(),
        total_teachers=User.query.filter_by(is_teacher=True).count(),
        total_admins=User.query.filter_by(is_admin=True).count(),
        pending_students=User.query.filter_by(
            is_teacher=False,
            is_admin=False,
            approval_status='pending',
        ).count(),
        total_doubts=Doubt.query.count(),
        total_quizzes=Quiz.query.count(),
        total_notes=TeacherNote.query.count(),
        users=users,
        teachers=teachers,
        teacher_invitations=teacher_invitations,
        teacher_subject_map=teacher_subject_map,
        recent_admin_activity=AdminActivity.query.order_by(
            AdminActivity.created_at.desc()
        ).limit(20).all(),
        available_subjects=AVAILABLE_SUBJECTS,
        now=utcnow_naive(),
    )


@app.route('/admin/teachers/<int:teacher_id>/subjects', methods=['POST'])
@admin_required
def update_teacher_subjects(teacher_id):
    teacher = User.query.filter_by(
        id=teacher_id,
        is_teacher=True,
        is_admin=False,
    ).first_or_404()
    selected_subjects = set(request.form.getlist('subjects'))
    if not selected_subjects.issubset(AVAILABLE_SUBJECTS):
        abort(400, description='One or more selected subjects are not available.')

    TeacherSubject.query.filter_by(teacher_id=teacher.id).delete()
    db.session.add_all(
        TeacherSubject(teacher_id=teacher.id, subject=subject)
        for subject in sorted(selected_subjects)
    )
    db.session.add(create_admin_activity(
        'teacher_subjects_updated',
        f'Updated subject assignments for {teacher.username}.',
    ))
    db.session.commit()
    flash(f'Subject assignments updated for {teacher.username}.', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/submit-doubt', methods=['POST'])
@login_required
def submit_doubt():
    if g.user.is_admin:
        abort(403)
    raw_text = request.form.get('doubt_text')
    if not raw_text:
        return redirect(url_for('index'))
    
    # Run NLP Classification
    subject, topic = classifier.classify_text(raw_text)
    
    # Save to SQLite Database
    new_doubt = Doubt(
        raw_text=raw_text,
        predicted_subject=subject,
        predicted_topic=topic,
        student_id=g.user.id if is_student(g.user) else None,
    )
    db.session.add(new_doubt)
    db.session.commit()
    
    return render_template('index.html', success=True, predicted_sub=subject, predicted_top=topic)

@app.route('/dashboard')
@teacher_required
def dashboard():
    subjects = assigned_subjects(g.user.id)
    subject_filter = Doubt.predicted_subject.in_(subjects)
    total_submissions = Doubt.query.filter(subject_filter).count()
    student_doubts = Doubt.query.filter(
        subject_filter,
        Doubt.student_id.is_not(None),
    )
    total_students = db.session.query(db.func.count(db.func.distinct(Doubt.student_id))).filter(
        subject_filter,
        Doubt.student_id.is_not(None)
    ).scalar() or 0

    subject_rows = db.session.query(
        Doubt.predicted_subject,
        db.func.count(db.func.distinct(Doubt.student_id)),
    ).filter(
        subject_filter,
        Doubt.student_id.is_not(None)
    ).group_by(Doubt.predicted_subject).all()
    subject_data = {subject: count for subject, count in subject_rows}

    topic_rows = db.session.query(
        Doubt.predicted_topic,
        db.func.count(db.func.distinct(Doubt.student_id)),
        db.func.count(Doubt.id),
    ).filter(subject_filter).group_by(Doubt.predicted_topic).all()
    topic_data = {
        topic: student_count
        for topic, student_count, _ in topic_rows
        if student_count
    }
    topic_submissions = {
        topic: submission_count
        for topic, _, submission_count in topic_rows
    }
    topic_summary = [
        {
            'topic': topic,
            'student_count': student_count,
            'submission_count': submission_count,
        }
        for topic, student_count, submission_count in topic_rows
        if student_count
    ]
    topic_summary.sort(key=lambda item: item['student_count'], reverse=True)

    alerts = [
        f"High Friction Area: {topic} ({student_count} students reported difficulty)"
        for topic, student_count in topic_data.items()
        if student_count >= 3
    ]

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent_start = now - timedelta(days=7)
    previous_start = now - timedelta(days=14)
    recent_topic_rows = db.session.query(
        Doubt.predicted_topic,
        func.count(func.distinct(Doubt.student_id)),
    ).filter(
        subject_filter,
        Doubt.student_id.is_not(None),
        Doubt.created_at >= recent_start,
        Doubt.created_at <= now,
    ).group_by(Doubt.predicted_topic).all()
    previous_topic_rows = db.session.query(
        Doubt.predicted_topic,
        func.count(func.distinct(Doubt.student_id)),
    ).filter(
        subject_filter,
        Doubt.student_id.is_not(None),
        Doubt.created_at >= previous_start,
        Doubt.created_at < recent_start,
    ).group_by(Doubt.predicted_topic).all()
    recent_counts = dict(recent_topic_rows)
    previous_counts = dict(previous_topic_rows)
    trend_alerts = []
    for topic, current_count in recent_counts.items():
        previous_count = previous_counts.get(topic, 0)
        rising = (
            current_count >= 3
            and current_count - previous_count >= 2
            and (
                previous_count == 0
                or current_count >= previous_count * 1.5
            )
        )
        if rising:
            trend_alerts.append({
                'topic': topic,
                'recent_count': current_count,
                'previous_count': previous_count,
                'change': current_count - previous_count,
            })
    trend_alerts.sort(key=lambda item: item['change'], reverse=True)

    feedback_rows = db.session.query(
        LearningFeedback.topic,
        func.count(LearningFeedback.id),
        func.sum(case((LearningFeedback.helped.is_(True), 1), else_=0)),
        func.sum(case((LearningFeedback.helped.is_(False), 1), else_=0)),
        func.sum(case((LearningFeedback.practice_correct.is_(False), 1), else_=0)),
    ).filter(
        LearningFeedback.subject.in_(subjects),
        LearningFeedback.created_at >= now - timedelta(days=30),
        LearningFeedback.helped.is_not(None),
    ).group_by(LearningFeedback.topic).all()
    learning_support = [
        {
            'topic': topic,
            'responses': response_count,
            'helped': helped_count or 0,
            'not_helped': not_helped_count or 0,
            'incorrect_practice': incorrect_count or 0,
        }
        for topic, response_count, helped_count, not_helped_count, incorrect_count
        in feedback_rows
    ]
    learning_support.sort(
        key=lambda item: (item['not_helped'], item['incorrect_practice']),
        reverse=True,
    )
    for item in learning_support:
        if item['responses'] >= 3 and item['not_helped'] / item['responses'] >= 0.5:
            trend_alerts.append({
                'topic': item['topic'],
                'message': (
                    f"{item['not_helped']} of {item['responses']} students said help "
                    "was still needed in the last 30 days."
                ),
                'change': item['not_helped'],
            })

    recent_doubts = Doubt.query.filter(
        subject_filter,
        Doubt.student_id.is_not(None),
    ).order_by(Doubt.created_at.desc()).limit(30).all()

    return render_template(
        'dashboard.html',
        assigned_subjects=subjects,
        recent_doubts=recent_doubts,
        total_count=total_submissions,
        total_students=total_students,
        unattributed_count=total_submissions - student_doubts.count(),
        subject_data=subject_data,
        topic_data=topic_data,
        topic_submissions=topic_submissions,
        topic_summary=topic_summary,
        alerts=alerts,
        trend_alerts=trend_alerts,
        learning_support=learning_support,
    )


@app.route('/quizzes')
@login_required
def quizzes():
    if not is_student(g.user):
        return redirect(url_for('admin_dashboard' if g.user.is_admin else 'teacher_quizzes'))

    available_quizzes = student_scope_filter(
        Quiz.query.filter_by(is_published=True),
        Quiz,
        g.user,
    ).order_by(Quiz.created_at.desc()).all()
    attempts_by_quiz = {}
    if available_quizzes:
        attempts = QuizAttempt.query.filter(
            QuizAttempt.student_id == g.user.id,
            QuizAttempt.quiz_id.in_([quiz.id for quiz in available_quizzes]),
        ).order_by(QuizAttempt.submitted_at.desc()).all()
        for attempt in attempts:
            attempts_by_quiz.setdefault(attempt.quiz_id, []).append(attempt)
    return render_template('quizzes.html', quizzes=available_quizzes, attempts_by_quiz=attempts_by_quiz)


@app.route('/announcements')
@login_required
def announcements():
    if not is_student(g.user):
        abort(403)
    items = student_scope_filter(
        TeacherAnnouncement.query,
        TeacherAnnouncement,
        g.user,
    ).order_by(
        TeacherAnnouncement.created_at.desc()
    ).limit(30).all()
    return render_template('announcements.html', announcements=items)


@app.route('/teacher/quizzes', methods=['GET', 'POST'])
@teacher_required
def teacher_quizzes():
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        topic = request.form.get('topic', '').strip()
        description = request.form.get('description', '').strip()
        subject = request.form.get('subject', '').strip()
        target_branch, target_semester, scope_error = requested_resource_scope()
        question_texts = request.form.getlist('question_text[]')
        option_lists = {
            letter: request.form.getlist(f'option_{letter.lower()}[]')
            for letter in 'ABCD'
        }
        correct_options = request.form.getlist('correct_option[]')

        if subject not in assigned_subjects(g.user.id):
            flash('Choose a subject assigned to your teacher account.', 'danger')
        elif scope_error:
            flash(scope_error, 'danger')
        elif not title or len(title) > 120:
            flash('Enter a quiz title no longer than 120 characters.', 'danger')
        elif not topic or len(topic) > 100:
            flash('Enter a topic no longer than 100 characters.', 'danger')
        elif len(description) > 500:
            flash('The quiz description must be no longer than 500 characters.', 'danger')
        elif not 1 <= len(question_texts) <= 30:
            flash('A quiz must have between 1 and 30 questions.', 'danger')
        elif any(len(option_lists[letter]) != len(question_texts) for letter in 'ABCD') or len(correct_options) != len(question_texts):
            flash('Some question fields are missing. Please check the quiz and try again.', 'danger')
        else:
            questions = []
            for index, text in enumerate(question_texts):
                text = text.strip()
                options = {
                    letter: option_lists[letter][index].strip()
                    for letter in 'ABCD'
                }
                correct_option = correct_options[index].strip().upper()
                if not text or len(text) > 1000:
                    flash(f'Question {index + 1} needs text (maximum 1,000 characters).', 'danger')
                    break
                if any(not option or len(option) > 300 for option in options.values()):
                    flash(f'Add all four options for question {index + 1} (maximum 300 characters each).', 'danger')
                    break
                if correct_option not in options:
                    flash(f'Select a correct answer for question {index + 1}.', 'danger')
                    break
                questions.append(QuizQuestion(
                    text=text,
                    option_a=options['A'],
                    option_b=options['B'],
                    option_c=options['C'],
                    option_d=options['D'],
                    correct_option=correct_option,
                ))
            else:
                quiz = Quiz(
                    title=title,
                    topic=topic,
                    subject=subject,
                    description=description,
                    created_by=g.user.id,
                    target_branch=target_branch,
                    target_semester=target_semester,
                    questions=questions,
                )
                db.session.add(quiz)
                db.session.commit()
                flash('Your quiz is published and ready for students.', 'success')
                return redirect(url_for('teacher_quizzes'))

    subjects = assigned_subjects(g.user.id)
    teacher_quizzes_list = Quiz.query.filter(
        Quiz.subject.in_(subjects),
    ).order_by(Quiz.created_at.desc()).all()
    return render_template(
        'teacher_quizzes.html',
        quizzes=teacher_quizzes_list,
        assigned_subjects=subjects,
    )


@app.route('/teacher/quizzes/<int:quiz_id>/delete', methods=['POST'])
@teacher_required
def delete_quiz(quiz_id):
    quiz = Quiz.query.filter(
        Quiz.id == quiz_id,
        Quiz.created_by == g.user.id,
        Quiz.subject.in_(assigned_subjects(g.user.id)),
    ).first_or_404()
    db.session.delete(quiz)
    db.session.commit()
    flash('The quiz and its attempts were deleted.', 'success')
    return redirect(url_for('teacher_quizzes'))


@app.route('/teacher/quizzes/<int:quiz_id>/results')
@teacher_required
def quiz_results(quiz_id):
    quiz = Quiz.query.filter(
        Quiz.id == quiz_id,
        Quiz.subject.in_(assigned_subjects(g.user.id)),
    ).first_or_404()
    attempts = QuizAttempt.query.filter_by(quiz_id=quiz.id).order_by(QuizAttempt.submitted_at.desc()).all()
    student_ids = {attempt.student_id for attempt in attempts}
    students = User.query.filter(User.id.in_(student_ids)).all() if student_ids else []
    usernames = {student.id: student.username for student in students}
    return render_template('quiz_results.html', quiz=quiz, attempts=attempts, usernames=usernames)


@app.route('/quizzes/<int:quiz_id>', methods=['GET', 'POST'])
@login_required
def take_quiz(quiz_id):
    if not is_student(g.user):
        abort(403)
    quiz = student_scope_filter(
        Quiz.query.filter_by(id=quiz_id, is_published=True),
        Quiz,
        g.user,
    ).first_or_404()
    if not quiz.questions:
        abort(404)

    if request.method == 'POST':
        score = 0
        for question in quiz.questions:
            answer = request.form.get(f'answer_{question.id}', '').upper()
            if answer and answer not in {'A', 'B', 'C', 'D'}:
                abort(400, description='The submitted quiz answer is invalid.')
            if answer == question.correct_option:
                score += 1

        attempt = QuizAttempt(
            quiz_id=quiz.id,
            student_id=g.user.id,
            score=score,
            total_questions=len(quiz.questions),
        )
        db.session.add(attempt)
        db.session.commit()
        return redirect(url_for('quiz_result', quiz_id=quiz.id, attempt_id=attempt.id))

    return render_template('take_quiz.html', quiz=quiz)


@app.route('/quizzes/<int:quiz_id>/results/<int:attempt_id>')
@login_required
def quiz_result(quiz_id, attempt_id):
    if not is_student(g.user):
        abort(403)
    attempt = QuizAttempt.query.filter_by(
        id=attempt_id,
        quiz_id=quiz_id,
        student_id=g.user.id,
    ).first_or_404()
    quiz = Quiz.query.filter_by(id=quiz_id, is_published=True).first_or_404()
    return render_template('quiz_result.html', quiz=quiz, attempt=attempt)


@app.route('/teacher/notes', methods=['GET', 'POST'])
@teacher_required
def teacher_notes():
    if request.method == 'POST':
        subject = request.form.get('subject', '').strip()
        if subject not in assigned_subjects(g.user.id):
            flash('Choose a subject assigned to your teacher account.', 'danger')
            return redirect(url_for('teacher_notes'))
        target_branch, target_semester, scope_error = requested_resource_scope()
        if scope_error:
            flash(scope_error, 'danger')
            return redirect(url_for('teacher_notes'))
        uploaded_file = request.files.get('note_file')
        if uploaded_file is None or not uploaded_file.filename:
            flash('Choose a PDF or TXT notes file to upload.', 'danger')
            return redirect(url_for('teacher_notes'))

        filename = secure_filename(uploaded_file.filename)
        extension = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        if extension not in {'pdf', 'txt'}:
            flash('Only PDF and TXT files are supported.', 'danger')
            return redirect(url_for('teacher_notes'))

        file_bytes = uploaded_file.read()
        try:
            if extension == 'pdf':
                reader = PdfReader(io.BytesIO(file_bytes))
                if len(reader.pages) > 100:
                    flash('PDF notes may contain at most 100 pages.', 'danger')
                    return redirect(url_for('teacher_notes'))
                text = '\n\n'.join(page.extract_text() or '' for page in reader.pages)
            else:
                text = file_bytes.decode('utf-8-sig')
        except (PdfReadError, ValueError, OSError, UnicodeDecodeError):
            flash('The file could not be read. Please check that it is a valid PDF or UTF-8 text file.', 'danger')
            return redirect(url_for('teacher_notes'))

        text = text.strip()
        if not text:
            flash('No readable text was found in that file.', 'danger')
            return redirect(url_for('teacher_notes'))
        if len(text) > 1_000_000:
            flash('Extracted notes must be no longer than 1,000,000 characters.', 'danger')
            return redirect(url_for('teacher_notes'))

        note = TeacherNote(
            title=filename,
            content=text,
            uploaded_by=g.user.id,
            subject=subject,
            target_branch=target_branch,
            target_semester=target_semester,
        )
        db.session.add(note)
        db.session.commit()
        flash('Notes uploaded. The chatbot can now use them to answer students.', 'success')
        return redirect(url_for('teacher_notes'))

    subjects = assigned_subjects(g.user.id)
    notes = TeacherNote.query.filter(
        TeacherNote.subject.in_(subjects),
    ).order_by(TeacherNote.created_at.desc()).all()
    return render_template('teacher_notes.html', notes=notes, assigned_subjects=subjects)


@app.route('/teacher/notes/<int:note_id>/delete', methods=['POST'])
@teacher_required
def delete_teacher_note(note_id):
    note = TeacherNote.query.filter(
        TeacherNote.id == note_id,
        TeacherNote.uploaded_by == g.user.id,
        TeacherNote.subject.in_(assigned_subjects(g.user.id)),
    ).first_or_404()
    db.session.delete(note)
    db.session.commit()
    flash('The notes file was removed from the chatbot.', 'success')
    return redirect(url_for('teacher_notes'))


@app.route('/teacher/announcements', methods=['GET', 'POST'])
@teacher_required
def teacher_announcements():
    subjects = assigned_subjects(g.user.id)
    if request.method == 'POST':
        subject = request.form.get('subject', '').strip()
        title = request.form.get('title', '').strip()
        body = request.form.get('body', '').strip()
        target_branch, target_semester, scope_error = requested_resource_scope()
        if subject not in subjects:
            flash('Choose a subject assigned to your teacher account.', 'danger')
        elif scope_error:
            flash(scope_error, 'danger')
        elif not title or len(title) > 160:
            flash('Enter a title no longer than 160 characters.', 'danger')
        elif not body or len(body) > 5000:
            flash('Enter a message no longer than 5,000 characters.', 'danger')
        else:
            announcement = TeacherAnnouncement(
                title=title,
                body=body,
                subject=subject,
                target_branch=target_branch,
                target_semester=target_semester,
                created_by=g.user.id,
            )
            db.session.add(announcement)
            db.session.commit()
            try:
                notified_count = send_announcement_notifications(announcement)
            except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
                app.logger.exception('Unable to email students about a teacher announcement')
                flash(
                    'Your announcement is published, but email notifications could not be sent. '
                    'Check the SMTP settings.',
                    'warning',
                )
            else:
                flash(
                    f'Your announcement is published. {notified_count} student'
                    f'{"s" if notified_count != 1 else ""} notified by email.',
                    'success',
                )
            return redirect(url_for('teacher_announcements'))

    items = TeacherAnnouncement.query.filter(
        TeacherAnnouncement.subject.in_(subjects),
    ).order_by(TeacherAnnouncement.created_at.desc()).all()
    return render_template(
        'teacher_announcements.html',
        assigned_subjects=subjects,
        announcements=items,
    )


@app.route('/teacher/announcements/<int:announcement_id>/delete', methods=['POST'])
@teacher_required
def delete_teacher_announcement(announcement_id):
    item = TeacherAnnouncement.query.filter(
        TeacherAnnouncement.id == announcement_id,
        TeacherAnnouncement.created_by == g.user.id,
        TeacherAnnouncement.subject.in_(assigned_subjects(g.user.id)),
    ).first_or_404()
    db.session.delete(item)
    db.session.commit()
    flash('The announcement was removed.', 'success')
    return redirect(url_for('teacher_announcements'))


@app.route('/chat', methods=['POST'])
@login_required
def chat():
    if not is_student(g.user):
        return jsonify({'answer': 'The student chat widget is available to student accounts.'}), 403

    question = request.get_json(silent=True)
    question_text = question.get('message', '').strip() if isinstance(question, dict) else ''
    if not question_text:
        return jsonify({'error': 'Type a question first.'}), 400
    if len(question_text) > 1000:
        return jsonify({'error': 'Questions must be 1,000 characters or fewer.'}), 400

    normalized_question = re.sub(r'\s+', ' ', question_text.casefold()).strip()
    casual_text = re.sub(r'[^a-z0-9\s]', ' ', normalized_question)
    casual_text = re.sub(r'\s+', ' ', casual_text).strip()
    if re.fullmatch(
        r'(?:ok|okay|sure|alright|all right|yep|yeah|yup|yes|nope|nah|no|cool|nice|great|'
        r'perfect|got it|i see|makes sense|sounds good|of course|no worries|no problem)'
        r'(?: (?:sure|okay|ok|yeah|yep|yup|then|please|thanks|thank you|that s fine|'
        r'i understand|i got it))?',
        casual_text,
    ):
        return jsonify({'answer': 'Sounds good! What would you like to chat about or learn today?'})

    conversational_replies = (
        (
            r'\b(i don t understand|i do not understand|i m confused|i am confused|'
            r'that is confusing|this is confusing|what do you mean|i don t get it|i do not get it)\b',
            'No worries—let’s take it one step at a time. Tell me which part is confusing, or ask me to find a matching passage in your class notes.',
        ),
        (
            r'\b(can you repeat that|could you repeat that|say that again|repeat that|'
            r'can you explain again|please explain again)\b',
            'Of course! Send me the topic or question again, and I’ll look for a relevant passage in your class notes.',
        ),
        (
            r'\b(tell me more|go on|continue|and then|what happened next)\b',
            'Sure! Tell me which part you’d like to hear more about, or share a topic and I’ll search your class notes.',
        ),
        (
            r'\b(thank you so much|thanks a lot|many thanks|thanks|thank you|thank u|cheers|ta)\b',
            'You’re welcome! Let me know if you’d like help with anything else.',
        ),
        (
            r'\b(bye|goodbye|see you|see ya|catch you later|talk to you later|good night)\b',
            'See you later! I’ll be here whenever you want to chat or check your class notes.',
        ),
        (
            r'\b(hi|hello|hey|hiya|howdy|namaste|namaskar|hola|greetings)\b|'
            r'\b(good morning|good afternoon|good evening|good day)\b|'
            r"\bwhat'?s up\b|\bhow'?s it going\b",
            'Hi! What would you like to chat about? You can ask me about your class notes too.',
        ),
        (
            r'\bhow are you\b|\bhow have you been\b|\bare you (okay|ok|well)\b',
            "I’m doing well, thanks for asking! I’m ready to chat or help you look through your class notes. How are you?",
        ),
        (
            r"\b(i'?m|i am|i feel|feeling)\s+(good|great|fine|okay|ok|happy|excited|well)\b",
            'That’s lovely to hear! What’s been going well?',
        ),
        (
            r"\b(i'?m|i am|i feel|feeling)\s+(sad|down|upset|worried|stressed|tired|bored|not good|not okay|not ok)\b",
            'I’m sorry you’re having a tough moment. Want to tell me a little more, or would a light study question or joke help take your mind off it?',
        ),
        (
            r"\b(who are you|what are you|what is your name|what'?s your name)\b",
            'I’m your DoubtTrend study helper. I can chat about everyday things and search the notes your teacher has shared with me.',
        ),
        (
            r'\b(what can you do|how can you help|what do you do|help me)\b',
            'I can have a friendly chat, and I can look for relevant passages in your teachers’ notes when you have a study question. Try asking, “Can you explain photosynthesis?”',
        ),
        (
            r'\b(tell me a joke|make me laugh|joke please)\b',
            'Why did the student eat their homework? The teacher said it was a piece of cake! Want another one, or shall we look at your class notes?',
        ),
        (
            r'\b(weather|forecast|temperature today|rain today|sunny today)\b',
            'I can’t check live weather, but I can still chat with you or help search your class notes.',
        ),
    )
    for pattern, answer in conversational_replies:
        if re.search(pattern, normalized_question):
            return jsonify({'answer': answer})

    stop_words = {
        'about', 'after', 'again', 'also', 'and', 'are', 'because', 'been', 'being',
        'between', 'can', 'could', 'does', 'explain', 'for', 'from', 'have', 'help',
        'how', 'into', 'its', 'just', 'more', 'not', 'please', 'show', 'some', 'that',
        'the', 'their', 'them', 'then', 'there', 'these', 'they', 'this', 'those',
        'through', 'what', 'when', 'where', 'which', 'while', 'with', 'would', 'you',
        'your',
    }
    question_words = {
        word for word in re.findall(r'[a-z0-9]+', normalized_question)
        if len(word) > 1 and word not in stop_words
    }
    if not question_words:
        return jsonify({
            'answer': 'I’m not quite sure what you mean yet. You can chat with me, ask me something about your studies, or try rephrasing your message.'
        })

    ranked_passages = []
    notes = student_scope_filter(
        TeacherNote.query,
        TeacherNote,
        g.user,
    ).order_by(TeacherNote.created_at.desc()).all()
    for note in notes:
        paragraphs = [
            paragraph.strip()
            for paragraph in re.split(r'\n\s*\n', note.content)
            if paragraph.strip()
        ]
        for paragraph in paragraphs:
            passage_words = set(re.findall(r'[a-z0-9]+', paragraph.casefold()))
            matches = question_words.intersection(passage_words)
            if len(matches) < min(2, len(question_words)):
                continue
            score = len(matches) / len(question_words)
            ranked_passages.append((score, note.title, paragraph))

    ranked_passages.sort(key=lambda item: item[0], reverse=True)
    if not ranked_passages:
        return jsonify({
            'answer': "I couldn't find a matching passage in your teachers’ notes. Could you try different keywords? I’m also happy to chat about everyday things."
        })

    results = []
    seen_passages = set()
    for _, title, paragraph in ranked_passages:
        if paragraph in seen_passages:
            continue
        seen_passages.add(paragraph)
        excerpt = paragraph if len(paragraph) <= 700 else paragraph[:697].rsplit(' ', 1)[0] + '...'
        results.append({'title': title, 'text': excerpt})
        if len(results) == 3:
            break

    available_quizzes = student_scope_filter(
        Quiz.query.filter_by(is_published=True),
        Quiz,
        g.user,
    ).all()
    matching_quizzes = []
    for quiz in available_quizzes:
        topic_terms = set(re.findall(r'[a-z0-9]+', quiz.topic.casefold()))
        overlap = len(question_words.intersection(topic_terms))
        if overlap:
            matching_quizzes.append((overlap, quiz))
    matching_quizzes.sort(key=lambda item: item[0], reverse=True)

    practice = None
    practice_question_id = None
    feedback_subject, feedback_topic = classifier.classify_text(question_text)
    if matching_quizzes:
        practice_quiz = matching_quizzes[0][1]
        if practice_quiz.questions:
            question = practice_quiz.questions[0]
            practice_question_id = question.id
            feedback_subject = practice_quiz.subject
            feedback_topic = practice_quiz.topic
            practice = {
                'text': question.text,
                'options': {
                    'A': question.option_a,
                    'B': question.option_b,
                    'C': question.option_c,
                    'D': question.option_d,
                },
            }

    feedback = LearningFeedback(
        student_id=g.user.id,
        topic=feedback_topic,
        subject=feedback_subject,
        question_id=practice_question_id,
    )
    db.session.add(feedback)
    db.session.commit()

    return jsonify({
        'answer': 'Here are the most relevant passages I found in your teachers’ notes:',
        'sources': results,
        'feedback_id': feedback.id,
        'practice': practice,
    })


@app.route('/chat/feedback', methods=['POST'])
@login_required
def chat_feedback():
    if not is_student(g.user):
        return jsonify({'error': 'Student feedback is available to student accounts.'}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get('helped'), bool):
        return jsonify({'error': 'Choose whether the explanation helped.'}), 400
    try:
        feedback_id = int(payload.get('feedback_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'The feedback request is invalid.'}), 400

    feedback = LearningFeedback.query.filter_by(
        id=feedback_id,
        student_id=g.user.id,
    ).first_or_404()
    feedback.helped = payload['helped']
    db.session.commit()
    return jsonify({'message': 'Thanks for your feedback.'})


@app.route('/chat/teach-back', methods=['POST'])
@login_required
def chat_teach_back():
    if not is_student(g.user):
        return jsonify({'error': 'Practice is available to student accounts.'}), 403
    payload = request.get_json(silent=True)
    answer = payload.get('answer', '').strip().upper() if isinstance(payload, dict) else ''
    if answer not in {'A', 'B', 'C', 'D'}:
        return jsonify({'error': 'Choose one of the practice options.'}), 400
    try:
        feedback_id = int(payload.get('feedback_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'The practice response is invalid.'}), 400

    feedback = LearningFeedback.query.filter_by(
        id=feedback_id,
        student_id=g.user.id,
    ).first_or_404()
    if feedback.question_id is None:
        abort(404)
    question = db.session.get(QuizQuestion, feedback.question_id)
    if question is None:
        abort(404)
    student_scope_filter(
        Quiz.query.filter_by(id=question.quiz_id, is_published=True),
        Quiz,
        g.user,
    ).first_or_404()
    feedback.practice_correct = answer == question.correct_option
    db.session.commit()
    return jsonify({
        'correct': feedback.practice_correct,
        'message': (
            'That’s right! Nice work.'
            if feedback.practice_correct
            else 'Not quite. Review the note passage and give it another try later.'
        ),
    })


if __name__ == '__main__':
    app.run(
        debug=os.environ.get('FLASK_DEBUG', '').strip().lower() == 'true',
        port=int(os.environ.get('PORT', '5000')),
    )