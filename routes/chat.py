from flask import Blueprint, abort, g, jsonify, request

from models import LearningFeedback, Quiz, QuizQuestion, db
from services import (
    build_chat_response,
    is_student,
    login_required,
    student_scope_filter,
)

chat_bp = Blueprint('chat', __name__)


@chat_bp.route('/chat', methods=['POST'])
@login_required
def chat():
    if not is_student(g.user):
        return jsonify({'answer': 'The student chat widget is available to student accounts.'}), 403

    question = request.get_json(silent=True)
    message = question.get('message', '') if isinstance(question, dict) else ''
    question_text = message.strip() if isinstance(message, str) else ''
    if not question_text:
        return jsonify({'error': 'Type a question first.'}), 400
    if len(question_text) > 1000:
        return jsonify({'error': 'Questions must be 1,000 characters or fewer.'}), 400

    return jsonify(build_chat_response(g.user, question_text))


@chat_bp.route('/chat/feedback', methods=['POST'])
@login_required
def chat_feedback():
    if not is_student(g.user):
        return jsonify({'error': 'Student feedback is available to student accounts.'}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get('helped'), bool):
        return jsonify({'error': 'Choose whether the explanation helped.'}), 400
    try:
        feedback_id = int(payload.get('feedback_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'The feedback request is invalid.'}), 400

    feedback = LearningFeedback.query.filter_by(
        id=feedback_id,
        student_id=g.user.id,
    ).first_or_404()
    feedback.helped = payload['helped']
    db.session.commit()
    return jsonify({'message': 'Thanks for your feedback.'})


@chat_bp.route('/chat/teach-back', methods=['POST'])
@login_required
def chat_teach_back():
    if not is_student(g.user):
        return jsonify({'error': 'Practice is available to student accounts.'}), 403
    payload = request.get_json(silent=True)
    raw_answer = payload.get('answer', '') if isinstance(payload, dict) else ''
    answer = raw_answer.strip().upper() if isinstance(raw_answer, str) else ''
    if answer not in {'A', 'B', 'C', 'D'}:
        return jsonify({'error': 'Choose one of the practice options.'}), 400
    try:
        feedback_id = int(payload.get('feedback_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'The practice response is invalid.'}), 400

    feedback = LearningFeedback.query.filter_by(
        id=feedback_id,
        student_id=g.user.id,
    ).first_or_404()
    if feedback.question_id is None:
        abort(404)
    question = db.session.get(QuizQuestion, feedback.question_id)
    if question is None:
        abort(404)
    student_scope_filter(
        Quiz.query.filter_by(id=question.quiz_id, is_published=True),
        Quiz,
        g.user,
    ).first_or_404()
    feedback.practice_correct = answer == question.correct_option
    db.session.commit()
    return jsonify({
        'correct': feedback.practice_correct,
        'message': (
            'That’s right! Nice work.'
            if feedback.practice_correct
            else 'Not quite. Review the note passage and give it another try later.'
        ),
    })
