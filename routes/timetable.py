import io
from datetime import timezone, timedelta
import psycopg2
from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, send_file, abort)
from flask_login import current_user
from werkzeug.utils import secure_filename
from db import run_query
from helpers import role_required

timetable_bp = Blueprint("timetable", __name__, url_prefix="/timetable")

IST = timezone(timedelta(hours=5, minutes=30))
MAX_BYTES = 5 * 1024 * 1024  # 5 MB


def detect_type(data):
    """File ke andar ke bytes dekhkar type batata hai (sirf extension par bharosa nahi)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def student_class():
    return run_query("SELECT branch, semester FROM students WHERE user_id = %s",
                     (current_user.id,), fetch="one")


@timetable_bp.route("/")
@role_required("student", "teacher", "admin")
def view():
    branch = semester = None
    my_class = None
    if current_user.role == "student":
        cls = student_class()
        if cls:
            branch, semester = cls["branch"], cls["semester"]
            my_class = f"{branch}, Semester {semester}"
        else:
            branch, semester = "", -1

    files = run_query(
        """SELECT file_id, branch, semester, title, mimetype, uploaded_at
           FROM timetable_files
           WHERE (%s::text IS NULL OR branch = %s::text)
             AND (%s::int IS NULL OR semester = %s::int)
           ORDER BY branch, semester""",
        (branch, branch, semester, semester), fetch="all",
    )
    wanted = request.args.get("id", type=int)
    selected = next((f for f in files if f["file_id"] == wanted), None)
    if selected is None and files:
        selected = files[0]
    uploaded = selected["uploaded_at"].astimezone(IST).strftime("%d %b %Y") if selected else None
    return render_template("timetable/view.html", files=files, selected=selected,
                           uploaded=uploaded, my_class=my_class)


@timetable_bp.route("/file/<int:file_id>")
@role_required("student", "teacher", "admin")
def serve_file(file_id):
    row = run_query(
        "SELECT branch, semester, filename, mimetype, data FROM timetable_files WHERE file_id = %s",
        (file_id,), fetch="one",
    )
    if not row:
        abort(404)
    if current_user.role == "student":
        cls = student_class()
        if not cls or cls["branch"] != row["branch"] or cls["semester"] != row["semester"]:
            abort(403)
    resp = send_file(
        io.BytesIO(bytes(row["data"])),
        mimetype=row["mimetype"],
        as_attachment=request.args.get("download") == "1",
        download_name=row["filename"] or "timetable",
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp


@timetable_bp.route("/manage", methods=["GET", "POST"])
@role_required("admin")
def manage():
    if request.method == "POST":
        branch = request.form.get("branch", "").strip().upper()
        title = request.form.get("title", "").strip()
        try:
            semester = int(request.form.get("semester", ""))
        except ValueError:
            semester = 0
        upload = request.files.get("file")

        error, data, mimetype = None, b"", None
        if not branch or not 1 <= semester <= 8:
            error = "Enter a branch and a semester between 1 and 8."
        elif not upload or not upload.filename:
            error = "Choose a file to upload."
        else:
            data = upload.read(MAX_BYTES + 1)
            mimetype = detect_type(data)
            if len(data) > MAX_BYTES:
                error = "The file is larger than 5 MB."
            elif not mimetype:
                error = "Only PNG, JPG, WEBP images or PDF files are allowed."

        if error:
            flash(error, "danger")
        else:
            try:
                run_query(
                    """INSERT INTO timetable_files (branch, semester, title, filename, mimetype, data)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (branch, semester) DO UPDATE
                       SET title = EXCLUDED.title, filename = EXCLUDED.filename,
                           mimetype = EXCLUDED.mimetype, data = EXCLUDED.data,
                           uploaded_at = now()""",
                    (branch, semester, title or None, secure_filename(upload.filename) or "timetable",
                     mimetype, psycopg2.Binary(data)),
                    commit=True,
                )
                flash(f"Timetable saved for {branch}, Semester {semester}.", "success")
            except Exception as e:
                print("TIMETABLE UPLOAD ERROR:", e)
                flash("Could not save the timetable. Please try again.", "danger")
        return redirect(url_for("timetable.manage"))

    files = run_query(
        """SELECT file_id, branch, semester, title, filename, mimetype, uploaded_at,
                  octet_length(data) AS size
           FROM timetable_files ORDER BY branch, semester""",
        fetch="all",
    )
    items = [{**f, "uploaded": f["uploaded_at"].astimezone(IST).strftime("%d %b %Y, %I:%M %p"),
              "size_kb": max(1, round(f["size"] / 1024))} for f in files]
    branches = run_query(
        """SELECT DISTINCT branch
           FROM (SELECT branch FROM subjects UNION SELECT branch FROM students) b
           WHERE branch IS NOT NULL ORDER BY branch""",
        fetch="all",
    )
    return render_template("timetable/manage.html", files=items, branches=branches)


@timetable_bp.route("/manage/<int:file_id>/delete", methods=["POST"])
@role_required("admin")
def delete_file(file_id):
    run_query("DELETE FROM timetable_files WHERE file_id = %s", (file_id,), commit=True)
    flash("Timetable removed.", "success")
    return redirect(url_for("timetable.manage"))