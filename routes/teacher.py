from email.mime import base
import io
import os
import token
from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, send_file, jsonify, abort)
from flask_login import current_user
import qrcode
from itsdangerous import URLSafeTimedSerializer
from db import run_query
from helpers import role_required

teacher_bp = Blueprint("teacher", __name__, url_prefix="/teacher")


def serializer():
    return URLSafeTimedSerializer(os.getenv("SECRET_KEY"))


def get_teacher_id():
    row = run_query("SELECT teacher_id FROM teachers WHERE user_id = %s",
                    (current_user.id,), fetch="one")
    if not row:
        abort(403)
    return row["teacher_id"]


def get_my_session(session_id):
    row = run_query(
        """SELECT s.*, sub.subject_name, sub.branch, sub.semester
           FROM attendance_sessions s
           JOIN subjects sub ON sub.subject_id = s.subject_id
           WHERE s.session_id = %s AND s.teacher_id = %s""",
        (session_id, get_teacher_id()), fetch="one",
    )
    if not row:
        abort(404)
    return row


@teacher_bp.route("/session/start", methods=["POST"])
@role_required("teacher")
def start_session():
    teacher_id = get_teacher_id()
    subject_id = int(request.form["subject_id"])
    owned = run_query(
        "SELECT 1 AS ok FROM subjects WHERE subject_id = %s AND teacher_id = %s",
        (subject_id, teacher_id), fetch="one",
    )
    if not owned:
        abort(403)

    # purane khule sessions band karo
    run_query(
        "UPDATE attendance_sessions SET is_active = FALSE, end_time = now() "
        "WHERE teacher_id = %s AND is_active",
        (teacher_id,), commit=True,
    )
    row = run_query(
        "INSERT INTO attendance_sessions (subject_id, teacher_id) "
        "VALUES (%s, %s) RETURNING session_id",
        (subject_id, teacher_id), fetch="one", commit=True,
    )
    return redirect(url_for("teacher.session_page", session_id=row["session_id"]))


@teacher_bp.route("/session/<int:session_id>")
@role_required("teacher")
def session_page(session_id):
    sess = get_my_session(session_id)
    total = run_query(
        "SELECT COUNT(*) AS n FROM enrollments WHERE subject_id = %s",
        (sess["subject_id"],), fetch="one",
    )["n"]
    return render_template("teacher/session.html", sess=sess, total=total)


