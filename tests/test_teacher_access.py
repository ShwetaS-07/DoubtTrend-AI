import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from werkzeug.security import check_password_hash, generate_password_hash

import app as app_module
from app import app, db
import create_admin
from database import TeacherAnnouncement, TeacherInvitation, TeacherSubject, User


class TeacherAccessTestCase(unittest.TestCase):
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
        app.config['PUBLIC_BASE_URL'] = 'https://doubttrend.example'
        self.admin = User(
            username='administrator',
            password_hash=generate_password_hash('admin-password'),
            is_admin=True,
            is_teacher=False,
            is_active=True,
            approval_status='approved',
        )
        db.session.add(self.admin)
        db.session.commit()
        self.admin_client = app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.engine_registry[None] = self.original_engine
        self.test_engine.dispose()
        self.app_context.pop()

    @staticmethod
    def csrf_token(client, page='/login'):
        client.get(page)
        with client.session_transaction() as session:
            return session['_csrf_token']

    def login_admin(self):
        token = self.csrf_token(self.admin_client)
        response = self.admin_client.post('/login', data={
            'csrf_token': token,
            'username': 'administrator',
            'password': 'admin-password',
        })
        self.assertEqual(response.status_code, 302)

    def test_admin_bootstrap_adds_admins_incrementally_up_to_three(self):
        for username, password in (
            ('second-admin', 'private-second-password'),
            ('third-admin', 'private-third-password'),
        ):
            with patch('builtins.input', side_effect=[username, f'{username} Name']), \
                    patch.object(create_admin, 'getpass', side_effect=[password, password]):
                create_admin.main()
            admin = User.query.filter_by(username=username).one()
            self.assertTrue(admin.is_admin)
            self.assertFalse(admin.is_teacher)
            self.assertTrue(check_password_hash(admin.password_hash, password))

        self.assertEqual(User.query.filter_by(is_admin=True).count(), 3)
        with self.assertRaisesRegex(SystemExit, 'maximum of 3'):
            create_admin.main()
        self.assertEqual(User.query.filter_by(is_admin=True).count(), 3)

    def test_public_registration_cannot_create_privileged_accounts(self):
        client = app.test_client()
        token = self.csrf_token(client, '/register')
        client.post('/register', data={
            'csrf_token': token,
            'username': 'self-appointed-teacher',
            'email': 'newteacher@example.com',
            'password': 'student-password',
            'confirm_password': 'student-password',
            'teacher_password': 'legacy-teacher-secret',
            'admin_password': 'legacy-admin-secret',
        })

        account = User.query.filter_by(username='self-appointed-teacher').one()
        self.assertFalse(account.is_teacher)
        self.assertFalse(account.is_admin)

    def test_publishing_announcement_does_not_send_email(self):
        teacher = User(
            username='announcement-teacher',
            full_name='Announcement Teacher',
            password_hash=generate_password_hash('teacher-password'),
            is_teacher=True,
            is_active=True,
            approval_status='approved',
        )
        db.session.add(teacher)
        db.session.flush()
        db.session.add(TeacherSubject(teacher_id=teacher.id, subject='DBMS'))
        db.session.commit()

        teacher_client = app.test_client()
        with teacher_client.session_transaction() as session:
            session['user_id'] = teacher.id
            session['session_version'] = teacher.session_version
        token = self.csrf_token(teacher_client, '/teacher/announcements')

        with patch.object(
            app_module.smtplib,
            'SMTP',
            side_effect=AssertionError('announcement email must not be sent'),
        ), patch.object(
            app_module.smtplib,
            'SMTP_SSL',
            side_effect=AssertionError('announcement email must not be sent'),
        ):
            response = teacher_client.post('/teacher/announcements', data={
                'csrf_token': token,
                'subject': 'DBMS',
                'title': 'Normalization review',
                'body': 'Review the normalization material.',
            })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(TeacherAnnouncement.query.count(), 1)

    def test_invitation_activation_and_deactivation_flow(self):
        self.login_admin()
        dashboard_response = self.admin_client.get('/admin/dashboard')
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertIn(b'admin-dashboard.css', dashboard_response.data)
        self.assertIn(b'admin-dashboard.js', dashboard_response.data)
        self.assertIn(b'Your command center', dashboard_response.data)
        self.assertIn(b'role="tablist"', dashboard_response.data)
        for panel_id in (
            'admin-panel-overview',
            'teacher-management',
            'subject-access',
            'recent-accounts',
            'admin-activity',
        ):
            self.assertIn(f'id="{panel_id}"'.encode(), dashboard_response.data)
        login_page = app.test_client().get('/login')
        self.assertNotIn(b'admin-dashboard.css', login_page.data)
        self.assertNotIn(b'admin-dashboard.js', login_page.data)
        admin_token = self.csrf_token(self.admin_client, '/admin/dashboard')
        with patch.object(app_module, 'send_teacher_invitation') as send_invitation:
            response = self.admin_client.post('/admin/teachers/invite', data={
                'csrf_token': admin_token,
                'full_name': 'Taylor Teacher',
                'email': 'taylor@example.com',
            })
        self.assertEqual(response.status_code, 302)
        invitation = TeacherInvitation.query.filter_by(email='taylor@example.com').one()
        invitation_token = send_invitation.call_args.args[1]

        teacher_client = app.test_client()
        activation_csrf = self.csrf_token(
            teacher_client,
            f'/teacher/activate/{invitation_token}',
        )
        response = teacher_client.post(
            f'/teacher/activate/{invitation_token}',
            data={
                'csrf_token': activation_csrf,
                'username': 'taylor',
                'password': 'teacher-password',
                'confirm_password': 'teacher-password',
            },
        )
        self.assertEqual(response.status_code, 302)
        teacher = User.query.filter_by(username='taylor').one()
        self.assertTrue(teacher.is_teacher)
        self.assertTrue(teacher.is_active)
        self.assertEqual(teacher.approval_status, 'approved')
        self.assertEqual(
            teacher_client.get(f'/teacher/activate/{invitation_token}').status_code,
            302,
        )
        self.assertEqual(User.query.filter_by(email='taylor@example.com').count(), 1)

        response = teacher_client.post('/login', data={
            'csrf_token': activation_csrf,
            'username': 'taylor',
            'password': 'teacher-password',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(teacher_client.get('/dashboard').status_code, 200)

        admin_token = self.csrf_token(self.admin_client, '/admin/dashboard')
        response = self.admin_client.post(
            f'/admin/teachers/{teacher.id}/deactivate',
            data={'csrf_token': admin_token},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(teacher_client.get('/dashboard').status_code, 302)


if __name__ == '__main__':
    unittest.main()
