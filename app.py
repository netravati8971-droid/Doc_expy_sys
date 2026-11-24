
import os
import re
import sqlite3
import smtplib
import secrets

from email.message import EmailMessage
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from functools import wraps

from ocr import extract_text

from apscheduler.schedulers.background import BackgroundScheduler

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, send_from_directory
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from werkzeug.utils import secure_filename


# =====================================================
# APPLICATION CONFIGURATION
# =====================================================

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app.secret_key = os.environ.get(
    "SECRET_KEY",
    "docualert-development-secret-change-this"
)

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

TIMEZONE = ZoneInfo("Asia/Kolkata")

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

scheduler = None


# =====================================================
# DATABASE CONNECTION
# =====================================================

def get_db():

    conn = sqlite3.connect(
        DB_PATH,
        timeout=30
    )

    conn.row_factory = sqlite3.Row

    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")

    return conn


# =====================================================
# DATABASE INITIALIZATION
# =====================================================

def init_db():

    conn = get_db()

    try:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                first_name TEXT NOT NULL,
                last_name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL
            )
        """)

        user_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(users)"
            ).fetchall()
        }

        if "phone" not in user_columns:
            conn.execute("""
                ALTER TABLE users ADD COLUMN phone TEXT
            """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS family_members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                member_name TEXT NOT NULL,
                relationship TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                document_name TEXT NOT NULL,
                category TEXT,
                expiry_date TEXT NOT NULL,
                file_name TEXT NOT NULL,
                uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
            )
        """)

        document_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(documents)"
            ).fetchall()
        }

        migrations = {
            "email_reminder":
                "ALTER TABLE documents ADD COLUMN email_reminder INTEGER DEFAULT 1",

            "reminder_days":
                "ALTER TABLE documents ADD COLUMN reminder_days TEXT DEFAULT '30,15,7,2'",

            "family_member_id":
                "ALTER TABLE documents ADD COLUMN family_member_id INTEGER"
        }

        for column, sql in migrations.items():

            if column not in document_columns:
                conn.execute(sql)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS renewal_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                document_name TEXT NOT NULL,
                old_expiry_date TEXT NOT NULL,
                new_expiry_date TEXT NOT NULL,
                renewal_date TEXT NOT NULL,
                FOREIGN KEY (document_id)
                    REFERENCES documents(id),
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS sent_reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                days_before INTEGER NOT NULL,
                sent_at TEXT,
                UNIQUE(document_id, days_before)
            )
        """)

        conn.commit()

        print("DocuAlert database initialized successfully.")

    finally:
        conn.close()


# =====================================================
# LOGIN PROTECTION
# =====================================================

def login_required(view):

    @wraps(view)
    def wrapped_view(*args, **kwargs):

        if "user_id" not in session:
            return redirect(url_for("login"))

        return view(*args, **kwargs)

    return wrapped_view


# =====================================================
# FILE VALIDATION
# =====================================================

def allowed_file(filename):

    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


def valid_date(value):

    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def get_today():

    return datetime.now(TIMEZONE).date()


def user_document(document_id):

    conn = get_db()

    try:

        return conn.execute("""
            SELECT *
            FROM documents
            WHERE id = ? AND user_id = ?
        """, (
            document_id,
            session["user_id"]
        )).fetchone()

    finally:
        conn.close()


# =====================================================
# HOME
# =====================================================

@app.route("/")
def home():

    if "user_id" in session:
        return redirect(url_for("dashboard"))

    return redirect(url_for("login"))


# =====================================================
# REGISTER
# =====================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        full_name = request.form.get(
            "name", ""
        ).strip()

        email = request.form.get(
            "email", ""
        ).strip().lower()

        phone = request.form.get(
            "phone", ""
        ).strip()

        password = request.form.get("password", "")

        confirm_password = request.form.get(
            "confirm_password", ""
        )

        if not all([
            full_name,
            email,
            phone,
            password,
            confirm_password
        ]):

            flash("Please fill all required fields.")
            return render_template("register.html")

        if not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+",
            email
        ):

            flash("Please enter a valid email address.")
            return render_template("register.html")

        if password != confirm_password:

            flash("Passwords do not match.")
            return render_template("register.html")

        if len(password) < 8:

            flash("Password must contain at least 8 characters.")
            return render_template("register.html")

        name_parts = full_name.split(maxsplit=1)

        first_name = name_parts[0]

        last_name = (
            name_parts[1]
            if len(name_parts) > 1
            else ""
        )

        hashed_password = generate_password_hash(password)

        conn = get_db()

        try:

            conn.execute("""
                INSERT INTO users (
                    first_name,
                    last_name,
                    email,
                    password,
                    phone
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                first_name,
                last_name,
                email,
                hashed_password,
                phone
            ))

            conn.commit()

            flash(
                "Registration successful! Please login.",
                "success"
            )

            return redirect(url_for("login"))

        except sqlite3.IntegrityError:

            flash("Email already registered.")

        finally:
            conn.close()

    return render_template("register.html")


