from flask import Blueprint, render_template, request, redirect, url_for, session, flash, abort
from db_utils import get_db_connection

employee_bp = Blueprint("employee", __name__, url_prefix="/employee")

OPEN_STATUSES = ("PLACED", "IN_PROGRESS")
COMPLETE_STATUSES = ("READY", "PICKED_UP")


def _require_employee():
    """Ensure the user is logged in and is an employee."""
    if not session.get("user_id"):
        return redirect(url_for("auth.login"))

    role = session.get("user_role", "student")
    if role != "employee":
        abort(403)
    return None


def _get_orders_for_station(station_id, employee_userid):
    """Return open + completed orders for a single station, including line items."""
    open_orders = []
    completed_orders = []

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Check if this employee already has any order in progress (any station)
            cur.execute(
                """
                SELECT COUNT(*)
                FROM orders
                WHERE assignedemployeeuserid = %s
                  AND status = 'IN_PROGRESS';
                """,
                (employee_userid,),
            )
            has_in_progress = cur.fetchone()[0] > 0

            # Pull all orders for this station
            cur.execute(
                """
                SELECT
                  o.orderid,
                  o.userid,
                  stu.name AS student_name,
                  o.stationid,
                  s.stationname,
                  o.status,
                  o.orderplacedat,
                  o.orderstartedat,
                  o.orderreadyat,
                  o.orderpickedupat,
                  o.assignedemployeeuserid,
                  emp.name AS employee_name
                FROM orders o
                  JOIN stations s ON o.stationid = s.stationid
                  JOIN users stu ON o.userid = stu.userid
                  LEFT JOIN users emp ON o.assignedemployeeuserid = emp.userid
                WHERE o.stationid = %s
                ORDER BY o.orderplacedat ASC;
                """,
                (station_id,),
            )
            rows = cur.fetchall()

            orders = []
            for row in rows:
                order = {
                    "order_id": row[0],
                    "student_id": row[1],
                    "student_name": row[2],
                    "station_id": row[3],
                    "station_name": row[4],
                    "status": row[5],
                    "placed_at": row[6],
                    "started_at": row[7],
                    "ready_at": row[8],
                    "picked_up_at": row[9],
                    "assigned_employee_id": row[10],
                    "assigned_employee_name": row[11],
                }
                # Visibility / actions
                assigned_id = order["assigned_employee_id"]
                order["is_mine"] = assigned_id == employee_userid
                order["show_items"] = (assigned_id is None) or order["is_mine"]
                order["can_start"] = (
                    order["status"] == "PLACED"
                    and assigned_id is None
                    and not has_in_progress
                )
                order["can_complete"] = (
                    order["status"] == "IN_PROGRESS" and order["is_mine"]
                )
                orders.append(order)

            # Attach line items only for open orders (PLACED/IN_PROGRESS)
            open_ids = [o["order_id"] for o in orders if o["status"] in OPEN_STATUSES]
            if open_ids:
                placeholders = ", ".join(["%s"] * len(open_ids))
                cur.execute(
                    f"""
                    SELECT
                      oi.orderid,
                      m.itemname,
                      oi.quantity
                    FROM orderitems oi
                      JOIN menuitems m ON oi.itemid = m.itemid
                    WHERE oi.orderid IN ({placeholders})
                    ORDER BY oi.orderid, m.itemname;
                    """,
                    open_ids,
                )
                order_map = {o["order_id"]: o for o in orders}
                for order_id, itemname, qty in cur.fetchall():
                    order = order_map.get(order_id)
                    if order is not None:
                        order.setdefault("items", []).append(
                            {"name": itemname, "quantity": qty}
                        )

    # Split into open vs completed lists
    for o in orders:
        if o["status"] in OPEN_STATUSES:
            open_orders.append(o)
        elif o["status"] in COMPLETE_STATUSES:
            completed_orders.append(o)

    # Sort completed (most recent first) and cap to something reasonable
    completed_orders.sort(
        key=lambda o: (o["ready_at"] or o["placed_at"] or o["order_id"]), reverse=True
    )
    completed_orders = completed_orders[:20]

    return open_orders, completed_orders


