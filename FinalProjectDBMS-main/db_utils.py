
import os
import re
import psycopg
import bcrypt


# Prefer a single DATABASE_URL if present; otherwise fall back to discrete vars
DATABASE_URL = os.getenv("DATABASE_URL")


def get_db_connection():
    """Return a psycopg (v3) connection using DATABASE_URL or discrete env vars."""
    if DATABASE_URL:
        # Render-style full URL, e.g. postgres://...
        return psycopg.connect(DATABASE_URL)
    return psycopg.connect(
        host=os.getenv("DB_HOST"),
        dbname=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        port=os.getenv("DB_PORT", "5432"),
    )


def _scrub_mysql_bits(sql: str) -> str:
    """Remove MySQL-only bits like 'USE dbname;' so Postgres doesn't choke."""
    return re.sub(r'^\s*USE\s+[^;]+;\s*$', '', sql, flags=re.IGNORECASE | re.MULTILINE)


def run_sql_file(filename: str):
    """Execute a full SQL file against the DB (handles PL/pgSQL blocks safely)."""
    path = os.path.join(os.path.dirname(__file__), filename)
    with open(path, "r", encoding="utf-8") as f:
        sql = f.read()
    sql = _scrub_mysql_bits(sql)

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(sql)
    finally:
        conn.close()


# ---- Password utilities (bcrypt) ----

def hash_password(plaintext: str) -> str:
    return bcrypt.hashpw(plaintext.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plaintext: str, stored: str) -> bool:
    if not stored:
        return False
    # bcrypt format markers
    if stored.startswith(("$2a$", "$2b$", "$2y$")):
        try:
            return bcrypt.checkpw(plaintext.encode("utf-8"), stored.encode("utf-8"))
        except Exception:
            return False
    # Dev fallback – remove for real prod
    return stored == plaintext


def init_database_if_needed():
    """Create schema + seed if the 'users' table is missing, and ensure performance objects exist."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.users');")
                users_exists = cur.fetchone()[0] is not None

        if not users_exists:
            print("No tables found. Creating schema + seeding data from files...")
            try:
                run_sql_file("gsu_ordering_postgre.sql")
                run_sql_file("dbseed_postgre.sql")
                print("Database initialized from files.")
            except Exception as e:
                print(f"[init] Initialization error: {e}")

        # Ensure stations exist even if seed did not run for some reason
        try:
            ensure_default_stations()
        except Exception as e:
            print(f"[init] Default stations ensure skipped/failed: {e}")

        # Ensure employee performance schema/function/view exist
        try:
            run_sql_file("employee_performance_postgre.sql")
            print("Employee performance schema ensured.")
        except Exception as e:
            print(f"[init] Employee performance init skipped/failed: {e}")
    except Exception as e:
        # If DB isn't reachable yet (e.g., env var missing), don't crash the import
        print(f"[init] Skipped auto-init: {e}")

def ensure_default_stations():
    """
    Make sure the core stations exist.
    If the table already has rows, we do nothing.
    """
    stations = [
        (1, "Sandwiches"),
        (2, "Pasta/Pizza"),
        (3, "Asian"),
        (4, "Daily Special"),
        (5, "Burger"),
        (6, "Burrito"),
        (7, "Salad Bar"),
        (8, "Fruit Bar"),
    ]

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                # If there is already at least one station, assume seeded and bail out
                cur.execute("SELECT COUNT(*) FROM stations;")
                count = cur.fetchone()[0]
                if count and count > 0:
                    return

                # Otherwise insert the defaults
                for sid, sname in stations:
                    cur.execute(
                        "INSERT INTO stations (stationid, stationname) VALUES (%s, %s);",
                        (sid, sname),
                    )
    finally:
        conn.close()

    print("[init] Default stations ensured.")


def ensure_default_admin():
    """
    Create a default admin account if it does not already exist.
    For a real deployment you would set these via env vars.
    """
    email = os.getenv("DEFAULT_ADMIN_EMAIL", "admin@georgiasouthern.edu")
    password = os.getenv("DEFAULT_ADMIN_PASSWORD", "Admin123!test")
    name = os.getenv("DEFAULT_ADMIN_NAME", "System Admin")

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Does this admin already exist?
            cur.execute("SELECT userid FROM users WHERE email = %s;", (email,))
            if cur.fetchone():
                return  # already there

            # Create it as an admin
            hashed = hash_password(password)
            cur.execute(
                """
                INSERT INTO users (name, email, role, passwordhash)
                VALUES (%s, %s, %s, %s)
                """,
                (name, email, "admin", hashed),
            )
            conn.commit()

    print(f"[init] Default admin ensured: {email}")

