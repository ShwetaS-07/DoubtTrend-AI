import os

from flask import Flask
from dotenv import load_dotenv
from werkzeug.middleware.proxy_fix import ProxyFix

from config import load_app_config
from ml import AVAILABLE_SUBJECTS, classifier
from models import db, ensure_schema
from routes import register_blueprints

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), '.env'))


def create_app():
    """Application factory for DoubtTrend-AI."""
    flask_app = Flask(__name__)
    is_production = load_app_config(flask_app)
    if is_production:
        flask_app.wsgi_app = ProxyFix(flask_app.wsgi_app, x_for=1, x_proto=1)

    db.init_app(flask_app)
    ensure_schema(flask_app)
    register_blueprints(flask_app)
    return flask_app


app = create_app()

__all__ = ['AVAILABLE_SUBJECTS', 'app', 'classifier', 'create_app', 'db']


if __name__ == '__main__':
    app.run(
        debug=os.environ.get('FLASK_DEBUG', '').strip().lower() == 'true',
        port=int(os.environ.get('PORT', '5000')),
    )
