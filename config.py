import os
import secrets


def load_app_config(app):
    """Load environment-driven configuration onto the Flask app."""
    is_production = os.environ.get('APP_ENV', '').strip().lower() == 'production'
    secret_key = os.environ.get('FLASK_SECRET_KEY')
    if is_production and not secret_key:
        raise RuntimeError('Set FLASK_SECRET_KEY to a persistent secret before production startup.')

    database_uri = os.environ.get('DATABASE_URL', 'sqlite:///academic_doubts.db')
    if not database_uri.startswith('sqlite'):
        raise RuntimeError('This application currently supports SQLite database URLs only.')

    app.config['IS_PRODUCTION'] = is_production
    app.config['SECRET_KEY'] = secret_key or secrets.token_hex(32)
    app.config['SQLALCHEMY_DATABASE_URI'] = database_uri
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    app.config['SESSION_COOKIE_SECURE'] = is_production
    return is_production
