import secrets

from flask import abort, flash, g, redirect, request, session, url_for

from models import AnnouncementRead, TeacherAnnouncement, User, db
from routes.admin import admin_bp
from routes.auth import auth_bp
from routes.chat import chat_bp
from routes.student import student_bp
from routes.teacher import teacher_bp
from services import (
    is_student,
    student_access_exempt_endpoints,
    student_announcements_query,
    student_profile_complete,
)


def register_hooks(app):
    """Register request lifecycle hooks and template context processors."""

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
            return redirect(url_for('auth.login'))

        if (
            g.user is not None
            and is_student(g.user)
            and not student_profile_complete(g.user)
            and request.endpoint not in student_access_exempt_endpoints()
        ):
            return redirect(url_for('student.student_profile'))
        if (
            g.user is not None
            and is_student(g.user)
            and g.user.approval_status != 'approved'
            and request.endpoint not in student_access_exempt_endpoints()
        ):
            return redirect(url_for('student.student_access_status'))

    @app.context_processor
    def inject_template_values():
        if '_csrf_token' not in session:
            session['_csrf_token'] = secrets.token_hex(32)
        user = g.get('user')
        unread_count = 0
        if (
            user is not None
            and is_student(user)
            and student_profile_complete(user)
            and user.approval_status == 'approved'
        ):
            visible_ids = student_announcements_query(user).with_entities(
                TeacherAnnouncement.id
            ).all()
            announcement_ids = [row[0] for row in visible_ids]
            if announcement_ids:
                read_count = AnnouncementRead.query.filter(
                    AnnouncementRead.student_id == user.id,
                    AnnouncementRead.announcement_id.in_(announcement_ids),
                ).count()
                unread_count = len(announcement_ids) - read_count
        return {
            'csrf_token': session['_csrf_token'],
            'current_user': user,
            'unread_announcement_count': unread_count,
            'student_profile_complete': user is not None and (
                not is_student(user) or student_profile_complete(user)
            ),
            'student_approved': user is not None and (
                not is_student(user) or user.approval_status == 'approved'
            ),
        }


def register_blueprints(app):
    """Register all domain blueprints onto the Flask app."""
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(teacher_bp)
    app.register_blueprint(chat_bp)
    register_hooks(app)
