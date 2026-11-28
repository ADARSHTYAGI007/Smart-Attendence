from flask import Blueprint, render_template, request, redirect, url_for, flash
from werkzeug.security import generate_password_hash
from db import run_query
from helpers import role_required

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


# ---------- Students ----------
@admin_bp.route("/students", methods=["GET", "POST"])
@role_required("admin")
def students():
    if request.method == "POST":
        f = request.form
        try:
            run_query(
                """
                WITH new_user AS (
                  INSERT INTO users (email, password_hash, role)
                  VALUES (%s, %s, 'student') RETURNING user_id
                ), new_student AS (
                  INSERT INTO students (user_id, name, roll_no, branch, semester)
                  SELECT user_id, %s, %s, %s, %s FROM new_user
                  RETURNING student_id, branch, semester
                )
                INSERT INTO enrollments (student_id, subject_id)
                SELECT ns.student_id, sub.subject_id
                FROM new_student ns
                JOIN subjects sub ON sub.branch = ns.branch
                                 AND sub.semester = ns.semester
                """,
                (f["email"].strip().lower(), generate_password_hash(f["password"]),
                 f["name"].strip(), f["roll_no"].strip(),
                 f["branch"].strip().upper(), int(f["semester"])),
                commit=True,
            )
            flash("Student added.", "success")
        except Exception as e:
            print("ADD STUDENT ERROR:", e)
            flash("Could not add student. Email or roll number may already exist.", "danger")
        return redirect(url_for("admin.students"))

    rows = run_query(
        """SELECT s.student_id, s.name, s.roll_no, s.branch, s.semester, u.email
           FROM students s JOIN users u ON u.user_id = s.user_id
           ORDER BY s.roll_no""",
        fetch="all",
    )
    return render_template("admin/students.html", students=rows)


@admin_bp.route("/students/<int:student_id>/delete", methods=["POST"])
@role_required("admin")
def delete_student(student_id):
    run_query(
        "DELETE FROM users WHERE user_id = (SELECT user_id FROM students WHERE student_id = %s)",
        (student_id,), commit=True,
    )
    flash("Student deleted.", "success")
    return redirect(url_for("admin.students"))


# ---------- Teachers ----------
@admin_bp.route("/teachers", methods=["GET", "POST"])
@role_required("admin")
def teachers():
    if request.method == "POST":
        f = request.form
        try:
            run_query(
                """
                WITH new_user AS (
                  INSERT INTO users (email, password_hash, role)
                  VALUES (%s, %s, 'teacher') RETURNING user_id
                )
                INSERT INTO teachers (user_id, name, department)
                SELECT user_id, %s, %s FROM new_user
                """,
                (f["email"].strip().lower(), generate_password_hash(f["password"]),
                 f["name"].strip(), f["department"].strip()),
                commit=True,
            )
            flash("Teacher added.", "success")
        except Exception as e:
            print("ADD TEACHER ERROR:", e)
            flash("Could not add teacher. Email may already exist.", "danger")
        return redirect(url_for("admin.teachers"))

    rows = run_query(
        """SELECT t.teacher_id, t.name, t.department, u.email
           FROM teachers t JOIN users u ON u.user_id = t.user_id
           ORDER BY t.name""",
        fetch="all",
    )
    return render_template("admin/teachers.html", teachers=rows)


@admin_bp.route("/teachers/<int:teacher_id>/delete", methods=["POST"])
@role_required("admin")
def delete_teacher(teacher_id):
    try:
        run_query(
            "DELETE FROM users WHERE user_id = (SELECT user_id FROM teachers WHERE teacher_id = %s)",
            (teacher_id,), commit=True,
        )
        flash("Teacher deleted.", "success")
    except Exception as e:
        print("DELETE TEACHER ERROR:", e)
        flash("Cannot delete this teacher because attendance sessions exist.", "danger")
    return redirect(url_for("admin.teachers"))


# ---------- Subjects ----------
@admin_bp.route("/subjects", methods=["GET", "POST"])
@role_required("admin")
def subjects():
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
                (f["subject_name"].strip(), int(f["teacher_id"]) if f["teacher_id"] else None,
                 f["branch"].strip().upper(), int(f["semester"])),
                commit=True,
            )
            flash("Subject added.", "success")
        except Exception as e:
            print("ADD SUBJECT ERROR:", e)
            flash("Could not add subject.", "danger")
        return redirect(url_for("admin.subjects"))

    rows = run_query(
        """SELECT sub.subject_id, sub.subject_name, sub.branch, sub.semester,
                  t.name AS teacher_name
           FROM subjects sub LEFT JOIN teachers t ON t.teacher_id = sub.teacher_id
           ORDER BY sub.branch, sub.semester, sub.subject_name""",
        fetch="all",
    )
    teacher_list = run_query("SELECT teacher_id, name FROM teachers ORDER BY name", fetch="all")
    return render_template("admin/subjects.html", subjects=rows, teachers=teacher_list)


@admin_bp.route("/subjects/<int:subject_id>/delete", methods=["POST"])
@role_required("admin")
def delete_subject(subject_id):
    run_query("DELETE FROM subjects WHERE subject_id = %s", (subject_id,), commit=True)
    flash("Subject deleted.", "success")
    return redirect(url_for("admin.subjects"))