@teacher_bp.route("/session/<int:session_id>/qr.png")
@role_required("teacher")
def session_qr(session_id):
    sess = get_my_session(session_id)
    if not sess["is_active"]:
        abort(410)
    token = serializer().dumps({"session_id": session_id})
    base = os.getenv("BASE_URL") or request.host_url
    url = base.rstrip("/") + "/scan/" + token
    print("SCAN URL:", url)
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    resp = send_file(buf, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


# =====================  STEP 9: manual edit + reports  =====================
from datetime import datetime, timezone, timedelta
from helpers import attendance_status

IST = timezone(timedelta(hours=5, minutes=30))


def my_subject_or_404(subject_id):
    row = run_query(
        "SELECT subject_id, subject_name, branch, semester FROM subjects "
        "WHERE subject_id = %s AND teacher_id = %s",
        (subject_id, get_teacher_id()), fetch="one",
    )
    if not row:
        abort(404)
    return row


@teacher_bp.route("/sessions")
@role_required("teacher")
def sessions():
    rows = run_query(
        """SELECT s.session_id, s.start_time, s.is_active, sub.subject_name,
                  (SELECT COUNT(*) FROM attendance a
                    WHERE a.session_id = s.session_id AND a.status = 'Present') AS present,
                  (SELECT COUNT(*) FROM enrollments e
                    WHERE e.subject_id = s.subject_id) AS total
           FROM attendance_sessions s
           JOIN subjects sub ON sub.subject_id = s.subject_id
           WHERE s.teacher_id = %s
           ORDER BY s.start_time DESC
           LIMIT 50""",
        (get_teacher_id(),), fetch="all",
    )
    items = [{**r, "when": r["start_time"].astimezone(IST).strftime("%d %b %Y, %I:%M %p")}
             for r in rows]
    return render_template("teacher/sessions.html", sessions=items)


@teacher_bp.route("/session/<int:session_id>/edit", methods=["GET", "POST"])
@role_required("teacher")
def edit_session(session_id):
    sess = get_my_session(session_id)

    if request.method == "POST":
        present_ids = [int(x) for x in request.form.getlist("present")]
        run_query(
            """INSERT INTO attendance (session_id, student_id, status)
               SELECT %s, e.student_id,
                      CASE WHEN e.student_id = ANY(%s::int[]) THEN 'Present' ELSE 'Absent' END
               FROM enrollments e
               WHERE e.subject_id = %s
               ON CONFLICT (session_id, student_id)
               DO UPDATE SET status = EXCLUDED.status, marked_at = now()""",
            (session_id, present_ids, sess["subject_id"]), commit=True,
        )
        flash("Attendance saved.", "success")
        return redirect(url_for("teacher.edit_session", session_id=session_id))

    students = run_query(
        """SELECT st.student_id, st.roll_no, st.name, (a.status = 'Present') AS present
           FROM enrollments e
           JOIN students st ON st.student_id = e.student_id
           LEFT JOIN attendance a
                  ON a.session_id = %s AND a.student_id = st.student_id
           WHERE e.subject_id = %s
           ORDER BY st.roll_no""",
        (session_id, sess["subject_id"]), fetch="all",
    )
    when = sess["start_time"].astimezone(IST).strftime("%d %b %Y, %I:%M %p")
    return render_template("teacher/edit_session.html", sess=sess, students=students, when=when)


def report_rows(subject_id, month):
    """Subject ke har student ka present/total. month = 'YYYY-MM' ya None."""
    month_start = None
    if month:
        try:
            datetime.strptime(month, "%Y-%m")
            month_start = month + "-01"
        except ValueError:
            month_start = None
    rows = run_query(
        """SELECT st.roll_no, st.name,
                  COUNT(s.session_id) AS total,
                  COUNT(a.attendance_id) AS present
           FROM enrollments e
           JOIN students st ON st.student_id = e.student_id
           LEFT JOIN attendance_sessions s
                  ON s.subject_id = e.subject_id
                 AND s.is_active = FALSE
                 AND (%s::date IS NULL
                      OR (s.session_date >= %s::date
                          AND s.session_date < (%s::date + interval '1 month')))
           LEFT JOIN attendance a
                  ON a.session_id = s.session_id
                 AND a.student_id = e.student_id
                 AND a.status = 'Present'
           WHERE e.subject_id = %s
           GROUP BY st.student_id, st.roll_no, st.name
           ORDER BY st.roll_no""",
        (month_start, month_start, month_start, subject_id), fetch="all",
    )
    out = []
    for r in rows:
        pct = round(r["present"] * 100 / r["total"], 1) if r["total"] else None
        label, color = attendance_status(pct)
        out.append({**r, "absent": r["total"] - r["present"],
                    "pct": pct, "label": label, "color": color})
    return out


@teacher_bp.route("/reports")
@role_required("teacher")
def reports():
    subjects = run_query(
        "SELECT subject_id, subject_name, branch, semester FROM subjects "
        "WHERE teacher_id = %s ORDER BY subject_name",
        (get_teacher_id(),), fetch="all",
    )
    subject_id = request.args.get("subject_id", type=int)
    month = request.args.get("month", "").strip()
    rows, subject = None, None
    if subject_id:
        subject = my_subject_or_404(subject_id)
        rows = report_rows(subject_id, month or None)
    return render_template("teacher/reports.html", subjects=subjects, subject=subject,
                           rows=rows, subject_id=subject_id, month=month)


@teacher_bp.route("/reports/download")
@role_required("teacher")
def download_report():
    subject_id = request.args.get("subject_id", type=int)
    month = request.args.get("month", "").strip() or None
    fmt = request.args.get("fmt", "xlsx")
    if not subject_id:
        abort(400)
    subject = my_subject_or_404(subject_id)
    rows = report_rows(subject_id, month)
    title = f"{subject['subject_name']} - {subject['branch']} Sem {subject['semester']}"
    if month:
        title += f" ({month})"
    filename = f"attendance_{subject['subject_name'].replace(' ', '_')}" + (f"_{month}" if month else "")

    header = ["Roll No", "Name", "Present", "Absent", "Total", "Percentage", "Status"]
    table = [[r["roll_no"], r["name"], r["present"], r["absent"], r["total"],
              (f"{r['pct']}%" if r["pct"] is not None else "-"), r["label"]] for r in rows]

    buf = io.BytesIO()
    if fmt == "pdf":
        from reportlab.lib.pagesizes import A4
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer

        doc = SimpleDocTemplate(buf, pagesize=A4, title=title)
        styles = getSampleStyleSheet()
        t = Table([header] + table, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#212529")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f3f5")]),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
        ]))
        doc.build([Paragraph("Attendance Report", styles["Title"]),
                   Paragraph(title, styles["Heading3"]), Spacer(1, 12), t])
        mimetype, ext = "application/pdf", "pdf"
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font

        wb = Workbook()
        ws = wb.active
        ws.title = "Attendance"
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=13)
        ws.append([])
        ws.append(header)
        for c in ws[3]:
            c.font = Font(bold=True)
        for row in table:
            ws.append(row)
        for col, width in zip("ABCDEFG", [14, 28, 10, 10, 10, 12, 12]):
            ws.column_dimensions[col].width = width
        wb.save(buf)
        mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ext = "xlsx"

    buf.seek(0)
    return send_file(buf, mimetype=mimetype, as_attachment=True,
                     download_name=f"{filename}.{ext}")


