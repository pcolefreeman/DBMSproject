from flask import Blueprint, render_template, request, redirect, url_for, session, flash, abort, jsonify
from db_utils import get_db_connection

student_bp = Blueprint("student", __name__, url_prefix="/student")

# Order statuses that count as "current" and block starting a new order
CURRENT_STATUSES = ("PLACED", "IN_PROGRESS", "READY")
DRAFT_SESSION_KEY = "student_order_draft"


def _require_student():
    """Ensure the user is logged in and is a student."""
    if not session.get("user_id"):
        return redirect(url_for("auth.login"))

    role = session.get("user_role", "student")
    if role != "student":
        abort(403)
    return None


def _get_orders_for_user(user_id):
    """Return (current_orders, previous_orders)."""
    current_orders = []
    previous_orders = []

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Get all orders for this user, newest first
            cur.execute(
                """
                SELECT
                  o.orderid,
                  o.stationid,
                  s.stationname,
                  o.status,
                  o.orderplacedat,
                  o.orderpickedupat
                FROM orders o
                  JOIN stations s ON o.stationid = s.stationid
                WHERE o.userid = %s
                ORDER BY o.orderplacedat DESC;
                """,
                (user_id,),
            )
            rows = cur.fetchall()

            # Split into current vs previous
            for row in rows:
                order = {
                    "order_id": row[0],
                    "station_id": row[1],
                    "station_name": row[2],
                    "status": row[3],
                    "placed_at": row[4],
                    "picked_up_at": row[5],
                }
                if order["status"] in CURRENT_STATUSES:
                    current_orders.append(order)
                else:
                    previous_orders.append(order)

            # Keep only the 5 most recent previous orders
            if len(previous_orders) > 5:
                previous_orders = previous_orders[:5]

            # Attach line items for all orders we're going to show
            all_orders = current_orders + previous_orders
            if all_orders:
                order_map = {o["order_id"]: o for o in all_orders}
                order_ids = list(order_map.keys())
                placeholders = ", ".join(["%s"] * len(order_ids))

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
                    order_ids,
                )

                for order_id, itemname, qty in cur.fetchall():
                    order = order_map[order_id]
                    order.setdefault("items", []).append(
                        {"name": itemname, "quantity": qty}
                    )

    return current_orders, previous_orders


def _get_draft():
    """Return the current draft order from the session, or None."""
    draft = session.get(DRAFT_SESSION_KEY)
    if not draft:
        return None

    station_id = draft.get("station_id")
    item_ids = draft.get("item_ids", [])

    if station_id is None:
        return None

    try:
        station_id = int(station_id)
        item_ids = [int(i) for i in item_ids]
    except (TypeError, ValueError):
        return None

    return {"station_id": station_id, "item_ids": item_ids}


def _save_draft(station_id, item_ids):
    session[DRAFT_SESSION_KEY] = {
        "station_id": int(station_id),
        "item_ids": [int(i) for i in item_ids],
    }


def _clear_draft():
    session.pop(DRAFT_SESSION_KEY, None)


@student_bp.route("/menu")
def menu():
    # Require login + correct role
    result = _require_student()
    if result:
        return result

    user_id = session["user_id"]

    # Load all stations for the selector at the top
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT stationid, stationname FROM stations ORDER BY stationname;"
            )
            stations = cur.fetchall()

    current_orders, previous_orders = _get_orders_for_user(user_id)
    has_blocking_order = bool(current_orders)

    draft = _get_draft()
    draft_station_id = draft["station_id"] if draft else None
    draft_item_ids = set(draft["item_ids"]) if draft else set()
    draft_station_name = None
    menu_items = []
    draft_items = []

    # If the user now has a real active order, discard any stale draft
    if has_blocking_order and draft:
        _clear_draft()
        draft = None
        draft_station_id = None
        draft_item_ids = set()

    # If we have a draft (no active order yet), load menu + item details
    if draft and not has_blocking_order:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                # Station name
                cur.execute(
                    "SELECT stationname FROM stations WHERE stationid = %s;",
                    (draft_station_id,),
                )
                row = cur.fetchone()
                draft_station_name = row[0] if row else "Unknown station"

                # All available items for this station
                cur.execute(
                    '''
                    SELECT
                      m.itemid,
                      m.itemname,
                      m.isavailable,
                      m.expectedretrievalseconds,
                      m.difficultyrank,
                      s.stationname,
                      s.stationid
                    FROM menuitems m
                    JOIN stations s ON m.stationid = s.stationid
                    WHERE m.isavailable = TRUE
                      AND m.stationid = %s
                    ORDER BY m.itemname;
                    ''',
                    (draft_station_id,),
                )
                menu_items = cur.fetchall()

                # Build the "your order so far" list from the selected IDs
                if draft_item_ids:
                    for mi in menu_items:
                        if mi[0] in draft_item_ids:
                            draft_items.append(mi)

    return render_template(
        "student_menu.html",
        stations=stations,
        current_orders=current_orders,
        previous_orders=previous_orders,
        has_blocking_order=has_blocking_order,
        draft_station_id=draft_station_id,
        draft_station_name=draft_station_name,
        menu_items=menu_items,
        draft_item_ids=draft_item_ids,
        draft_items=draft_items,
    )


