import io

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from werkzeug.utils import secure_filename

from models import (
    AnnouncementRead,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    TeacherAnnouncement,
    TeacherNote,
    User,
    db,
)
from services import (
    assigned_subjects,
    build_teacher_dashboard_context,
    requested_resource_scope,
    teacher_required,
)
from services.pdf_service import extract_pdf_text

teacher_bp = Blueprint('teacher', __name__)


@teacher_bp.route('/dashboard')
@teacher_required
def dashboard():
    context = build_teacher_dashboard_context(g.user.id)
    return render_template('dashboard.html', **context)


@teacher_bp.route('/teacher/quizzes', methods=['GET', 'POST'])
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
                return redirect(url_for('teacher.teacher_quizzes'))

    subjects = assigned_subjects(g.user.id)
    teacher_quizzes_list = Quiz.query.filter(
        Quiz.subject.in_(subjects),
    ).order_by(Quiz.created_at.desc()).all()
    return render_template(
        'teacher_quizzes.html',
        quizzes=teacher_quizzes_list,
        assigned_subjects=subjects,
    )


@teacher_bp.route('/teacher/quizzes/<int:quiz_id>/delete', methods=['POST'])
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
    return redirect(url_for('teacher.teacher_quizzes'))


@teacher_bp.route('/teacher/quizzes/<int:quiz_id>/results')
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


@teacher_bp.route('/teacher/notes', methods=['GET', 'POST'])
@teacher_required
def teacher_notes():
    if request.method == 'POST':
        subject = request.form.get('subject', '').strip()
        if subject not in assigned_subjects(g.user.id):
            flash('Choose a subject assigned to your teacher account.', 'danger')
            return redirect(url_for('teacher.teacher_notes'))
        target_branch, target_semester, scope_error = requested_resource_scope()
        if scope_error:
            flash(scope_error, 'danger')
            return redirect(url_for('teacher.teacher_notes'))
        uploaded_file = request.files.get('note_file')
        if uploaded_file is None or not uploaded_file.filename:
            flash('Choose a PDF or TXT notes file to upload.', 'danger')
            return redirect(url_for('teacher.teacher_notes'))

        filename = secure_filename(uploaded_file.filename)
        extension = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        if extension not in {'pdf', 'txt'}:
            flash('Only PDF and TXT files are supported.', 'danger')
            return redirect(url_for('teacher.teacher_notes'))

        file_bytes = uploaded_file.read()
        try:
            if extension == 'pdf':
                reader = PdfReader(io.BytesIO(file_bytes))
                if len(reader.pages) > 100:
                    flash('PDF notes may contain at most 100 pages.', 'danger')
                    return redirect(url_for('teacher.teacher_notes'))
                text = extract_pdf_text(file_bytes)
            else:
                text = file_bytes.decode('utf-8-sig')
        except (PdfReadError, ValueError, OSError, UnicodeDecodeError):
            flash('The file could not be read. Please check that it is a valid PDF or UTF-8 text file.', 'danger')
            return redirect(url_for('teacher.teacher_notes'))

        text = text.strip()
        if not text:
            flash('No readable text was found in that file.', 'danger')
            return redirect(url_for('teacher.teacher_notes'))
        if len(text) > 1_000_000:
            flash('Extracted notes must be no longer than 1,000,000 characters.', 'danger')
            return redirect(url_for('teacher.teacher_notes'))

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
        return redirect(url_for('teacher.teacher_notes'))

    subjects = assigned_subjects(g.user.id)
    notes = TeacherNote.query.filter(
        TeacherNote.subject.in_(subjects),
    ).order_by(TeacherNote.created_at.desc()).all()
    return render_template('teacher_notes.html', notes=notes, assigned_subjects=subjects)


@teacher_bp.route('/teacher/notes/<int:note_id>/delete', methods=['POST'])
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
    return redirect(url_for('teacher.teacher_notes'))


@teacher_bp.route('/teacher/announcements', methods=['GET', 'POST'])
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
            flash('Your announcement is published in the app.', 'success')
            return redirect(url_for('teacher.teacher_announcements'))

    items = TeacherAnnouncement.query.filter(
        TeacherAnnouncement.subject.in_(subjects),
    ).order_by(TeacherAnnouncement.created_at.desc()).all()
    return render_template(
        'teacher_announcements.html',
        assigned_subjects=subjects,
        announcements=items,
    )


@teacher_bp.route('/teacher/announcements/<int:announcement_id>/delete', methods=['POST'])
@teacher_required
def delete_teacher_announcement(announcement_id):
    item = TeacherAnnouncement.query.filter(
        TeacherAnnouncement.id == announcement_id,
        TeacherAnnouncement.created_by == g.user.id,
        TeacherAnnouncement.subject.in_(assigned_subjects(g.user.id)),
    ).first_or_404()
    AnnouncementRead.query.filter_by(announcement_id=item.id).delete()
    db.session.delete(item)
    db.session.commit()
    flash('The announcement was removed.', 'success')
    return redirect(url_for('teacher.teacher_announcements'))
import io
