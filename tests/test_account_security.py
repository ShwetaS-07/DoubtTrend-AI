import re
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from werkzeug.security import check_password_hash, generate_password_hash

import app as app_module
from app import app, db
from database import AdminActivity, AuthRateLimit, TeacherAnnouncement, User


class AccountSecurityTestCase(unittest.TestCase):
    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()
        self.engine_registry = db.engines
        self.original_engine = self.engine_registry[None]
        self.test_engine = create_engine(
            'sqlite://',
            connect_args={'check_same_thread': False},
            poolclass=StaticPool,
        )
        self.engine_registry[None] = self.test_engine
        db.create_all()
        app.config['TESTING'] = True
        app.config['SECRET_KEY'] = 'test-secret-key-for-account-security'
        app.config['PUBLIC_BASE_URL'] = 'https://doubttrend.example'
        self.admin = User(
            username='administrator',
            full_name='Admin Person',
            email='admin@example.com',
            email_verified_at=app_module_utcnow(),
            password_hash=generate_password_hash('old-secure-password'),
            is_admin=True,
            is_active=True,
            approval_status='approved',
        )
        db.session.add(self.admin)
        db.session.commit()
        self.client = app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.engine_registry[None] = self.original_engine
        self.test_engine.dispose()
        self.app_context.pop()

    def csrf_token(self, path):
        self.client.get(path)
        with self.client.session_transaction() as session:
            return session['_csrf_token']

    @staticmethod
    def csrf_token_for(client, path):
        client.get(path)
        with client.session_transaction() as session:
            return session['_csrf_token']

    def authenticate_as_admin(self):
        with self.client.session_transaction() as session:
            session['user_id'] = self.admin.id
            session['session_version'] = self.admin.session_version

    def test_password_change_requires_current_password_and_revokes_session(self):
        self.authenticate_as_admin()
        token = self.csrf_token('/account/settings')
        response = self.client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'change_password',
            'current_password': 'wrong-password',
            'new_password': 'new-password-long-enough',
            'confirm_password': 'new-password-long-enough',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(check_password_hash(self.admin.password_hash, 'old-secure-password'))

        response = self.client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'change_password',
            'current_password': 'old-secure-password',
            'new_password': 'new-password-long-enough',
            'confirm_password': 'new-password-long-enough',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, '/login')
        self.assertTrue(check_password_hash(self.admin.password_hash, 'new-password-long-enough'))
        self.assertEqual(self.admin.session_version, 1)

    def test_email_change_requires_code_and_persists_only_after_verification(self):
        self.authenticate_as_admin()
        token = self.csrf_token('/account/settings')
        with patch('app.send_account_email') as send_email:
            response = self.client.post('/account/settings', data={
                'csrf_token': token,
                'action': 'request_email_change',
                'email': 'new-admin@example.com',
                'email_current_password': 'old-secure-password',
            })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.admin.email, 'admin@example.com')
        otp = re.search(r'\b[0-9]{6}\b', send_email.call_args.args[2]).group()

        response = self.client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'confirm_email_change',
            'otp': '000000' if otp != '000000' else '000001',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.admin.email, 'admin@example.com')

        response = self.client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'confirm_email_change',
            'otp': otp,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.admin.email, 'new-admin@example.com')
        self.assertIsNotNone(self.admin.email_verified_at)

    def test_password_reset_uses_one_time_token_and_revokes_sessions(self):
        request_token = self.csrf_token('/forgot-password')
        with patch('app.send_account_email') as send_email:
            response = self.client.post('/forgot-password', data={
                'csrf_token': request_token,
                'identifier': 'admin@example.com',
            })
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'If an account with that verified email exists', response.data)
        reset_url = re.search(r'https://doubttrend\.example/reset-password/([A-Za-z0-9_-]+)', send_email.call_args.args[2])
        self.assertIsNotNone(reset_url)
        reset_token = reset_url.group(1)

        reset_csrf = self.csrf_token(f'/reset-password/{reset_token}')
        response = self.client.post(f'/reset-password/{reset_token}', data={
            'csrf_token': reset_csrf,
            'password': 'replacement-password-long',
            'confirm_password': 'replacement-password-long',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(check_password_hash(self.admin.password_hash, 'replacement-password-long'))
        self.assertIsNone(self.admin.password_reset_token_hash)
        self.assertEqual(self.admin.session_version, 1)
        self.assertEqual(
            self.client.get(f'/reset-password/{reset_token}').location,
            '/forgot-password',
        )

    def test_login_throttles_repeated_failures_by_client_address(self):
        token = self.csrf_token('/login')
        responses = [
            self.client.post('/login', data={
                'csrf_token': token,
                'username': 'administrator',
                'password': 'wrong-password',
            })
            for _ in range(9)
        ]
        self.assertEqual(responses[-1].status_code, 429)
        self.assertEqual(AuthRateLimit.query.count(), 1)

    def test_preferences_save_and_dark_theme_is_rendered(self):
        self.authenticate_as_admin()
        token = self.csrf_token('/account/settings')
        response = self.client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'save_preferences',
            'full_name': 'Updated Admin',
            'theme_preference': 'dark',
            'email_notifications': 'on',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.admin.full_name, 'Updated Admin')
        self.assertEqual(self.admin.theme_preference, 'dark')
        self.assertTrue(self.admin.email_notifications)
        page = self.client.get('/account/settings')
        self.assertIn(b'data-theme="dark"', page.data)

    def test_student_announcement_email_respects_preferences_and_targeting(self):
        first_student = User(
            username='first-student',
            full_name='First Student',
            email='first@example.com',
            email_verified_at=app_module_utcnow(),
            password_hash=generate_password_hash('student-password'),
            branch='CSE',
            semester=5,
            is_active=True,
            approval_status='approved',
            email_notifications=True,
        )
        opted_out_student = User(
            username='second-student',
            full_name='Second Student',
            email='second@example.com',
            email_verified_at=app_module_utcnow(),
            password_hash=generate_password_hash('student-password'),
            branch='CSE',
            semester=5,
            is_active=True,
            approval_status='approved',
            email_notifications=False,
        )
        db.session.add_all([first_student, opted_out_student])
        announcement = TeacherAnnouncement(
            title='Normalization review',
            body='Review the practice material.',
            subject='DBMS',
            target_branch='CSE',
            target_semester=5,
            created_by=self.admin.id,
        )
        db.session.add(announcement)
        db.session.commit()

        class FakeSMTP:
            def __init__(self, *_args, **_kwargs):
                self.messages = []

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def ehlo(self):
                return None

            def starttls(self):
                return None

            def send_message(self, message):
                self.messages.append(message)

        smtp = FakeSMTP()
        with patch.dict('os.environ', {'SMTP_HOST': 'smtp.example', 'SMTP_FROM': 'updates@example.com'}), \
                patch.object(app_module.smtplib, 'SMTP', return_value=smtp):
            notified = app_module.send_announcement_notifications(announcement)

        self.assertEqual(notified, 1)
        self.assertEqual([message['To'] for message in smtp.messages], ['first@example.com'])

    def test_registration_keeps_new_student_signed_in_to_profile_setup(self):
        registration_client = app.test_client()
        token = self.csrf_token_for(registration_client, '/register')
        with patch('app.send_email_verification'):
            response = registration_client.post('/register', data={
                'csrf_token': token,
                'username': 'new-student',
                'email': 'new-student@example.com',
                'password': 'student-password-long',
                'confirm_password': 'student-password-long',
            })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, '/student/profile')
        self.assertEqual(registration_client.get('/student/profile').status_code, 200)

    def test_student_can_open_settings_and_save_preferences(self):
        student = User(
            username='settings-student',
            full_name='Settings Student',
            usn='1RV25CS997',
            branch='CSE',
            semester=5,
            email='settings-student@example.com',
            email_verified_at=app_module_utcnow(),
            password_hash=generate_password_hash('student-password'),
            approval_status='approved',
        )
        db.session.add(student)
        db.session.commit()
        student_client = app.test_client()
        with student_client.session_transaction() as session:
            session['user_id'] = student.id
            session['session_version'] = student.session_version
        token = self.csrf_token_for(student_client, '/account/settings')
        self.assertEqual(student_client.get('/account/settings').status_code, 200)

        response = student_client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'save_preferences',
            'theme_preference': 'dark',
            'email_notifications': 'on',
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(student.theme_preference, 'dark')
        self.assertTrue(student.email_notifications)

    def test_admin_student_decision_is_recorded_in_audit_history(self):
        student = User(
            username='awaiting-student',
            full_name='Awaiting Student',
            usn='1RV25CS999',
            branch='CSE',
            semester=5,
            email='awaiting@example.com',
            email_verified_at=app_module_utcnow(),
            password_hash=generate_password_hash('student-password'),
            approval_status='pending',
        )
        db.session.add(student)
        db.session.commit()
        self.authenticate_as_admin()
        token = self.csrf_token('/admin/student-approvals')

        response = self.client.post(
            f'/admin/student-approvals/{student.id}/approve',
            data={'csrf_token': token},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(student.approval_status, 'approved')
        activity = AdminActivity.query.filter_by(action='student_approve').one()
        self.assertEqual(activity.actor_username, 'administrator')
        self.assertIn('awaiting-student', activity.details)


def app_module_utcnow():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(tzinfo=None)


if __name__ == '__main__':
    unittest.main()
