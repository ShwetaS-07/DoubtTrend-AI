import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from ml import classifier
from models import AnnouncementRead, Doubt, Quiz, QuizAttempt, User, db
from services import (
    is_student,
    login_required,
    student_announcements_query,
    student_profile_complete,
    student_scope_filter,
)

student_bp = Blueprint('student', __name__)


@student_bp.route('/')
@login_required
def index():
    if g.user.is_admin:
        return redirect(url_for('admin.admin_dashboard'))
    if g.user.is_teacher:
        return redirect(url_for('teacher.dashboard'))
    return render_template('index.html')


@student_bp.route('/submit-doubt', methods=['POST'])
@login_required
def submit_doubt():
    if g.user.is_admin:
        abort(403)
    if g.user.is_teacher:
        abort(403)
    raw_text = request.form.get('doubt_text', '').strip()
    if not raw_text:
        return redirect(url_for('student.index'))
    if len(raw_text) > 1000:
        abort(400, description='The doubt must be no longer than 1,000 characters.')

    subject, topic = classifier.classify_text(raw_text)
    new_doubt = Doubt(
        raw_text=raw_text,
        predicted_subject=subject,
        predicted_topic=topic,
        student_id=g.user.id if is_student(g.user) else None,
    )
    db.session.add(new_doubt)
    db.session.commit()

    return render_template('index.html', success=True, predicted_sub=subject, predicted_top=topic)


@student_bp.route('/student/profile', methods=['GET', 'POST'])
@login_required
def student_profile():
    if not is_student(g.user):
        return redirect(url_for('student.index'))

    if request.method == 'POST':
        if request.form.get('action') != 'save_profile':
            abort(400, description='Unknown student profile action.')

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
                flash('Your student details are waiting for admin approval.', 'success')
                return redirect(url_for('student.student_access_status'))

    return render_template('student_profile.html', profile=g.user)


@student_bp.route('/student/access-status')
@login_required
def student_access_status():
    if not is_student(g.user):
        return redirect(url_for('student.index'))
    if not student_profile_complete(g.user):
        return redirect(url_for('student.student_profile'))
    if g.user.approval_status == 'approved':
        return redirect(url_for('student.index'))
    return render_template(
        'student_access_status.html',
        approval_status=g.user.approval_status,
    )


@student_bp.route('/announcements')
@login_required
def announcements():
    if not is_student(g.user):
        abort(403)
    items = student_announcements_query(g.user).all()
    if items:
        db.session.execute(
            sqlite_insert(AnnouncementRead).values([
                {
                    'student_id': g.user.id,
                    'announcement_id': item.id,
                }
                for item in items
            ]).on_conflict_do_nothing(
                index_elements=[
                    AnnouncementRead.student_id,
                    AnnouncementRead.announcement_id,
                ],
            )
        )
        db.session.commit()
    return render_template('announcements.html', announcements=items)


@student_bp.route('/quizzes')
@login_required
def quizzes():
    if not is_student(g.user):
        return redirect(url_for('admin.admin_dashboard' if g.user.is_admin else 'teacher.teacher_quizzes'))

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


@student_bp.route('/quizzes/<int:quiz_id>', methods=['GET', 'POST'])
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
        return redirect(url_for('student.quiz_result', quiz_id=quiz.id, attempt_id=attempt.id))

    return render_template('take_quiz.html', quiz=quiz)


@student_bp.route('/quizzes/<int:quiz_id>/results/<int:attempt_id>')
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
