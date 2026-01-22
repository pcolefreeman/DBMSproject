import re
from flask import Blueprint, render_template, request, redirect, url_for, session
from db_utils import get_db_connection, hash_password, verify_password

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        # User can type either "xx#####@georgiasouthern.edu" or just "xx#####"
        raw_email = request.form.get("email", "").strip().lower()

        # Always take only the part before '@'
        local_part = raw_email.split("@", 1)[0]

        # Force the domain
        email = f"{local_part}@georgiasouthern.edu"

        password = request.form.get("password", "")

        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT userid, name, role, passwordhash FROM users WHERE email = %s;",
                    (email,),
                )
                row = cur.fetchone()

        if row and verify_password(password, row[3] or ""):
            session["user_id"] = row[0]
            session["user_name"] = row[1]
            session["user_role"] = row[2]
            return redirect(url_for("dashboard"))

        # POST but invalid credentials
        return render_template("login.html", error="Invalid email or password")

    # GET: just show login page
    return render_template("login.html", error=None)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        raw_email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        # Basic required-field check first
        if not name or not raw_email or not password:
            return render_template("register.html", error="All fields are required")

        # Normalize: always use @georgiasouthern.edu
        local_part = raw_email.split("@", 1)[0]
        email = f"{local_part}@georgiasouthern.edu"

        # Build patterns based on the name initials
        initials = "".join(part[0].lower() for part in name.split() if part)

        # Ensuring that name is only first and last name
        if len(initials) != 2: 
            render_template("register.html", error= "Name should be in the form FirstName LastName")
            
        # Password: ≥12 chars, ≥1 uppercase, ≥3 digits, ≥1 special
        passwrd_pattern = r"^(?=.*[A-Z])(?=(?:.*\d){3,})(?=.*[^A-Za-z0-9]).{12,}$"

        # Email: initials + 5 digits + @georgiasouthern.edu
        email_pattern = rf"^{initials}\d{{5}}@georgiasouthern\.edu$"

        def is_valid_email(e: str) -> bool:
            return re.match(email_pattern, e) is not None

        def is_valid_password(pw: str) -> bool:
            return re.match(passwrd_pattern, pw) is not None

        if not is_valid_email(email):
            return render_template("register.html", error="Email ID is incorrect")

        if not is_valid_password(password):
            return render_template(
                "register.html",
                error=(
                    "Password must be at least 12 characters, include 1 uppercase letter, "
                    "3 digits, and 1 special character"
                ),
            )

        with get_db_connection() as conn:
            with conn.cursor() as cur:
                # Check for existing email
                cur.execute("SELECT 1 FROM users WHERE email = %s;", (email,))
                if cur.fetchone():
                    return render_template("register.html", error="Email already registered")

                hashed = hash_password(password)
                # All self-registered users are students by default
                cur.execute(
                    "INSERT INTO users (name, email, role, passwordhash) VALUES (%s, %s, %s, %s)",
                    (name, email, "student", hashed),
                )
                conn.commit()

        return redirect(url_for("auth.login"))

    # GET: show empty registration form
    return render_template("register.html", error=None)


@auth_bp.route("/logout")
def logout():
    session.pop("user_id", None)
    session.pop("user_name", None)
    session.pop("user_role", None)
    return redirect(url_for("auth.login"))
