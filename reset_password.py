from werkzeug.security import generate_password_hash
from db import run_query

email = input("Email: ").strip().lower()
password = input("Naya password: ")

run_query(
    "UPDATE users SET password_hash = %s WHERE email = %s",
    (generate_password_hash(password), email),
    commit=True,
)
print("Password update ho gaya:", email)
