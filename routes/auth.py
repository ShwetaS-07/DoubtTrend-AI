import re
from urllib.parse import quote

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from models import User, db
from services import (
    auth_rate_limited,
    is_student,
    login_required,
    record_auth_attempt,
    student_profile_complete,
)

auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if g.user is not None:
        return redirect(url_for('student.index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip().casefold()
        email = request.form.get('email', '').strip().casefold()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not username or not email or not password:
            flash('Username, email, and password are required.', 'danger')
        elif len(email) > 254 or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) is None:
            flash('Enter a valid email address.', 'danger')
        elif len(username) > 80:
            flash('Your username must be no longer than 80 characters.', 'danger')
        elif len(password) < 8:
            flash('Your password must be at least 8 characters long.', 'danger')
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
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash('That username or email address is already in use.', 'danger')
                return render_template('auth.html', is_register=True)
            session.clear()
            session['user_id'] = user.id
            session['session_version'] = user.session_version
            flash('Your account has been created.', 'success')
            flash('Complete your student profile to submit it for admin approval.', 'info')
            response = redirect(url_for('student.student_profile'))
            response.set_cookie(
                'doubttrend_returning',
                quote(username, safe=''),
                max_age=60 * 60 * 24 * 365,
                secure=request.is_secure,
                samesite='Lax',
            )
            return response

    return render_template('auth.html', is_register=True)


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if g.user is not None:
        return redirect(url_for('student.index'))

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
            destination = 'admin.admin_dashboard' if user.is_admin else (
                'student.student_profile'
                if is_student(user) and not student_profile_complete(user)
                else (
                    'student.student_access_status'
                    if is_student(user) and user.approval_status != 'approved'
                    else 'student.index'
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

    return render_template('auth.html', is_register=False)


@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('auth.login'))


@auth_bp.route('/account/settings', methods=['GET', 'POST'])
@login_required
def account_settings():
    if request.method == 'POST':
        action = request.form.get('action', '')
        if action == 'save_preferences':
            full_name = (
                request.form.get('full_name', '').strip()
                if not is_student(g.user)
                else g.user.full_name
            )
            theme = request.form.get('theme_preference', '')
            if not is_student(g.user) and (not full_name or len(full_name) > 120):
                flash('Enter a full name no longer than 120 characters.', 'danger')
            elif theme not in {'light', 'dark'}:
                flash('Choose a valid appearance theme.', 'danger')
            else:
                g.user.full_name = full_name
                g.user.theme_preference = theme
                db.session.commit()
                flash('Account settings saved.', 'success')
                return redirect(url_for('auth.account_settings'))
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
            elif email == g.user.email:
                flash('That is already the email address on your account.', 'info')
            else:
                g.user.email = email
                if is_student(g.user):
                    g.user.approval_status = 'pending'
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    flash('That email address is already linked to another account.', 'danger')
                else:
                    flash('Your email address has been updated.', 'success')
                    if is_student(g.user):
                        flash('Your access is awaiting admin approval.', 'info')
                    return redirect(url_for('auth.account_settings'))
        elif action == 'change_password':
            current_password = request.form.get('current_password', '')
            new_password = request.form.get('new_password', '')
            confirm_password = request.form.get('confirm_password', '')
            if not check_password_hash(g.user.password_hash, current_password):
                flash('Your current password is incorrect.', 'danger')
            elif len(new_password) < 8:
                flash('Choose a new password with at least 8 characters.', 'danger')
            elif new_password != confirm_password:
                flash('The new passwords do not match.', 'danger')
            else:
                g.user.password_hash = generate_password_hash(new_password)
                g.user.session_version += 1
                db.session.commit()
                session.clear()
                flash('Your password has been changed. Sign in again with your new password.', 'success')
                return redirect(url_for('auth.login'))
        else:
            abort(400, description='Unknown account settings action.')

    return render_template('account_settings.html')