# =====================================================
# LOGIN
# =====================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get(
            "email", ""
        ).strip().lower()

        password = request.form.get("password", "")

        conn = get_db()

        try:

            user = conn.execute("""
                SELECT *
                FROM users
                WHERE email = ?
            """, (email,)).fetchone()

        finally:
            conn.close()

        if user and check_password_hash(
            user["password"],
            password
        ):

            session.clear()

            session["user_id"] = user["id"]

            session["user_name"] = user["first_name"]

            return redirect(url_for("dashboard"))

        flash("Invalid email or password.")

    return render_template("login.html")


# =====================================================
# DASHBOARD
# =====================================================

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
        """, (
            session["user_id"],
        )).fetchall()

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
        today_date=today.isoformat(),
        soon_date=(
            today + timedelta(days=30)
        ).isoformat(),
        documents=documents,
        total=total,
        expired=expired,
        expiring_soon=expiring_soon,
        valid=valid
    )


# =====================================================
# ADD DOCUMENT
# =====================================================

@app.route("/add_document", methods=["GET", "POST"])
@login_required
def add_document():

    conn = get_db()

    try:

        members = conn.execute("""
            SELECT id, member_name, relationship
            FROM family_members
            WHERE user_id = ?
            ORDER BY member_name ASC
        """, (
            session["user_id"],
        )).fetchall()

    finally:
        conn.close()

    if request.method == "POST":

        document_name = request.form.get(
            "document_name", ""
        ).strip()

        category = request.form.get(
            "category", ""
        ).strip()

        expiry_date = request.form.get(
            "expiry_date", ""
        ).strip()

        file = request.files.get("document_file")

        family_member_id = request.form.get(
            "family_member_id", ""
        ).strip()

        if not document_name or not expiry_date or not file:

            flash("Please complete all required fields.")

            return render_template(
                "add_document.html",
                members=members
            )

        if not valid_date(expiry_date):

            flash("Please enter a valid expiry date.")

            return render_template(
                "add_document.html",
                members=members
            )

        if not file.filename:

            flash("Please select a file.")

            return render_template(
                "add_document.html",
                members=members
            )

        if not allowed_file(file.filename):

            flash("Only PDF, PNG, JPG and JPEG files are allowed.")

            return render_template(
                "add_document.html",
                members=members
            )

        if family_member_id:

            try:
                family_member_id = int(family_member_id)

            except ValueError:

                flash("Invalid family member selected.")

                return render_template(
                    "add_document.html",
                    members=members
                )

            conn = get_db()

            try:

                valid_member = conn.execute("""
                    SELECT id
                    FROM family_members
                    WHERE id = ? AND user_id = ?
                """, (
                    family_member_id,
                    session["user_id"]
                )).fetchone()

            finally:
                conn.close()

            if not valid_member:

                flash("Invalid family member selected.")

                return render_template(
                    "add_document.html",
                    members=members
                )

        else:
            family_member_id = None

        email_reminder = (
            1 if request.form.get("email_reminder") == "yes"
            else 0
        )

        selected_days = request.form.getlist(
            "reminder_days"
        )

        valid_days = {"30", "15", "7", "1"}

        reminder_days = ",".join(
            day
            for day in ["30", "15", "7", "1"]
            if day in selected_days and day in valid_days
        )

        safe_name = secure_filename(file.filename)

        if not safe_name:

            flash("Invalid file name.")

            return render_template(
                "add_document.html",
                members=members
            )

        stored_name = (
            str(session["user_id"])
            + "_"
            + secrets.token_hex(8)
            + "_"
            + safe_name
        )

        file_path = os.path.join(
            UPLOAD_FOLDER,
            stored_name
        )

        try:

            file.save(file_path)

            conn = get_db()

            try:

                conn.execute("""
                    INSERT INTO documents (
                        user_id,
                        document_name,
                        category,
                        expiry_date,
                        file_name,
                        email_reminder,
                        reminder_days,
                        family_member_id
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    session["user_id"],
                    document_name,
                    category,
                    expiry_date,
                    stored_name,
                    email_reminder,
                    reminder_days,
                    family_member_id
                ))

                conn.commit()

            finally:
                conn.close()

        except Exception:

            if os.path.exists(file_path):
                os.remove(file_path)

            flash("Unable to save document. Please try again.")

            return render_template(
                "add_document.html",
                members=members
            )

        flash(
            "Document uploaded successfully!",
            "success"
        )

        return redirect(url_for("my_documents"))

    return render_template(
        "add_document.html",
        members=members
    )


