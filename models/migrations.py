from sqlalchemy import inspect, text

from models.base import db
from models.learning import LearningFeedback, TeacherAnnouncement, TeacherNote
from models.user import Subject, TeacherSubject


def ensure_schema(app):
    """Create missing tables, columns, and indexes for SQLite deployments."""
    with app.app_context():
        db.create_all()
        existing_subject_names = {
            subject
            for (subject,) in db.session.query(TeacherSubject.subject).distinct().all()
        }
        existing_subject_names.update({'DBMS', 'OS'})
        current_subject_names = {
            subject.name.casefold()
            for subject in Subject.query.all()
        }
        db.session.add_all(
            Subject(name=subject)
            for subject in sorted(existing_subject_names)
            if subject.casefold() not in current_subject_names
        )
        db.session.commit()
        with db.engine.begin() as connection:
            doubt_columns = {
                column['name'] for column in inspect(connection).get_columns('doubt')
            }
            if 'student_id' not in doubt_columns:
                connection.execute(text('ALTER TABLE doubt ADD COLUMN student_id INTEGER'))
            connection.execute(text(
                'CREATE INDEX IF NOT EXISTS ix_doubt_student_id ON doubt (student_id)'
            ))

            user_columns = {
                column['name'] for column in inspect(connection).get_columns('user')
            }
            profile_columns = {
                'full_name': 'VARCHAR(120)',
                'usn': 'VARCHAR(50)',
                'branch': 'VARCHAR(100)',
                'semester': 'INTEGER',
                'email': 'VARCHAR(254)',
                'theme_preference': "VARCHAR(10) NOT NULL DEFAULT 'light'",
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