@student_bp.route("/start_order", methods=["POST"])
def start_order():
    result = _require_student()
    if result:
        return result

    user_id = session["user_id"]
    station_id = request.form.get("station_id")

    if not station_id:
        flash("No station selected.")
        return redirect(url_for("student.menu"))

    try:
        station_id = int(station_id)
    except ValueError:
        flash("Invalid station.")
        return redirect(url_for("student.menu"))

    # If the user already has a real order in progress, they can't start another
    current_orders, _ = _get_orders_for_user(user_id)
    if current_orders:
        flash("You already have an active order. You can't start another until it is completed.")
        return redirect(url_for("student.menu"))

    draft = _get_draft()
    if draft and draft["station_id"] != station_id:
        flash("You already have an order in progress. Cancel it before starting a new one.")
        return redirect(url_for("student.menu"))

    # Ensure the station exists
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT stationid FROM stations WHERE stationid = %s;",
                (station_id,),
            )
            if not cur.fetchone():
                flash("Selected station does not exist.")
                return redirect(url_for("student.menu"))

    # Start or reset the draft
    _save_draft(station_id, draft["item_ids"] if draft else [])
    flash("Order started. Add items from this station.")
    return redirect(url_for("student.menu"))


@student_bp.route("/add_item", methods=["POST"])
def add_item():
    result = _require_student()
    if result:
        return result

    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    draft = _get_draft()
    if not draft:
        message = "You don't have an order in progress. Start an order first."
        if is_ajax:
            return jsonify(success=False, message=message), 400
        flash(message)
        return redirect(url_for("student.menu"))

    item_id = request.form.get("item_id")
    if not item_id:
        message = "No item specified."
        if is_ajax:
            return jsonify(success=False, message=message), 400
        flash(message)
        return redirect(url_for("student.menu"))

    try:
        item_id = int(item_id)
    except ValueError:
        message = "Invalid item."
        if is_ajax:
            return jsonify(success=False, message=message), 400
        flash(message)
        return redirect(url_for("student.menu"))

    station_id = draft["station_id"]
    item_ids = set(draft["item_ids"])

    # Only allow one of each item and only from the same station
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT stationid
                FROM menuitems
                WHERE itemid = %s AND isavailable = TRUE;
                """,
                (item_id,),
            )
            row = cur.fetchone()
            if not row or row[0] != station_id:
                message = "You can only add available items from your selected station."
                if is_ajax:
                    return jsonify(success=False, message=message), 400
                flash(message)
                return redirect(url_for("student.menu"))

    if item_id in item_ids:
        message = "That item is already in your order."
        if is_ajax:
            return jsonify(success=False, message=message), 400
        flash(message)
        return redirect(url_for("student.menu"))

    item_ids.add(item_id)
    _save_draft(station_id, item_ids)

    if is_ajax:
        draft_html, menu_html = _build_draft_fragments()
        return jsonify(
            success=True,
            message="Item added to your order.",
            draft_html=draft_html,
            menu_html=menu_html,
        )

    flash("Item added to your order.")
    return redirect(url_for("student.menu"))


@student_bp.route("/remove_item", methods=["POST"])
def remove_item():
    result = _require_student()
    if result:
        return result

    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    draft = _get_draft()
    if not draft:
        message = "You don't have an order in progress."
        if is_ajax:
            return jsonify(success=False, message=message), 400
        flash(message)
        return redirect(url_for("student.menu"))

    item_id = request.form.get("item_id")
    if not item_id:
        message = "No item specified."
        if is_ajax:
            return jsonify(success=False, message=message), 400
        return redirect(url_for("student.menu"))

    try:
        item_id = int(item_id)
    except ValueError:
        message = "Invalid item."
        if is_ajax:
            return jsonify(success=False, message=message), 400
        return redirect(url_for("student.menu"))

    station_id = draft["station_id"]
    item_ids = set(draft["item_ids"])
    if item_id in item_ids:
        item_ids.remove(item_id)
        _save_draft(station_id, item_ids)

    if is_ajax:
        draft_html, menu_html = _build_draft_fragments()
        return jsonify(
            success=True,
            message="Item removed from your order.",
            draft_html=draft_html,
            menu_html=menu_html,
        )

    flash("Item removed from your order.")
    return redirect(url_for("student.menu"))


def _build_draft_fragments():
    """
    Helper used by AJAX endpoints to rebuild the "Your order so far"
    and "Menu items" HTML snippets.
    """
    draft = _get_draft()

    # If the draft disappeared, return empty fragments
    if not draft:
        draft_html = render_template(
            "_student_draft_table.html",
            draft_items=[],
        )
        menu_html = render_template(
            "_student_menu_table.html",
            menu_items=[],
            draft_item_ids=set(),
        )
        return draft_html, menu_html

    draft_station_id = draft["station_id"]
    draft_item_ids = set(draft["item_ids"])
    draft_items = []
    menu_items = []

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                  m.itemid,
                  m.itemname,
                  m.isavailable,
                  m.expectedretrievalseconds,
                  m.difficultyrank,
                  s.stationname,
                  s.stationid
                FROM menuitems m
                  JOIN stations s ON m.stationid = s.stationid
                WHERE m.isavailable = TRUE
                  AND m.stationid = %s
                ORDER BY m.itemname;
                """,
                (draft_station_id,),
            )
            menu_items = cur.fetchall()

    for mi in menu_items:
        if mi[0] in draft_item_ids:
            draft_items.append(mi)

    draft_html = render_template(
        "_student_draft_table.html",
        draft_items=draft_items,
    )
    menu_html = render_template(
        "_student_menu_table.html",
        menu_items=menu_items,
        draft_item_ids=draft_item_ids,
    )
    return draft_html, menu_html