# =====================================================
# OCR SCANNER
# =====================================================

@app.route("/ocr_scanner", methods=["GET", "POST"])
@login_required
def ocr_scanner():

    extracted_text = ""
    detected_dates = []
    detected_expiry_date = ""
    pending_file = ""

    if request.method == "POST":

        action = request.form.get("action", "scan")

        # ---------------------------------------------
        # SAVE OCR DOCUMENT
        # ---------------------------------------------

        if action == "save_document":

            document_name = request.form.get(
                "document_name", ""
            ).strip()

            category = request.form.get(
                "category", ""
            ).strip()

            expiry_date = request.form.get(
                "expiry_date", ""
            ).strip()

            pending_file = request.form.get(
                "pending_file", ""
            )

            safe_name = secure_filename(pending_file)

            expected_prefix = (
                f"ocr_{session['user_id']}_"
            )

            if (
                not document_name
                or not expiry_date
                or safe_name != pending_file
                or not safe_name.startswith(expected_prefix)
                or not allowed_file(safe_name)
                or not valid_date(expiry_date)
            ):

                flash("Invalid document details.", "danger")

                return redirect(url_for("ocr_scanner"))

            file_path = os.path.join(
                UPLOAD_FOLDER,
                safe_name
            )

            if not os.path.isfile(file_path):

                flash(
                    "Scanned file not found. Please scan again.",
                    "danger"
                )

                return redirect(url_for("ocr_scanner"))

            conn = get_db()

            try:

                conn.execute("""
                    INSERT INTO documents (
                        user_id,
                        document_name,
                        category,
                        expiry_date,
                        file_name,
                        email_reminder,
                        reminder_days
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    session["user_id"],
                    document_name,
                    category,
                    expiry_date,
                    safe_name,
                    1,
                    "30,15,7,1"
                ))

                conn.commit()

            except Exception:

                flash(
                    "Unable to save scanned document.",
                    "danger"
                )

                return redirect(url_for("ocr_scanner"))

            finally:
                conn.close()

            flash(
                "OCR document saved successfully!",
                "success"
            )

            return redirect(url_for("my_documents"))

        # ---------------------------------------------
        # SCAN DOCUMENT
        # ---------------------------------------------

        file = request.files.get("file")

        if not file or not file.filename:

            flash(
                "Please select a document.",
                "warning"
            )

        elif not allowed_file(file.filename):

            flash(
                "Only PDF, PNG, JPG and JPEG files are allowed.",
                "danger"
            )

        else:

            safe_name = secure_filename(file.filename)

            stored_name = (
                f"ocr_{session['user_id']}_"
                + secrets.token_hex(8)
                + "_"
                + safe_name
            )

            file_path = os.path.join(
                UPLOAD_FOLDER,
                stored_name
            )

            try:

                file.save(file_path)

                extracted_text = extract_text(file_path)

                if not extracted_text or not extracted_text.strip():

                    raise ValueError(
                        "No readable text found in this document."
                    )

                # Detect date formats
                date_pattern = (
                    r"\b("
                    r"(?:\d{1,2}[/-]\d{1,2}[/-]\d{4})"
                    r"|(?:\d{4}-\d{2}-\d{2})"
                    r")\b"
                )

                detected_dates = re.findall(
                    date_pattern,
                    extracted_text
                )

                # Detect expiry date using its label
                expiry_pattern = (
                    r"(?:expiry\s*date|expiry|expiration\s*date|"
                    r"expiration|valid\s*until|valid\s*up\s*to|"
                    r"valid\s*upto)"
                    r"\s*[:\-]?\s*"
                    + date_pattern
                )

                match = re.search(
                    expiry_pattern,
                    extracted_text,
                    re.IGNORECASE
                )

                if match:

                    raw_date = match.group(1)

                    formats = [
                        "%d/%m/%Y",
                        "%d-%m-%Y",
                        "%Y-%m-%d"
                    ]

                    for fmt in formats:

                        try:

                            parsed_date = datetime.strptime(
                                raw_date,
                                fmt
                            ).date()

                            detected_expiry_date = (
                                parsed_date.isoformat()
                            )

                            break

                        except ValueError:
                            continue

                pending_file = stored_name

                flash(
                    "Document scanned successfully!",
                    "success"
                )

            except Exception as error:

                if os.path.exists(file_path):
                    os.remove(file_path)

                print("OCR error:", error)

                flash(
                    str(error),
                    "danger"
                )

                extracted_text = ""
                detected_dates = []
                detected_expiry_date = ""
                pending_file = ""

    return render_template(
        "ocr_scanner.html",
        extracted_text=extracted_text,
        detected_dates=detected_dates,
        detected_expiry_date=detected_expiry_date,
        pending_file=pending_file
    )


# =====================================================
# FAMILY MEMBERS
# =====================================================

@app.route("/family_members", methods=["GET", "POST"])
@login_required
def family_members():

    conn = get_db()

    try:

        if request.method == "POST":

            member_name = request.form.get(
                "member_name", ""
            ).strip()

            relationship = request.form.get(
                "relationship", ""
            ).strip()

            if not member_name:

                flash("Please enter a family member name.")

            else:

                conn.execute("""
                    INSERT INTO family_members (
                        user_id,
                        member_name,
                        relationship
                    )
                    VALUES (?, ?, ?)
                """, (
                    session["user_id"],
                    member_name,
                    relationship
                ))

                conn.commit()

                flash(
                    "Family member added successfully!",
                    "success"
                )

        members = conn.execute("""
            SELECT *
            FROM family_members
            WHERE user_id = ?
            ORDER BY id DESC
        """, (
            session["user_id"],
        )).fetchall()

    finally:
        conn.close()

    return render_template(
        "family_members.html",
        members=members
    )


# =====================================================
# DELETE FAMILY MEMBER
# =====================================================

@app.route(
    "/delete_family_member/<int:member_id>",
    methods=["POST"]
)
@login_required
def delete_family_member(member_id):

    conn = get_db()

    try:

        conn.execute("""
            UPDATE documents
            SET family_member_id = NULL
            WHERE family_member_id = ?
            AND user_id = ?
        """, (
            member_id,
            session["user_id"]
        ))

        conn.execute("""
            DELETE FROM family_members
            WHERE id = ? AND user_id = ?
        """, (
            member_id,
            session["user_id"]
        ))

        conn.commit()

    finally:
        conn.close()

    flash(
        "Family member deleted successfully!",
        "success"
    )

    return redirect(url_for("family_members"))


# =====================================================
# MY DOCUMENTS
# =====================================================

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
        """, (
            session["user_id"],
        )).fetchall()

    finally:
        conn.close()

    return render_template(
        "my_documents.html",
        documents=documents
    )


