import os, sys, sqlite3, secrets, socket, time, json, re, logging
from datetime import datetime, date
from decimal import Decimal, ROUND_HALF_UP
from functools import wraps
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, session, flash, g, abort, jsonify
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "database.db"

app = Flask(__name__)

# FIX #5: Require SECRET_KEY in production; warn in dev.
_secret = os.environ.get("ELITE_EATS_SECRET")
if not _secret:
    if os.environ.get("ELITE_EATS_ENV") == "production":
        raise RuntimeError("ELITE_EATS_SECRET must be set in production")
    _secret = secrets.token_hex(32)
    app.logger.warning("Using random SECRET_KEY — set ELITE_EATS_SECRET to persist sessions across restarts.")

app.config.update(
    SECRET_KEY=_secret,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=False,  # Local HTTP only. Set True behind HTTPS in production.
    PERMANENT_SESSION_LIFETIME=60 * 60 * 8,
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

CATEGORIES = ["Biryani", "Pizza", "Burger", "Chinese", "Snacks", "Drinks", "Dessert"]

# FIX #9: Minimal email validation regex.
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# FIX #17: Dummy hash so login is timing-safe even when the account doesn't exist.
_DUMMY_HASH = generate_password_hash("timing-equalizer-not-a-real-password")

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        # FIX: WAL for concurrent readers; safe/idempotent for local SQLite.
        g.db.execute("PRAGMA journal_mode = WAL")
    return g.db

@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()

def init_db():
    db = sqlite3.connect(DB_PATH)
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('customer','admin','owner')),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        active INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS foods (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        description TEXT DEFAULT '',
        category TEXT NOT NULL,
        price REAL NOT NULL CHECK(price >= 0),
        image_url TEXT DEFAULT '',
        available INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        customer_name TEXT NOT NULL,
        phone TEXT NOT NULL,
        address TEXT NOT NULL,
        total REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(user_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        food_id INTEGER,
        food_name TEXT NOT NULL,
        quantity INTEGER NOT NULL,
        unit_price REAL NOT NULL,
        FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE,
        FOREIGN KEY(food_id) REFERENCES foods(id) ON DELETE SET NULL
    );
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        amount REAL NOT NULL CHECK(amount >= 0),
        expense_date TEXT NOT NULL,
        created_by INTEGER,
        FOREIGN KEY(created_by) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS login_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL,
        attempted_at INTEGER NOT NULL,
        success INTEGER NOT NULL DEFAULT 0
    );
    """)
    count = db.execute("SELECT COUNT(*) FROM foods").fetchone()[0]
    if count == 0:
        demo = [
            ("Chicken Biryani", "Aromatic basmati rice with chicken and spices.", "Biryani", 189, "https://images.unsplash.com/photo-1563379091339-03246963d96c?w=700"),
            ("Classic Cheese Pizza", "Cheesy pizza with fresh vegetables.", "Pizza", 249, "https://images.unsplash.com/photo-1513104890138-7c749659a591?w=700"),
            ("Crispy Chicken Burger", "Crispy chicken, lettuce and house sauce.", "Burger", 149, "https://images.unsplash.com/photo-1568901346375-23c9450c58cd?w=700"),
            ("Veg Hakka Noodles", "Wok-tossed noodles with fresh vegetables.", "Chinese", 139, "https://images.unsplash.com/photo-1585032226651-759b368d7246?w=700"),
            ("French Fries", "Golden, crispy salted fries.", "Snacks", 89, "https://images.unsplash.com/photo-1573080496219-bb080dd4f877?w=700"),
            ("Cold Coffee", "Chilled creamy coffee.", "Drinks", 99, "https://images.unsplash.com/photo-1461023058943-07fcbe16d735?w=700"),
            ("Chocolate Brownie", "Rich chocolate brownie dessert.", "Dessert", 109, "https://images.unsplash.com/photo-1606313564200-e75d5e30476c?w=700"),
        ]
        db.executemany("INSERT INTO foods(name,description,category,price,image_url) VALUES(?,?,?,?,?)", demo)
    db.commit()
    db.close()

# FIX #15: Initialize schema at import so WSGI servers (gunicorn/uWSGI) also work.
init_db()

# ---------- helpers ----------

def _dec(v):
    """Convert a numeric value to a Decimal quantized to 2 places."""
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def _safe_next(target):
    """FIX #6: Validate a post-login redirect target — must be a relative path."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None

