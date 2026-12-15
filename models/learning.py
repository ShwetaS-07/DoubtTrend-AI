from datetime import datetime

from models.base import db, utcnow_naive


class Doubt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    raw_text = db.Column(db.Text, nullable=False)
    predicted_subject = db.Column(db.String(100), nullable=False)
    predicted_topic = db.Column(db.String(100), nullable=False)
    student_id = db.Column(db.Integer, nullable=True, index=True)
    difficulty_score = db.Column(db.Float, default=1.0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class TeacherNote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    content = db.Column(db.Text, nullable=False)
    uploaded_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    subject = db.Column(db.String(100), nullable=True)
    target_branch = db.Column(db.String(100), nullable=True)
    target_semester = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class LearningFeedback(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    topic = db.Column(db.String(100), nullable=False, index=True)
    subject = db.Column(db.String(100), nullable=True, index=True)
    question_id = db.Column(db.Integer, db.ForeignKey('quiz_question.id'), nullable=True)
    helped = db.Column(db.Boolean, nullable=True)
    practice_correct = db.Column(db.Boolean, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow_naive, nullable=False, index=True)


class TeacherAnnouncement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False)
    subject = db.Column(db.String(100), nullable=False, index=True)
    target_branch = db.Column(db.String(100), nullable=True)
    target_semester = db.Column(db.Integer, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)


class AnnouncementRead(db.Model):
    student_id = db.Column(
        db.Integer,
        db.ForeignKey('user.id', ondelete='CASCADE'),
        primary_key=True,
    )
    announcement_id = db.Column(
        db.Integer,
        db.ForeignKey('teacher_announcement.id', ondelete='CASCADE'),
        primary_key=True,
    )
    read_at = db.Column(db.DateTime, nullable=False, default=utcnow_naive)
