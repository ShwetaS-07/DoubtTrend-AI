from flask import g

from models import AdminActivity


def create_admin_activity(action, details):
    """Create an AdminActivity audit entry for the currently signed-in admin."""
    return AdminActivity(
        admin_id=g.user.id,
        actor_username=g.user.username,
        action=action,
        details=details[:255],
    )