# =====================================================
# RENEWAL HISTORY
# =====================================================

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
        """, (
            session["user_id"],
        )).fetchall()

    finally:
        conn.close()

    return render_template(
        "renewal_history.html",
        history=history
    )


# =====================================================
# EXPIRY CALENDAR
# =====================================================

@app.route("/expiry_calendar")
@login_required
def expiry_calendar():

    conn = get_db()

    try:

        documents = conn.execute("""
            SELECT
                id,
                document_name,
                category,
                expiry_date
            FROM documents
            WHERE user_id = ?
            ORDER BY expiry_date ASC
        """, (
            session["user_id"],
        )).fetchall()

    finally:
        conn.close()

    return render_template(
        "expiry_calendar.html",
        documents=documents
    )


# =====================================================
# RENEW DOCUMENT
# =====================================================

@app.route(
    "/renew_document/<int:document_id>",
    methods=["GET", "POST"]
)
@login_required
def renew_document(document_id):

    conn = get_db()

    try:

        doc = conn.execute("""
            SELECT *
            FROM documents
            WHERE id = ? AND user_id = ?
        """, (
            document_id,
            session["user_id"]
        )).fetchone()

        if not doc:

            flash("Document not found.", "danger")

            return redirect(url_for("my_documents"))

        if request.method == "POST":

            new_expiry_date = request.form.get(
                "new_expiry_date", ""
            ).strip()

            new_date = valid_date(new_expiry_date)

            if not new_date:

                flash(
                    "Please enter a valid expiry date.",
                    "danger"
                )

                return redirect(url_for(
                    "renew_document",
                    document_id=document_id
                ))

            old_expiry_date = doc["expiry_date"]

            if new_expiry_date <= old_expiry_date:

                flash(
                    "New expiry date must be later than the current expiry date.",
                    "warning"
                )

                return redirect(url_for(
                    "renew_document",
                    document_id=document_id
                ))

            renewal_date = get_today().isoformat()

            conn.execute("""
                INSERT INTO renewal_history (
                    document_id,
                    user_id,
                    document_name,
                    old_expiry_date,
                    new_expiry_date,
                    renewal_date
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                document_id,
                session["user_id"],
                doc["document_name"],
                old_expiry_date,
                new_expiry_date,
                renewal_date
            ))

            conn.execute("""
                UPDATE documents
                SET expiry_date = ?
                WHERE id = ? AND user_id = ?
            """, (
                new_expiry_date,
                document_id,
                session["user_id"]
            ))

            # Allow reminders for the new expiry date
            conn.execute("""
                DELETE FROM sent_reminders
                WHERE document_id = ?
            """, (document_id,))

            conn.commit()

            flash(
                "Document renewed successfully!",
                "success"
            )

            return redirect(url_for("my_documents"))

    finally:
        conn.close()

    return render_template(
        "renew_document.html",
        doc=doc
    )


