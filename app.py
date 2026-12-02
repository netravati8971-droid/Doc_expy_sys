import json
import os
import re
import sqlite3
import secrets
import smtplib
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, send_from_directory
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from ocr import extract_text


# =========================================================
# APPLICATION CONFIGURATION
# =========================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TIMEZONE = ZoneInfo("Asia/Kolkata")


def _load_dotenv(path):
    """Load simple KEY=VALUE pairs from .env when not already set."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


_load_dotenv(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__)
app.secret_key = os.environ.get(
    "SECRET_KEY",
    "replace-this-with-a-long-random-secret-key"
)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
USE_POSTGRES = bool(DATABASE_URL)

if USE_POSTGRES:
    import psycopg
    from psycopg.rows import dict_row
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError)
else:
    psycopg = None
    dict_row = None
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError,)

DB_PATH = os.environ.get(
    "DATABASE_PATH",
    os.path.join(BASE_DIR, "database.db")
)
UPLOAD_FOLDER = os.environ.get(
    "UPLOAD_FOLDER",
    os.path.join(BASE_DIR, "uploads")
)

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

scheduler = None


# =========================================================
# DATABASE
# =========================================================

def _adapt_sql_for_postgres(sql):
    """Translate SQLite '?' placeholders outside string literals to '%s'."""
    out = []
    in_quote = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("'")
                i += 1
            else:
                in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PostgresConnection:
    """Thin wrapper giving psycopg connections a sqlite3-compatible API."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        return self._conn.execute(_adapt_sql_for_postgres(sql), params)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        return self._conn.close()


def get_db():
    if USE_POSTGRES:
        conn = psycopg.connect(
            DATABASE_URL,
            row_factory=dict_row,
            connect_timeout=30,
        )
        return _PostgresConnection(conn)

    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db():
    """Create tables and safely add columns to older databases."""
    id_col = (
        "SERIAL PRIMARY KEY"
        if USE_POSTGRES
        else "INTEGER PRIMARY KEY AUTOINCREMENT"
    )
    conn = get_db()
    try:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS users (
                id {id_col},
                first_name TEXT NOT NULL,
                last_name TEXT NOT NULL DEFAULT '',
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                phone TEXT
            )
        """)

        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS family_members (
                id {id_col},
                user_id INTEGER NOT NULL,
                member_name TEXT NOT NULL,
                relationship TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS documents (
                id {id_col},
                user_id INTEGER NOT NULL,
                document_name TEXT NOT NULL,
                category TEXT,
                expiry_date TEXT NOT NULL,
                file_name TEXT NOT NULL,
                uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
                email_reminder INTEGER DEFAULT 1,
                reminder_days TEXT DEFAULT '30,15,7,1',
                family_member_id INTEGER,
                FOREIGN KEY (user_id) REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS renewal_history (
                id {id_col},
                document_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                document_name TEXT NOT NULL,
                old_expiry_date TEXT NOT NULL,
                new_expiry_date TEXT NOT NULL,
                renewal_date TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS sent_reminders (
                id {id_col},
                document_id INTEGER NOT NULL,
                days_before INTEGER NOT NULL,
                sent_at TEXT,
                UNIQUE(document_id, days_before)
            )
        """)

        # Store password reset OTPs
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS password_reset_otps (
                id {id_col},
                email TEXT UNIQUE NOT NULL,
                otp_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                attempts INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Migrate databases created by earlier versions.
        if USE_POSTGRES:
            user_columns = {
                row["column_name"]
                for row in conn.execute("""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'users'
                """).fetchall()
            }
            document_columns = {
                row["column_name"]
                for row in conn.execute("""
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'documents'
                """).fetchall()
            }
        else:
            user_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(users)").fetchall()
            }
            document_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(documents)").fetchall()
            }

        if "phone" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN phone TEXT")

        migrations = {
            "email_reminder":
                "ALTER TABLE documents ADD COLUMN email_reminder INTEGER DEFAULT 1",
            "reminder_days":
                "ALTER TABLE documents ADD COLUMN reminder_days TEXT DEFAULT '30,15,7,1'",
            "family_member_id":
                "ALTER TABLE documents ADD COLUMN family_member_id INTEGER"
        }
        for column, sql in migrations.items():
            if column not in document_columns:
                conn.execute(sql)

        conn.commit()
        if USE_POSTGRES:
            print("DocuAlert PostgreSQL database initialized.")
        else:
            print("DocuAlert SQLite database initialized:", DB_PATH)
    finally:
        conn.close()
# =========================================================
# EMAIL DELIVERY (HTTPS API + GMAIL SMTP FALLBACK)
# =========================================================

