from datetime import datetime, date, timedelta
import os
import sqlite3
import json
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import uuid
import urllib.request
import urllib.error
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_from_directory

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-this-secret-key")
app.config.update(
    SESSION_COOKIE_NAME="pixora_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_PATH="/",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0").lower() in ("1", "true", "yes"),
    SESSION_REFRESH_EACH_REQUEST=True,
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)
# Keep the signing key stable between reloads/restarts. Set SECRET_KEY in production
# (for example, as a persistent Render environment variable) and never rotate it
# during normal deployments, otherwise existing browser sessions cannot be decoded.

DATABASE = os.environ.get("DATABASE_PATH", os.path.join(os.path.dirname(__file__), "capturemoments.db"))
UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(os.path.dirname(__file__), "static", "uploads"))
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

def get_db():
    # Wait briefly for another request to finish its SQLite transaction.
    connection = sqlite3.connect(DATABASE, timeout=20)
    connection.execute("PRAGMA busy_timeout = 20000")
    connection.row_factory = sqlite3.Row
    return connection

def init_db():
    with get_db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS photographer_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
            bio TEXT DEFAULT '', phone TEXT DEFAULT '', location TEXT DEFAULT '',
            specialization TEXT DEFAULT '', photo TEXT DEFAULT '', portfolio TEXT DEFAULT '[]',
            slots TEXT DEFAULT '[]', qr_code TEXT DEFAULT ''
        )""")
        # Safely add the slots column to databases created by an older version.
        columns = {row['name'] for row in db.execute('PRAGMA table_info(photographer_accounts)').fetchall()}
        if 'slots' not in columns:
            db.execute("ALTER TABLE photographer_accounts ADD COLUMN slots TEXT DEFAULT '[]'")
        if 'qr_code' not in columns:
            db.execute("ALTER TABLE photographer_accounts ADD COLUMN qr_code TEXT DEFAULT ''")
        # Prices are stored separately so they persist for both registered and demo profiles.
        db.execute("""CREATE TABLE IF NOT EXISTS photographer_prices (
            photographer_id INTEGER PRIMARY KEY,
            services TEXT NOT NULL DEFAULT '{}'
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS photographer_availability (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            photographer_id INTEGER NOT NULL,
            slot_date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            available INTEGER NOT NULL DEFAULT 1,
            UNIQUE(photographer_id, slot_date, start_time)
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS photographer_settings (
            photographer_id INTEGER PRIMARY KEY,
            advance_percentage INTEGER NOT NULL DEFAULT 30
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            photographer_id INTEGER NOT NULL,
            photographer_name TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            customer_email TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            slot_date TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            service TEXT NOT NULL,
            total_price INTEGER NOT NULL,
            advance_percentage INTEGER NOT NULL,
            advance_amount INTEGER NOT NULL,
            venue_type TEXT NOT NULL,
            event_address TEXT NOT NULL,
            event_notes TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Awaiting advance payment',
            payment_status TEXT NOT NULL DEFAULT 'Pending',
            created_at TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL,
            role TEXT NOT NULL, title TEXT NOT NULL, message TEXT NOT NULL,
            booking_id INTEGER, created_at TEXT NOT NULL, is_read INTEGER NOT NULL DEFAULT 0
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            booking_id INTEGER NOT NULL UNIQUE,
            photographer_id INTEGER NOT NULL,
            customer_name TEXT NOT NULL,
            customer_email TEXT NOT NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            description TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""")
        # Per-account archive flags: hiding an event never deletes the other user's record.
        booking_columns = {row['name'] for row in db.execute('PRAGMA table_info(bookings)').fetchall()}
        if 'hidden_by_photographer' not in booking_columns:
            db.execute("ALTER TABLE bookings ADD COLUMN hidden_by_photographer INTEGER NOT NULL DEFAULT 0")
        feedback_columns = {row['name'] for row in db.execute('PRAGMA table_info(feedback)').fetchall()}
        if 'hidden_by_customer' not in feedback_columns:
            db.execute("ALTER TABLE feedback ADD COLUMN hidden_by_customer INTEGER NOT NULL DEFAULT 0")
        # Demo project: advance is displayed as an example only; no payment is collected.
        db.execute("""UPDATE bookings SET status='Booking received', payment_status='Not collected (demo)'
                      WHERE status='Awaiting advance payment' OR payment_status='Pending'""")

init_db()


def create_notification(email, role, title, message, booking_id=None):
    with get_db() as db:
        db.execute("INSERT INTO notifications(email,role,title,message,booking_id,created_at) VALUES(?,?,?,?,?,?)",
                   (email, role, title, message, booking_id, datetime.now().isoformat(timespec="seconds")))
    # Email/SMS delivery is intentionally disabled for now; keep in-app notifications only.


def get_notifications(email, role):
    with get_db() as db:
        rows = db.execute("SELECT * FROM notifications WHERE lower(email)=lower(?) AND role=? ORDER BY id DESC LIMIT 20", (email, role)).fetchall()
    return [dict(row) for row in rows]


@app.errorhandler(413)
def upload_too_large(_error):
    flash("Image is too large. Please upload an image smaller than 8 MB.", "error")
    return redirect(request.referrer or url_for("login_choice"))

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

def save_uploaded_image(file, prefix):
    if not file or not file.filename or not allowed_file(file.filename):
        return None
    extension = secure_filename(file.filename).rsplit(".", 1)[1].lower()
    filename = prefix + "_" + uuid.uuid4().hex + "." + extension
    file.save(os.path.join(UPLOAD_FOLDER, filename))
    return url_for("uploaded_file", filename=filename)

def delete_uploaded_image(image_url):
    filename = image_url.rsplit("/", 1)[-1]
    if filename and filename == secure_filename(filename):
        path = os.path.join(UPLOAD_FOLDER, filename)
        if os.path.isfile(path):
            os.remove(path)

def registered_photographers():
    with get_db() as db:
        rows = db.execute("SELECT * FROM photographer_accounts ORDER BY id DESC").fetchall()
    result = []
    for row in rows:
        result.append({"id": 100000 + row["id"], "account_id": row["id"], "name": row["name"],
            "email": row["email"], "area": row["location"] or "Not specified", "rating": "New",
            "reviews": 0, "experience": "New photographer", "about": row["bio"],
            "photo": row["photo"] or "", "phone": row["phone"] or "",
            "portfolio": json.loads(row["portfolio"] or "[]"),
            "services": {x: 0 for x in (row["specialization"].split(",") if row["specialization"] else ["Wedding"])},
            "slots": json.loads(row["slots"] or "[]")})
    # Attach live customer ratings to registered photographer profiles.
    with get_db() as db:
        rating_rows = db.execute("""
            SELECT photographer_id, ROUND(AVG(rating), 1) AS average_rating,
                   COUNT(*) AS review_count
            FROM feedback GROUP BY photographer_id
        """).fetchall()
    rating_summary = {row["photographer_id"]: row for row in rating_rows}
    for profile in result:
        summary = rating_summary.get(profile["id"])
        if summary:
            profile["rating"] = float(summary["average_rating"])
            profile["reviews"] = int(summary["review_count"])
            profile["is_registered"] = True
        else:
            profile["rating"] = 0
            profile["reviews"] = 0
            profile["is_registered"] = True
    return result

def apply_saved_prices(profiles):
    """Overlay database-saved service prices on photographer profile data."""
    with get_db() as db:
        rows = db.execute("SELECT photographer_id, services FROM photographer_prices").fetchall()
    saved = {row["photographer_id"]: json.loads(row["services"] or "{}") for row in rows}
    for profile in profiles:
        profile["services"].update(saved.get(profile["id"], {}))
    return profiles

def all_photographers():
    # Copy demo profiles so request-specific changes never mutate global data.
    import copy
    profiles = copy.deepcopy(photographers) + registered_photographers()
    profiles = apply_saved_prices(profiles)
    with get_db() as db:
        rows = db.execute("SELECT photographer_id, slot_date, start_time, end_time, available FROM photographer_availability ORDER BY slot_date, start_time").fetchall()
    saved_slots = {}
    for row in rows:
        saved_slots.setdefault(row["photographer_id"], []).append({
            "date": row["slot_date"], "start": row["start_time"],
            "end": row["end_time"], "available": bool(row["available"])
        })
    for profile in profiles:
        # Merge legacy/default slots with persisted slots; persisted entries win on duplicates.
        merged = {(slot["date"], slot["start"]): slot for slot in profile.get("slots", [])}
        for slot in saved_slots.get(profile["id"], []):
            merged[(slot["date"], slot["start"])] = slot
        profile["slots"] = sorted(merged.values(), key=lambda slot: (slot["date"], slot["start"]))
        for slot in profile["slots"]:
            try:
                slot["display_date"] = date.fromisoformat(slot["date"]).strftime("%d %B %Y")
                slot["day_number"] = date.fromisoformat(slot["date"]).strftime("%d")
                slot["month_year"] = date.fromisoformat(slot["date"]).strftime("%B %Y")
            except (TypeError, ValueError):
                slot["display_date"] = slot["date"]
                slot["day_number"] = slot["date"]
                slot["month_year"] = ""
    return profiles

def get_photographer(photographer_id):
    photographer = next((p for p in all_photographers() if p["id"] == photographer_id), None)
    if photographer:
        with get_db() as db:
            setting = db.execute("SELECT advance_percentage FROM photographer_settings WHERE photographer_id=?", (photographer_id,)).fetchone()
        photographer["advance_percentage"] = setting["advance_percentage"] if setting else 30
    return photographer

def fetch_bookings(where="", params=()):
    sql = "SELECT * FROM bookings"
    if where:
        sql += " WHERE " + where
    sql += " ORDER BY id DESC"
    with get_db() as db:
        rows = db.execute(sql, params).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item.update(id=row["id"], date=row["slot_date"], start=row["start_time"], end=row["end_time"], price=row["total_price"])
        result.append(item)
    return result

def login_required(role=None):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("user_id"):
                flash("Please log in to continue.", "error")
                return redirect(url_for("login_choice"))
            if role and session.get("role") != role:
                flash("Please use the correct account type to access this page.", "error")
                return redirect(url_for("login_choice"))
            return view(*args, **kwargs)
        return wrapped
    return decorator

# Demonstration profiles only. These are sample listings, not verified businesses.
photographers = [
    {
        "id": 1, "name": "Arjun Photography", "email": "photographer1@capturemoments.demo", "area": "Anantapur",
        "rating": 4.8, "reviews": 42, "experience": "5 years",
        "about": "Wedding, portrait and event photography with a focus on natural moments.",
        "photo": "https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=600&h=600&fit=crop",
        "portfolio": ["https://images.unsplash.com/photo-1519741497674-611481863552?w=900", "https://images.unsplash.com/photo-1511285560929-80b456fea0bc?w=900", "https://images.unsplash.com/photo-1511988617509-a57c8a288659?w=900"],
        "services": {"Wedding": 25000, "Birthday": 5000, "Engagement": 10000, "Portrait": 2000},
        "slots": [{"date": "2027-01-10", "start": "09:00", "end": "12:00", "available": True}, {"date": "2027-01-10", "start": "14:00", "end": "17:00", "available": True}, {"date": "2027-01-11", "start": "10:00", "end": "13:00", "available": True}]
    },
    {
        "id": 2, "name": "Moments Studio", "email": "photographer2@capturemoments.demo", "area": "Tadipatri",
        "rating": 4.6, "reviews": 28, "experience": "3 years",
        "about": "Creative event and family photography for joyful celebrations.",
        "photo": "https://images.unsplash.com/photo-1500648767791-00dcc994a43e?w=600&h=600&fit=crop",
        "portfolio": ["https://images.unsplash.com/photo-1492691527719-9d1e07e534b4?w=900", "https://images.unsplash.com/photo-1507504031003-b417219a0e4b?w=900"],
        "services": {"Wedding": 22000, "Birthday": 4500, "Engagement": 9000, "Portrait": 1800},
        "slots": [{"date": "2027-01-10", "start": "09:00", "end": "11:00", "available": True}, {"date": "2027-01-12", "start": "13:00", "end": "16:00", "available": True}]
    },
    {
        "id": 3, "name": "Creative Frames", "email": "photographer3@capturemoments.demo", "area": "Bengaluru",
        "rating": 4.7, "reviews": 35, "experience": "4 years",
        "about": "Lifestyle, candid portraits and modern celebration photography.",
        "photo": "https://images.unsplash.com/photo-1531123897727-8f129e1688ce?w=600&h=600&fit=crop",
        "portfolio": ["https://images.unsplash.com/photo-1520857014576-2c4f4c972b57?w=900", "https://images.unsplash.com/photo-1537633552985-df8429e8048b?w=900"],
        "services": {"Wedding": 28000, "Birthday": 6000, "Engagement": 12000, "Portrait": 2500},
        "slots": [{"date": "2027-01-13", "start": "10:00", "end": "13:00", "available": True}, {"date": "2027-01-14", "start": "15:00", "end": "18:00", "available": True}]
    },
    {
        "id": 4, "name": "Pixel Stories", "email": "photographer4@capturemoments.demo", "area": "Hyderabad",
        "rating": 4.9, "reviews": 56, "experience": "6 years",
        "about": "Story-led wedding, event and portrait photography.",
        "photo": "https://images.unsplash.com/photo-1524504388940-b1c1722653e1?w=600&h=600&fit=crop",
        "portfolio": ["https://images.unsplash.com/photo-1519225421980-715cb0215aed?w=900", "https://images.unsplash.com/photo-1532712938310-34cb3982ef74?w=900"],
        "services": {"Wedding": 32000, "Birthday": 7000, "Engagement": 14000, "Portrait": 3000},
        "slots": [{"date": "2027-01-15", "start": "09:00", "end": "12:00", "available": True}, {"date": "2027-01-16", "start": "14:00", "end": "17:00", "available": True}]
    },
    {
        "id": 5, "name": "Dream Capture Studio", "email": "photographer5@capturemoments.demo", "area": "Kurnool",
        "rating": 4.5, "reviews": 21, "experience": "2 years",
        "about": "Warm family portraits, birthdays and small event coverage.",
        "photo": "https://images.unsplash.com/photo-1544005313-94ddf0286df2?w=600&h=600&fit=crop",
        "portfolio": ["https://images.unsplash.com/photo-1511895426328-dc8714191300?w=900", "https://images.unsplash.com/photo-1511988617509-a57c8a288659?w=900"],
        "services": {"Wedding": 20000, "Birthday": 4000, "Engagement": 8000, "Portrait": 1500},
        "slots": [{"date": "2027-01-17", "start": "10:00", "end": "13:00", "available": True}, {"date": "2027-01-18", "start": "15:00", "end": "18:00", "available": True}]
    },
    {
        "id": 6, "name": "Golden Lens Photography", "email": "photographer6@capturemoments.demo", "area": "Vijayawada",
        "rating": 4.7, "reviews": 31, "experience": "4 years",
        "about": "Bright, colorful photography for weddings and special occasions.",
        "photo": "https://images.unsplash.com/photo-1508214751196-bcfd4ca60f91?w=600&h=600&fit=crop",
        "portfolio": ["https://images.unsplash.com/photo-1464366400600-7168b8af9bc3?w=900", "https://images.unsplash.com/photo-1519741497674-611481863552?w=900"],
        "services": {"Wedding": 26000, "Birthday": 5500, "Engagement": 11000, "Portrait": 2200},
        "slots": [{"date": "2027-01-19", "start": "09:00", "end": "12:00", "available": True}, {"date": "2027-01-20", "start": "13:00", "end": "16:00", "available": True}]
    }
]



@app.route("/")
def index():
    """Send each signed-in role to its own landing page, repairing stale photographer IDs."""
    if session.get("role") == "customer" and session.get("user_id") and session.get("email"):
        return redirect(url_for("home", mode="all"))
    if session.get("role") == "photographer" and session.get("user_id"):
        if session.get("photographer_account_id"):
            canonical_id = 100000 + int(session["photographer_account_id"])
            session["photographer_id"] = canonical_id
            return redirect(url_for("photographer_dashboard", photographer_id=canonical_id))
        if session.get("demo_account") and session.get("photographer_id"):
            return redirect(url_for("photographer_dashboard", photographer_id=int(session["photographer_id"])))
        session.clear()
        flash("Your photographer session has expired. Please log in again.", "error")
    return redirect(url_for("login_choice"))

@app.route("/login")
def login_choice():
    return render_template("login_choice.html")

@app.route("/login/customer", methods=["GET", "POST"])
def customer_login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with get_db() as db:
            customer = db.execute("SELECT * FROM customers WHERE email = ?", (email,)).fetchone()
        if customer and check_password_hash(customer["password_hash"], password):
            session.clear()
            session.update(user_id=customer["id"], name=customer["name"], email=customer["email"], role="customer")
            session.permanent = True
            flash("Welcome back! You are now logged in.", "success")
            return redirect(url_for("home"))
        flash("Incorrect email or password.", "error")
    return render_template("login.html", account_type="Customer", register=False)

@app.route("/register/customer", methods=["GET", "POST"])
def customer_register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 8:
            flash("Enter your name, a valid email and a password with at least 8 characters.", "error")
            return render_template("register.html")
        try:
            with get_db() as db:
                cur = db.execute("INSERT INTO customers(name,email,password_hash) VALUES(?,?,?)",
                                 (name, email, generate_password_hash(password)))
            session.clear()
            session.update(user_id=cur.lastrowid, name=name, email=email, role="customer")
            session.permanent = True
            flash("Your customer account has been created successfully.", "success")
            return redirect(url_for("home"))
        except sqlite3.IntegrityError:
            flash("An account with this email already exists. Please log in.", "error")
    return render_template("register.html")

@app.route("/login/photographer", methods=["GET", "POST"])
def photographer_login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        # Demo accounts remain available for local demonstrations only.
        demo = next((p for p in photographers if p["email"] == email), None)
        if demo and password == "Capture@123":
            session.clear()
            session.update(user_id=demo["id"], photographer_id=demo["id"], name=demo["name"], email=email, role="photographer", demo_account=True)
            session.permanent = True
            flash("Demo photographer login successful.", "success")
            return redirect(url_for("photographer_dashboard", photographer_id=demo["id"]))
        with get_db() as db:
            account = db.execute("SELECT * FROM photographer_accounts WHERE email=?", (email,)).fetchone()
        if account and check_password_hash(account["password_hash"], password):
            photographer_id = 100000 + account["id"]
            session.clear()
            session.update(user_id=photographer_id, photographer_id=photographer_id,
                           photographer_account_id=account["id"], name=account["name"],
                           email=account["email"], role="photographer")
            session.permanent = True
            flash("Welcome back! You are now logged in.", "success")
            if not account["location"] or not account["specialization"] or not account["qr_code"]:
                session["photographer_registration_step"] = 2
                return redirect(url_for("photographer_register_profile"))
            return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))
        flash("Incorrect photographer email or password.", "error")
    return render_template("login.html", account_type="Photographer", register=False)

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login_choice"))

@app.route("/customer-dashboard")
@login_required("customer")
def customer_dashboard():
    mine = fetch_bookings("lower(customer_email)=lower(?)", (session.get("email", ""),))
    photographer_contacts = {}
    with get_db() as db:
        for booking in mine:
            account_id = booking["photographer_id"] - 100000
            account = db.execute("SELECT phone FROM photographer_accounts WHERE id=?", (account_id,)).fetchone() if account_id > 0 else None
            photographer_contacts[booking["photographer_id"]] = account["phone"] if account else ""
        feedback_rows = db.execute("SELECT booking_id FROM feedback WHERE lower(customer_email)=lower(?)", (session.get("email", ""),)).fetchall()
        customer_feedback = [dict(row) for row in db.execute("SELECT f.*, b.photographer_name FROM feedback f LEFT JOIN bookings b ON b.id=f.booking_id WHERE lower(f.customer_email)=lower(?) AND f.hidden_by_customer=0 ORDER BY f.id DESC", (session.get("email", ""),)).fetchall()]
    reviewed_ids = {row["booking_id"] for row in feedback_rows}
    return render_template("customer_dashboard.html", bookings=mine, photographer_contacts=photographer_contacts,
                           reviewed_ids=reviewed_ids, notifications=get_notifications(session.get("email", ""), "customer"), customer_feedback=customer_feedback)

@app.route("/discover")
@login_required("customer")
def home():
    mode = request.args.get("mode", "nearby").strip().lower()
    if mode not in ("nearby", "all"):
        mode = "nearby"
    area = request.args.get("area", "").strip()
    service = request.args.get("service", "").strip()

    if mode == "nearby":
        results = [p for p in all_photographers() if area.lower() in p["area"].lower()] if area else []
    else:
        results = all_photographers()

    if service:
        results = [p for p in results if service in p["services"]]
    results.sort(key=lambda p: not any(slot["available"] for slot in p["slots"]))
    return render_template("home.html", photographers=results, area=area, mode=mode, service=service)


@app.route("/photographer/<int:photographer_id>")
def photographer_detail(photographer_id):
    photographer = get_photographer(photographer_id)
    if not photographer:
        flash("Photographer not found.", "error")
        return redirect(url_for("home"))
    with get_db() as db:
        profile_reviews = [dict(row) for row in db.execute(
            "SELECT customer_name, rating, description, created_at FROM feedback WHERE photographer_id=? ORDER BY id DESC",
            (photographer_id,)).fetchall()]
    return render_template("photographer.html", photographer=photographer, profile_reviews=profile_reviews)


@app.route("/book/<int:photographer_id>", methods=["GET", "POST"])
@login_required("customer")
def book(photographer_id):
    photographer = get_photographer(photographer_id)
    if not photographer:
        flash("Photographer not found.", "error")
        return redirect(url_for("home"))
    if request.method == "POST":
        selected_date = request.form.get("date", "")
        selected_start = request.form.get("start", "")
        service = request.form.get("service", "")
        venue_type = request.form.get("venue_type", "")
        event_address = request.form.get("event_address", "").strip()
        event_notes = request.form.get("event_notes", "").strip()
        customer = session.get("name", "")
        customer_email = session.get("email", "")
        customer_phone = request.form.get("customer_phone", "").strip()
        slot = next((item for item in photographer["slots"] if item["date"] == selected_date and item["start"] == selected_start), None)
        if not all([selected_date, selected_start, service, venue_type, event_address, customer, customer_email, customer_phone]):
            flash("Please complete all required fields.", "error")
            return redirect(url_for("book", photographer_id=photographer_id))
        if not slot or not slot["available"]:
            flash("Sorry, that time slot is no longer available. Please choose another.", "error")
            return redirect(url_for("book", photographer_id=photographer_id))
        if service not in photographer["services"]:
            flash("Please select a valid service.", "error")
            return redirect(url_for("book", photographer_id=photographer_id))
        total = int(photographer["services"][service])
        percentage = int(photographer.get("advance_percentage", 30))
        advance = (total * percentage + 99) // 100
        try:
            with get_db() as db:
                db.execute("BEGIN IMMEDIATE")
                existing = db.execute("SELECT available FROM photographer_availability WHERE photographer_id=? AND slot_date=? AND start_time=?", (photographer_id, selected_date, selected_start)).fetchone()
                if existing and not existing["available"]:
                    raise ValueError("This slot has just been booked. Please choose another.")
                if existing:
                    update_result = db.execute("UPDATE photographer_availability SET available=0 WHERE photographer_id=? AND slot_date=? AND start_time=? AND available=1", (photographer_id, selected_date, selected_start))
                    if update_result.rowcount != 1:
                        raise ValueError("This slot has just been booked. Please choose another.")
                else:
                    db.execute("INSERT INTO photographer_availability(photographer_id,slot_date,start_time,end_time,available) VALUES(?,?,?,?,0)", (photographer_id, selected_date, selected_start, slot["end"]))
                cur = db.execute("""INSERT INTO bookings(photographer_id,photographer_name,customer_name,customer_email,customer_phone,slot_date,start_time,end_time,service,total_price,advance_percentage,advance_amount,venue_type,event_address,event_notes,status,payment_status,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (photographer_id, photographer["name"], customer, customer_email, customer_phone, selected_date, selected_start, slot["end"], service, total, percentage, advance, venue_type, event_address, event_notes, "Booking received", "Not collected (demo)", datetime.now().isoformat(timespec="seconds")))
                booking_id = cur.lastrowid
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("book", photographer_id=photographer_id))
        booking = fetch_bookings("id=?", (booking_id,))[0]
        reference = f"CM-{booking_id:05d}"
        customer_message = (f"Your booking request {reference} has been received. Photographer: {photographer['name']}. "
            f"Service: {service}. Date: {selected_date}, time: {slot['start']}-{slot['end']}. "
            f"Total: ₹{total:,}. Advance amount shown for demonstration only: ₹{advance:,} ({percentage}%). No payment is collected. Status: Booking received.")
        with get_db() as db:
            photographer_account = db.execute("SELECT email FROM photographer_accounts WHERE id=?", (photographer_id - 100000,)).fetchone() if photographer_id >= 100000 else None
        photographer_email = photographer_account["email"] if photographer_account else photographer.get("email", "")
        photographer_message = (f"New booking request {reference} received from {customer}. Service: {service}. "
            f"Date: {selected_date}, time: {slot['start']}-{slot['end']}. Customer email: {customer_email}. "
            f"Customer phone: {customer_phone}. Demo advance amount: ₹{advance:,} (display only; no payment collected). Status: Booking received.")
        if photographer_email:
            create_notification(photographer_email, "photographer", "New booking request received", photographer_message, booking_id)
        return render_template("confirmation.html", booking=booking, photographer=photographer)
    available_slots = [item for item in photographer["slots"] if item["available"]]
    return render_template("book.html", photographer=photographer, slots=available_slots)

@app.route("/photographer-dashboard/<int:photographer_id>")
@login_required("photographer")
def photographer_dashboard(photographer_id):
    # Registered photographer IDs are namespaced as 100000 + database account ID.
    # Rebuild the canonical ID from the authenticated account to recover old/stale sessions.
    if session.get("photographer_account_id"):
        canonical_id = 100000 + int(session["photographer_account_id"])
        if photographer_id != canonical_id:
            session["photographer_id"] = canonical_id
            return redirect(url_for("photographer_dashboard", photographer_id=canonical_id))
        photographer_id = canonical_id
    elif session.get("demo_account"):
        if int(session.get("photographer_id", -1)) != photographer_id:
            flash("You can only access your own photographer dashboard.", "error")
            return redirect(url_for("login_choice"))
    else:
        session.clear()
        flash("Please log in again to open your photographer dashboard.", "error")
        return redirect(url_for("login_choice"))

    photographer = get_photographer(photographer_id)
    if not photographer:
        # A registered account must still exist in the current database.
        session.clear()
        flash("We could not find this photographer account in the current database. Please log in again or contact support.", "error")
        return redirect(url_for("login_choice"))
    own_bookings = fetch_bookings("photographer_id=? AND hidden_by_photographer=0", (photographer_id,))
    with get_db() as db:
        reviews = [dict(row) for row in db.execute(
            "SELECT * FROM feedback WHERE photographer_id=? ORDER BY id DESC", (photographer_id,)).fetchall()]
    account = None
    if session.get("photographer_account_id"):
        with get_db() as db:
            account = db.execute("SELECT * FROM photographer_accounts WHERE id=?", (session["photographer_account_id"],)).fetchone()
    return render_template("photographer_dashboard.html", photographer=photographer, bookings=own_bookings, reviews=reviews, account=account, notifications=get_notifications(session.get("email", ""), "photographer"))


@app.route("/register/photographer", methods=["GET", "POST"])
def photographer_register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 8:
            flash("Enter your name, a valid email and a password with at least 8 characters.", "error")
            return render_template("photographer_register.html", step=1)
        try:
            with get_db() as db:
                cur = db.execute("INSERT INTO photographer_accounts(name,email,password_hash) VALUES(?,?,?)",
                                 (name, email, generate_password_hash(password)))
            photographer_id = 100000 + cur.lastrowid
            session.clear()
            session.update(user_id=photographer_id, photographer_id=photographer_id,
                           photographer_account_id=cur.lastrowid, name=name, email=email,
                           role="photographer", photographer_registration_step=2)
            flash("Your login is created. Complete your photographer profile.", "success")
            return redirect(url_for("photographer_register_profile"))
        except sqlite3.IntegrityError:
            flash("An account with this email already exists. Please log in.", "error")
    return render_template("photographer_register.html", step=1)

@app.route("/register/photographer/profile", methods=["GET", "POST"])
@login_required("photographer")
def photographer_register_profile():
    account_id = session.get("photographer_account_id")
    if not account_id:
        return redirect(url_for("photographer_login"))
    if request.method == "POST":
        bio = request.form.get("bio", "").strip()
        phone = request.form.get("phone", "").strip()
        location = request.form.get("location", "").strip()
        specialization = request.form.get("specialization", "").strip()
        qr_file = request.files.get("qr_code")
        if not location or not specialization:
            flash("Location and specialization are required.", "error")
            return render_template("photographer_register.html", step=2)
        qr_url = save_uploaded_image(qr_file, "upi_qr")
        if not qr_url:
            flash("Please upload your UPI QR code as a JPG, PNG, WEBP or GIF image.", "error")
            return render_template("photographer_register.html", step=2)
        with get_db() as db:
            db.execute("UPDATE photographer_accounts SET bio=?,phone=?,location=?,specialization=?,qr_code=? WHERE id=?",
                       (bio, phone, location, specialization, qr_url, account_id))
        session.pop("photographer_registration_step", None)
        flash("Your photographer profile is ready!", "success")
        return redirect(url_for("photographer_dashboard", photographer_id=session["photographer_id"]))
    return render_template("photographer_register.html", step=2)

@app.route("/photographer-dashboard/<int:photographer_id>/qr-code", methods=["POST"])
@login_required("photographer")
def upload_photographer_qr(photographer_id):
    account_id = session.get("photographer_account_id")
    if session.get("photographer_id") != photographer_id or not account_id:
        flash("You cannot edit this payment QR code.", "error")
        return redirect(url_for("login_choice"))
    qr_url = save_uploaded_image(request.files.get("qr_code"), "upi_qr")
    if not qr_url:
        flash("Choose a valid JPG, PNG, WEBP or GIF UPI QR image.", "error")
        return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))
    with get_db() as db:
        old = db.execute("SELECT qr_code FROM photographer_accounts WHERE id=?", (account_id,)).fetchone()
        db.execute("UPDATE photographer_accounts SET qr_code=? WHERE id=?", (qr_url, account_id))
    if old and old["qr_code"]:
        delete_uploaded_image(old["qr_code"])
    flash("UPI payment QR code saved.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))


@app.route("/photographer-dashboard/<int:photographer_id>/profile", methods=["POST"])
@login_required("photographer")
def update_photographer_profile(photographer_id):
    if session.get("photographer_id") != photographer_id or not session.get("photographer_account_id"):
        flash("You cannot edit this profile.", "error")
        return redirect(url_for("login_choice"))
    with get_db() as db:
        db.execute("UPDATE photographer_accounts SET name=?,bio=?,phone=?,location=?,specialization=? WHERE id=?",
            (request.form.get("name", "").strip(), request.form.get("bio", "").strip(),
             request.form.get("phone", "").strip(), request.form.get("location", "").strip(),
             request.form.get("specialization", "").strip(), session["photographer_account_id"]))
    session["name"] = request.form.get("name", "").strip()
    flash("Profile updated.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

@app.route("/photographer-dashboard/<int:photographer_id>/photo", methods=["POST"])
@login_required("photographer")
def upload_profile_photo(photographer_id):
    account_id = session.get("photographer_account_id")
    if session.get("photographer_id") != photographer_id or not account_id:
        flash("You cannot edit this profile picture.", "error")
        return redirect(url_for("login_choice"))
    image_url = save_uploaded_image(request.files.get("photo"), "profile")
    if not image_url:
        flash("Choose a JPG, PNG, WEBP or GIF profile picture.", "error")
        return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))
    with get_db() as db:
        old = db.execute("SELECT photo FROM photographer_accounts WHERE id=?", (account_id,)).fetchone()
        db.execute("UPDATE photographer_accounts SET photo=? WHERE id=?", (image_url, account_id))
    if old and old["photo"]:
        delete_uploaded_image(old["photo"])
    flash("Profile picture updated.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

@app.route("/photographer-dashboard/<int:photographer_id>/photo/delete", methods=["POST"])
@login_required("photographer")
def delete_profile_photo(photographer_id):
    account_id = session.get("photographer_account_id")
    if session.get("photographer_id") != photographer_id or not account_id:
        flash("You cannot edit this profile picture.", "error")
        return redirect(url_for("login_choice"))
    with get_db() as db:
        row = db.execute("SELECT photo FROM photographer_accounts WHERE id=?", (account_id,)).fetchone()
        db.execute("UPDATE photographer_accounts SET photo='' WHERE id=?", (account_id,))
    if row and row["photo"]:
        delete_uploaded_image(row["photo"])
    flash("Profile picture deleted.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

@app.route("/photographer-dashboard/<int:photographer_id>/portfolio", methods=["POST"])
@login_required("photographer")
def upload_portfolio(photographer_id):
    import json
    if session.get("photographer_id") != photographer_id or not session.get("photographer_account_id"):
        flash("You cannot edit this portfolio.", "error")
        return redirect(url_for("login_choice"))
    file = request.files.get("image")
    if not file or not file.filename or not allowed_file(file.filename):
        flash("Choose a JPG, PNG, WEBP or GIF image.", "error")
        return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))
    image_url = save_uploaded_image(file, "portfolio")
    if not image_url:
        flash("Choose a JPG, PNG, WEBP or GIF image.", "error")
        return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))
    with get_db() as db:
        row = db.execute("SELECT portfolio FROM photographer_accounts WHERE id=?", (session["photographer_account_id"],)).fetchone()
        items = json.loads(row["portfolio"] or "[]")
        items.append(image_url)
        db.execute("UPDATE photographer_accounts SET portfolio=? WHERE id=?", (json.dumps(items), session["photographer_account_id"]))
    flash("Portfolio image uploaded.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

@app.route("/photographer-dashboard/<int:photographer_id>/portfolio/delete", methods=["POST"])
@login_required("photographer")
def delete_portfolio_image(photographer_id):
    import json
    if session.get("photographer_id") != photographer_id or not session.get("photographer_account_id"):
        flash("You cannot edit this portfolio.", "error")
        return redirect(url_for("login_choice"))
    image_url = request.form.get("image", "")
    with get_db() as db:
        row = db.execute("SELECT portfolio FROM photographer_accounts WHERE id=?", (session["photographer_account_id"],)).fetchone()
        items = json.loads(row["portfolio"] or "[]")
        if image_url in items:
            items.remove(image_url)
            db.execute("UPDATE photographer_accounts SET portfolio=? WHERE id=?", (json.dumps(items), session["photographer_account_id"]))
            delete_uploaded_image(image_url)
    flash("Portfolio image deleted.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

@app.route("/photographer-dashboard/<int:photographer_id>/availability", methods=["POST"])
@login_required("photographer")
def add_availability(photographer_id):
    if session.get("photographer_id") != photographer_id:
        flash("You can only edit your own account.", "error")
        return redirect(url_for("login_choice"))
    photographer = get_photographer(photographer_id)
    if not photographer:
        flash("Photographer not found.", "error")
        return redirect(url_for("home"))

    start = request.form.get("start", "")
    end = request.form.get("end", "")
    mode = request.form.get("availability_mode", "single")
    try:
        if not start or not end or start >= end:
            raise ValueError
        if mode == "recurring":
            raw_dates = request.form.getlist("selected_dates")
            selected_month = request.form.get("availability_month", "")
            if not raw_dates or not selected_month:
                raise ValueError
            year, month = (int(part) for part in selected_month.split("-", 1))
            dates = sorted({date.fromisoformat(value).isoformat() for value in raw_dates})
            if any((date.fromisoformat(value).year, date.fromisoformat(value).month) != (year, month) for value in dates):
                raise ValueError
        else:
            dates = [date.fromisoformat(request.form.get("date", "")).isoformat()]
    except (ValueError, TypeError):
        flash("Choose a month, select at least one date in that month, and enter a valid start and end time.", "error")
        return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

    added = 0
    skipped = 0
    existing = {(item["date"], item["start"]) for item in photographer["slots"]}
    updated_slots = list(photographer["slots"])
    with get_db() as db:
        for slot_date in dates:
            key = (slot_date, start)
            if key in existing:
                skipped += 1
                continue
            try:
                db.execute("INSERT INTO photographer_availability(photographer_id, slot_date, start_time, end_time, available) VALUES(?,?,?,?,1)",
                           (photographer_id, slot_date, start, end))
                existing.add(key)
                updated_slots.append({"date": slot_date, "start": start, "end": end, "available": True})
                added += 1
            except sqlite3.IntegrityError:
                skipped += 1
        # Keep the registered-account JSON column in sync for compatibility with older code/data.
        if photographer.get("account_id"):
            db.execute("UPDATE photographer_accounts SET slots=? WHERE id=?",
                       (json.dumps(updated_slots), photographer["account_id"]))
    if added:
        flash(f"Added {added} availability date(s)." + (f" Skipped {skipped} duplicate(s)." if skipped else ""), "success")
    else:
        flash("Those availability slots already exist. No duplicates were added.", "error")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))