@employee_bp.route("/menu", methods=["GET"])
def menu():
    """Employee station view: pick a station and see its orders."""
    result = _require_employee()
    if result:
        return result

    employee_userid = session["user_id"]

    # Get all stations to show in the grid
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT stationid, stationname FROM stations ORDER BY stationname;"
            )
            stations = cur.fetchall()

    if not stations:
        flash("No stations are configured in the system.")
        return render_template(
            "employee_menu.html",
            stations=[],
            selected_station_id=None,
            current_station_name=None,
            open_orders=[],
            completed_orders=[],
        )

    # Determine which station is currently selected
    station_id_param = request.args.get("station_id")
    if station_id_param is not None:
        try:
            selected_station_id = int(station_id_param)
        except ValueError:
            selected_station_id = stations[0][0]
    else:
        # Fall back to last chosen station in session or first station
        selected_station_id = session.get("employee_station_id", stations[0][0])

    # Make sure the chosen station actually exists in the list
    station_ids = [s[0] for s in stations]
    if selected_station_id not in station_ids:
        selected_station_id = stations[0][0]

    session["employee_station_id"] = selected_station_id
    current_station_name = next(
        (s[1] for s in stations if s[0] == selected_station_id), None
    )

    open_orders, completed_orders = _get_orders_for_station(
        selected_station_id, employee_userid
    )

    return render_template(
        "employee_menu.html",
        stations=stations,
        selected_station_id=selected_station_id,
        current_station_name=current_station_name,
        open_orders=open_orders,
        completed_orders=completed_orders,
    )


@employee_bp.route("/start_order", methods=["POST"])
def start_order():
    """Employee starts working an order (status: PLACED → IN_PROGRESS)."""
    result = _require_employee()
    if result:
        return result

    employee_userid = session["user_id"]
    order_id = request.form.get("order_id")
    if not order_id:
        flash("Missing order id.")
        return redirect(url_for("employee.menu"))

    try:
        order_id = int(order_id)
    except ValueError:
        flash("Invalid order id.")
        return redirect(url_for("employee.menu"))

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Ensure this user has a matching employees row to satisfy FK constraints.
            # This guards against older accounts created before employee syncing logic existed.
            cur.execute(
                """
                INSERT INTO employees (employeeuserid, jobtitle)
                VALUES (%s, %s)
                ON CONFLICT (employeeuserid) DO NOTHING;
                """,
                (employee_userid, 'Staff'),
            )

            # Lock the row to avoid race conditions
            cur.execute(
                """
                SELECT status, assignedemployeeuserid, stationid
                FROM orders
                WHERE orderid = %s
                FOR UPDATE;
                """,
                (order_id,),
            )
            row = cur.fetchone()
            if not row:
                flash("Order not found.")
                return redirect(url_for("employee.menu"))

            status, assigned_id, station_id = row

            # Check whether this employee already has another order in progress
            cur.execute(
                """
                SELECT orderid
                FROM orders
                WHERE assignedemployeeuserid = %s
                  AND status = 'IN_PROGRESS'
                  AND orderid <> %s
                LIMIT 1;
                """,
                (employee_userid, order_id),
            )
            other = cur.fetchone()

            if other:
                flash("You already have another order in progress. Complete it before starting a new one.")
            elif status != "PLACED" or assigned_id is not None:
                flash("This order cannot be started (already in progress or completed).")
            else:
                cur.execute(
                    """
                    UPDATE orders
                    SET status = 'IN_PROGRESS',
                        assignedemployeeuserid = %s,
                        orderstartedat = CURRENT_TIMESTAMP
                    WHERE orderid = %s;
                    """,
                    (employee_userid, order_id),
                )
                conn.commit()
                flash(f"Order #{order_id} started.")

    return redirect(url_for("employee.menu", station_id=station_id))



