from getpass import getpass

from werkzeug.security import generate_password_hash

from app import app
from database import User, db

MAX_ADMIN_ACCOUNTS = 3


def main():
    with app.app_context():
        admin_count = User.query.filter_by(is_admin=True).count()
        if admin_count >= MAX_ADMIN_ACCOUNTS:
            raise SystemExit(
                f'The maximum of {MAX_ADMIN_ACCOUNTS} admin accounts has been reached.'
            )

        username = input('Admin username: ').strip().casefold()
        full_name = input('Admin full name: ').strip()
        password = getpass('Admin password (minimum 12 characters): ')
        confirm_password = getpass('Confirm admin password: ')

        if not username or len(username) > 80:
            raise SystemExit('Enter a username no longer than 80 characters.')
        if User.query.filter_by(username=username).first() is not None:
            raise SystemExit('That username is already in use; no account was created.')
        if not full_name or len(full_name) > 120:
            raise SystemExit('Enter a full name no longer than 120 characters.')
        if len(password) < 12:
            raise SystemExit('The admin password must be at least 12 characters.')
        if password != confirm_password:
            raise SystemExit('The passwords do not match; no account was created.')

        admin = User(
            username=username,
            full_name=full_name,
            password_hash=generate_password_hash(password),
            is_teacher=False,
            is_admin=True,
            is_active=True,
            approval_status='approved',
        )
        db.session.add(admin)
        db.session.commit()
        print(
            f'Admin account "{username}" created '
            f'({admin_count + 1} of {MAX_ADMIN_ACCOUNTS}). '
            'The password was not displayed or stored in plaintext.'
        )


if __name__ == '__main__':
    main()