def current_user():
    if "user_id" not in session:
        return None
    return get_db().execute(
        "SELECT id,name,email,role,active FROM users WHERE id=?",
        (session["user_id"],)
    ).fetchone()

# ---------- request lifecycle ----------

@app.before_request
def load_user_and_csrf():
    g.user = current_user()
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    if request.method == "POST":
        token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not token or not secrets.compare_digest(token, session.get("csrf_token", "")):
            abort(400, "Invalid or missing security token. Refresh the page and try again.")

# FIX #8: Security headers on every response.
@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp

@app.context_processor
def inject_globals():
    return {"csrf_token": session.get("csrf_token", ""), "site_name": "ELITE EATS"}

# ---------- decorators ----------

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not g.user:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        if not g.user["active"]:
            session.clear()
            flash("This account is disabled. Contact the owner.", "danger")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

def roles_required(*roles):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return deco

# ---------- template filters ----------

def money(value):
    return f"₹{float(value):,.2f}"

@app.template_filter("money")
def money_filter(value):
    return money(value)

@app.template_filter("datetime")
def datetime_filter(value):
    return value[:16] if value else ""

# ---------- public routes ----------

@app.route("/")
def index():
    db = get_db()
    foods = db.execute("SELECT * FROM foods WHERE available=1 ORDER BY id DESC").fetchall()
    categories = db.execute("SELECT DISTINCT category FROM foods WHERE available=1 ORDER BY category").fetchall()
    return render_template("index.html", foods=foods, categories=categories)

@app.route("/menu")
def menu():
    category = request.args.get("category", "").strip()
    search = request.args.get("q", "").strip()
    sql = "SELECT * FROM foods WHERE available=1"
    args = []
    if category:
        sql += " AND category=?"; args.append(category)
    if search:
        sql += " AND (name LIKE ? OR description LIKE ?)"; args += [f"%{search}%", f"%{search}%"]
    db = get_db()
    foods = db.execute(sql + " ORDER BY name", args).fetchall()
    # FIX: use categories actually present in DB, fall back to CATEGORIES.
    db_cats = [r["category"] for r in db.execute("SELECT DISTINCT category FROM foods ORDER BY category").fetchall()]
    categories = db_cats or CATEGORIES
    return render_template("menu.html", foods=foods, category=category, q=search, categories=categories)

# ---------- auth ----------

@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        # FIX #9 & #12: proper email regex, consistent min-length of 12.
        if len(name) < 2 or not EMAIL_RE.match(email) or len(password) < 12:
            flash("Enter a valid name/email and a password of at least 12 characters.", "danger")
            return render_template("register.html")
        try:
            db = get_db()
            cur = db.execute(
                "INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,'customer')",
                (name, email, generate_password_hash(password))
            )
            db.commit()
            session.clear()
            session["user_id"] = cur.lastrowid
            session["csrf_token"] = secrets.token_urlsafe(32)
            session.permanent = True
            flash("Your account is ready. Welcome to Elite Eats!", "success")
            return redirect(url_for("index"))
        except sqlite3.IntegrityError:
            flash("That email is already registered.", "danger")
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard_router"))
    # FIX #6: read and validate next target.
    next_url = _safe_next(request.args.get("next") or request.form.get("next"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        db = get_db()
        now = int(time.time())
        db.execute("DELETE FROM login_attempts WHERE attempted_at < ?", (now - 3600,))
        # FIX #2: only count FAILED attempts for rate-limiting.
        attempts = db.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE email=? AND attempted_at>? AND success=0",
            (email, now - 900)
        ).fetchone()[0]
        if attempts >= 8:
            db.commit()
            flash("Too many attempts. Please wait 15 minutes before trying again.", "danger")
            return render_template("login.html", next=next_url)
        user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        # FIX #17: constant-time comparison even on miss.
        if user and user["active"]:
            ok = check_password_hash(user["password_hash"], password)
        else:
            check_password_hash(_DUMMY_HASH, password)
            ok = False
        db.execute("INSERT INTO login_attempts(email,attempted_at,success) VALUES(?,?,?)",
                   (email, now, int(ok)))
        if ok:
            # FIX #2: clear failed attempts on successful login.
            db.execute("DELETE FROM login_attempts WHERE email=?", (email,))
        db.commit()
        if ok:
            session.clear()
            session["user_id"] = user["id"]
            session["csrf_token"] = secrets.token_urlsafe(32)
            session.permanent = True
            flash("Login successful.", "success")
            # FIX #6: honour next_url.
            if next_url:
                return redirect(next_url)
            return redirect(url_for("dashboard_router"))
        flash("Incorrect email or password.", "danger")
    return render_template("login.html", next=next_url)

@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))

