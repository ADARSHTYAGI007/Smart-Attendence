from werkzeug.security import generate_password_hash
from db import run_query

email = input("Email: ").strip().lower()
password = input("Password: ")
role = input("Role (admin/teacher/student): ").strip().lower()

run_query(
    "INSERT INTO users (email, password_hash, role) VALUES (%s, %s, %s)",
    (email, generate_password_hash(password), role),
    commit=True,
)
print("User created:", email, role)