@app.route("/photographer-dashboard/<int:photographer_id>/advance", methods=["POST"])
@login_required("photographer")
def update_advance_percentage(photographer_id):
    if session.get("photographer_id") != photographer_id:
        flash("You can only edit your own payment settings.", "error")
        return redirect(url_for("login_choice"))
    try:
        percentage = int(request.form.get("advance_percentage", "30"))
        if percentage < 1 or percentage > 100:
            raise ValueError
    except ValueError:
        flash("Advance percentage must be a whole number between 1 and 100.", "error")
        return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))
    with get_db() as db:
        db.execute("INSERT INTO photographer_settings(photographer_id,advance_percentage) VALUES(?,?) ON CONFLICT(photographer_id) DO UPDATE SET advance_percentage=excluded.advance_percentage", (photographer_id, percentage))
    flash(f"Advance payment updated to {percentage}% for new bookings. Existing bookings are unchanged.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

@app.route("/notifications/<int:notification_id>/delete", methods=["POST"])
@login_required()
def delete_notification(notification_id):
    with get_db() as db:
        db.execute(
            "DELETE FROM notifications WHERE id=? AND lower(email)=lower(?) AND role=?",
            (notification_id, session.get("email", ""), session.get("role", ""))
        )
    if session.get("role") == "photographer":
        return redirect(url_for("photographer_dashboard", photographer_id=session.get("photographer_id")))
    return redirect(url_for("customer_dashboard"))


@app.route("/booking/<int:booking_id>/complete", methods=["POST"])
@login_required("photographer")
def complete_booking(booking_id):
    with get_db() as db:
        booking = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not booking or booking["photographer_id"] != session.get("photographer_id"):
            flash("You are not allowed to update this booking.", "error")
        elif booking["status"] == "Cancelled":
            flash("A cancelled booking cannot be marked completed.", "error")
        else:
            db.execute("UPDATE bookings SET status='Completed' WHERE id=?", (booking_id,))
            flash("Booking marked as completed. The customer can now leave feedback.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=session.get("photographer_id")))


@app.route("/booking/<int:booking_id>/hide-completed", methods=["POST"])
@login_required("photographer")
def hide_completed_booking(booking_id):
    with get_db() as db:
        booking = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not booking or booking["photographer_id"] != session.get("photographer_id"):
            flash("You cannot remove this event.", "error")
        elif booking["status"] != "Completed":
            flash("Only completed events can be removed from this list.", "error")
        else:
            db.execute("UPDATE bookings SET hidden_by_photographer=1 WHERE id=?", (booking_id,))
            flash("Completed event removed from your dashboard. The customer's booking history is unchanged.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=session.get("photographer_id")) + "#bookings")

@app.route("/feedback/<int:feedback_id>/hide", methods=["POST"])
@login_required("customer")
def hide_customer_feedback(feedback_id):
    with get_db() as db:
        review = db.execute("SELECT * FROM feedback WHERE id=?", (feedback_id,)).fetchone()
        if not review or review["customer_email"].lower() != session.get("email", "").lower():
            flash("Feedback not found for your account.", "error")
        else:
            db.execute("UPDATE feedback SET hidden_by_customer=1 WHERE id=?", (feedback_id,))
            flash("Feedback removed from your dashboard. The photographer's review remains visible.", "success")
    return redirect(url_for("customer_dashboard") + "#feedback-given")

@app.route("/booking/<int:booking_id>/feedback", methods=["GET", "POST"])
@login_required("customer")
def booking_feedback(booking_id):
    with get_db() as db:
        booking = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not booking or booking["customer_email"].lower() != session.get("email", "").lower():
            flash("Booking not found for your account.", "error")
            return redirect(url_for("customer_dashboard"))
        if booking["status"] != "Completed":
            flash("Feedback is available after the photographer marks the booking completed.", "error")
            return redirect(url_for("customer_dashboard"))
        existing = db.execute("SELECT id FROM feedback WHERE booking_id=?", (booking_id,)).fetchone()
        if existing:
            flash("Feedback has already been submitted for this booking.", "error")
            return redirect(url_for("customer_dashboard"))
        if request.method == "POST":
            description = request.form.get("description", "").strip()
            try:
                rating = int(request.form.get("rating", "0"))
            except ValueError:
                rating = 0
            if not description or rating < 1 or rating > 5:
                flash("Please enter a review and select a star rating from 1 to 5.", "error")
            else:
                db.execute("""INSERT INTO feedback(booking_id,photographer_id,customer_name,customer_email,rating,description,created_at)
                    VALUES(?,?,?,?,?,?,?)""",
                    (booking_id, booking["photographer_id"], booking["customer_name"], booking["customer_email"],
                     rating, description, datetime.now().isoformat(timespec="seconds")))
                photographer_account_id = booking["photographer_id"] - 100000
                photographer = db.execute("SELECT email FROM photographer_accounts WHERE id=?", (photographer_account_id,)).fetchone() if photographer_account_id > 0 else None
                photographer_email = photographer["email"] if photographer else ""
                notification_time = datetime.now().isoformat(timespec="seconds")
                review_notice = f"{booking['customer_name']} submitted a {rating}/5 star review for booking CM-{booking_id:05d}."
                if photographer_email:
                    db.execute(
                        "INSERT INTO notifications(email,role,title,message,booking_id,created_at) VALUES(?,?,?,?,?,?)",
                        (photographer_email, "photographer", "New customer feedback", review_notice,
                         booking_id, notification_time)
                    )
                db.execute(
                    "INSERT INTO notifications(email,role,title,message,booking_id,created_at) VALUES(?,?,?,?,?,?)",
                    (booking["customer_email"], "customer", "Feedback submitted",
                     f"Your feedback for booking CM-{booking_id:05d} was submitted successfully.", booking_id, notification_time)
                )
                flash("Thank you! Your feedback has been sent to the photographer and saved to their profile.", "success")
                return redirect(url_for("customer_dashboard"))
    return render_template("feedback.html", booking=dict(booking))


@app.route("/booking/<int:booking_id>/cancel", methods=["POST"])
@login_required()
def cancel_booking(booking_id):
    with get_db() as db:
        booking = db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not booking:
            flash("Booking not found.", "error")
            return redirect(url_for("customer_dashboard" if session.get("role") == "customer" else "login_choice"))
        is_customer = session.get("role") == "customer" and booking["customer_email"].lower() == session.get("email", "").lower()
        is_photographer = session.get("role") == "photographer" and booking["photographer_id"] == session.get("photographer_id")
        if not (is_customer or is_photographer):
            flash("You are not allowed to cancel this booking.", "error")
            return redirect(url_for("login_choice"))
        if booking["status"] == "Cancelled":
            flash("This booking is already cancelled.", "error")
        else:
            db.execute("UPDATE bookings SET status='Cancelled' WHERE id=?", (booking_id,))
            db.execute("UPDATE photographer_availability SET available=1 WHERE photographer_id=? AND slot_date=? AND start_time=?", (booking["photographer_id"], booking["slot_date"], booking["start_time"]))
            if is_customer:
                photographer_account_id = booking["photographer_id"] - 100000
                photographer_row = db.execute("SELECT email FROM photographer_accounts WHERE id=?", (photographer_account_id,)).fetchone() if photographer_account_id > 0 else None
                photographer_email = photographer_row["email"] if photographer_row else next((p["email"] for p in photographers if p["id"] == booking["photographer_id"]), "")
                actor_name = booking["customer_name"]
            else:
                photographer_email = session.get("email", "")
                actor_name = booking["photographer_name"]
            notification_time = datetime.now().isoformat(timespec="seconds")
            cancellation_text = f"Booking CM-{booking_id:05d} for {booking['service']} on {booking['slot_date']} was cancelled by {actor_name}."
            recipients = [(booking["customer_email"], "customer"), (photographer_email, "photographer")]
            inserted_recipients = set()
            for recipient_email, recipient_role in recipients:
                key = (recipient_email.lower(), recipient_role)
                if recipient_email and key not in inserted_recipients:
                    db.execute("INSERT INTO notifications(email,role,title,message,booking_id,created_at) VALUES(?,?,?,?,?,?)",
                               (recipient_email, recipient_role, "Booking cancelled", cancellation_text, booking_id, notification_time))
                    inserted_recipients.add(key)
            flash("Booking cancelled. The time slot is available again.", "success")
    if session.get("role") == "photographer":
        return redirect(url_for("photographer_dashboard", photographer_id=session["photographer_id"]))
    return redirect(url_for("customer_dashboard"))

@app.route("/photographer-dashboard/<int:photographer_id>/prices", methods=["POST"])
@login_required("photographer")
def update_prices(photographer_id):
    if session.get("photographer_id") != photographer_id:
        flash("You can only edit your own account.", "error")
        return redirect(url_for("login_choice"))

    photographer = get_photographer(photographer_id)
    if not photographer:
        flash("Photographer not found.", "error")
        return redirect(url_for("home"))

    updated_services = dict(photographer["services"])
    for service in updated_services:
        raw_price = request.form.get(service, "").strip()
        if not raw_price:
            continue
        try:
            # Accept whole-number prices only; prevent negative or invalid values.
            price = int(raw_price)
            if price < 0:
                raise ValueError
            updated_services[service] = price
        except ValueError:
            flash(f"Enter a valid non-negative whole-number price for {service}.", "error")
            return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))

    # Save prices for every profile type (registered and original demo accounts).
    with get_db() as db:
        db.execute(
            "INSERT INTO photographer_prices(photographer_id, services) VALUES(?, ?) "
            "ON CONFLICT(photographer_id) DO UPDATE SET services=excluded.services",
            (photographer_id, json.dumps(updated_services))
        )
    flash("Prices saved successfully.", "success")
    return redirect(url_for("photographer_dashboard", photographer_id=photographer_id))


if __name__ == "__main__":
    app.run(debug=True)