@app.route("/go")
@login_required
def dashboard_router():
    role = g.user["role"]
    return redirect(url_for({"owner":"owner_dashboard","admin":"admin_dashboard","customer":"my_orders"}[role]))

# ---------- cart / checkout ----------

@app.route("/cart")
def cart():
    return render_template("cart.html")

@app.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    if g.user["role"] != "customer":
        abort(403)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        raw_items = request.form.get("items_json", "[]")
        try:
            items = json.loads(raw_items)
        except Exception:
            items = []
        if len(name) < 2 or len(phone) < 8 or len(address) < 8 or not isinstance(items, list) or not items:
            flash("Please provide delivery details and add food to your cart.", "danger")
            return redirect(url_for("cart"))

        # FIX #14: merge duplicate food_ids so the per-food cap can't be bypassed.
        merged = {}
        for item in items[:30]:
            try:
                food_id, qty = int(item.get("id")), int(item.get("qty"))
            except Exception:
                continue
            if qty < 1:
                continue
            merged[food_id] = merged.get(food_id, 0) + qty
        merged = {k: min(v, 20) for k, v in merged.items()}

        db = get_db()
        validated, total = [], Decimal("0")
        for food_id, qty in merged.items():
            food = db.execute("SELECT * FROM foods WHERE id=? AND available=1", (food_id,)).fetchone()
            if food:
                # FIX #19: Decimal arithmetic for money.
                validated.append((food, qty))
                total += _dec(food["price"]) * qty
        if not validated:
            flash("Your cart is empty or contains unavailable items.", "danger")
            return redirect(url_for("cart"))

        total_q = _dec(total)
        cur = db.execute(
            "INSERT INTO orders(user_id,customer_name,phone,address,total) VALUES(?,?,?,?,?)",
            (g.user["id"], name, phone, address, float(total_q))
        )
        order_id = cur.lastrowid
        for food, qty in validated:
            db.execute(
                "INSERT INTO order_items(order_id,food_id,food_name,quantity,unit_price) VALUES(?,?,?,?,?)",
                (order_id, food["id"], food["name"], qty, float(_dec(food["price"])))
            )
        db.commit()

        # FIX #1: Post/Redirect/Get — never re-render after a POST.
        flash(f"Order #{order_id} placed successfully!", "success")
        session["last_order_id"] = order_id
        return redirect(url_for("order_detail", order_id=order_id))
    return redirect(url_for("cart"))

@app.route("/my-orders")
@roles_required("customer")
def my_orders():
    orders = get_db().execute(
        "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC", (g.user["id"],)
    ).fetchall()
    return render_template("my_orders.html", orders=orders)

@app.route("/order/<int:order_id>")
@login_required
def order_detail(order_id):
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not order:
        abort(404)
    if g.user["role"] == "customer" and order["user_id"] != g.user["id"]:
        abort(403)
    items = db.execute("SELECT * FROM order_items WHERE order_id=?", (order_id,)).fetchall()
    # FIX #1: template can use just_placed to render a "success" banner.
    just_placed = session.pop("last_order_id", None) == order_id
    return render_template("order_detail.html", order=order, items=items, just_placed=just_placed)

# ---------- admin ----------

@app.route("/admin")
@roles_required("admin", "owner")
def admin_dashboard():
    db = get_db()
    orders = db.execute(
        "SELECT o.*,u.email FROM orders o JOIN users u ON u.id=o.user_id ORDER BY o.id DESC LIMIT 100"
    ).fetchall()
    foods = db.execute("SELECT * FROM foods ORDER BY id DESC").fetchall()
    stats = {
        # FIX #4: localtime-aware date comparison.
        "today_orders": db.execute(
            "SELECT COUNT(*) FROM orders WHERE date(created_at,'localtime')=date('now','localtime')"
        ).fetchone()[0],
        "pending": db.execute("SELECT COUNT(*) FROM orders WHERE status='Pending'").fetchone()[0],
        "food_count": db.execute("SELECT COUNT(*) FROM foods").fetchone()[0],
        "customers": db.execute("SELECT COUNT(*) FROM users WHERE role='customer'").fetchone()[0],
    }
    db_cats = [r["category"] for r in db.execute("SELECT DISTINCT category FROM foods ORDER BY category").fetchall()]
    categories = db_cats or CATEGORIES
    return render_template("admin_dashboard.html", orders=orders, foods=foods, stats=stats, categories=categories)