def _get_email_config():
    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    resend_from = os.environ.get(
        "RESEND_FROM",
        "DocuAlert <onboarding@resend.dev>",
    ).strip()
    brevo_key = os.environ.get("BREVO_API_KEY", "").strip()
    gmail_address = os.environ.get("GMAIL_ADDRESS", "").strip()
    gmail_password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    brevo_sender = (os.environ.get("BREVO_SENDER_EMAIL") or gmail_address).strip()
    return {
        "resend_key": resend_key,
        "resend_from": resend_from,
        "brevo_key": brevo_key,
        "brevo_sender": brevo_sender,
        "gmail_address": gmail_address,
        "gmail_password": gmail_password,
    }


def is_email_configured():
    cfg = _get_email_config()
    return bool(
        cfg["resend_key"]
        or (cfg["brevo_key"] and cfg["brevo_sender"])
        or (cfg["gmail_address"] and cfg["gmail_password"])
    )


def _send_via_https_api(url, headers, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        if 200 <= resp.status < 300:
            return True
    return False


def send_email(to_email, subject, body):
    """Send email via Resend/Brevo HTTPS API if configured, else Gmail SMTP."""
    cfg = _get_email_config()

    if cfg["resend_key"]:
        try:
            ok = _send_via_https_api(
                "https://api.resend.com/emails",
                {"Authorization": f"Bearer {cfg['resend_key']}"},
                {
                    "from": cfg["resend_from"],
                    "to": [to_email],
                    "subject": subject,
                    "text": body,
                },
            )
            if ok:
                return True
        except Exception:
            app.logger.exception("Resend email delivery failed.")

    if cfg["brevo_key"] and cfg["brevo_sender"]:
        try:
            ok = _send_via_https_api(
                "https://api.brevo.com/v3/smtp/email",
                {"api-key": cfg["brevo_key"]},
                {
                    "sender": {"name": "DocuAlert", "email": cfg["brevo_sender"]},
                    "to": [{"email": to_email}],
                    "subject": subject,
                    "textContent": body,
                },
            )
            if ok:
                return True
        except Exception:
            app.logger.exception("Brevo email delivery failed.")

    gmail_address = cfg["gmail_address"]
    gmail_password = cfg["gmail_password"]
    if not gmail_address or not gmail_password:
        app.logger.error(
            "Email delivery is not configured: set GMAIL_ADDRESS and "
            "GMAIL_APP_PASSWORD (or RESEND_API_KEY / BREVO_API_KEY)."
        )
        return False

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = gmail_address
    message["To"] = to_email
    message.set_content(body)

    # Try STARTTLS (587) first, then SSL (465) with short timeouts for gunicorn.
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=10) as server:
            server.starttls()
            server.login(gmail_address, gmail_password)
            server.send_message(message)
        return True
    except Exception:
        app.logger.exception("Gmail SMTP (587) failed; trying SSL (465).")

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=10) as server:
            server.login(gmail_address, gmail_password)
            server.send_message(message)
        return True
    except Exception:
        app.logger.exception("Gmail SMTP_SSL (465) failed.")
        return False


def send_password_reset_otp(email, otp):
    body = f"""Hello,

Your DocuAlert password reset OTP is: {otp}

This OTP is valid for 5 minutes.

If you did not request this, please ignore this email.

Regards,
DocuAlert Team
"""
    return send_email(email, "DocuAlert - Password Reset OTP", body)


# =========================================================
# COMMON HELPERS
# =========================================================

def get_today():
    return datetime.now(TIMEZONE).date()


def valid_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def allowed_file(filename):
    return (
        bool(filename)
        and "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        user_id = session.get("user_id")
        if not user_id:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))

        conn = get_db()
        try:
            user = conn.execute(
                "SELECT id FROM users WHERE id = ?",
                (user_id,)
            ).fetchone()
        finally:
            conn.close()

        if not user:
            session.clear()
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))

        return view(*args, **kwargs)
    return wrapped_view


def get_user_document(document_id):
    conn = get_db()
    try:
        return conn.execute("""
            SELECT *
            FROM documents
            WHERE id = ? AND user_id = ?
        """, (document_id, session["user_id"])).fetchone()
    finally:
        conn.close()


def make_stored_filename(user_id, original_filename, prefix=""):
    safe_name = secure_filename(original_filename)
    if not safe_name:
        raise ValueError("Invalid file name.")
    return f"{prefix}{user_id}_{secrets.token_hex(12)}_{safe_name}"


