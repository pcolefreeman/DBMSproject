from flask import Flask, redirect, url_for, session, abort
import os
from db_utils import get_db_connection, run_sql_file, init_database_if_needed, ensure_default_admin, ensure_default_stations
from auth_routes import auth_bp
from admin_routes import admin_bp
from student_routes import student_bp
from employee_routes import employee_bp

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "super_secret_dev_key")

# Register blueprints
app.register_blueprint(auth_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(student_bp)
app.register_blueprint(employee_bp)


@app.route("/resetdb")
def resetdb():
    """Drop and recreate the public schema, then rerun schema + seed via init_database_if_needed.
    Only admins can trigger this.
    """
    if session.get("user_role") != "admin":
        abort(403)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA public CASCADE;")
            cur.execute("CREATE SCHEMA public;")
            conn.commit()

    # Recreate + reseed everything from the SQL files
    init_database_if_needed()
    ensure_default_admin()
    ensure_default_stations()

    return "Database has been reset and reseeded.", 200


@app.route("/")
def home():
    """Always start at login and clear any existing session."""
    session.clear()  # or pop the individual keys if you prefer
    return redirect(url_for("auth.login"))

@app.route("/dashboard")
def dashboard():
    if not session.get("user_id"):
        return redirect(url_for("auth.login"))

    name = session.get("user_name", "User")
    role = session.get("user_role", "student")

    # Students go straight to the menu screen
    if role == "student":
        return redirect(url_for("student.menu"))

    # Employees go to their station orders view
    if role == "employee":
        return redirect(url_for("employee.menu"))

    # Admins see a simple dashboard page with links
    links = ["<p><a href='/logout'>Logout</a></p>"]
    if role == "admin":
        links.insert(0, "<p><a href='/admin/performance'>View Employee Performance</a></p>")
        links.insert(0, "<p><a href='/admin/CreateUser'>Create User</a></p>")
        links.insert(0, "<p><a href='/admin/users'>Manage Users</a></p>")
        links.insert(0, "<p><a href='/admin/menu'>Manage Menu</a></p>")

    return f"<h2>Welcome, {name}!</h2><p>Role: {role}</p>{''.join(links)}"


@app.route("/createschema")
def create_schema_from_file():
    """Manually run the schema SQL file."""
    try:
        run_sql_file("gsu_ordering_postgre.sql")
        return "✅ Schema created from gsu_ordering_postgre.sql"
    except Exception as e:
        return f"❌ Schema creation failed: {e}"


@app.route("/seeddb")
def seed_db_from_file():
    """Manually run the seed SQL file."""
    try:
        # NOTE: file name uses an underscore to match dbseed_postgre.sql
        run_sql_file("dbseed_postgre.sql")
        return "✅ Seed data loaded from dbseed_postgre.sql"
    except Exception as e:
        return f"❌ Seeding failed: {e}"


@app.route("/testdb")
def test_db():
    """Quick connectivity test."""
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT NOW();")
                result = cur.fetchone()
        return f"Database connection successful! Server time: {result[0]}"
    except Exception as e:
        return f"Database connection failed: {e}"


@app.route("/debug/stations")
def debug_stations():
    """List all stations currently in the database (admin only)."""
    if session.get("user_role") != "admin":
        abort(403)

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT stationid, stationname FROM stations ORDER BY stationid;")
            rows = cur.fetchall()

    if not rows:
        return "No stations found in the database."

    lines = [f"{sid}: {name}" for sid, name in rows]
    return "<br>".join(lines)


@app.route("/debug/add_stations")
def debug_add_stations():
    """Insert/update the default station rows directly from code (admin only)."""
    if session.get("user_role") != "admin":
        abort(403)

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

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for sid, sname in stations:
                # Assumes stationid is PRIMARY KEY or UNIQUE
                cur.execute(
                    """
                    INSERT INTO stations (stationid, stationname)
                    VALUES (%s, %s)
                    ON CONFLICT (stationid)
                    DO UPDATE SET stationname = EXCLUDED.stationname;
                    """,
                    (sid, sname),
                )
            conn.commit()

    return "Default stations inserted/updated.", 200


# Run setup once at import
init_database_if_needed()
ensure_default_admin()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