@app.route("/admin/food/save", methods=["POST"])
@roles_required("admin", "owner")
def save_food():
    db = get_db()
    raw_food_id = request.form.get("food_id", "").strip()
    name = request.form.get("name", "").strip()
    desc = request.form.get("description", "").strip()
    category = request.form.get("category", "Snacks")
    image = request.form.get("image_url", "").strip()
    try:
        price = float(request.form.get("price", "0"))
    except ValueError:
        price = -1
    if not name or price < 0 or price > 100000 or category not in CATEGORIES:
        flash("Check food name, category and price.", "danger")
        return redirect(url_for("admin_dashboard"))
    if image and not (image.startswith("https://") or image.startswith("http://")):
        flash("Image URL must start with http:// or https://.", "danger")
        return redirect(url_for("admin_dashboard"))

    if raw_food_id:
        # FIX #3: guard int() conversion.
        try:
            food_id = int(raw_food_id)
        except ValueError:
            flash("Invalid food ID.", "danger")
            return redirect(url_for("admin_dashboard"))
        cur = db.execute(
            "UPDATE foods SET name=?,description=?,category=?,price=?,image_url=? WHERE id=?",
            (name, desc, category, price, image, food_id)
        )
        db.commit()
        # FIX #7: check rowcount.
        if cur.rowcount == 0:
            flash("Food item not found.", "danger")
            return redirect(url_for("admin_dashboard"))
    else:
        db.execute(
            "INSERT INTO foods(name,description,category,price,image_url) VALUES(?,?,?,?,?)",
            (name, desc, category, price, image)
        )
        db.commit()
    flash("Food item saved.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/food/<int:food_id>/availability", methods=["POST"])
@roles_required("admin", "owner")
def toggle_food(food_id):
    db = get_db()
    cur = db.execute(
        "UPDATE foods SET available=CASE available WHEN 1 THEN 0 ELSE 1 END WHERE id=?",
        (food_id,)
    )
    db.commit()
    # FIX #7
    if cur.rowcount == 0:
        flash("Food item not found.", "danger")
    else:
        flash("Food availability updated.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/order/<int:order_id>/status", methods=["POST"])
@roles_required("admin", "owner")
def update_order(order_id):
    status = request.form.get("status")
    allowed = ["Pending", "Accepted", "Preparing", "Out for delivery", "Delivered", "Cancelled"]
    if status not in allowed:
        abort(400)
    db = get_db()
    cur = db.execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))
    db.commit()
    # FIX #7
    if cur.rowcount == 0:
        flash(f"Order #{order_id} not found.", "danger")
    else:
        flash(f"Order #{order_id} updated.", "success")
    return redirect(url_for("admin_dashboard"))

# ---------- owner ----------

@app.route("/owner")
@roles_required("owner")
def owner_dashboard():
    db = get_db()
    # FIX #4: all date filters use localtime consistently.
    today_sales = db.execute(
        "SELECT COALESCE(SUM(total),0) FROM orders "
        "WHERE date(created_at,'localtime')=date('now','localtime') AND status!='Cancelled'"
    ).fetchone()[0]
    total_sales = db.execute(
        "SELECT COALESCE(SUM(total),0) FROM orders WHERE status!='Cancelled'"
    ).fetchone()[0]
    month_sales = db.execute(
        "SELECT COALESCE(SUM(total),0) FROM orders "
        "WHERE strftime('%Y-%m',created_at,'localtime')=strftime('%Y-%m','now','localtime') AND status!='Cancelled'"
    ).fetchone()[0]
    expenses = db.execute("SELECT COALESCE(SUM(amount),0) FROM expenses").fetchone()[0]
    order_count = db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    customers = db.execute("SELECT COUNT(*) FROM users WHERE role='customer'").fetchone()[0]
    best = db.execute(
        "SELECT food_name,SUM(quantity) qty FROM order_items "
        "JOIN orders ON orders.id=order_items.order_id "
        "WHERE orders.status!='Cancelled' GROUP BY food_name ORDER BY qty DESC LIMIT 5"
    ).fetchall()
    recent = db.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 10").fetchall()
    admins = db.execute(
        "SELECT id,name,email,active,created_at FROM users WHERE role='admin' ORDER BY id DESC"
    ).fetchall()
    # 7 daily buckets ending today (inclusive).
    sales_days = db.execute(
        "SELECT date(created_at,'localtime') day, SUM(total) total FROM orders "
        "WHERE status!='Cancelled' AND created_at >= datetime('now','-6 days') "
        "GROUP BY date(created_at,'localtime') ORDER BY day"
    ).fetchall()
    return render_template("owner_dashboard.html", today_sales=today_sales, total_sales=total_sales,
                           month_sales=month_sales, expenses=expenses, profit=total_sales-expenses,
                           order_count=order_count, customers=customers, best=best, recent=recent,
                           admins=admins, sales_days=sales_days)

