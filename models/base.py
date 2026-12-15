from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def utcnow_naive():
    """Return the current UTC timestamp as a naive datetime."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
