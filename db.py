import os
import time
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

load_dotenv()


def get_connection():
    """Supabase se connect karta hai. Network glitch par 3 baar try karta hai."""
    last_error = None
    for _ in range(3):
        try:
            return psycopg2.connect(
                host=os.getenv("DB_HOST"),
                port=os.getenv("DB_PORT", "5432"),
                dbname=os.getenv("DB_NAME", "postgres"),
                user=os.getenv("DB_USER"),
                password=os.getenv("DB_PASSWORD"),
                sslmode="require",
                connect_timeout=10,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=3,
            )
        except psycopg2.OperationalError as e:
            last_error = e
            time.sleep(1)
    raise last_error


def run_query(sql, params=None, fetch=None, commit=False):
    """fetch: None | "one" | "all".  INSERT/UPDATE/DELETE ke liye commit=True.

    Sirf padhne wali queries (commit=False) connection toot jaye to ek baar dobara chalti hain.
    Likhne wali queries dobara nahi chalti, taaki kuch do baar save na ho.
    """
    attempts = 1 if commit else 2
    for attempt in range(attempts):
        conn = get_connection()
        try:
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(sql, params)
            result = None
            if fetch == "one":
                result = cur.fetchone()
            elif fetch == "all":
                result = cur.fetchall()
            if commit:
                conn.commit()
            return result
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if attempt == attempts - 1:
                raise
            time.sleep(1)
        finally:
            conn.close()


if __name__ == "__main__":
    print(run_query("SELECT version();", fetch="one"))