@student_bp.route("/cancel_order", methods=["POST"])
def cancel_order():
    """Cancel the in-progress draft order (before it is placed)."""
    result = _require_student()
    if result:
        return result

    _clear_draft()
    flash("Order cancelled. You can start a new order from any station.")
    return redirect(url_for("student.menu"))


@student_bp.route("/cancel_placed_order", methods=["POST"])
def cancel_placed_order():
    """Allow a student to cancel an already placed order that is still in PLACED status."""
    result = _require_student()
    if result:
        return result

    user_id = session["user_id"]
    order_id = request.form.get("order_id")

    if not order_id:
        return redirect(url_for("student.menu"))

    try:
        order_id = int(order_id)
    except ValueError:
        flash("Invalid order.")
        return redirect(url_for("student.menu"))

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE orders
                SET status = 'CANCELLED'
                WHERE orderid = %s AND userid = %s AND status = 'PLACED';
                """,
                (order_id, user_id),
            )
            if cur.rowcount == 0:
                flash("This order can no longer be cancelled.")
            else:
                flash("Your order has been cancelled.")

        conn.commit()

    return redirect(url_for("student.menu"))


@student_bp.route("/finish_order", methods=["POST"])
def finish_order():
    """Convert the draft into a real PLACED order with items."""
    result = _require_student()
    if result:
        return result

    user_id = session["user_id"]
    draft = _get_draft()
    if not draft:
        flash("No order in progress.")
        return redirect(url_for("student.menu"))

    station_id = draft["station_id"]
    item_ids = list(dict.fromkeys(draft["item_ids"]))  # unique, preserve order

    if not item_ids:
        flash("Your order is empty. Add at least one item or cancel the order.")
        return redirect(url_for("student.menu"))

    # Make sure the user still doesn't have another active order
    current_orders, _ = _get_orders_for_user(user_id)
    if current_orders:
        flash("You already have an active order. You can't place another.")
        _clear_draft()
        return redirect(url_for("student.menu"))

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Ensure station still exists
            cur.execute(
                "SELECT stationid FROM stations WHERE stationid = %s;",
                (station_id,),
            )
            if not cur.fetchone():
                flash("Station no longer exists.")
                conn.rollback()
                _clear_draft()
                return redirect(url_for("student.menu"))

            # Create the order as PLACED
            cur.execute(
                '''
                INSERT INTO orders (userid, stationid, status)
                VALUES (%s, %s, 'PLACED')
                RETURNING orderid;
                ''',
                (user_id, station_id),
            )
            order_id = cur.fetchone()[0]

            # Insert one of each item into OrderItems
            for item_id in item_ids:
                cur.execute(
                    '''
                    INSERT INTO orderitems (orderid, itemid, quantity)
                    VALUES (%s, %s, 1);
                    ''',
                    (order_id, item_id),
                )

        conn.commit()

    _clear_draft()
    flash("Your order has been placed. It now appears in your current orders.")
    return redirect(url_for("student.menu"))


@student_bp.route("/mark_picked_up", methods=["POST"])
def mark_picked_up():
    """Student marks a READY order as picked up.
    This sets orderpickedupat but does not change the status; an employee must
    later verify pickup to move the order to PICKED_UP.
    """
    result = _require_student()
    if result:
        return result

    user_id = session["user_id"]
    order_id = request.form.get("order_id")
    if not order_id:
        flash("Missing order id.")
        return redirect(url_for("student.menu"))

    try:
        order_id = int(order_id)
    except ValueError:
        flash("Invalid order id.")
        return redirect(url_for("student.menu"))

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, orderpickedupat
                FROM orders
                WHERE orderid = %s AND userid = %s
                FOR UPDATE;
                """,
                (order_id, user_id),
            )
            row = cur.fetchone()
            if not row:
                flash("Order not found.")
                return redirect(url_for("student.menu"))

            status, picked_at = row

            if status != "READY":
                flash("This order is not ready for pickup.")
                return redirect(url_for("student.menu"))

            if picked_at is not None:
                flash("You have already marked this order as picked up.")
                return redirect(url_for("student.menu"))

            cur.execute(
                """
                UPDATE orders
                SET orderpickedupat = CURRENT_TIMESTAMP
                WHERE orderid = %s;
                """,
                (order_id,),
            )
        conn.commit()

    flash("Order marked as picked up. A staff member will verify it shortly.")
    return redirect(url_for("student.menu"))

