import hashlib
import hmac
import json
import os
import re
import sqlite3
import secrets
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, send_from_directory, abort, jsonify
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

DATABASE_URL = (
    os.environ.get("DATABASE_URL")
    or os.environ.get("SUPABASE_DB_URL")
    or ""
).strip()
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
        connect_kwargs = {
            "row_factory": dict_row,
            "connect_timeout": 30,
        }
        is_local_pg = "localhost" in DATABASE_URL or "127.0.0.1" in DATABASE_URL
        if "sslmode=" not in DATABASE_URL and not is_local_pg:
            connect_kwargs["sslmode"] = "require"
        conn = psycopg.connect(DATABASE_URL, **connect_kwargs)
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

        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS feedback (
                id {id_col},
                user_id INTEGER NOT NULL,
                rating INTEGER NOT NULL,
                category TEXT NOT NULL,
                message TEXT NOT NULL,
                suggestions TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS support_messages (
                id {id_col},
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
                    ON DELETE CASCADE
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
        if "is_admin" not in user_columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0"
            )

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

    # Use Gmail SMTP over SSL (port 465) first, with STARTTLS (587) fallback.
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
            server.login(gmail_address, gmail_password)
            server.send_message(message)
        return True
    except smtplib.SMTPAuthenticationError:
        app.logger.exception(
            "Gmail SMTP authentication failed. Ensure GMAIL_ADDRESS and a "
            "16-character Gmail App Password (GMAIL_APP_PASSWORD) are valid."
        )
        return False
    except Exception:
        app.logger.exception("Gmail SMTP_SSL (465) failed; trying STARTTLS (587).")

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(gmail_address, gmail_password)
            server.send_message(message)
        return True
    except Exception:
        app.logger.exception("Gmail SMTP (587) failed.")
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


EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

FEEDBACK_CATEGORIES = (
    "UI/Design",
    "Document Management",
    "OCR Scanner",
    "Reminder System",
    "Performance",
    "Other",
)


def _get_admin_emails():
    return {
        item.strip().lower()
        for item in os.environ.get("ADMIN_EMAILS", "").split(",")
        if item.strip()
    }


def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = get_csrf_token


def validate_csrf():
    session_token = session.get("_csrf_token")
    submitted_token = request.form.get("csrf_token", "")
    return bool(
        session_token
        and submitted_token
        and secrets.compare_digest(session_token, submitted_token)
    )


def is_current_user_admin():
    user_id = session.get("user_id")
    if not user_id:
        return False
    conn = get_db()
    try:
        user = conn.execute(
            "SELECT email, is_admin FROM users WHERE id = ?",
            (user_id,)
        ).fetchone()
    finally:
        conn.close()
    if not user:
        return False
    return bool(user["is_admin"]) or (
        (user["email"] or "").strip().lower() in _get_admin_emails()
    )


app.jinja_env.globals["is_current_user_admin"] = is_current_user_admin


def admin_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if not is_current_user_admin():
            abort(403)
        return view(*args, **kwargs)
    return wrapped_view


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

OTP_COOLDOWN_SECONDS = 60
OTP_EXPIRY_MINUTES = 5
OTP_MAX_ATTEMPTS = 5


def _get_otp_cooldown_remaining(conn, email):
    existing = conn.execute(
        "SELECT created_at FROM password_reset_otps WHERE LOWER(TRIM(email)) = ?",
        (email,)
    ).fetchone()
    if not existing or not existing["created_at"]:
        return 0
    try:
        last_sent = datetime.fromisoformat(existing["created_at"])
        if last_sent.tzinfo is None:
            last_sent = last_sent.replace(tzinfo=TIMEZONE)
        elapsed = (datetime.now(TIMEZONE) - last_sent).total_seconds()
        if elapsed < OTP_COOLDOWN_SECONDS:
            return max(1, int(OTP_COOLDOWN_SECONDS - elapsed))
    except ValueError:
        return 0
    return 0


def _issue_and_send_otp(email):
    """Generate, hash, store (5-min expiry), and email a 6-digit OTP."""
    if not is_email_configured():
        app.logger.error(
            "Password reset requested for %s, but Gmail/email credentials are not configured.",
            email,
        )
        return (
            "not_configured",
            "Email service is not configured on the server. Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD.",
            "danger",
        )

    conn = get_db()
    try:
        user = conn.execute(
            "SELECT id, email FROM users WHERE LOWER(TRIM(email)) = ?",
            (email,)
        ).fetchone()

        if not user:
            return (
                "not_found",
                "If this email is registered, an OTP will be sent.",
                "info",
            )

        remaining = _get_otp_cooldown_remaining(conn, email)
        if remaining > 0:
            return (
                "cooldown",
                f"Please wait {remaining} second(s) before requesting another OTP.",
                "warning",
            )

        now = datetime.now(TIMEZONE)
        otp = f"{secrets.randbelow(1000000):06d}"
        otp_hash = generate_password_hash(otp)
        expires_at = (now + timedelta(minutes=OTP_EXPIRY_MINUTES)).isoformat()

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
        return (
            "sent",
            "OTP sent to your registered email address. It is valid for 5 minutes.",
            "success",
        )

    conn = get_db()
    try:
        conn.execute(
            "DELETE FROM password_reset_otps WHERE LOWER(TRIM(email)) = ?",
            (email,)
        )
        conn.commit()
    finally:
        conn.close()

    return (
        "send_failed",
        "Unable to send OTP email. Please check Gmail SMTP settings or try again later.",
        "danger",
    )


def _verify_and_upgrade_password(conn, user, password):
    """Verify hashed or legacy passwords and upgrade legacy formats in place."""
    stored_password = user["password"] or ""
    password_valid = False

    try:
        password_valid = check_password_hash(stored_password, password)
    except (ValueError, TypeError):
        password_valid = False

    if not password_valid and len(stored_password) == 64:
        try:
            int(stored_password, 16)
            sha256_hex = hashlib.sha256(password.encode("utf-8")).hexdigest()
            if hmac.compare_digest(stored_password.lower(), sha256_hex):
                password_valid = True
        except ValueError:
            password_valid = False

    if not password_valid and stored_password and hmac.compare_digest(stored_password, password):
        password_valid = True

    if password_valid and not stored_password.startswith(("scrypt:", "pbkdf2:")):
        new_hash = generate_password_hash(password)
        conn.execute(
            "UPDATE users SET password = ? WHERE id = ?",
            (new_hash, user["id"])
        )
        conn.commit()

    return password_valid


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
            existing_user = conn.execute(
                "SELECT id FROM users WHERE LOWER(TRIM(email)) = ?",
                (email,)
            ).fetchone()
            if existing_user:
                flash("This email address is already registered. Please log in.", "danger")
                return render_template("register.html")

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

        status, message, category = _issue_and_send_otp(email)
        flash(message, category)
        if status == "sent":
            return redirect(url_for("verify_otp", email=email))

    return render_template("forgot_password.html", email=email)


@app.route("/resend_otp", methods=["POST"])
def resend_otp():
    if not validate_csrf():
        abort(403)

    email = request.form.get("email", "").strip().lower()
    if not email:
        flash("Please enter your registered email.", "warning")
        return redirect(url_for("forgot_password"))

    _, message, category = _issue_and_send_otp(email)
    flash(message, category)
    return redirect(url_for("verify_otp", email=email))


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
                WHERE LOWER(TRIM(email)) = ?
            """, (email,)).fetchone()

            if not record:
                flash("OTP not found. Please request a new OTP.", "warning")
                return redirect(url_for("forgot_password"))

            if record["attempts"] >= OTP_MAX_ATTEMPTS:
                conn.execute(
                    "DELETE FROM password_reset_otps WHERE LOWER(TRIM(email)) = ?",
                    (email,)
                )
                conn.commit()
                flash("Too many incorrect attempts. Please request a new OTP.", "danger")
                return redirect(url_for("forgot_password"))

            expiry = datetime.fromisoformat(record["expires_at"])
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=TIMEZONE)

            if datetime.now(TIMEZONE) > expiry:
                conn.execute(
                    "DELETE FROM password_reset_otps WHERE LOWER(TRIM(email)) = ?",
                    (email,)
                )
                conn.commit()
                flash("OTP expired. Please request a new OTP.", "warning")
                return redirect(url_for("forgot_password"))

            if not check_password_hash(record["otp_hash"], otp):
                new_attempts = (record["attempts"] or 0) + 1
                if new_attempts >= OTP_MAX_ATTEMPTS:
                    conn.execute(
                        "DELETE FROM password_reset_otps WHERE LOWER(TRIM(email)) = ?",
                        (email,)
                    )
                    conn.commit()
                    flash("Too many incorrect OTP attempts. Please request a new OTP.", "danger")
                    return redirect(url_for("forgot_password"))

                conn.execute("""
                    UPDATE password_reset_otps
                    SET attempts = ?
                    WHERE LOWER(TRIM(email)) = ?
                """, (new_attempts, email))
                conn.commit()
                remaining_attempts = OTP_MAX_ATTEMPTS - new_attempts
                flash(
                    f"Incorrect OTP. {remaining_attempts} attempt(s) remaining.",
                    "danger",
                )
                cooldown_remaining = _get_otp_cooldown_remaining(conn, email)
                return render_template(
                    "verify_otp.html",
                    email=email,
                    cooldown_remaining=cooldown_remaining,
                )

            session["password_reset_email"] = email
            return redirect(url_for("reset_password"))

        finally:
            conn.close()

    if not email:
        return redirect(url_for("forgot_password"))

    conn = get_db()
    try:
        cooldown_remaining = _get_otp_cooldown_remaining(conn, email)
    finally:
        conn.close()

    return render_template(
        "verify_otp.html",
        email=email,
        cooldown_remaining=cooldown_remaining,
    )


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
                "SELECT id FROM users WHERE LOWER(TRIM(email)) = ?",
                (email,)
            ).fetchone()

            if not user:
                session.pop("password_reset_email", None)
                flash("Account not found.", "danger")
                return redirect(url_for("forgot_password"))

            conn.execute("""
                UPDATE users
                SET password = ?
                WHERE id = ?
            """, (generate_password_hash(password), user["id"]))

            conn.execute(
                "DELETE FROM password_reset_otps WHERE LOWER(TRIM(email)) = ?",
                (email,)
            )

            conn.commit()

        finally:
            conn.close()

        session.pop("password_reset_email", None)
        flash("Password changed successfully. Please log in.", "success")
        return redirect(url_for("login", email=email))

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

        if not email or not password:
            flash("Please enter both email and password.", "warning")
            return render_template("login.html", prefill_email=prefill_email)

        conn = get_db()
        try:
            user = conn.execute(
                "SELECT * FROM users WHERE LOWER(TRIM(email)) = ? ORDER BY id ASC LIMIT 1",
                (email,)
            ).fetchone()

            if user and _verify_and_upgrade_password(conn, user, password):
                session.clear()
                session["user_id"] = user["id"]
                session["user_name"] = user["first_name"]
                session.permanent = remember_me

                flash("Welcome to DocuAlert!", "success")
                return redirect(url_for("dashboard"))

            if user:
                flash("Invalid password. Please try again or use Forgot Password.", "danger")
            else:
                flash("No account found with this email address.", "danger")
        finally:
            conn.close()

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
# TRANSLATOR API (NO GOOGLE TRANSLATE)
# =========================================================

SUPPORTED_TRANSLATION_LANGS = {
    "en", "kn", "hi", "te", "ta", "ml", "mr", "bn",
    "gu", "pa", "ur", "es", "fr", "de", "ar",
}
_TRANSLATION_CACHE = {}


def _translate_single_text(text, target_lang):
    cache_key = (target_lang, text)
    if cache_key in _TRANSLATION_CACHE:
        return _TRANSLATION_CACHE[cache_key]

    query = urllib.parse.urlencode({
        "q": text[:500],
        "langpair": f"en|{target_lang}",
    })
    url = f"https://api.mymemory.translated.net/get?{query}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "DocuAlert/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            translated = (
                (payload.get("responseData") or {}).get("translatedText") or ""
            ).strip()
            if translated and "MYMEMORY WARNING" not in translated.upper():
                if len(_TRANSLATION_CACHE) < 2000:
                    _TRANSLATION_CACHE[cache_key] = translated
                return translated
    except Exception:
        pass
    return text


@app.route("/api/translate", methods=["POST"])
def api_translate():
    data = request.get_json(silent=True) or {}
    target = str(data.get("target", "en")).strip().lower()
    texts = data.get("texts")

    if target not in SUPPORTED_TRANSLATION_LANGS or not isinstance(texts, list):
        return jsonify({"ok": False, "translations": {}}), 400

    if target == "en":
        return jsonify({"ok": True, "translations": {}})

    translations = {}
    for raw in texts[:25]:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or len(cleaned) > 400:
            continue
        translations[cleaned] = _translate_single_text(cleaned, target)

    return jsonify({"ok": True, "translations": translations})


# =========================================================
# OCR SCANNER
# =========================================================

def _parse_single_date(raw_date):
    formats = ("%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%m-%d-%Y", "%Y-%m-%d")
    for fmt in formats:
        try:
            return datetime.strptime(raw_date, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _extract_dates_from_text(extracted_text):
    """Extract date strings and pick the best expiry date ISO string."""
    date_pattern = r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}-\d{2}-\d{2})\b"
    detected_dates = re.findall(date_pattern, extracted_text)
    detected_expiry_date = ""

    expiry_keywords = (
        "expiry", "expires", "exp date", "exp:", "valid thru",
        "valid till", "valid until", "valid upto", "valid up to",
        "validity", "due date", "date of expiry",
    )
    for line in extracted_text.splitlines():
        lowered = line.lower()
        if any(keyword in lowered for keyword in expiry_keywords):
            for raw_date in re.findall(date_pattern, line):
                parsed = _parse_single_date(raw_date)
                if parsed:
                    detected_expiry_date = parsed
                    break
        if detected_expiry_date:
            break

    if not detected_expiry_date:
        parsed_dates = [
            parsed for raw_date in detected_dates
            if (parsed := _parse_single_date(raw_date))
        ]
        if parsed_dates:
            detected_expiry_date = max(parsed_dates)

    return detected_dates, detected_expiry_date


def _is_ocr_error_text(text):
    if not text or not text.strip():
        return True
    lowered = text.strip().lower()
    return lowered.startswith((
        "ocr error:",
        "error:",
        "no text found",
        "unsupported file format",
    ))


@app.route("/api/ocr_extract", methods=["POST"])
@login_required
def api_ocr_extract():
    if not validate_csrf():
        return jsonify({"ok": False, "error": "Invalid security token. Please refresh the page."}), 403

    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"ok": False, "error": "Please select a document first."}), 400

    if not allowed_file(file.filename):
        return jsonify({"ok": False, "error": "Only PDF, PNG, JPG and JPEG files are allowed."}), 400

    file_path = None
    try:
        temp_name = make_stored_filename(
            session["user_id"], file.filename, prefix=f"tmp_ocr_{session['user_id']}_"
        )
        file_path = os.path.join(UPLOAD_FOLDER, temp_name)
        file.save(file_path)

        extracted_text = extract_text(file_path)
        if _is_ocr_error_text(extracted_text):
            return jsonify({
                "ok": False,
                "error": extracted_text if extracted_text and extracted_text.strip() else "No readable text found.",
            }), 422

        detected_dates, detected_expiry_date = _extract_dates_from_text(extracted_text)
        return jsonify({
            "ok": True,
            "extracted_text": extracted_text,
            "detected_dates": detected_dates,
            "expiry_date": detected_expiry_date,
        })
    except Exception as error:
        app.logger.exception("API OCR extraction failed")
        return jsonify({"ok": False, "error": str(error)}), 500
    finally:
        if file_path and os.path.isfile(file_path):
            os.remove(file_path)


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

            if _is_ocr_error_text(extracted_text):
                raise ValueError(
                    extracted_text.strip()
                    if extracted_text and extracted_text.strip()
                    else "No readable text found. Please upload a clearer document."
                )

            detected_dates, detected_expiry_date = _extract_dates_from_text(
                extracted_text
            )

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
# HELP & SUPPORT
# =========================================================

@app.route("/help_support", methods=["GET", "POST"])
@login_required
def help_support():
    conn = get_db()
    try:
        user = conn.execute(
            "SELECT first_name, last_name, email FROM users WHERE id = ?",
            (session["user_id"],)
        ).fetchone()

        default_name = ""
        default_email = ""
        if user:
            default_name = f"{user['first_name']} {user['last_name']}".strip()
            default_email = user["email"] or ""

        form_data = {
            "name": default_name,
            "email": default_email,
            "subject": "",
            "message": "",
        }

        if request.method == "POST":
            if not validate_csrf():
                abort(403)

            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            subject = request.form.get("subject", "").strip()
            message = request.form.get("message", "").strip()

            form_data = {
                "name": name,
                "email": email,
                "subject": subject,
                "message": message,
            }

            error_msg = None
            if not all([name, email, subject, message]):
                error_msg = "Please fill in all required support fields."
            elif len(name) < 2 or len(name) > 100:
                error_msg = "Name must be between 2 and 100 characters."
            elif not EMAIL_PATTERN.fullmatch(email):
                error_msg = "Please enter a valid email address."
            elif len(subject) < 3 or len(subject) > 150:
                error_msg = "Subject must be between 3 and 150 characters."
            elif len(message) < 10 or len(message) > 2000:
                error_msg = "Message must be between 10 and 2000 characters."

            if error_msg:
                flash(error_msg, "danger")
            else:
                created_at = datetime.now(TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")
                conn.execute("""
                    INSERT INTO support_messages
                        (user_id, name, email, subject, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    session["user_id"], name, email, subject, message, created_at
                ))
                conn.commit()
                flash(
                    "Your support message has been submitted successfully! We will respond soon.",
                    "success",
                )
                return redirect(url_for("help_support"))

        support_history = conn.execute("""
            SELECT id, subject, message, created_at
            FROM support_messages
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 10
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    return render_template(
        "help_support.html",
        form_data=form_data,
        support_history=support_history,
    )


# =========================================================
# FEEDBACK
# =========================================================

@app.route("/feedback", methods=["GET", "POST"])
@login_required
def feedback():
    form_data = {
        "rating": "",
        "category": "",
        "message": "",
        "suggestions": "",
    }

    conn = get_db()
    try:
        if request.method == "POST":
            if not validate_csrf():
                abort(403)

            raw_rating = request.form.get("rating", "").strip()
            category = request.form.get("category", "").strip()
            message = request.form.get("message", "").strip()
            suggestions = request.form.get("suggestions", "").strip()

            form_data = {
                "rating": raw_rating,
                "category": category,
                "message": message,
                "suggestions": suggestions,
            }

            try:
                rating = int(raw_rating)
            except ValueError:
                rating = 0

            error_msg = None
            if rating < 1 or rating > 5:
                error_msg = "Please select a star rating between 1 and 5."
            elif category not in FEEDBACK_CATEGORIES:
                error_msg = "Please select a valid feedback category."
            elif len(message) < 5 or len(message) > 2000:
                error_msg = "Feedback message must be between 5 and 2000 characters."
            elif len(suggestions) > 2000:
                error_msg = "Suggestions cannot exceed 2000 characters."

            if error_msg:
                flash(error_msg, "danger")
            else:
                created_at = datetime.now(TIMEZONE).strftime("%Y-%m-%d %H:%M:%S")
                conn.execute("""
                    INSERT INTO feedback
                        (user_id, rating, category, message, suggestions, status, created_at)
                    VALUES (?, ?, ?, ?, ?, 'Pending', ?)
                """, (
                    session["user_id"],
                    rating,
                    category,
                    message,
                    suggestions,
                    created_at,
                ))
                conn.commit()
                flash(
                    "Thank you for your feedback! Your response has been recorded.",
                    "success",
                )
                return redirect(url_for("feedback"))

        stats_row = conn.execute("""
            SELECT COUNT(*) AS total_reviews, AVG(rating) AS avg_rating
            FROM feedback
        """).fetchone()

        total_reviews = int(stats_row["total_reviews"] or 0) if stats_row else 0
        avg_rating = (
            round(float(stats_row["avg_rating"]), 1)
            if stats_row and stats_row["avg_rating"] is not None
            else 0.0
        )

        my_feedback = conn.execute("""
            SELECT id, rating, category, message, suggestions, status, created_at
            FROM feedback
            WHERE user_id = ?
            ORDER BY id DESC
        """, (session["user_id"],)).fetchall()
    finally:
        conn.close()

    return render_template(
        "feedback.html",
        categories=FEEDBACK_CATEGORIES,
        form_data=form_data,
        total_reviews=total_reviews,
        avg_rating=avg_rating,
        my_feedback=my_feedback,
    )


# =========================================================
# ADMIN FEEDBACK MANAGEMENT
# =========================================================

@app.route("/admin/feedback")
@login_required
@admin_required
def admin_feedback():
    selected_category = request.args.get("category", "All").strip()
    if selected_category not in FEEDBACK_CATEGORIES:
        selected_category = "All"

    conn = get_db()
    try:
        if selected_category == "All":
            feedback_list = conn.execute("""
                SELECT
                    f.id,
                    f.rating,
                    f.category,
                    f.message,
                    f.suggestions,
                    f.status,
                    f.created_at,
                    u.first_name,
                    u.last_name,
                    u.email
                FROM feedback AS f
                JOIN users AS u ON f.user_id = u.id
                ORDER BY f.id DESC
            """).fetchall()
        else:
            feedback_list = conn.execute("""
                SELECT
                    f.id,
                    f.rating,
                    f.category,
                    f.message,
                    f.suggestions,
                    f.status,
                    f.created_at,
                    u.first_name,
                    u.last_name,
                    u.email
                FROM feedback AS f
                JOIN users AS u ON f.user_id = u.id
                WHERE f.category = ?
                ORDER BY f.id DESC
            """, (selected_category,)).fetchall()

        summary = conn.execute("""
            SELECT
                COUNT(*) AS total_count,
                AVG(rating) AS avg_rating,
                SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END) AS pending_count,
                SUM(CASE WHEN status = 'Reviewed' THEN 1 ELSE 0 END) AS reviewed_count
            FROM feedback
        """).fetchone()
    finally:
        conn.close()

    total_count = int(summary["total_count"] or 0) if summary else 0
    avg_rating = (
        round(float(summary["avg_rating"]), 1)
        if summary and summary["avg_rating"] is not None
        else 0.0
    )
    pending_count = int(summary["pending_count"] or 0) if summary else 0
    reviewed_count = int(summary["reviewed_count"] or 0) if summary else 0

    return render_template(
        "admin_feedback.html",
        feedback_list=feedback_list,
        categories=FEEDBACK_CATEGORIES,
        selected_category=selected_category,
        total_count=total_count,
        avg_rating=avg_rating,
        pending_count=pending_count,
        reviewed_count=reviewed_count,
    )


@app.route("/admin/feedback/review/<int:feedback_id>", methods=["POST"])
@login_required
@admin_required
def review_feedback(feedback_id):
    if not validate_csrf():
        abort(403)

    selected_category = request.form.get("category", "All").strip()
    if selected_category not in FEEDBACK_CATEGORIES:
        selected_category = "All"

    conn = get_db()
    try:
        conn.execute(
            "UPDATE feedback SET status = 'Reviewed' WHERE id = ?",
            (feedback_id,)
        )
        conn.commit()
    finally:
        conn.close()

    flash("Feedback marked as reviewed.", "success")
    return redirect(url_for("admin_feedback", category=selected_category))


@app.route("/admin/feedback/delete/<int:feedback_id>", methods=["POST"])
@login_required
@admin_required
def delete_feedback(feedback_id):
    if not validate_csrf():
        abort(403)

    selected_category = request.form.get("category", "All").strip()
    if selected_category not in FEEDBACK_CATEGORIES:
        selected_category = "All"

    conn = get_db()
    try:
        conn.execute(
            "DELETE FROM feedback WHERE id = ?",
            (feedback_id,)
        )
        conn.commit()
    finally:
        conn.close()

    flash("Feedback deleted successfully.", "success")
    return redirect(url_for("admin_feedback", category=selected_category))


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