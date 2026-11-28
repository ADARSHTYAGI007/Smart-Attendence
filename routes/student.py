import os
from datetime import timezone, timedelta
from flask import Blueprint, render_template, request
from flask_login import current_user
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
from db import run_query
from helpers import role_required

student_bp = Blueprint("student", __name__)

TOKEN_MAX_AGE = 60  # seconds


def result(ok, message, subject=None):
    return render_template("student/scan_result.html",
                           ok=ok, message=message, subject=subject)


@student_bp.route("/scan/<token>")
@role_required("student")
def scan(token):
    # 1. Token valid aur expire to nahi hua
    try:
        data = URLSafeTimedSerializer(os.getenv("SECRET_KEY")).loads(
            token, max_age=TOKEN_MAX_AGE)
    except SignatureExpired:
        return result(False, "This QR code has expired. Scan the latest one on the teacher's screen.")
    except BadSignature:
        return result(False, "Invalid QR code.")

    # 2. Session exist karta hai aur active hai
    sess = run_query(
        """SELECT s.session_id, s.is_active, s.subject_id, sub.subject_name
           FROM attendance_sessions s
           JOIN subjects sub ON sub.subject_id = s.subject_id
           WHERE s.session_id = %s""",
        (data["session_id"],), fetch="one",
    )
    if not sess:
        return result(False, "Session not found.")
    if not sess["is_active"]:
        return result(False, "This attendance session has ended.", sess["subject_name"])

    # 3. Student profile
    student = run_query(
        "SELECT student_id FROM students WHERE user_id = %s",
        (current_user.id,), fetch="one",
    )
    if not student:
        return result(False, "Student profile not found. Contact the admin.")

    # 4. Student is subject mein enrolled hai
    enrolled = run_query(
        "SELECT 1 AS ok FROM enrollments WHERE student_id = %s AND subject_id = %s",
        (student["student_id"], sess["subject_id"]), fetch="one",
    )
    if not enrolled:
        return result(False, "You are not enrolled in this subject.", sess["subject_name"])

    # 5. Attendance mark karo (duplicate hone par kuch insert nahi hoga)
    row = run_query(
        """INSERT INTO attendance (session_id, student_id, status)
           VALUES (%s, %s, 'Present')
           ON CONFLICT (session_id, student_id) DO NOTHING
           RETURNING attendance_id""",
        (sess["session_id"], student["student_id"]), fetch="one", commit=True,
    )
    if not row:
        return result(False, "You have already marked attendance for this session.",
                      sess["subject_name"])

    return result(True, "Your attendance has been recorded.", sess["subject_name"])
IST = timezone(timedelta(hours=5, minutes=30))


@student_bp.route("/student/history")
@role_required("student")
def history():
    student = run_query(
        "SELECT student_id FROM students WHERE user_id = %s",
        (current_user.id,), fetch="one",
    )
    if not student:
        return result(False, "Student profile not found. Contact the admin.")

    subject_id = request.args.get("subject_id", type=int)
    subjects = run_query(
        """SELECT sub.subject_id, sub.subject_name
           FROM enrollments e JOIN subjects sub ON sub.subject_id = e.subject_id
           WHERE e.student_id = %s ORDER BY sub.subject_name""",
        (student["student_id"],), fetch="all",
    )
    rows = run_query(
        """
        SELECT s.start_time, sub.subject_name,
               CASE WHEN a.attendance_id IS NOT NULL THEN 'Present' ELSE 'Absent' END AS status
        FROM enrollments e
        JOIN attendance_sessions s ON s.subject_id = e.subject_id
        JOIN subjects sub ON sub.subject_id = s.subject_id
        LEFT JOIN attendance a
               ON a.session_id = s.session_id
              AND a.student_id = e.student_id
              AND a.status = 'Present'
        WHERE e.student_id = %s
          AND (s.is_active = FALSE OR a.attendance_id IS NOT NULL)
          AND (%s::int IS NULL OR s.subject_id = %s::int)
        ORDER BY s.start_time DESC
        """,
        (student["student_id"], subject_id, subject_id), fetch="all",
    )
    records = [
        {"when": r["start_time"].astimezone(IST).strftime("%d %b %Y, %I:%M %p"),
         "subject": r["subject_name"], "status": r["status"]}
        for r in rows
    ]
    return render_template("student/history.html", records=records,
                           subjects=subjects, selected=subject_id)