def get_family_members():
    conn = get_db()
    try:
        return conn.execute("""
            SELECT id, member_name, relationship
            FROM family_members
            WHERE user_id = ?
            ORDER BY member_name
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()


# =========================================================
# HOME
# =========================================================

@app.route("/")
def home():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


# =========================================================
# REGISTER
# =========================================================

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not all([full_name, email, phone, password, confirm_password]):
            flash("Please fill all required fields.", "warning")
            return render_template("register.html")

        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Please enter a valid email address.", "warning")
            return render_template("register.html")

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("register.html")

        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "warning")
            return render_template("register.html")

        parts = full_name.split(maxsplit=1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) > 1 else ""
        password_hash = generate_password_hash(password)

        conn = get_db()
        try:
            conn.execute("""
                INSERT INTO users
                    (first_name, last_name, email, password, phone)
                VALUES (?, ?, ?, ?, ?)
            """, (first_name, last_name, email, password_hash, phone))
            conn.commit()
            flash("Registration successful. Please log in.", "success")
            return redirect(url_for("login", email=email))
        except DB_INTEGRITY_ERRORS:
            conn.rollback()
            flash("This email address is already registered.", "danger")
        finally:
            conn.close()

    return render_template("register.html")
# =========================================================
# FORGOT PASSWORD - SEND OTP
# =========================================================

@app.route("/forgot_password", methods=["GET", "POST"])
def forgot_password():
    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()

        if not email:
            flash("Please enter your registered email.", "warning")
            return render_template("forgot_password.html", email=email)

        if not is_email_configured():
            app.logger.error(
                "Password reset requested for %s, but no email provider is configured.",
                email,
            )
            flash(
                "Email service is not configured on the server. Please contact the administrator.",
                "danger",
            )
            return render_template("forgot_password.html", email=email)

        conn = get_db()
        try:
            user = conn.execute(
                "SELECT id FROM users WHERE email = ?",
                (email,)
            ).fetchone()

            if not user:
                flash("If this email is registered, an OTP will be sent.", "info")
                return render_template("forgot_password.html", email=email)

            now = datetime.now(TIMEZONE)
            existing = conn.execute(
                "SELECT created_at FROM password_reset_otps WHERE email = ?",
                (email,)
            ).fetchone()

            # Limit repeated OTP requests
            if existing and existing["created_at"]:
                try:
                    last_sent = datetime.fromisoformat(existing["created_at"])
                    if last_sent.tzinfo is None:
                        last_sent = last_sent.replace(tzinfo=TIMEZONE)

                    if now - last_sent < timedelta(seconds=60):
                        flash("Please wait 60 seconds before requesting another OTP.", "warning")
                        return render_template("forgot_password.html", email=email)
                except ValueError:
                    pass

            otp = f"{secrets.randbelow(1000000):06d}"
            otp_hash = generate_password_hash(otp)
            expires_at = (now + timedelta(minutes=5)).isoformat()

            conn.execute("""
                INSERT INTO password_reset_otps
                    (email, otp_hash, expires_at, attempts, created_at)
                VALUES (?, ?, ?, 0, ?)
                ON CONFLICT(email) DO UPDATE SET
                    otp_hash = excluded.otp_hash,
                    expires_at = excluded.expires_at,
                    attempts = 0,
                    created_at = excluded.created_at
            """, (email, otp_hash, expires_at, now.isoformat()))
            conn.commit()

        finally:
            conn.close()

        if send_password_reset_otp(email, otp):
            flash("OTP sent to your registered email address.", "success")
            return redirect(url_for("verify_otp", email=email))

        conn = get_db()
        try:
            conn.execute(
                "DELETE FROM password_reset_otps WHERE email = ?",
                (email,)
            )
            conn.commit()
        finally:
            conn.close()

        flash("Unable to send OTP email. Please check email server settings or try again later.", "danger")

    return render_template("forgot_password.html", email=email)

# =========================================================
# VERIFY OTP
# =========================================================

@app.route("/verify_otp", methods=["GET", "POST"])
def verify_otp():
    email = request.args.get("email", "").strip().lower()

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        otp = request.form.get("otp", "").strip()

        conn = get_db()
        try:
            record = conn.execute("""
                SELECT * FROM password_reset_otps
                WHERE email = ?
            """, (email,)).fetchone()

            if not record:
                flash("OTP not found. Please request a new OTP.", "warning")
                return redirect(url_for("forgot_password"))

            if record["attempts"] >= 5:
                conn.execute(
                    "DELETE FROM password_reset_otps WHERE email = ?",
                    (email,)
                )
                conn.commit()
                flash("Too many attempts. Please request a new OTP.", "danger")
                return redirect(url_for("forgot_password"))

            expiry = datetime.fromisoformat(record["expires_at"])
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=TIMEZONE)

            if datetime.now(TIMEZONE) > expiry:
                conn.execute(
                    "DELETE FROM password_reset_otps WHERE email = ?",
                    (email,)
                )
                conn.commit()
                flash("OTP expired. Please request a new OTP.", "warning")
                return redirect(url_for("forgot_password"))

            if not check_password_hash(record["otp_hash"], otp):
                conn.execute("""
                    UPDATE password_reset_otps
                    SET attempts = attempts + 1
                    WHERE email = ?
                """, (email,))
                conn.commit()
                flash("Incorrect OTP. Please try again.", "danger")
                return render_template("verify_otp.html", email=email)

            session["password_reset_email"] = email
            return redirect(url_for("reset_password"))

        finally:
            conn.close()

    if not email:
        return redirect(url_for("forgot_password"))

    return render_template("verify_otp.html", email=email)


# =========================================================
# RESET PASSWORD
# =========================================================

@app.route("/reset_password", methods=["GET", "POST"])
def reset_password():
    email = session.get("password_reset_email")

    if not email:
        flash("Please verify your OTP first.", "warning")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(password) < 8:
            flash("Password must contain at least 8 characters.", "warning")
            return render_template("reset_password.html")

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("reset_password.html")

        conn = get_db()
        try:
            user = conn.execute(
                "SELECT id FROM users WHERE email = ?",
                (email,)
            ).fetchone()

            if not user:
                session.pop("password_reset_email", None)
                flash("Account not found.", "danger")
                return redirect(url_for("forgot_password"))

            conn.execute("""
                UPDATE users
                SET password = ?
                WHERE email = ?
            """, (generate_password_hash(password), email))

            conn.execute(
                "DELETE FROM password_reset_otps WHERE email = ?",
                (email,)
            )

            conn.commit()

        finally:
            conn.close()

        session.pop("password_reset_email", None)
        flash("Password changed successfully. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("reset_password.html")



# =========================================================
# LOGIN / LOGOUT
# =========================================================


@app.route("/login", methods=["GET", "POST"])
def login():
    prefill_email = request.args.get("email", "").strip().lower()

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        remember_me = bool(request.form.get("remember"))
        prefill_email = email

        conn = get_db()
        try:
            user = conn.execute(
                "SELECT * FROM users WHERE email = ?",
                (email,)
            ).fetchone()

            if user:
                stored_password = user["password"]
                password_valid = False

                # Check the current hashed password
                try:
                    password_valid = check_password_hash(
                        stored_password, password
                    )
                except (ValueError, TypeError):
                    password_valid = False

                # Support older accounts that stored plain passwords
                if not password_valid and stored_password == password:
                    password_valid = True

                    # Upgrade old password to a secure hash
                    new_hash = generate_password_hash(password)

                    conn.execute(
                        "UPDATE users SET password = ? WHERE id = ?",
                        (new_hash, user["id"])
                    )
                    conn.commit()

                if password_valid:
                    session.clear()
                    session["user_id"] = user["id"]
                    session["user_name"] = user["first_name"]
                    session.permanent = remember_me

                    flash("Welcome to DocuAlert!", "success")
                    return redirect(url_for("dashboard"))

        finally:
            conn.close()

        flash("Invalid email or password.", "danger")

    return render_template("login.html", prefill_email=prefill_email)

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# =========================================================
# DASHBOARD
# =========================================================

@app.route("/dashboard")
@login_required
def dashboard():
    conn = get_db()
    try:
        documents = conn.execute("""
            SELECT *
            FROM documents
            WHERE user_id = ?
            ORDER BY expiry_date ASC
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    today = get_today()
    total = len(documents)
    expired = 0
    expiring_soon = 0
    valid = 0

    for doc in documents:
        expiry = valid_date(doc["expiry_date"])
        if not expiry:
            continue
        days_left = (expiry - today).days
        if days_left < 0:
            expired += 1
        elif days_left <= 30:
            expiring_soon += 1
        else:
            valid += 1

    return render_template(
        "dashboard.html",
        documents=documents,
        total=total,
        expired=expired,
        expiring_soon=expiring_soon,
        valid=valid,
        today_date=today.isoformat(),
        soon_date=(today + timedelta(days=30)).isoformat()
    )


# =========================================================
# ADD DOCUMENT
# =========================================================

@app.route("/add_document", methods=["GET", "POST"])
@login_required
def add_document():
    members = get_family_members()

    if request.method == "POST":
        document_name = request.form.get("document_name", "").strip()
        category = request.form.get("category", "").strip()
        expiry_date = request.form.get("expiry_date", "").strip()
        file = request.files.get("document_file")
        family_member_id = request.form.get("family_member_id", "").strip()

        if not document_name or not expiry_date or not file or not file.filename:
            flash("Please complete all required fields.", "warning")
            return render_template("add_document.html", members=members)

        if not valid_date(expiry_date):
            flash("Please enter a valid expiry date.", "warning")
            return render_template("add_document.html", members=members)

        if not allowed_file(file.filename):
            flash("Only PDF, PNG, JPG and JPEG files are allowed.", "danger")
            return render_template("add_document.html", members=members)

        if family_member_id:
            try:
                family_member_id = int(family_member_id)
            except ValueError:
                flash("Invalid family member selected.", "danger")
                return render_template("add_document.html", members=members)

            conn = get_db()
            try:
                member = conn.execute("""
                    SELECT id FROM family_members
                    WHERE id = ? AND user_id = ?
                """, (family_member_id, session["user_id"])).fetchone()
            finally:
                conn.close()

            if not member:
                flash("Invalid family member selected.", "danger")
                return render_template("add_document.html", members=members)
        else:
            family_member_id = None

        selected_days = set(request.form.getlist("reminder_days"))
        allowed_days = ["30", "15", "7", "1"]
        reminder_days = ",".join(
            day for day in allowed_days if day in selected_days
        )
        email_reminder = 1 if request.form.get("email_reminder") == "yes" else 0

        try:
            stored_name = make_stored_filename(
                session["user_id"], file.filename
            )
        except ValueError as error:
            flash(str(error), "danger")
            return render_template("add_document.html", members=members)

        file_path = os.path.join(UPLOAD_FOLDER, stored_name)
        file.save(file_path)

        conn = get_db()
        try:
            conn.execute("""
                INSERT INTO documents (
                    user_id, document_name, category, expiry_date,
                    file_name, email_reminder, reminder_days,
                    family_member_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                session["user_id"], document_name, category, expiry_date,
                stored_name, email_reminder, reminder_days, family_member_id
            ))
            conn.commit()
        except Exception:
            if os.path.isfile(file_path):
                os.remove(file_path)
            app.logger.exception("Unable to save document")
            flash("Unable to save document. Please try again.", "danger")
            return render_template("add_document.html", members=members)
        finally:
            conn.close()

        flash("Document uploaded successfully!", "success")
        return redirect(url_for("my_documents"))

    return render_template("add_document.html", members=members)


# =========================================================
# OCR SCANNER
# =========================================================

@app.route("/ocr_scanner", methods=["GET", "POST"])
@login_required
def ocr_scanner():
    if request.method == "POST":
        action = request.form.get("action", "scan")

        # Save a previously scanned document after user confirmation.
        if action == "save_document":
            document_name = request.form.get("document_name", "").strip()
            category = request.form.get("category", "").strip()
            expiry_date = request.form.get("expiry_date", "").strip()
            pending_file = request.form.get("pending_file", "")
            safe_name = secure_filename(pending_file)
            expected_prefix = f"ocr_{session['user_id']}_"

            if (
                not document_name
                or not valid_date(expiry_date)
                or safe_name != pending_file
                or not safe_name.startswith(expected_prefix)
                or not allowed_file(safe_name)
            ):
                flash("Invalid scanned document details.", "danger")
                return redirect(url_for("ocr_scanner"))

            file_path = os.path.join(UPLOAD_FOLDER, safe_name)
            if not os.path.isfile(file_path):
                flash("Scanned file not found. Please scan again.", "danger")
                return redirect(url_for("ocr_scanner"))

            conn = get_db()
            try:
                conn.execute("""
                    INSERT INTO documents (
                        user_id, document_name, category, expiry_date,
                        file_name, email_reminder, reminder_days
                    )
                    VALUES (?, ?, ?, ?, ?, 1, '30,15,7,1')
                """, (
                    session["user_id"], document_name, category,
                    expiry_date, safe_name
                ))
                conn.commit()
            except Exception:
                app.logger.exception("Unable to save OCR document")
                flash("Unable to save scanned document.", "danger")
                return redirect(url_for("ocr_scanner"))
            finally:
                conn.close()

            flash("OCR document saved successfully!", "success")
            return redirect(url_for("my_documents"))

        # Upload and scan a new document.
        file = request.files.get("file")
        if not file or not file.filename:
            flash("Please select a document.", "warning")
            return render_template(
                "ocr_scanner.html",
                extracted_text="",
                detected_dates=[],
                detected_expiry_date="",
                pending_file=""
            )

        if not allowed_file(file.filename):
            flash("Only PDF, PNG, JPG and JPEG files are allowed.", "danger")
            return render_template(
                "ocr_scanner.html",
                extracted_text="",
                detected_dates=[],
                detected_expiry_date="",
                pending_file=""
            )

        try:
            stored_name = make_stored_filename(
                session["user_id"], file.filename, prefix=f"ocr_{session['user_id']}_"
            )
            file_path = os.path.join(UPLOAD_FOLDER, stored_name)
            file.save(file_path)
            extracted_text = extract_text(file_path)

            if not extracted_text or not extracted_text.strip():
                raise ValueError(
                    "No readable text found. Please upload a clearer document."
                )

        
            

            date_pattern = (
                r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}-\d{2}-\d{2})\b"
            )
            detected_dates = re.findall(date_pattern, extracted_text)
            detected_expiry_date = ""

            formats = ("%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%m-%d-%Y", "%Y-%m-%d")
            for raw_date in detected_dates:
                for fmt in formats:
                    try:
                        parsed = datetime.strptime(raw_date, fmt).date()
                        detected_expiry_date = parsed.isoformat()
                        break
                    except ValueError:
                        continue
                if detected_expiry_date:
                    break

            return render_template(
                "ocr_scanner.html",
                extracted_text=extracted_text,
                detected_dates=detected_dates,
                detected_expiry_date=detected_expiry_date,
                pending_file=stored_name
            )

        except Exception as error:
            if "file_path" in locals() and os.path.isfile(file_path):
                os.remove(file_path)
            app.logger.exception("OCR scanning failed")
            flash(str(error), "danger")
            return render_template(
                "ocr_scanner.html",
                extracted_text="",
                detected_dates=[],
                detected_expiry_date="",
                pending_file=""
            )

    return render_template(
        "ocr_scanner.html",
        extracted_text="",
        detected_dates=[],
        detected_expiry_date="",
        pending_file=""
    )


# =========================================================
# FAMILY MEMBERS
# =========================================================

@app.route("/family_members", methods=["GET", "POST"])
@login_required
def family_members():
    conn = get_db()
    try:
        if request.method == "POST":
            member_name = request.form.get("member_name", "").strip()
            relationship = request.form.get("relationship", "").strip()

            if not member_name:
                flash("Please enter a family member name.", "warning")
            else:
                conn.execute("""
                    INSERT INTO family_members
                        (user_id, member_name, relationship)
                    VALUES (?, ?, ?)
                """, (session["user_id"], member_name, relationship))
                conn.commit()
                flash("Family member added successfully!", "success")

        members = conn.execute("""
            SELECT *
            FROM family_members
            WHERE user_id = ?
            ORDER BY id DESC
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    return render_template("family_members.html", members=members)


@app.route("/delete_family_member/<int:member_id>", methods=["POST"])
@login_required
def delete_family_member(member_id):
    conn = get_db()
    try:
        conn.execute("""
            UPDATE documents
            SET family_member_id = NULL
            WHERE family_member_id = ? AND user_id = ?
        """, (member_id, session["user_id"]))

        conn.execute("""
            DELETE FROM family_members
            WHERE id = ? AND user_id = ?
        """, (member_id, session["user_id"]))
        conn.commit()
        flash("Family member deleted successfully!", "success")
    finally:
        conn.close()

    return redirect(url_for("family_members"))


# =========================================================
# MY DOCUMENTS
# =========================================================

@app.route("/my_documents")
@login_required
def my_documents():
    conn = get_db()
    try:
        documents = conn.execute("""
            SELECT
                documents.*,
                family_members.member_name AS owner_name,
                family_members.relationship AS owner_relationship
            FROM documents
            LEFT JOIN family_members
                ON documents.family_member_id = family_members.id
                AND documents.user_id = family_members.user_id
            WHERE documents.user_id = ?
            ORDER BY documents.expiry_date ASC
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    return render_template("my_documents.html", documents=documents)


# =========================================================
# RENEWAL HISTORY
# =========================================================

@app.route("/renewal_history")
@login_required
def renewal_history():
    conn = get_db()
    try:
        history = conn.execute("""
            SELECT
                renewal_history.*,
                family_members.member_name AS owner_name
            FROM renewal_history
            LEFT JOIN documents
                ON renewal_history.document_id = documents.id
            LEFT JOIN family_members
                ON documents.family_member_id = family_members.id
            WHERE renewal_history.user_id = ?
            ORDER BY renewal_history.id DESC
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    return render_template("renewal_history.html", history=history)


# =========================================================
# EXPIRY CALENDAR
# =========================================================

@app.route("/expiry_calendar")
@login_required
def expiry_calendar():
    conn = get_db()
    try:
        documents = conn.execute("""
            SELECT id, document_name, category, expiry_date
            FROM documents
            WHERE user_id = ?
            ORDER BY expiry_date ASC
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    return render_template("expiry_calendar.html", documents=documents)


# =========================================================
# RENEW DOCUMENT
# =========================================================

@app.route("/renew_document/<int:document_id>", methods=["GET", "POST"])
@login_required
def renew_document(document_id):
    conn = get_db()
    try:
        doc = conn.execute("""
            SELECT *
            FROM documents
            WHERE id = ? AND user_id = ?
        """, (document_id, session["user_id"])).fetchone()

        if not doc:
            flash("Document not found.", "danger")
            return redirect(url_for("my_documents"))

        if request.method == "POST":
            new_expiry_date = request.form.get("new_expiry_date", "").strip()
            new_date = valid_date(new_expiry_date)

            if not new_date:
                flash("Please enter a valid expiry date.", "danger")
                return redirect(url_for(
                    "renew_document", document_id=document_id
                ))

            old_date = valid_date(doc["expiry_date"])
            if old_date and new_date <= old_date:
                flash(
                    "New expiry date must be later than the current expiry date.",
                    "warning"
                )
                return redirect(url_for(
                    "renew_document", document_id=document_id
                ))

            conn.execute("""
                INSERT INTO renewal_history (
                    document_id, user_id, document_name,
                    old_expiry_date, new_expiry_date, renewal_date
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                document_id,
                session["user_id"],
                doc["document_name"],
                doc["expiry_date"],
                new_expiry_date,
                get_today().isoformat()
            ))

            conn.execute("""
                UPDATE documents
                SET expiry_date = ?
                WHERE id = ? AND user_id = ?
            """, (new_expiry_date, document_id, session["user_id"]))

            # A renewed document can receive reminders for its new expiry date.
            conn.execute(
                "DELETE FROM sent_reminders WHERE document_id = ?",
                (document_id,)
            )
            conn.commit()
            flash("Document renewed successfully!", "success")
            return redirect(url_for("my_documents"))
    finally:
        conn.close()

    return render_template("renew_document.html", doc=doc)


# =========================================================
# DOWNLOAD DOCUMENT
# =========================================================

@app.route("/download/<int:document_id>")
@login_required
def download_document(document_id):
    doc = get_user_document(document_id)

    if not doc:
        flash("Document not found.", "danger")
        return redirect(url_for("my_documents"))

    file_path = os.path.join(UPLOAD_FOLDER, doc["file_name"])
    if not os.path.isfile(file_path):
        flash("The document file is missing from storage.", "danger")
        return redirect(url_for("my_documents"))

    return send_from_directory(
        UPLOAD_FOLDER,
        doc["file_name"],
        as_attachment=True
    )


# =========================================================
# DELETE DOCUMENT
# =========================================================

@app.route("/delete/<int:document_id>", methods=["POST"])
@login_required
def delete_document(document_id):
    conn = get_db()
    try:
        doc = conn.execute("""
            SELECT file_name
            FROM documents
            WHERE id = ? AND user_id = ?
        """, (document_id, session["user_id"])).fetchone()

        if not doc:
            flash("Document not found.", "danger")
            return redirect(url_for("my_documents"))

        conn.execute("""
            DELETE FROM renewal_history
            WHERE document_id = ? AND user_id = ?
        """, (document_id, session["user_id"]))

        conn.execute(
            "DELETE FROM sent_reminders WHERE document_id = ?",
            (document_id,)
        )

        conn.execute("""
            DELETE FROM documents
            WHERE id = ? AND user_id = ?
        """, (document_id, session["user_id"]))
        conn.commit()

        file_path = os.path.join(UPLOAD_FOLDER, doc["file_name"])
        if os.path.isfile(file_path):
            os.remove(file_path)

        flash("Document deleted successfully.", "success")
    finally:
        conn.close()

    return redirect(url_for("my_documents"))


# =========================================================
# REPORTS AND ANALYTICS
# =========================================================

@app.route("/reports")
@login_required
def reports():
    conn = get_db()
    try:
        documents = conn.execute("""
            SELECT category, expiry_date
            FROM documents
            WHERE user_id = ?
        """, (session["user_id"],)).fetchall()

        category_stats = conn.execute("""
            SELECT
                COALESCE(NULLIF(category, ''), 'Uncategorized') AS category,
                COUNT(*) AS total
            FROM documents
            WHERE user_id = ?
            GROUP BY COALESCE(NULLIF(category, ''), 'Uncategorized')
            ORDER BY total DESC
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    today = get_today()
    total = len(documents)
    expired = 0
    expiring_soon = 0
    valid = 0

    for doc in documents:
        expiry = valid_date(doc["expiry_date"])
        if not expiry:
            continue
        days_left = (expiry - today).days
        if days_left < 0:
            expired += 1
        elif days_left <= 30:
            expiring_soon += 1
        else:
            valid += 1

    return render_template(
        "reports.html",
        documents=documents,
        category_stats=category_stats,
        total=total,
        expired=expired,
        expiring_soon=expiring_soon,
        valid=valid
    )


# =========================================================
# EMAIL EXPIRY REMINDERS
# =========================================================

def send_expiry_reminders():
    if not is_email_configured():
        app.logger.warning("Email settings missing. Reminders skipped.")
        return

    conn = get_db()
    try:
        documents = conn.execute("""
            SELECT
                d.id,
                d.document_name,
                d.expiry_date,
                d.reminder_days,
                u.email,
                u.first_name
            FROM documents AS d
            JOIN users AS u ON d.user_id = u.id
            WHERE d.email_reminder = 1
        """).fetchall()

        today = get_today()

        for doc in documents:
            expiry = valid_date(doc["expiry_date"])
            if not expiry:
                continue

            days_left = (expiry - today).days
            selected_days = {
                item.strip()
                for item in (doc["reminder_days"] or "").split(",")
                if item.strip()
            }

            if str(days_left) not in selected_days:
                continue

            already_sent = conn.execute("""
                SELECT id
                FROM sent_reminders
                WHERE document_id = ? AND days_before = ?
            """, (doc["id"], days_left)).fetchone()

            if already_sent:
                continue

            subject = f"DocuAlert: {doc['document_name']} expiry reminder"
            body = f"""Hello {doc['first_name']},

This is an expiry reminder from DocuAlert.

Your document "{doc['document_name']}" will expire in {days_left} day(s).
Expiry date: {expiry.strftime('%d-%m-%Y')}

Please take the necessary steps for renewal.

Regards,
DocuAlert Team
"""

            if send_email(doc["email"], subject, body):
                conn.execute("""
                    INSERT INTO sent_reminders
                        (document_id, days_before, sent_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT (document_id, days_before) DO NOTHING
                """, (
                    doc["id"],
                    days_left,
                    datetime.now(TIMEZONE).isoformat()
                ))
                conn.commit()
                app.logger.info(
                    "Reminder sent for document %s", doc["document_name"]
                )
            else:
                app.logger.error(
                    "Email sending failed for document %s",
                    doc["document_name"]
                )
    finally:
        conn.close()


@app.route("/test-reminder")
@login_required
def test_reminder():
    send_expiry_reminders()
    flash(
        "Reminder check completed. Check your email and server logs.",
        "info"
    )
    return redirect(url_for("dashboard"))


# =========================================================
# ERROR HANDLERS
# =========================================================

@app.errorhandler(413)
def file_too_large(error):
    flash("File is too large. Maximum allowed size is 10 MB.", "danger")
    return redirect(url_for("add_document"))


# =========================================================
# SCHEDULER
# =========================================================

def start_scheduler():
    global scheduler

    if scheduler and scheduler.running:
        return

    scheduler = BackgroundScheduler(timezone=TIMEZONE)

    scheduler.add_job(
        send_expiry_reminders,
        trigger="cron",
        hour=9,
        minute=0,
        id="document_expiry_reminders",
        replace_existing=True,
        max_instances=1,
        coalesce=True
    )

    scheduler.start()

    app.logger.warning(
        "DOCUALERT SCHEDULER CHECK: running=%s",
        scheduler.running
    )
# =========================================================
# APPLICATION STARTUP
# =========================================================

init_db()

if not USE_POSTGRES and os.environ.get("RENDER"):
    app.logger.warning(
        "Running on Render without DATABASE_URL; local SQLite data will be "
        "lost on restart. Configure DATABASE_URL (PostgreSQL) for persistent "
        "accounts."
    )

if os.environ.get("ENABLE_SCHEDULER") == "1":
    try:
        start_scheduler()
        app.logger.info("DocuAlert scheduler started successfully.")
    except Exception:
        app.logger.exception("DOCUALERT SCHEDULER FAILED TO START")


if __name__ == "__main__":
    if not scheduler:
        start_scheduler()

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8000)),
        debug=False,
        use_reloader=False
    )