import os
import hmac
from flask import Flask, render_template, request, redirect, url_for, flash
from flask_login import (LoginManager, UserMixin, login_user, logout_user,
                         login_required, current_user)
from werkzeug.security import check_password_hash, generate_password_hash
from psycopg2 import errors as pg_errors
from dotenv import load_dotenv
from db import run_query
from helpers import role_required, attendance_status
from routes.admin import admin_bp
from routes.teacher import teacher_bp
from routes.student import student_bp
from routes.timetable import timetable_bp

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY")
app.register_blueprint(admin_bp)
app.register_blueprint(teacher_bp)
app.register_blueprint(student_bp)
app.register_blueprint(timetable_bp)

login_manager = LoginManager(app)
login_manager.login_view = "login"


class User(UserMixin):
    def __init__(self, row):
        self.id = row["user_id"]
        self.email = row["email"]
        self.role = row["role"]


@login_manager.user_loader
def load_user(user_id):
    row = run_query(
        "SELECT user_id, email, role FROM users WHERE user_id = %s",
        (user_id,), fetch="one",
    )
    return User(row) if row else None


def go_to_dashboard(role):
    return redirect(url_for(f"{role}_dashboard"))


@app.route("/")
def home():
    if current_user.is_authenticated:
        return go_to_dashboard(current_user.role)
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        row = run_query("SELECT * FROM users WHERE email = %s", (email,), fetch="one")
        if row and check_password_hash(row["password_hash"], password):
            login_user(User(row))
            next_url = request.args.get("next", "")
            if next_url.startswith("/") and not next_url.startswith("//"):
                return redirect(next_url)
            return go_to_dashboard(row["role"])
        flash("Invalid email or password", "danger")
    return render_template("login.html")

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return go_to_dashboard(current_user.role)

    teacher_code = os.getenv("TEACHER_SIGNUP_CODE", "")
    branches = run_query(
        """SELECT DISTINCT branch
           FROM (SELECT branch FROM subjects UNION SELECT branch FROM students) b
           WHERE branch IS NOT NULL ORDER BY branch""",
        fetch="all",
    )
    form = {}
    if request.method == "POST":
        form = request.form
        role = "teacher" if form.get("role") == "teacher" else "student"
        name = form.get("name", "").strip()
        email = form.get("email", "").strip().lower()
        password = form.get("password", "")

        error = None
        if not (name and email):
            error = "Please fill in all the fields."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        elif password != form.get("confirm", ""):
            error = "The two passwords do not match."

        roll_no = branch = department = ""
        semester = 0
        if role == "student":
            roll_no = form.get("roll_no", "").strip()
            branch = form.get("branch", "").strip().upper()
            try:
                semester = int(form.get("semester", ""))
            except ValueError:
                semester = 0
            if not error:
                if not (roll_no and branch):
                    error = "Please fill in all the fields."
                elif not 1 <= semester <= 8:
                    error = "Semester must be between 1 and 8."
        else:
            department = form.get("department", "").strip()
            code = form.get("access_code", "")
            if not error:
                if not teacher_code:
                    error = "Teacher sign up is not enabled. Ask the admin to create your account."
                elif not hmac.compare_digest(code.encode(), teacher_code.encode()):
                    error = "The teacher access code is incorrect."

        if not error:
            try:
                if role == "student":
                    # Ek hi statement: user + student banta hai aur subjects mein enroll ho jata hai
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
                        (email, generate_password_hash(password),
                         name, roll_no, branch, semester),
                        commit=True,
                    )
                else:
                    run_query(
                        """
                        WITH new_user AS (
                          INSERT INTO users (email, password_hash, role)
                          VALUES (%s, %s, 'teacher') RETURNING user_id
                        )
                        INSERT INTO teachers (user_id, name, department)
                        SELECT user_id, %s, %s FROM new_user
                        """,
                        (email, generate_password_hash(password), name, department),
                        commit=True,
                    )
            except pg_errors.UniqueViolation as e:
                constraint = getattr(getattr(e, "diag", None), "constraint_name", "") or ""
                if "roll_no" in constraint:
                    error = "This roll number is already registered."
                else:
                    error = "This email is already registered."
            except Exception as e:
                print("SIGNUP ERROR:", e)
                error = "Could not create your account. Please try again."

        if error:
            flash(error, "danger")
        else:
            row = run_query("SELECT * FROM users WHERE email = %s", (email,), fetch="one")
            login_user(User(row))
            flash("Account created. Welcome!", "success")
            return go_to_dashboard(role)

    return render_template("signup.html", branches=branches, form=form,
                           teacher_enabled=bool(teacher_code))
@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


@app.route("/admin")
@role_required("admin")
def admin_dashboard():
    counts = run_query(
        """SELECT (SELECT COUNT(*) FROM students) AS students,
                  (SELECT COUNT(*) FROM teachers) AS teachers,
                  (SELECT COUNT(*) FROM subjects) AS subjects""",
        fetch="one",
    )
    return render_template("admin/dashboard.html", counts=counts)


@app.route("/teacher")
@role_required("teacher")
def teacher_dashboard():
    subjects = run_query(
        """SELECT sub.subject_id, sub.subject_name, sub.branch, sub.semester
           FROM subjects sub JOIN teachers t ON t.teacher_id = sub.teacher_id
           WHERE t.user_id = %s ORDER BY sub.subject_name""",
        (current_user.id,), fetch="all",
    )
    active = run_query(
        """SELECT s.session_id, sub.subject_name
           FROM attendance_sessions s
           JOIN subjects sub ON sub.subject_id = s.subject_id
           JOIN teachers t ON t.teacher_id = s.teacher_id
           WHERE t.user_id = %s AND s.is_active
           ORDER BY s.session_id DESC""",
        (current_user.id,), fetch="all",
    )
    return render_template("teacher/dashboard.html", subjects=subjects, active=active)


@app.route("/student")
@role_required("student")
def student_dashboard():
    student = run_query(
        "SELECT student_id, name, roll_no, branch, semester FROM students WHERE user_id = %s",
        (current_user.id,), fetch="one",
    )
    subjects = []
    total_all = present_all = 0

    if student:
        rows = run_query(
            """
            SELECT sub.subject_id, sub.subject_name,
                   COUNT(s.session_id) AS total,
                   COUNT(a.attendance_id) AS present
            FROM enrollments e
            JOIN subjects sub ON sub.subject_id = e.subject_id
            LEFT JOIN attendance_sessions s
                   ON s.subject_id = sub.subject_id
                  AND (s.is_active = FALSE OR EXISTS (
                        SELECT 1 FROM attendance x
                        WHERE x.session_id = s.session_id
                          AND x.student_id = e.student_id))
            LEFT JOIN attendance a
                   ON a.session_id = s.session_id
                  AND a.student_id = e.student_id
                  AND a.status = 'Present'
            WHERE e.student_id = %s
            GROUP BY sub.subject_id, sub.subject_name
            ORDER BY sub.subject_name
            """,
            (student["student_id"],), fetch="all",
        )
        for r in rows:
            pct = round(r["present"] * 100 / r["total"], 1) if r["total"] else None
            label, color = attendance_status(pct)
            subjects.append({**r, "absent": r["total"] - r["present"],
                             "pct": pct, "label": label, "color": color})
            total_all += r["total"]
            present_all += r["present"]

    overall = round(present_all * 100 / total_all, 1) if total_all else None
    o_label, o_color = attendance_status(overall)
    return render_template(
        "student/dashboard.html", student=student, subjects=subjects,
        total=total_all, present=present_all, absent=total_all - present_all,
        overall=overall, o_label=o_label, o_color=o_color,
    )

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)