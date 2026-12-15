import unittest
import os
from unittest.mock import patch

os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('APP_ENV', 'development')

from app import app
from models import User, db
from services.chat_service import (
    build_document_answer,
    _extract_numbered_items,
    rank_note_passages,
)
from services.pdf_service import extract_pdf_text


class ChatAnswerTests(unittest.TestCase):
    def test_pdf_extraction_keeps_page_markers(self):
        fake_pages = [
            type('Page', (), {
                'extract_text': lambda self, **kwargs: 'First page.'
            })(),
            type('Page', (), {
                'extract_text': lambda self, **kwargs: 'Second page.'
            })(),
        ]
        fake_reader = type('Reader', (), {'pages': fake_pages})()

        with patch('services.pdf_service.PdfReader', return_value=fake_reader):
            text = extract_pdf_text(b'pdf bytes')

        self.assertEqual(
            text,
            '[Page 1]\nFirst page.\n\n[Page 2]\nSecond page.',
        )

    def test_ranking_finds_semantically_related_document_text(self):
        notes = [
            {
                'title': 'TCP.pdf',
                'content': (
                    '[Page 1]\n'
                    'TCP congestion control prevents network overload. '
                    'Slow start grows the congestion window exponentially. '
                    'Congestion avoidance grows the window linearly.'
                ),
            },
        ]

        results = rank_note_passages(
            'Explain TCP congestion controls',
            {'tcp', 'congestion', 'controls'},
            notes,
        )

        self.assertEqual(len(results), 1)
        self.assertIn('Slow start', results[0]['text'])

    def test_document_answer_returns_relevant_long_explanation(self):
        sources = [
            {
                'title': 'TCP.pdf',
                'page': 1,
                'text': (
                    'TCP congestion control prevents network overload. '
                    'Slow start grows the congestion window exponentially. '
                    'Congestion avoidance grows the window linearly. '
                    'Fast retransmit detects packet loss from duplicate acknowledgements. '
                    'Fast recovery keeps the connection active after loss.'
                ),
            },
        ]

        answer = build_document_answer(
            'Explain TCP congestion controls',
            sources,
            {'tcp', 'congestion', 'controls'},
        )

        self.assertIn('TCP congestion control prevents', answer)
        self.assertIn('Slow start', answer)
        self.assertIn('Congestion avoidance', answer)
        self.assertIn('Fast retransmit', answer)
        self.assertLessEqual(len(answer.split()), 500)

    def test_document_answer_caps_long_text_at_500_words(self):
        sources = [
            {
                'title': 'TCP.pdf',
                'page': 1,
                'text': ' '.join(['congestion'] * 700),
            },
        ]

        answer = build_document_answer(
            'Explain TCP congestion controls',
            sources,
            {'tcp', 'congestion', 'controls'},
        )

        self.assertEqual(len(answer.split()), 500)

    def test_chat_rejects_non_string_json_values(self):
        with app.app_context():
            student = User(
                username='chat-invalid-type',
                password_hash='x',
                is_teacher=False,
                is_admin=False,
                is_active=True,
                approval_status='approved',
                full_name='Chat Student',
                usn='CHAT1234EF',
                branch='CSE',
                semester=5,
            )
            db.session.add(student)
            db.session.commit()
            client = app.test_client()
            with client.session_transaction() as session:
                session['user_id'] = student.id
                session['session_version'] = student.session_version
                session['_csrf_token'] = 'test-token'

            response = client.post(
                '/chat',
                json={'message': 123},
                headers={'X-CSRF-Token': 'test-token'},
            )
            teach_back_response = client.post(
                '/chat/teach-back',
                json={'answer': 123, 'feedback_id': 1},
                headers={'X-CSRF-Token': 'test-token'},
            )

            self.assertEqual(response.status_code, 400)
            self.assertEqual(teach_back_response.status_code, 400)

    def test_tcp_explanation_combines_congestion_sections(self):
        sources = [
            {
                'title': 'TCP.pdf',
                'page': 42,
                'text': (
                    'TCP Congestion Control. TCP uses policies to handle network congestion.'
                ),
            },
            {
                'title': 'TCP.pdf',
                'page': 42,
                'text': (
                    'Congestion Window. TCP uses cwnd to limit transmitted segments.'
                ),
            },
            {
                'title': 'TCP.pdf',
                'page': 42,
                'text': (
                    'Congestion Detection. TCP detects congestion through timeouts '
                    'and three duplicate ACKs.'
                ),
            },
            {
                'title': 'TCP.pdf',
                'page': 43,
                'text': (
                    'Congestion Policies. TCP uses slow start, congestion avoidance, '
                    'and fast recovery.'
                ),
            },
            {
                'title': 'TCP.pdf',
                'page': 43,
                'text': (
                    'Congestion Avoidance: Additive Increase. TCP increases cwnd '
                    'linearly after reaching the slow-start threshold.'
                ),
            },
            {
                'title': 'TCP.pdf',
                'page': 44,
                'text': (
                    'Fast Recovery. TCP continues transmitting after three duplicate ACKs.'
                ),
            },
        ]

        answer = build_document_answer(
            'Explain TCP congestion controls',
            sources,
            {'tcp', 'congestion', 'controls'},
        )

        self.assertIn('Congestion Window', answer)
        self.assertIn('Congestion Detection', answer)
        self.assertIn('slow start', answer.casefold())
        self.assertIn('Congestion Avoidance', answer)
        self.assertIn('Fast Recovery', answer)

    def test_four_approaches_returns_complete_numbered_answer(self):
        sources = [
            {
                'title': 'AI.pdf',
                'page': 2,
                'text': (
                    'Four approaches to AI: '
                    '1. Acting humanly: The Turing Test approach '
                    '2. Thinking humanly: The cognitive modeling approach '
                    '3. Thinking rationally: The laws of thought approach '
                    '4. Acting rationally: The rational agent approach'
                ),
            },
        ]

        answer = build_document_answer(
            'Four approaches to AI',
            sources,
            {'four', 'approaches', 'ai'},
        )

        self.assertIn('1. Acting humanly', answer)
        self.assertIn('2. Thinking humanly', answer)
        self.assertIn('3. Thinking rationally', answer)
        self.assertIn('4. Acting rationally', answer)

    def test_numbered_item_extraction_keeps_descriptions(self):
        items = _extract_numbered_items(
            '1. Acting humanly: The Turing Test approach '
            '2. Thinking humanly: The cognitive modeling approach'
        )

        self.assertEqual(len(items), 2)
        self.assertIn('Turing Test approach', items[0])

    def test_list_retrieval_keeps_adjacent_numbered_chunks(self):
        notes = [
            {
                'title': 'AI.pdf',
                'content': (
                    '[Page 2]\n'
                    'Four approaches to AI: 1. Acting humanly: The Turing Test approach '
                    '2. Thinking humanly: The cognitive modeling approach 3.\n\n'
                    '3. Thinking rationally: The laws of thought approach '
                    '4. Acting rationally: The rational agent approach'
                ),
            },
        ]

        sources = rank_note_passages(
            'Four approaches to AI',
            {'four', 'approaches', 'ai'},
            notes,
        )
        answer = build_document_answer(
            'Four approaches to AI',
            sources,
            {'four', 'approaches', 'ai'},
        )

        self.assertIn('1. Acting humanly', answer)
        self.assertIn('2. Thinking humanly', answer)
        self.assertIn('3. Thinking rationally', answer)
        self.assertIn('4. Acting rationally', answer)

    def test_list_retrieval_returns_full_matching_page(self):
        notes = [
            {
                'title': 'AI.pdf',
                'content': (
                    '[Page 1]\nUnrelated page.\n\n'
                    '[Page 2]\n'
                    'Four approaches to AI: '
                    '1. Acting humanly: The Turing Test approach '
                    '2. Thinking humanly: The cognitive modeling approach '
                    '3. Thinking rationally: The laws of thought approach '
                    '4. Acting rationally: The rational agent approach'
                ),
            },
        ]

        sources = rank_note_passages(
            'Four approaches to AI',
            {'four', 'approaches', 'ai'},
            notes,
        )

        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['page'], 2)
        self.assertIn('4. Acting rationally', sources[0]['text'])


if __name__ == '__main__':
    unittest.main()