# =====================================================
# DOWNLOAD DOCUMENT
# =====================================================

@app.route("/download/<int:document_id>")
@login_required
def download_document(document_id):

    doc = user_document(document_id)

    if not doc:

        flash("Document not found.", "danger")

        return redirect(url_for("my_documents"))

    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        doc["file_name"],
        as_attachment=True
    )


# =====================================================
# DELETE DOCUMENT
# =====================================================

@app.route(
    "/delete/<int:document_id>",
    methods=["POST"]
)
@login_required
def delete_document(document_id):

    conn = get_db()

    try:

        doc = conn.execute("""
            SELECT file_name
            FROM documents
            WHERE id = ? AND user_id = ?
        """, (
            document_id,
            session["user_id"]
        )).fetchone()

        if not doc:

            flash("Document not found.")

            return redirect(url_for("my_documents"))

        # Delete related history first
        conn.execute("""
            DELETE FROM renewal_history
            WHERE document_id = ? AND user_id = ?
        """, (
            document_id,
            session["user_id"]
        ))

        conn.execute("""
            DELETE FROM sent_reminders
            WHERE document_id = ?
        """, (document_id,))

        conn.execute("""
            DELETE FROM documents
            WHERE id = ? AND user_id = ?
        """, (
            document_id,
            session["user_id"]
        ))

        conn.commit()

        file_path = os.path.join(
            UPLOAD_FOLDER,
            doc["file_name"]
        )

        if os.path.isfile(file_path):
            os.remove(file_path)

        flash(
            "Document deleted successfully.",
            "success"
        )

    finally:
        conn.close()

    return redirect(url_for("my_documents"))


# =====================================================
# REPORTS AND ANALYTICS
# =====================================================

@app.route("/reports")
@login_required
def reports():

    conn = get_db()

    try:

        documents = conn.execute("""
            SELECT category, expiry_date
            FROM documents
            WHERE user_id = ?
        """, (
            session["user_id"],
        )).fetchall()

        category_stats = conn.execute("""
            SELECT
                COALESCE(category, 'Uncategorized') AS category,
                COUNT(*) AS total
            FROM documents
            WHERE user_id = ?
            GROUP BY category
            ORDER BY total DESC
        """, (
            session["user_id"],
        )).fetchall()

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
        total=total,
        expired=expired,
        expiring_soon=expiring_soon,
        valid=valid,
        category_stats=category_stats
    )


