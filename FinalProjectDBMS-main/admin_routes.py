from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify
from datetime import date, datetime
from db_utils import get_db_connection

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/performance")
def admin_performance():
    if session.get("user_role") != "admin":
        return redirect(url_for("dashboard"))

    day_str = request.args.get("day")
    if day_str:
        try:
            score_day = datetime.strptime(day_str, "%Y-%m-%d").date()
        except ValueError:
            score_day = date.today()
    else:
        score_day = date.today()

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                # Recompute the employee scores for this day
                cur.execute("SELECT compute_employee_scores(%s);", (score_day,))

                # Employee leaderboard
                cur.execute(
                    """
                    SELECT
                      esd.emp_id,
                      u.name AS employee_name,
                      esd.orders_completed,
                      ROUND(esd.avg_speed_idx::NUMERIC, 3) AS avg_speed_idx,
                      ROUND(esd.on_time_rate * 100, 1)     AS on_time_pct,
                      esd.avg_start_lag_sec,
                      esd.perf_score
                    FROM employee_scores_daily esd
                    LEFT JOIN users u ON u.userid = esd.emp_id
                    WHERE esd.work_day = %s
                    ORDER BY esd.perf_score DESC, esd.orders_completed DESC;
                    """,
                    (score_day,),
                )
                rows = cur.fetchall()

                # Station performance for this day
                cur.execute(
                    """
                    SELECT
                      s.stationid,
                      s.stationname,
                      ROUND(
                        AVG(
                          EXTRACT(EPOCH FROM (o.orderreadyat - o.orderstartedat))
                          / NULLIF(expected_by_order.expected_seconds, 0)
                        )::NUMERIC,
                        2
                      ) AS avg_actual_over_expected,
                      COUNT(*) AS n_orders
                    FROM orders o
                    JOIN stations s
                      ON s.stationid = o.stationid
                    LEFT JOIN (
                      SELECT
                        oi.orderid,
                        SUM(mi.expectedretrievalseconds * oi.quantity) AS expected_seconds
                      FROM orderitems oi
                      JOIN menuitems mi
                        ON mi.itemid = oi.itemid
                      GROUP BY oi.orderid
                    ) AS expected_by_order
                      ON expected_by_order.orderid = o.orderid
                    WHERE
                      DATE(o.orderplacedat) = %s
                      AND o.status IN ('READY','PICKED_UP')
                      AND o.orderstartedat IS NOT NULL
                      AND o.orderreadyat   IS NOT NULL
                      AND expected_by_order.expected_seconds IS NOT NULL
                    GROUP BY s.stationid, s.stationname
                    ORDER BY s.stationid;
                    """,
                    (score_day,),
                )
                station_rows = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin_performance.html",
        scores=rows,
        station_scores=station_rows,
        score_day=score_day.isoformat(),
    )


@admin_bp.route("/users", methods=["GET", "POST"])
def admin_users():
    if session.get("user_role") != "admin":
        return redirect(url_for("dashboard"))

    message = None
    error = None

    if request.method == "POST":
        action = request.form.get("action")
        conn = get_db_connection()
        try:
            with conn:
                with conn.cursor() as cur:
                    if action == "update_role":
                        user_id = request.form.get("user_id")
                        new_role = request.form.get("role", "student")
                        if new_role not in ("student", "employee", "admin"):
                            error = "Invalid role selected."
                        else:
                            cur.execute(
                                "UPDATE users SET role = %s WHERE userid = %s;",
                                (new_role, user_id),
                            )
                            message = "User role updated."

                    elif action == "delete_user":
                        user_id = request.form.get("user_id", type=int)
                        if user_id is None:
                            error = "Missing user id."
                        else:
                            cur.execute(
                                """
                                SELECT COUNT(*)
                                FROM orders
                                WHERE assignedemployeeuserid = %s
                                  AND status = 'IN_PROGRESS';
                                """,
                                (user_id,),
                            )
                            count_row = cur.fetchone()
                            active_in_progress = count_row[0] if count_row else 0

                            if active_in_progress > 0:
                                error = "Cannot delete an employee while they have an in-progress order assigned."
                            else:
                                cur.execute(
                                    """
                                    UPDATE users
                                    SET name = 'Deleted User',
                                        email = CONCAT('deleted_', userid, '@georgiasouthern.edu'),
                                        role = 'student',
                                        passwordhash = ''
                                    WHERE userid = %s;
                                    """,
                                    (user_id,),
                                )
                                cur.execute("DELETE FROM worksat WHERE employeeuserid = %s;", (user_id,))
                                cur.execute("DELETE FROM employees WHERE employeeuserid = %s;", (user_id,))
                                message = "User data scrubbed and employee records removed."
        finally:
            conn.close()

    search_query = request.args.get("q", "").strip()
    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                if search_query:
                    like_pattern = f"%{search_query.lower()}%"
                    cur.execute(
                        """
                        SELECT userid, name, email, role
                        FROM users
                        WHERE name <> 'Deleted User'
                          AND (LOWER(name) LIKE %s OR LOWER(email) LIKE %s)
                        ORDER BY userid;
                        """,
                        (like_pattern, like_pattern),
                    )
                else:
                    cur.execute(
                        "SELECT userid, name, email, role FROM users WHERE name <> 'Deleted User' ORDER BY userid;"
                    )
                users = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin_users.html",
        users=users,
        message=message,
        error=error,
        search_query=search_query,
    )

