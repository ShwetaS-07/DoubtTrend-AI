import re

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from models import (
    AdminActivity,
    AnnouncementRead,
    Doubt,
    LearningFeedback,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    Subject,
    TeacherAnnouncement,
    TeacherNote,
    TeacherSubject,
    User,
    db,
    utcnow_naive,
)
from services import admin_required, create_admin_activity

admin_bp = Blueprint('admin', __name__)


def _delete_user_account(user):
    user_id = user.id

    LearningFeedback.query.filter_by(student_id=user_id).delete()
    AnnouncementRead.query.filter_by(student_id=user_id).delete()
    QuizAttempt.query.filter_by(student_id=user_id).delete()
    Doubt.query.filter_by(student_id=user_id).update(
        {'student_id': None},
        synchronize_session=False,
    )

    if user.is_teacher:
        quiz_ids = [
            quiz_id
            for (quiz_id,) in db.session.query(Quiz.id).filter_by(created_by=user_id)
        ]
        if quiz_ids:
            question_ids = [
                question_id
                for (question_id,) in db.session.query(QuizQuestion.id).filter(
                    QuizQuestion.quiz_id.in_(quiz_ids)
                )
            ]
            if question_ids:
                LearningFeedback.query.filter(
                    LearningFeedback.question_id.in_(question_ids)
                ).update({'question_id': None}, synchronize_session=False)
            QuizAttempt.query.filter(QuizAttempt.quiz_id.in_(quiz_ids)).delete(
                synchronize_session=False
            )
            QuizQuestion.query.filter(QuizQuestion.quiz_id.in_(quiz_ids)).delete(
                synchronize_session=False
            )
            Quiz.query.filter(Quiz.id.in_(quiz_ids)).delete(
                synchronize_session=False
            )

        TeacherNote.query.filter_by(uploaded_by=user_id).delete()
        announcement_ids = [
            announcement_id
            for (announcement_id,) in db.session.query(TeacherAnnouncement.id).filter_by(
                created_by=user_id
            )
        ]
        if announcement_ids:
            AnnouncementRead.query.filter(
                AnnouncementRead.announcement_id.in_(announcement_ids)
            ).delete(synchronize_session=False)
            TeacherAnnouncement.query.filter(
                TeacherAnnouncement.id.in_(announcement_ids)
            ).delete(synchronize_session=False)
        TeacherSubject.query.filter_by(teacher_id=user_id).delete()

    if user.is_admin:
        AdminActivity.query.filter_by(admin_id=user_id).update(
            {'admin_id': None},
            synchronize_session=False,
        )

    db.session.delete(user)


@admin_bp.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    users = User.query.order_by(User.id.desc()).limit(10).all()
    teachers = User.query.filter_by(is_teacher=True, is_admin=False).order_by(User.username).all()
    subject_assignments = TeacherSubject.query.filter(
        TeacherSubject.teacher_id.in_([teacher.id for teacher in teachers])
    ).all() if teachers else []
    teacher_subject_map = {teacher.id: set() for teacher in teachers}
    for assignment in subject_assignments:
        teacher_subject_map[assignment.teacher_id].add(assignment.subject)
    doubt_details = Doubt.query.order_by(Doubt.created_at.desc()).limit(20).all()
    quiz_details = Quiz.query.order_by(Quiz.created_at.desc()).limit(20).all()
    note_details = TeacherNote.query.order_by(TeacherNote.created_at.desc()).limit(20).all()
    subject_catalog = Subject.query.order_by(Subject.name.asc()).all()
    available_subjects = [subject.name for subject in subject_catalog]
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
        doubt_details=doubt_details,
        quiz_details=quiz_details,
        note_details=note_details,
        teachers=teachers,
        teacher_subject_map=teacher_subject_map,
        recent_admin_activity=AdminActivity.query.order_by(
            AdminActivity.created_at.desc()
        ).limit(20).all(),
        available_subjects=available_subjects,
        subject_catalog=subject_catalog,
        subject_count=len(available_subjects),
    )


