from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone

db = SQLAlchemy()


def _utcnow_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Doubt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    raw_text = db.Column(db.Text, nullable=False)
    predicted_subject = db.Column(db.String(100), nullable=False)
    predicted_topic = db.Column(db.String(100), nullable=False)
    student_id = db.Column(db.Integer, nullable=True, index=True)
    difficulty_score = db.Column(db.Float, default=1.0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_teacher = db.Column(db.Boolean, nullable=False, default=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    full_name = db.Column(db.String(120), nullable=True)
    usn = db.Column(db.String(50), nullable=True)
    branch = db.Column(db.String(100), nullable=True)
    semester = db.Column(db.Integer, nullable=True)
    email = db.Column(db.String(254), nullable=True)
    email_verified_at = db.Column(db.DateTime, nullable=True)
    email_verification_token_hash = db.Column(db.String(64), nullable=True)
    email_verification_expires_at = db.Column(db.DateTime, nullable=True)
    email_verification_sent_at = db.Column(db.DateTime, nullable=True)
    email_verification_attempts = db.Column(db.Integer, nullable=False, default=0)
    pending_email = db.Column(db.String(254), nullable=True)
    email_change_token_hash = db.Column(db.String(64), nullable=True)
    email_change_expires_at = db.Column(db.DateTime, nullable=True)
    email_change_attempts = db.Column(db.Integer, nullable=False, default=0)
    password_reset_token_hash = db.Column(db.String(64), nullable=True)
    password_reset_expires_at = db.Column(db.DateTime, nullable=True)
    theme_preference = db.Column(db.String(10), nullable=False, default='light')
    email_notifications = db.Column(db.Boolean, nullable=False, default=True)
    session_version = db.Column(db.Integer, nullable=False, default=0)
    approval_status = db.Column(db.String(20), nullable=False, default='pending')


class AuthRateLimit(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    window_started_at = db.Column(db.DateTime, nullable=False)


class AdminActivity(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    actor_username = db.Column(db.String(80), nullable=False)
    action = db.Column(db.String(80), nullable=False)
    details = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=_utcnow_naive, index=True)


class TeacherInvitation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=True, unique=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    sent_at = db.Column(db.DateTime, nullable=False, default=_utcnow_naive)
    accepted_at = db.Column(db.DateTime, nullable=True)
    status = db.Column(db.String(20), nullable=False, default='pending')
    invited_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)


class TeacherSubject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    subject = db.Column(db.String(100), nullable=False)
    __table_args__ = (db.UniqueConstraint('teacher_id', 'subject'),)


class TeacherNote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    content = db.Column(db.Text, nullable=False)
    uploaded_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    subject = db.Column(db.String(100), nullable=True)
    target_branch = db.Column(db.String(100), nullable=True)
    target_semester = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class Quiz(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    topic = db.Column(db.String(100), nullable=False)
    subject = db.Column(db.String(100), nullable=True)
    description = db.Column(db.String(500), nullable=False, default='')
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    target_branch = db.Column(db.String(100), nullable=True)
    target_semester = db.Column(db.Integer, nullable=True)
    is_published = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    questions = db.relationship(
        'QuizQuestion',
        backref='quiz',
        cascade='all, delete-orphan',
        order_by='QuizQuestion.id',
    )
    attempts = db.relationship(
        'QuizAttempt',
        backref='quiz',
        cascade='all, delete-orphan',
        order_by='QuizAttempt.submitted_at.desc()',
    )


class QuizQuestion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    option_a = db.Column(db.String(300), nullable=False)
    option_b = db.Column(db.String(300), nullable=False)
    option_c = db.Column(db.String(300), nullable=False)
    option_d = db.Column(db.String(300), nullable=False)
    correct_option = db.Column(db.String(1), nullable=False)


class QuizAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quiz.id'), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    score = db.Column(db.Integer, nullable=False)
    total_questions = db.Column(db.Integer, nullable=False)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class QuizPerformance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.String(50), nullable=False)
    topic = db.Column(db.String(100), nullable=False)
    score = db.Column(db.Float, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)


class LearningFeedback(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    topic = db.Column(db.String(100), nullable=False, index=True)
    subject = db.Column(db.String(100), nullable=True, index=True)
    question_id = db.Column(db.Integer, db.ForeignKey('quiz_question.id'), nullable=True)
    helped = db.Column(db.Boolean, nullable=True)
    practice_correct = db.Column(db.Boolean, nullable=True)
    created_at = db.Column(db.DateTime, default=_utcnow_naive, nullable=False, index=True)


class TeacherAnnouncement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False)
    subject = db.Column(db.String(100), nullable=False, index=True)
    target_branch = db.Column(db.String(100), nullable=True)
    target_semester = db.Column(db.Integer, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)