from functools import wraps
from flask import abort
from flask_login import login_required, current_user

ATTENDANCE_OK = 75    # is se upar Normal
ATTENDANCE_WARN = 60  # is se upar Warning, neeche Low


def role_required(*roles):
    def decorator(f):
        @wraps(f)
        @login_required
        def wrapper(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return f(*args, **kwargs)
        return wrapper
    return decorator


def attendance_status(pct):
    if pct is None:
        return "No classes", "secondary"
    if pct >= ATTENDANCE_OK:
        return "Normal", "success"
    if pct >= ATTENDANCE_WARN:
        return "Warning", "warning"
    return "Low", "danger"