@admin_bp.route('/admin/student-approvals')
@admin_required
def student_approvals():
    pending_students = User.query.filter_by(
        is_teacher=False,
        is_admin=False,
        approval_status='pending',
    ).filter(
        func.trim(User.full_name) != '',
        func.trim(User.usn) != '',
        func.trim(User.branch) != '',
        User.semester.between(1, 8),
    ).order_by(User.id.asc()).all()
    return render_template('student_approvals.html', students=pending_students)


@admin_bp.route('/admin/student-approvals/<int:student_id>/<action>', methods=['POST'])
@admin_required
def review_student_access(student_id, action):
    if action not in {'approve', 'reject'}:
        abort(404)
    student = User.query.filter_by(
        is_teacher=False,
        is_admin=False,
        id=student_id,
    ).filter(
        func.trim(User.full_name) != '',
        func.trim(User.usn) != '',
        func.trim(User.branch) != '',
        User.semester.between(1, 8),
    ).first_or_404()
    if student.approval_status != 'pending':
        flash('This student request has already been reviewed.', 'warning')
        return redirect(url_for('admin.student_approvals'))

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
    return redirect(url_for('admin.student_approvals'))


@admin_bp.route('/admin/teachers/add', methods=['POST'])
@admin_required
def add_teacher():
    full_name = request.form.get('full_name', '').strip()
    username = request.form.get('username', '').strip().casefold()
    email = request.form.get('email', '').strip().casefold()
    subject_name = request.form.get('subject', '').strip()
    password = request.form.get('password', '')
    confirm_password = request.form.get('confirm_password', '')
    if not full_name or len(full_name) > 120:
        flash('Enter the teacher’s name (up to 120 characters).', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if not username or len(username) > 80:
        flash('Enter a username no longer than 80 characters.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if len(email) > 254 or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) is None:
        flash('Enter a valid teacher email address.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if not subject_name or len(subject_name) > 100:
        flash('Enter a subject name no longer than 100 characters.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if len(password) < 8:
        flash('The teacher password must be at least 8 characters long.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if password != confirm_password:
        flash('The passwords do not match.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if User.query.filter_by(username=username).first() is not None:
        flash('That username is already taken.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if User.query.filter(func.lower(User.email) == email).first() is not None:
        flash('That email address is already associated with an account.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    subject = Subject.query.filter(
        func.lower(Subject.name) == subject_name.casefold()
    ).first()
    subject_created = subject is None
    if subject is None:
        subject = Subject(name=subject_name)
        db.session.add(subject)
        db.session.flush()

    teacher = User(
        username=username,
        password_hash=generate_password_hash(password),
        is_teacher=True,
        is_admin=False,
        is_active=True,
        full_name=full_name,
        email=email,
        approval_status='approved',
    )
    db.session.add(teacher)
    db.session.flush()
    db.session.add(TeacherSubject(
        teacher_id=teacher.id,
        subject=subject.name,
    ))
    db.session.add(create_admin_activity(
        'teacher_added',
        f'Added teacher account {username} ({full_name}).',
    ))
    if subject_created:
        db.session.add(create_admin_activity(
            'subject_added',
            f'Added subject {subject.name} while creating teacher {username}.',
        ))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('That username or email is already in use.', 'danger')
    else:
        flash(f'Teacher account created for {full_name}.', 'success')
    return redirect(url_for('admin.admin_dashboard'))


@admin_bp.route('/admin/teachers/<int:teacher_id>/<action>', methods=['POST'])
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
    return redirect(url_for('admin.admin_dashboard'))


@admin_bp.route('/admin/teachers/<int:teacher_id>/subjects', methods=['POST'])
@admin_required
def update_teacher_subjects(teacher_id):
    teacher = User.query.filter_by(
        id=teacher_id,
        is_teacher=True,
        is_admin=False,
    ).first_or_404()
    selected_subjects = set(request.form.getlist('subjects'))
    available_subjects = {
        subject.name.casefold()
        for subject in Subject.query.all()
    }
    if not {
        subject.casefold()
        for subject in selected_subjects
    }.issubset(available_subjects):
        abort(400, description='One or more selected subjects are not available.')

    subject_names = {
        subject.name.casefold(): subject.name
        for subject in Subject.query.all()
    }
    TeacherSubject.query.filter_by(teacher_id=teacher.id).delete()
    db.session.add_all(
        TeacherSubject(
            teacher_id=teacher.id,
            subject=subject_names[subject.casefold()],
        )
        for subject in selected_subjects
    )
    db.session.add(create_admin_activity(
        'teacher_subjects_updated',
        f'Updated subject assignments for {teacher.username}.',
    ))
    db.session.commit()
    flash(f'Subject assignments updated for {teacher.username}.', 'success')
    return redirect(url_for('admin.admin_dashboard'))


@admin_bp.route('/admin/teachers/<int:teacher_id>/delete', methods=['POST'])
@admin_required
def delete_teacher(teacher_id):
    teacher = User.query.filter_by(
        id=teacher_id,
        is_teacher=True,
        is_admin=False,
    ).first_or_404()
    display_name = teacher.full_name or teacher.username
    _delete_user_account(teacher)
    db.session.add(create_admin_activity(
        'teacher_deleted',
        f'Deleted teacher account {teacher.username} ({display_name}).',
    ))
    db.session.commit()
    flash(f'Teacher account "{display_name}" was deleted.', 'success')
    return redirect(url_for('admin.admin_dashboard'))


@admin_bp.route('/admin/subjects/add', methods=['POST'])
@admin_required
def add_subject():
    subject = request.form.get('subject', '').strip()
    if not subject or len(subject) > 100:
        flash('Enter a subject name no longer than 100 characters.', 'danger')
        return redirect(url_for('admin.admin_dashboard'))
    if Subject.query.filter(func.lower(Subject.name) == subject.casefold()).first():
        flash('That subject already exists.', 'warning')
        return redirect(url_for('admin.admin_dashboard'))

    db.session.add(Subject(name=subject))
    db.session.add(create_admin_activity(
        'subject_added',
        f'Added subject {subject}.',
    ))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('That subject already exists.', 'warning')
        return redirect(url_for('admin.admin_dashboard'))
    flash(f'Subject "{subject}" added.', 'success')
    return redirect(url_for('admin.admin_dashboard'))


@admin_bp.route('/admin/subjects/<int:subject_id>/delete', methods=['POST'])
@admin_required
def delete_subject(subject_id):
    subject = Subject.query.get_or_404(subject_id)
    subject_name = subject.name
    TeacherSubject.query.filter(
        func.lower(TeacherSubject.subject) == subject_name.casefold()
    ).delete(synchronize_session=False)
    db.session.delete(subject)
    db.session.add(create_admin_activity(
        'subject_deleted',
        f'Deleted subject {subject_name}.',
    ))
    db.session.commit()
    flash(f'Subject "{subject_name}" was deleted.', 'success')
    return redirect(url_for('admin.admin_dashboard'))


@admin_bp.route('/admin/accounts/<int:user_id>/delete', methods=['POST'])
@admin_required
def delete_account(user_id):
    account = User.query.get_or_404(user_id)
    if account.id == g.user.id:
        flash('You cannot delete the account currently signed in.', 'warning')
        return redirect(url_for('admin.admin_dashboard'))

    role = 'administrator' if account.is_admin else (
        'teacher' if account.is_teacher else 'student'
    )
    display_name = account.full_name or account.username
    _delete_user_account(account)
    db.session.add(create_admin_activity(
        'account_deleted',
        f'Deleted {role} account {account.username}.',
    ))
    db.session.commit()
    flash(f'{role.capitalize()} account "{display_name}" was deleted.', 'success')
    return redirect(url_for('admin.admin_dashboard'))


