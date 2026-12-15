from flask import request
from sqlalchemy import func, or_

from models import TeacherAnnouncement, TeacherSubject


def assigned_subjects(teacher_id):
    """Return the list of subject names assigned to a teacher."""
    return [
        assignment.subject
        for assignment in TeacherSubject.query.filter_by(teacher_id=teacher_id).all()
    ]


def student_scope_filter(query, model, student):
    """Filter a branch/semester-scoped query to items visible to the student."""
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
    """Parse optional target_branch and target_semester form inputs."""
    branch = request.form.get('target_branch', '').strip()
    semester_value = request.form.get('target_semester', '').strip()
    if len(branch) > 100:
        return None, None, 'Branch must be no longer than 100 characters.'
    if semester_value and not branch:
        return None, None, 'Choose a branch before selecting a semester.'
    if semester_value not in {'', *(str(value) for value in range(1, 9))}:
        return None, None, 'Choose a semester from 1 to 8.'
    return branch or None, int(semester_value) if semester_value else None, None


def student_announcements_query(student):
    """Return the latest 30 announcements visible to the given student."""
    return student_scope_filter(
        TeacherAnnouncement.query,
        TeacherAnnouncement,
        student,
    ).order_by(
        TeacherAnnouncement.created_at.desc()
    ).limit(30)
