import re
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from werkzeug.security import check_password_hash, generate_password_hash

from app import app, db
from database import (
    AdminActivity,
    AnnouncementRead,
    AuthRateLimit,
    TeacherAnnouncement,
    User,
)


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

    def test_email_change_updates_immediately_after_current_password_check(self):
        self.authenticate_as_admin()
        token = self.csrf_token('/account/settings')
        response = self.client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'request_email_change',
            'email': 'new-admin@example.com',
            'email_current_password': 'old-secure-password',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.admin.email, 'new-admin@example.com')

        response = self.client.post('/account/settings', data={
            'csrf_token': token,
            'action': 'request_email_change',
            'email': 'other-admin@example.com',
            'email_current_password': 'wrong-password',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.admin.email, 'new-admin@example.com')

    def test_password_reset_uses_one_time_token_and_revokes_sessions(self):
        request_token = self.csrf_token('/forgot-password')
        with patch('app.send_account_email') as send_email:
            response = self.client.post('/forgot-password', data={
                'csrf_token': request_token,
                'identifier': 'admin@example.com',
            })
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'If an account with that email or username exists', response.data)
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
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.admin.full_name, 'Updated Admin')
        self.assertEqual(self.admin.theme_preference, 'dark')
        page = self.client.get('/account/settings')
        self.assertIn(b'data-theme="dark"', page.data)

    def test_announcement_unread_count_is_per_student_and_cleared_on_open(self):
        first_student = User(
            username='first-student',
            full_name='First Student',
            usn='1RV25CS901',
            password_hash=generate_password_hash('student-password'),
            branch='CSE',
            semester=5,
            is_active=True,
            approval_status='approved',
        )
        second_student = User(
            username='second-student',
            full_name='Second Student',
            usn='1RV25CS902',
            password_hash=generate_password_hash('student-password'),
            branch='CSE',
            semester=5,
            is_active=True,
            approval_status='approved',
        )
        db.session.add_all([first_student, second_student])
        visible_announcement = TeacherAnnouncement(
            title='Normalization review',
            body='Review the practice material.',
            subject='DBMS',
            target_branch='CSE',
            target_semester=5,
            created_by=self.admin.id,
        )
        out_of_scope_announcement = TeacherAnnouncement(
            title='Advanced review',
            body='Review the advanced material.',
            subject='DBMS',
            target_branch='CSE',
            target_semester=4,
            created_by=self.admin.id,
        )
        db.session.add_all([visible_announcement, out_of_scope_announcement])
        db.session.commit()

        first_client = app.test_client()
        second_client = app.test_client()
        for client, student in (
            (first_client, first_student),
            (second_client, second_student),
        ):
            with client.session_transaction() as session:
                session['user_id'] = student.id
                session['session_version'] = student.session_version

        self.assertIn(
            b'aria-label="1 unread announcements"',
            first_client.get('/').data,
        )
        response = first_client.get('/announcements')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Normalization review', response.data)
        self.assertNotIn(b'Advanced review', response.data)
        self.assertEqual(
            AnnouncementRead.query.filter_by(student_id=first_student.id).count(),
            1,
        )
        self.assertNotIn(
            b'aria-label="1 unread announcements"',
            first_client.get('/').data,
        )
        self.assertIn(
            b'aria-label="1 unread announcements"',
            second_client.get('/').data,
        )

        second_client.get('/announcements')
        self.assertEqual(
            AnnouncementRead.query.filter_by(student_id=second_student.id).count(),
            1,
        )
        self.assertNotIn(
            b'aria-label="1 unread announcements"',
            second_client.get('/').data,
        )

    def test_registration_keeps_new_student_signed_in_to_profile_setup(self):
        registration_client = app.test_client()
        token = self.csrf_token_for(registration_client, '/register')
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
        student = User.query.filter_by(username='new-student').one()
        self.assertEqual(student.approval_status, 'pending')

    def test_student_can_open_settings_and_save_preferences(self):
        student = User(
            username='settings-student',
            full_name='Settings Student',
            usn='1RV25CS997',
            branch='CSE',
            semester=5,
            email='settings-student@example.com',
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
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(student.theme_preference, 'dark')

    def test_student_access_waits_for_admin_approval_not_email_verification(self):
        student = User(
            username='unverified-student',
            full_name='Unverified Student',
            usn='1RV25CS998',
            branch='CSE',
            semester=5,
            email='unverified@example.com',
            password_hash=generate_password_hash('student-password'),
            approval_status='pending',
        )
        db.session.add(student)
        db.session.commit()
        student_client = app.test_client()
        with student_client.session_transaction() as session:
            session['user_id'] = student.id
            session['session_version'] = student.session_version

        self.assertEqual(student_client.get('/').location, '/student/access-status')
        self.assertEqual(student_client.get('/student/access-status').status_code, 200)

        student.approval_status = 'approved'
        db.session.commit()
        self.assertEqual(student_client.get('/').status_code, 200)

    def test_admin_student_decision_is_recorded_in_audit_history(self):
        student = User(
            username='awaiting-student',
            full_name='Awaiting Student',
            usn='1RV25CS999',
            branch='CSE',
            semester=5,
            email='awaiting@example.com',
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
if __name__ == '__main__':
    unittest.main()