@admin_bp.route("/CreateUser", methods=["GET", "POST"])
def create_user():
    if session.get("user_role") != "admin":
        return redirect(url_for("dashboard"))

    message = None
    error = None

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", "student")
        password = request.form.get("password", "")

        conn = get_db_connection()
        try:
            with conn:
                with conn.cursor() as cur:
                    if not name or not email or not password:
                        error = "All fields are required to create a user."
                    elif role not in ("student", "employee", "admin"):
                        error = "Invalid role selected."
                    else:
                        cur.execute("SELECT 1 FROM users WHERE email = %s;", (email,))
                        if cur.fetchone():
                            error = "Email already exists."
                        else:
                            from db_utils import hash_password
                            hashed = hash_password(password)
                            cur.execute(
                                "INSERT INTO users (name, email, role, passwordhash) VALUES (%s, %s, %s, %s);",
                                (name, email, role, hashed),
                            )
                            message = "User created."
        finally:
            conn.close()

    return render_template("admin_CreateUser.html", message=message, error=error)

@admin_bp.route("/menu", methods=["GET", "POST"])
def admin_menu():
    if session.get("user_role") != "admin":
        return redirect(url_for("dashboard"))

    message = None
    error = None

    # Handle any non-AJAX form submissions (kept for backwards compatibility)
    if request.method == "POST":
        action = request.form.get("action")

        # Simple POST fallback to toggle availability without JavaScript
        if action == "toggle_availability":
            item_id = request.form.get("item_id", type=int)
            new_status_str = request.form.get("new_status")

            if item_id is None or new_status_str is None:
                error = "Missing parameters for availability toggle."
            else:
                new_status = str(new_status_str).lower() == "true"
                conn = get_db_connection()
                try:
                    with conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                "UPDATE menuitems SET isavailable = %s WHERE itemid = %s;",
                                (new_status, item_id),
                            )
                            message = "Item availability updated."
                except Exception:
                    # Do not leak DB details, just show a generic error
                    error = "Failed to update item availability."
                finally:
                    conn.close()

        # Create a brand‑new menu item
        elif action == "create_item":
            station_id = request.form.get("station_id", type=int)
            item_name = request.form.get("item_name", "").strip()
            # Checkbox is present only when checked
            is_available_flag = request.form.get("is_available") is not None

            if not station_id or not item_name:
                error = "Station and item name are required to create a new menu item."
            else:
                conn = get_db_connection()
                try:
                    with conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                """INSERT INTO menuitems (stationid, itemname, isavailable)
                                VALUES (%s, %s, %s);""",
                                (station_id, item_name, is_available_flag),
                            )
                            message = "Menu item created successfully."
                except Exception:
                    # Again, avoid surfacing internal DB details
                    error = "Failed to create new menu item."
                finally:
                    conn.close()

    # Read station filter from query string
    selected_station_raw = request.args.get("station_id", "").strip()
    selected_station = None
    if selected_station_raw:
        try:
            selected_station = int(selected_station_raw)
        except ValueError:
            # Ignore bad values and just show all stations
            selected_station = None

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                # Load list of stations
                cur.execute(
                    "SELECT stationid, stationname FROM stations ORDER BY stationid;"
                )
                stations = cur.fetchall()

                # Load menu items, optionally filtered by station
                if selected_station is not None:
                    cur.execute(
                        """
                        SELECT mi.itemid,
                               s.stationname,
                               mi.itemname,
                               mi.isavailable
                        FROM menuitems mi
                        JOIN stations s ON s.stationid = mi.stationid
                        WHERE mi.stationid = %s
                        ORDER BY mi.itemname;
                        """,
                        (selected_station,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT mi.itemid,
                               s.stationname,
                               mi.itemname,
                               mi.isavailable
                        FROM menuitems mi
                        JOIN stations s ON s.stationid = mi.stationid
                        ORDER BY s.stationname, mi.itemname;
                        """
                    )
                menuitems = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin_menu.html",
        menuitems=menuitems,
        stations=stations,
        selected_station=selected_station,
        message=message,
        error=error,
    )

@admin_bp.route("/menu/toggle", methods=["POST"])
def toggle_menu_item():
    """AJAX endpoint to toggle menu item availability without reloading the page."""
    if session.get("user_role") != "admin":
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    item_id = request.form.get("item_id", type=int)
    new_status_str = request.form.get("new_status")

    if item_id is None or new_status_str is None:
        return jsonify({"success": False, "error": "Missing parameters"}), 400

    new_status = str(new_status_str).lower() == "true"

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE menuitems SET isavailable = %s WHERE itemid = %s;",
                    (new_status, item_id),
                )
    except Exception:
        # Do not leak internal DB details to the client
        return jsonify({"success": False, "error": "Failed to update item."}), 500
    finally:
        conn.close()

    return jsonify({"success": True, "item_id": item_id, "new_status": new_status})

@admin_bp.route("/menu/delete", methods=["POST"])
def delete_menu_item():
    """AJAX endpoint to delete a menu item permanently."""
    if session.get("user_role") != "admin":
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    item_id = request.form.get("item_id", type=int)
    if item_id is None:
        return jsonify({"success": False, "error": "Missing item id"}), 400

    conn = get_db_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                # First remove dependent orderitems rows
                cur.execute("DELETE FROM orderitems WHERE itemid = %s;", (item_id,))
                # Then delete the menu item itself
                cur.execute("DELETE FROM menuitems WHERE itemid = %s;", (item_id,))
    except Exception as e:
        print("Error deleting menu item:", e)  # helpful for Render logs
        return jsonify({"success": False, "error": "Failed to delete item."}), 500
    finally:
        conn.close()

    return jsonify({"success": True, "item_id": item_id})
    