@app.route("/owner/expense", methods=["POST"])
@roles_required("owner")
def add_expense():
    title = request.form.get("title", "").strip()
    try:
        amount = float(request.form.get("amount", "0"))
    except ValueError:
        amount = -1
    if not title or amount < 0 or amount > 10000000:
        flash("Enter a valid expense and amount.", "danger")
    else:
        db = get_db()
        db.execute(
            "INSERT INTO expenses(title,amount,expense_date,created_by) VALUES(?,?,?,?)",
            (title, amount, request.form.get("expense_date") or date.today().isoformat(), g.user["id"])
        )
        db.commit()
        flash("Expense added.", "success")
    return redirect(url_for("owner_dashboard"))

@app.route("/owner/admin/<int:user_id>/toggle", methods=["POST"])
@roles_required("owner")
def toggle_admin(user_id):
    db = get_db()
    cur = db.execute(
        "UPDATE users SET active=CASE active WHEN 1 THEN 0 ELSE 1 END WHERE id=? AND role='admin'",
        (user_id,)
    )
    db.commit()
    # FIX #7
    if cur.rowcount == 0:
        flash("Admin not found.", "danger")
    else:
        flash("Admin access updated.", "success")
    return redirect(url_for("owner_dashboard"))

# ---------- misc / errors ----------

@app.route("/health")
def health():
    return jsonify(status="ok", app="ELITE EATS")

@app.errorhandler(400)
def bad_request(e):
    # FIX #13: surface the CSRF/abort message to the user.
    msg = getattr(e, "description", "Bad request.")
    return render_template("error.html", code=400, message=msg), 400

@app.errorhandler(403)
def forbidden(e):
    return render_template("error.html", code=403, message="You do not have permission to access this page."), 403

@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", code=404, message="The page you requested was not found."), 404

# ---------- CLI ----------

def create_users():
    import getpass
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    print("\nELITE EATS — Initial account setup")
    for role in ("owner", "admin"):
        print(f"\nCreate {role.upper()} account")
        name = input(f"{role.title()} name: ").strip()
        email = input(f"{role.title()} email: ").strip().lower()
        while True:
            password = getpass.getpass("Password (minimum 12 characters): ")
            confirm = getpass.getpass("Confirm password: ")
            if len(password) >= 12 and password == confirm:
                break
            print("Passwords must match and contain at least 12 characters.")
        existing = db.execute("SELECT id, role FROM users WHERE email=?", (email,)).fetchone()
        # FIX #10: refuse to silently elevate an existing user with a different role.
        if existing and existing["role"] != role:
            print(f"ERROR: email {email} is already registered as '{existing['role']}'. "
                  f"Refusing to change role to '{role}'. Use a different email.")
            db.close()
            return
        if existing:
            db.execute("UPDATE users SET name=?,password_hash=?,active=1 WHERE email=?",
                       (name, generate_password_hash(password), email))
        else:
            db.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,?)",
                       (name, email, generate_password_hash(password), role))
        db.commit()
        print(f"{role.title()} account saved.")
    db.close()
    print("\nSetup complete. Keep these passwords private.")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "create-users":
        create_users()
    else:
        host = "0.0.0.0"
        print("\nELITE EATS server starting...")
        print("Laptop: http://127.0.0.1:5000")
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            print("Wi-Fi/LAN: http://" + s.getsockname()[0] + ":5000")
            s.close()
        except Exception:
            print("Find your laptop IPv4 address using ipconfig (Windows) or ifconfig/ip addr.")
        print("Use only on your trusted private Wi-Fi. Do not expose this development server to the public internet.")
        app.run(host=host, port=5000, debug=False)