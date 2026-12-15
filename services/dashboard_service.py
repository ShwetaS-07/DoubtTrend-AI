from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func

from models import Doubt, LearningFeedback, db
from services.access_service import assigned_subjects


def build_teacher_dashboard_context(teacher_id):
    """Compute doubt analytics, trend alerts, and learning-support metrics for a teacher."""
    subjects = assigned_subjects(teacher_id)
    subject_filter = Doubt.predicted_subject.in_(subjects)
    total_submissions = Doubt.query.filter(subject_filter).count()
    student_doubts = Doubt.query.filter(
        subject_filter,
        Doubt.student_id.is_not(None),
    )
    total_students = db.session.query(db.func.count(db.func.distinct(Doubt.student_id))).filter(
        subject_filter,
        Doubt.student_id.is_not(None),
    ).scalar() or 0

    subject_rows = db.session.query(
        Doubt.predicted_subject,
        db.func.count(db.func.distinct(Doubt.student_id)),
    ).filter(
        subject_filter,
        Doubt.student_id.is_not(None),
    ).group_by(Doubt.predicted_subject).all()
    subject_data = {subject: count for subject, count in subject_rows}

    topic_rows = db.session.query(
        Doubt.predicted_topic,
        db.func.count(db.func.distinct(Doubt.student_id)),
        db.func.count(Doubt.id),
    ).filter(subject_filter).group_by(Doubt.predicted_topic).all()
    topic_data = {
        topic: student_count
        for topic, student_count, _ in topic_rows
        if student_count
    }
    topic_submissions = {
        topic: submission_count
        for topic, _, submission_count in topic_rows
    }
    topic_summary = [
        {
            'topic': topic,
            'student_count': student_count,
            'submission_count': submission_count,
        }
        for topic, student_count, submission_count in topic_rows
        if student_count
    ]
    topic_summary.sort(key=lambda item: item['student_count'], reverse=True)

    alerts = [
        f'High Friction Area: {topic} ({student_count} students reported difficulty)'
        for topic, student_count in topic_data.items()
        if student_count >= 3
    ]

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent_start = now - timedelta(days=7)
    previous_start = now - timedelta(days=14)
    recent_topic_rows = db.session.query(
        Doubt.predicted_topic,
        func.count(func.distinct(Doubt.student_id)),
    ).filter(
        subject_filter,
        Doubt.student_id.is_not(None),
        Doubt.created_at >= recent_start,
        Doubt.created_at <= now,
    ).group_by(Doubt.predicted_topic).all()
    previous_topic_rows = db.session.query(
        Doubt.predicted_topic,
        func.count(func.distinct(Doubt.student_id)),
    ).filter(
        subject_filter,
        Doubt.student_id.is_not(None),
        Doubt.created_at >= previous_start,
        Doubt.created_at < recent_start,
    ).group_by(Doubt.predicted_topic).all()

    recent_counts = dict(recent_topic_rows)
    previous_counts = dict(previous_topic_rows)
    trend_alerts = []
    for topic, current_count in recent_counts.items():
        previous_count = previous_counts.get(topic, 0)
        rising = (
            current_count >= 3
            and current_count - previous_count >= 2
            and (
                previous_count == 0
                or current_count >= previous_count * 1.5
            )
        )
        if rising:
            trend_alerts.append({
                'topic': topic,
                'recent_count': current_count,
                'previous_count': previous_count,
                'change': current_count - previous_count,
            })
    trend_alerts.sort(key=lambda item: item['change'], reverse=True)

    feedback_rows = db.session.query(
        LearningFeedback.topic,
        func.count(LearningFeedback.id),
        func.sum(case((LearningFeedback.helped.is_(True), 1), else_=0)),
        func.sum(case((LearningFeedback.helped.is_(False), 1), else_=0)),
        func.sum(case((LearningFeedback.practice_correct.is_(False), 1), else_=0)),
    ).filter(
        LearningFeedback.subject.in_(subjects),
        LearningFeedback.created_at >= now - timedelta(days=30),
        LearningFeedback.helped.is_not(None),
    ).group_by(LearningFeedback.topic).all()

    learning_support = [
        {
            'topic': topic,
            'responses': response_count,
            'helped': helped_count or 0,
            'not_helped': not_helped_count or 0,
            'incorrect_practice': incorrect_count or 0,
        }
        for topic, response_count, helped_count, not_helped_count, incorrect_count
        in feedback_rows
    ]
    learning_support.sort(
        key=lambda item: (item['not_helped'], item['incorrect_practice']),
        reverse=True,
    )
    for item in learning_support:
        if item['responses'] >= 3 and item['not_helped'] / item['responses'] >= 0.5:
            trend_alerts.append({
                'topic': item['topic'],
                'message': (
                    f"{item['not_helped']} of {item['responses']} students said help "
                    'was still needed in the last 30 days.'
                ),
                'change': item['not_helped'],
            })

    recent_doubts = Doubt.query.filter(
        subject_filter,
        Doubt.student_id.is_not(None),
    ).order_by(Doubt.created_at.desc()).limit(30).all()

    return {
        'assigned_subjects': subjects,
        'recent_doubts': recent_doubts,
        'total_count': total_submissions,
        'total_students': total_students,
        'unattributed_count': total_submissions - student_doubts.count(),
        'subject_data': subject_data,
        'topic_data': topic_data,
        'topic_submissions': topic_submissions,
        'topic_summary': topic_summary,
        'alerts': alerts,
        'trend_alerts': trend_alerts,
        'learning_support': learning_support,
    }
