import argparse
import os
import secrets
from datetime import datetime, timezone

if os.environ.get('APP_ENV', '').strip().lower() != 'development':
    raise SystemExit('Demo data can only be created when APP_ENV=development.')
if os.environ.get('DEMO_DATA_ALLOWED', '').strip().lower() != 'true':
    raise SystemExit('Set DEMO_DATA_ALLOWED=true to enable demo data creation.')

from werkzeug.security import generate_password_hash

from app import app, db
from database import (
    Doubt,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    TeacherAnnouncement,
    TeacherNote,
    TeacherSubject,
    User,
)


def main():
    parser = argparse.ArgumentParser(description='Add disposable teacher and student demo data.')
    parser.add_argument(
        '--confirm',
        action='store_true',
        help='confirm adding new demo accounts and learning content to the configured database',
    )
    args = parser.parse_args()
    if not args.confirm:
        parser.error('pass --confirm after verifying DATABASE_URL points to a development database')
    if not app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite:'):
        raise SystemExit('Demo data only supports SQLite databases.')

    with app.app_context():
        existing_demo_users = User.query.filter(
            User.username.in_(['demo_teacher', 'demo_student'])
        ).count()
        if existing_demo_users:
            raise SystemExit('Demo accounts already exist; no data was changed.')

        teacher_password = secrets.token_urlsafe(18)
        student_password = secrets.token_urlsafe(18)
        teacher = User(
            username='demo_teacher',
            full_name='Demo Teacher',
            email='demo.teacher@example.invalid',
            email_verified_at=app_module_utcnow(),
            password_hash=generate_password_hash(teacher_password),
            is_teacher=True,
            is_active=True,
            approval_status='approved',
        )
        student = User(
            username='demo_student',
            full_name='Demo Student',
            usn='D3M025CS01',
            branch='CSE',
            semester=5,
            email='demo.student@example.invalid',
            email_verified_at=app_module_utcnow(),
            password_hash=generate_password_hash(student_password),
            is_active=True,
            email_notifications=False,
            approval_status='approved',
        )
        db.session.add_all([teacher, student])
        db.session.flush()
        db.session.add(TeacherSubject(teacher_id=teacher.id, subject='DBMS'))

        quiz = Quiz(
            title='Database Foundations',
            topic='Normalization',
            subject='DBMS',
            description='A short practice quiz about relational normalization.',
            created_by=teacher.id,
            target_branch='CSE',
            target_semester=5,
            questions=[
                QuizQuestion(
                    text='Which normal form removes partial dependencies?',
                    option_a='First normal form',
                    option_b='Second normal form',
                    option_c='Third normal form',
                    option_d='Boyce-Codd normal form',
                    correct_option='B',
                ),
                QuizQuestion(
                    text='A transitive dependency is removed in which normal form?',
                    option_a='First normal form',
                    option_b='Second normal form',
                    option_c='Third normal form',
                    option_d='No normal form',
                    correct_option='C',
                ),
            ],
        )
        db.session.add(quiz)
        db.session.add(TeacherNote(
            title='Normalization quick notes',
            content=(
                'First normal form requires atomic values. Second normal form removes '
                'partial dependencies on a composite key. Third normal form removes '
                'transitive dependencies between non-key attributes.'
            ),
            uploaded_by=teacher.id,
            subject='DBMS',
            target_branch='CSE',
            target_semester=5,
        ))
        db.session.add(TeacherAnnouncement(
            title='Normalization practice is ready',
            body='Review the private notes and try the new Database Foundations quiz.',
            subject='DBMS',
            target_branch='CSE',
            target_semester=5,
            created_by=teacher.id,
        ))
        db.session.add_all([
            Doubt(
                raw_text='How do I identify a transitive dependency?',
                predicted_subject='DBMS',
                predicted_topic='Normalization',
                student_id=student.id,
                difficulty_score=2.0,
            ),
            Doubt(
                raw_text='How can I convert a relation from second to third normal form?',
                predicted_subject='DBMS',
                predicted_topic='Normalization',
                student_id=student.id,
                difficulty_score=2.5,
            ),
        ])
        db.session.flush()
        db.session.add(QuizAttempt(
            quiz_id=quiz.id,
            student_id=student.id,
            score=1,
            total_questions=2,
        ))
        db.session.commit()

        print('Demo teacher: demo_teacher')
        print(f'Demo teacher password (shown once): {teacher_password}')
        print('Demo student: demo_student')
        print(f'Demo student password (shown once): {student_password}')
        print('Created a DBMS assignment, quiz, notes, announcement, doubts, and quiz attempt.')


def app_module_utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


if __name__ == '__main__':
    main()