# =====================================================
# LOGOUT
# =====================================================

@app.route("/logout")
def logout():

    session.clear()

    flash(
        "You have been logged out.",
        "success"
    )

    return redirect(url_for("login"))


# =====================================================
# GMAIL EXPIRY REMINDER SYSTEM
# =====================================================

def send_expiry_reminders():

    gmail_address = os.environ.get("GMAIL_ADDRESS")

    gmail_password = os.environ.get("GMAIL_APP_PASSWORD")

    if not gmail_address or not gmail_password:

        print("Gmail settings missing. Reminders skipped.")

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
            FROM documents d
            JOIN users u
                ON d.user_id = u.id
            WHERE d.email_reminder = 1
        """).fetchall()

        today = get_today()

        for doc in documents:

            expiry = valid_date(doc["expiry_date"])

            if not expiry:
                continue

            days_left = (expiry - today).days

            selected_days = (
                doc["reminder_days"] or ""
            ).split(",")

            if str(days_left) not in selected_days:
                continue

            already_sent = conn.execute("""
                SELECT id
                FROM sent_reminders
                WHERE document_id = ?
                AND days_before = ?
            """, (
                doc["id"],
                days_left
            )).fetchone()

            if already_sent:
                continue

            message = EmailMessage()

            message["Subject"] = (
                f"DocuAlert: {doc['document_name']} expiry reminder"
            )

            message["From"] = gmail_address

            message["To"] = doc["email"]

            message.set_content(f"""
Hello {doc['first_name']},

This is a reminder from DocuAlert.

Your document '{doc['document_name']}' will expire in {days_left} days.

Expiry date: {expiry.strftime('%d-%m-%Y')}

Please plan your renewal before the expiry date.

Regards,
DocuAlert Team
""")

            try:

                with smtplib.SMTP(
                    "smtp.gmail.com",
                    587,
                    timeout=30
                ) as server:

                    server.starttls()

                    server.login(
                        gmail_address,
                        gmail_password
                    )

                    server.send_message(message)

                conn.execute("""
                    INSERT OR IGNORE INTO sent_reminders (
                        document_id,
                        days_before,
                        sent_at
                    )
                    VALUES (?, ?, ?)
                """, (
                    doc["id"],
                    days_left,
                    datetime.now(TIMEZONE).isoformat()
                ))

                conn.commit()

                print(
                    "Reminder sent:",
                    doc["document_name"]
                )

            except Exception as error:

                print(
                    "Email sending failed:",
                    error
                )

    finally:
        conn.close()


# =====================================================
# TEST REMINDER ROUTE
# =====================================================

@app.route("/test-reminder")
@login_required
def test_reminder():

    send_expiry_reminders()

    flash(
        "Reminder check completed! Check your email and server logs.",
        "success"
    )

    return redirect(url_for("dashboard"))


# =====================================================
# ERROR HANDLER
# =====================================================

@app.errorhandler(413)
def file_too_large(error):

    flash(
        "File is too large. Maximum allowed size is 10 MB.",
        "danger"
    )

    return redirect(url_for("add_document"))


# =====================================================
# SCHEDULER
# =====================================================

def start_scheduler():

    global scheduler

    if scheduler and scheduler.running:
        return

    scheduler = BackgroundScheduler(
        timezone="Asia/Kolkata"
    )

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

    print("DocuAlert reminder scheduler started.")

    print("Daily reminder time: 9:00 AM IST")


# =====================================================
# APPLICATION STARTUP
# =====================================================

init_db()

print("DATABASE PATH:", DB_PATH)

conn = get_db()

try:

    tables = conn.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type = 'table'
    """).fetchall()

    print(
        "DATABASE TABLES:",
        [row["name"] for row in tables]
    )

finally:
    conn.close()


# For Render/Gunicorn:
# Set ENABLE_SCHEDULER=1 only when running one web worker.
# For multiple workers, run the scheduler as a separate service.

if os.environ.get("ENABLE_SCHEDULER") == "1":
    start_scheduler()


# =====================================================
# RUN LOCAL APPLICATION
# =====================================================

if __name__ == "__main__":

    if not scheduler:
        start_scheduler()

    app.run(
        host="127.0.0.1",
        port=8000,
        debug=False,
        use_reloader=False
    )