# =====================  Teacher apne subjects khud banaye  =====================
@teacher_bp.route("/subjects", methods=["GET", "POST"])
@role_required("teacher")
def my_subjects():
    teacher_id = get_teacher_id()
    if request.method == "POST":
        f = request.form
        try:
            run_query(
                """
                WITH new_subject AS (
                  INSERT INTO subjects (subject_name, teacher_id, branch, semester)
                  VALUES (%s, %s, %s, %s)
                  RETURNING subject_id, branch, semester
                )
                INSERT INTO enrollments (student_id, subject_id)
                SELECT st.student_id, ns.subject_id
                FROM new_subject ns
                JOIN students st ON st.branch = ns.branch
                                AND st.semester = ns.semester
                """,
                (f["subject_name"].strip(), teacher_id,
                 f["branch"].strip().upper(), int(f["semester"])),
                commit=True,
            )
            flash("Subject added.", "success")
        except Exception as e:
            print("ADD MY SUBJECT ERROR:", e)
            flash("Could not add the subject.", "danger")
        return redirect(url_for("teacher.my_subjects"))

    rows = run_query(
        """SELECT s.subject_id, s.subject_name, s.branch, s.semester,
                  (SELECT COUNT(*) FROM enrollments e WHERE e.subject_id = s.subject_id) AS students
           FROM subjects s WHERE s.teacher_id = %s ORDER BY s.subject_name""",
        (teacher_id,), fetch="all",
    )
    return render_template("teacher/subjects.html", subjects=rows)


@teacher_bp.route("/subjects/<int:subject_id>/delete", methods=["POST"])
@role_required("teacher")
def delete_my_subject(subject_id):
    run_query("DELETE FROM subjects WHERE subject_id = %s AND teacher_id = %s",
              (subject_id, get_teacher_id()), commit=True)
    flash("Subject deleted.", "success")
    return redirect(url_for("teacher.my_subjects"))