@employee_bp.route("/complete_order", methods=["POST"])
def complete_order():
    """Employee completes an order (status: IN_PROGRESS → READY)."""
    result = _require_employee()
    if result:
        return result

    employee_userid = session["user_id"]
    order_id = request.form.get("order_id")
    if not order_id:
        flash("Missing order id.")
        return redirect(url_for("employee.menu"))

    try:
        order_id = int(order_id)
    except ValueError:
        flash("Invalid order id.")
        return redirect(url_for("employee.menu"))

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Lock the row so that two employees cannot complete the same order concurrently
            cur.execute(
                """
                SELECT status, assignedemployeeuserid, stationid
                FROM orders
                WHERE orderid = %s
                FOR UPDATE;
                """,
                (order_id,),
            )
            row = cur.fetchone()
            if not row:
                flash("Order not found.")
                return redirect(url_for("employee.menu"))

            status, assigned_id, station_id = row

            if status != "IN_PROGRESS":
                flash("Only in-progress orders can be marked as ready.")
                return redirect(url_for("employee.menu", station_id=station_id))

            # If the order is assigned, only that employee may complete it
            if assigned_id is not None and assigned_id != employee_userid:
                flash("Only the assigned employee can complete this order.")
                return redirect(url_for("employee.menu", station_id=station_id))

            cur.execute(
                """
                UPDATE orders
                SET status = 'READY',
                    orderreadyat = CURRENT_TIMESTAMP
                WHERE orderid = %s;
                """,
                (order_id,),
            )
            conn.commit()
            flash(f"Order #{order_id} marked as ready.")

    return redirect(url_for("employee.menu", station_id=station_id))


@employee_bp.route("/verify_pickup", methods=["POST"])
def verify_pickup():
    """Employee verifies that a READY order marked by the student was picked up.
    This moves the order from READY to PICKED_UP.
    """
    result = _require_employee()
    if result:
        return result

    employee_userid = session["user_id"]
    order_id = request.form.get("order_id")
    if not order_id:
        flash("Missing order id.")
        return redirect(url_for("employee.menu"))

    try:
        order_id = int(order_id)
    except ValueError:
        flash("Invalid order id.")
        return redirect(url_for("employee.menu"))

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, orderpickedupat, stationid
                FROM orders
                WHERE orderid = %s
                FOR UPDATE;
                """
                ,
                (order_id,),
            )
            row = cur.fetchone()
            if not row:
                flash("Order not found.")
                return redirect(url_for("employee.menu"))

            status, picked_at, station_id = row

            if status != "READY":
                flash("Only READY orders can be verified as picked up.")
                return redirect(url_for("employee.menu", station_id=station_id))

            if picked_at is None:
                flash("The student has not marked this order as picked up yet.")
                return redirect(url_for("employee.menu", station_id=station_id))

            cur.execute(
                """
                UPDATE orders
                SET status = 'PICKED_UP'
                WHERE orderid = %s;
                """
                ,
                (order_id,),
            )
            conn.commit()
            flash(f"Order #{order_id} marked as picked up.")

    return redirect(url_for("employee.menu", station_id=station_id))
    employee_userid = session["user_id"]
    order_id = request.form.get("order_id")
    if not order_id:
        flash("Missing order id.")
        return redirect(url_for("employee.menu"))

    try:
        order_id = int(order_id)
    except ValueError:
        flash("Invalid order id.")
        return redirect(url_for("employee.menu"))

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, assignedemployeeuserid, stationid
                FROM orders
                WHERE orderid = %s
                FOR UPDATE;
                """,
                (order_id,),
            )
            row = cur.fetchone()
            if not row:
                flash("Order not found.")
                return redirect(url_for("employee.menu"))

            status, assigned_id, station_id = row

            if status != "IN_PROGRESS" or assigned_id != employee_userid:
                flash("You can only complete orders you have in progress.")
            else:
                cur.execute(
                    """
                    UPDATE orders
                    SET status = 'READY',
                        orderreadyat = CURRENT_TIMESTAMP
                    WHERE orderid = %s;
                    """,
                    (order_id,),
                )
                conn.commit()
                flash(f"Order #{order_id} marked as ready.")

    return redirect(url_for("employee.menu", station_id=station_id))
