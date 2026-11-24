
import os
import sqlite3
import smtplib
import re
import tempfile
from email.message import EmailMessage
from ocr import extract_text
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from functools import wraps
from apscheduler.schedulers.background import BackgroundScheduler

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, send_from_directory
)

from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
print("Template folder:", app.template_folder)
print("Template found:", app.jinja_env.get_or_select_template("my_documents.html"))
app.secret_key = "change_this_to_a_secret_key"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}
TIMEZONE = ZoneInfo("Asia/Kolkata")


# DATABASE CONNECTION
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# CREATE DATABASE TABLES
def init_db():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_name TEXT NOT NULL,
            last_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
    """)
        # FAMILY MEMBERS TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS family_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            member_name TEXT NOT NULL,
            relationship TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    user_columns = [
        row["name"]
        for row in conn.execute(
            "PRAGMA table_info(users)"
        ).fetchall()
    ]

    if "phone" not in user_columns:
        conn.execute(
            "ALTER TABLE users ADD COLUMN phone TEXT"
        )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            document_name TEXT NOT NULL,
            category TEXT,
            expiry_date TEXT NOT NULL,
            file_name TEXT NOT NULL,
            uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    # Add reminder columns if missing
    document_columns = [
        row["name"]
        for row in conn.execute(
            "PRAGMA table_info(documents)"
        ).fetchall()
    ]
        if "email_reminder" not in document_columns:
        conn.execute("""
            ALTER TABLE documents
            ADD COLUMN email_reminder INTEGER DEFAULT 1
        """)

    if "reminder_days" not in document_columns:
        conn.execute("""
            ALTER TABLE documents
            ADD COLUMN reminder_days TEXT DEFAULT '30,15,7,2'
        """)

    if "family_member_id" not in document_columns:
        conn.execute("""
            ALTER TABLE documents
            ADD COLUMN family_member_id INTEGER
        """)

    
            # RENEWAL HISTORY TABLE
    conn.execute("""
        CREATE TABLE IF NOT EXISTS renewal_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            document_name TEXT NOT NULL,
            old_expiry_date TEXT NOT NULL,
            new_expiry_date TEXT NOT NULL,
            renewal_date TEXT NOT NULL,
            FOREIGN KEY (document_id) REFERENCES documents(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    # Store already sent reminders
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
    conn.close()


# LOGIN PROTECTION
def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped_view


# FILE VALIDATION
def allowed_file(filename):
    return (
        "." in filename and
        filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


# HOME
@app.route("/")
def home():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


# REGISTER
@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        full_name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not full_name or not email or not phone or not password:
            flash("Please fill all required fields.")
            return render_template("register.html")

        if password != confirm_password:
            flash("Passwords do not match.")
            return render_template("register.html")

        if len(password) < 8:
            flash("Password must contain at least 8 characters.")
            return render_template("register.html")

        name_parts = full_name.split(maxsplit=1)
        first_name = name_parts[0]
        last_name = name_parts[1] if len(name_parts) > 1 else ""

        hashed_password = generate_password_hash(password)

        conn = get_db()

        try:
            conn.execute("""
                INSERT INTO users
                (first_name, last_name, email, password, phone)
                VALUES (?, ?, ?, ?, ?)
            """, (
                first_name,
                last_name,
                email,
                hashed_password,
                phone
            ))

            conn.commit()
            flash("Registration successful! Please login.")
            return redirect(url_for("login"))

        except sqlite3.IntegrityError:
            flash("Email already registered.")

        finally:
            conn.close()

    return render_template("register.html")


# LOGIN
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db()

        user = conn.execute("""
            SELECT * FROM users WHERE email = ?
        """, (email,)).fetchone()

        conn.close()

        if user and check_password_hash(user["password"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["first_name"]

            return redirect(url_for("dashboard"))

        flash("Invalid email or password.")

    return render_template("login.html")


# DASHBOARD
@app.route("/dashboard")
@login_required
def dashboard():

    conn = get_db()

    documents = conn.execute("""
        SELECT * FROM documents
        WHERE user_id = ?
        ORDER BY expiry_date ASC
    """, (session["user_id"],)).fetchall()

    conn.close()

    today = date.today()
    today_date = today.isoformat()
    soon_date = (today + timedelta(days=30)).isoformat()

    total = len(documents)
    expired = 0
    expiring_soon = 0
    valid = 0

    for doc in documents:
        expiry = date.fromisoformat(doc["expiry_date"])
        days_left = (expiry - today).days

        if days_left < 0:
            expired += 1
        elif days_left <= 30:
            expiring_soon += 1
        else:
            valid += 1

    return render_template(
        "dashboard.html",
        today_date=today_date,
        soon_date=soon_date,
        documents=documents,
        total=total,
        expired=expired,
        expiring_soon=expiring_soon,
        valid=valid
    )


# ADD DOCUMENT

# ADD DOCUMENT
@app.route("/add_document", methods=["GET", "POST"])
@login_required
def add_document():

    conn = get_db()

    members = conn.execute("""
        SELECT id, member_name, relationship
        FROM family_members
        WHERE user_id = ?
        ORDER BY member_name ASC
    """, (session["user_id"],)).fetchall()

    conn.close()

    if request.method == "POST":

        document_name = request.form.get("document_name", "").strip()
        category = request.form.get("category", "").strip()
        expiry_date = request.form.get("expiry_date", "").strip()

        # Match the HTML file input name
        file = request.files.get("document_file")

        # Family member selection
        family_member_id = request.form.get("family_member_id", "").strip()

        if family_member_id == "":
            family_member_id = None
        else:
            try:
                family_member_id = int(family_member_id)
            except ValueError:
                flash("Invalid family member selected.")
                return render_template(
                    "add_document.html", members=members
                )

            conn = get_db()

            valid_member = conn.execute("""
                SELECT id FROM family_members
                WHERE id = ? AND user_id = ?
            """, (family_member_id, session["user_id"])).fetchone()

            conn.close()

            if not valid_member:
                flash("Invalid family member selected.")
                return render_template(
                    "add_document.html", members=members
                )

        email_reminder = (
            1 if request.form.get("email_reminder") == "yes" else 0
        )

        selected_days = request.form.getlist("reminder_days")
        valid_days = {"30", "15", "7", "1"}

        reminder_days = ",".join(
            day for day in ["30", "15", "7", "1"]
            if day in selected_days and day in valid_days
        )

        if not document_name or not expiry_date or not file:
            flash("Please complete all required fields.")
            return render_template(
                "add_document.html", members=members
            )

        try:
            date.fromisoformat(expiry_date)
        except ValueError:
            flash("Please enter a valid expiry date.")
            return render_template(
                "add_document.html", members=members
            )

        if file.filename == "":
            flash("Please select a file.")
            return render_template(
                "add_document.html", members=members
            )

        if not allowed_file(file.filename):
            flash("Only PDF, PNG and JPG files are allowed.")
            return render_template(
                "add_document.html", members=members
            )

        safe_name = secure_filename(file.filename)

        if not safe_name:
            flash("Invalid file name.")
            return render_template(
                "add_document.html", members=members
            )

        stored_name = (
            str(session["user_id"]) + "_" +
            os.urandom(8).hex() + "_" +
            safe_name
        )

        file.save(os.path.join(UPLOAD_FOLDER, stored_name))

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

        flash("Document uploaded successfully!")
        return redirect(url_for("my_documents"))

    return render_template(
        "add_document.html",
        members=members
    )


# OCR SCANNER WITH EXPIRY DATE DETECTION
@app.route("/ocr_scanner", methods=["GET", "POST"])
@login_required
def ocr_scanner():

    extracted_text = ""
    detected_dates = []
    detected_expiry_date = ""
    pending_file = ""

    if request.method == "POST":

        action = request.form.get("action", "scan")

        # SAVE CONFIRMED DOCUMENT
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

            expected_prefix = f"ocr_{session['user_id']}_"

            if (
                not document_name
                or not expiry_date
                or safe_name != pending_file
                or not safe_name.startswith(expected_prefix)
                or not allowed_file(safe_name)
            ):
                flash("Invalid document details.", "danger")
                return redirect(url_for("ocr_scanner"))

            file_path = os.path.join(
                UPLOAD_FOLDER, safe_name
            )

            if not os.path.isfile(file_path):
                flash("Scanned file not found. Please scan again.", "danger")
                return redirect(url_for("ocr_scanner"))

            try:
                date.fromisoformat(expiry_date)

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
                        "30,15,7,2"
                    ))

                    conn.commit()

                finally:
                    conn.close()

                flash(
                    "OCR document saved successfully!",
                    "success"
                )

                return redirect(url_for("my_documents"))

            except ValueError:
                flash("Please enter a valid expiry date.", "danger")
                return redirect(url_for("ocr_scanner"))

        # SCAN DOCUMENT
        file = request.files.get("file")

        if not file or file.filename == "":
            flash("Please select a document.", "warning")

        elif not allowed_file(file.filename):
            flash("Only PDF, PNG, JPG and JPEG files are allowed.", "danger")

        else:
            safe_name = secure_filename(file.filename)

            stored_name = (
                f"ocr_{session['user_id']}_"
                + os.urandom(8).hex()
                + "_"
                + safe_name
            )

            file_path = os.path.join(
                UPLOAD_FOLDER, stored_name
            )

            try:
                file.save(file_path)

                extracted_text = extract_text(file_path)

                if not extracted_text.strip():
                    raise ValueError(
                        "No readable text found in this document."
                    )

                # Detect all dates
                date_pattern = (
                    r"\b((?:\d{1,2}[/-]\d{1,2}[/-]\d{4}"
                    r"|\d{4}-\d{2}-\d{2}))\b"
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

                    for fmt in (
                        "%d/%m/%Y",
                        "%d-%m-%Y",
                        "%Y-%m-%d"
                    ):
                        try:
                            parsed_date = datetime.strptime(
                                raw_date, fmt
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

                flash(str(error), "danger")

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

# FAMILY MEMBERS
@app.route("/family_members", methods=["GET", "POST"])
@login_required
def family_members():

    conn = get_db()

    if request.method == "POST":

        member_name = request.form.get("member_name", "").strip()
        relationship = request.form.get("relationship", "").strip()

        if not member_name:
            flash("Please enter a family member name.")
        else:
            conn.execute("""
                INSERT INTO family_members
                (user_id, member_name, relationship)
                VALUES (?, ?, ?)
            """, (
                session["user_id"],
                member_name,
                relationship
            ))

            conn.commit()
            flash("Family member added successfully!")

    members = conn.execute("""
        SELECT * FROM family_members
        WHERE user_id = ?
        ORDER BY id DESC
    """, (session["user_id"],)).fetchall()

    conn.close()

    return render_template(
        "family_members.html",
        members=members
    )


# DELETE FAMILY MEMBER
@app.route("/delete_family_member/<int:member_id>", methods=["POST"])
@login_required
def delete_family_member(member_id):

    conn = get_db()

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
    conn.close()

    flash("Family member deleted successfully!")

    return redirect(url_for("family_members"))

# MY DOCUMENTS
@app.route("/my_documents")
@login_required
def my_documents():

    conn = get_db()

    documents = conn.execute("""
    SELECT
        documents.*,
        family_members.member_name AS owner_name,
        family_members.relationship AS owner_relationship
    FROM documents
    LEFT JOIN family_members
        ON documents.family_member_id = family_members.id
    WHERE documents.user_id = ?
    ORDER BY documents.expiry_date ASC
""", (session["user_id"],)).fetchall()

    return render_template(
        "my_documents.html",
        documents=documents
    )
# RENEWAL HISTORY
@app.route("/renewal_history")
@login_required
def renewal_history():

    conn = get_db()

    history = conn.execute("""
        SELECT
            renewal_history.*,
            family_members.member_name AS owner_name
        FROM renewal_history
        JOIN documents
            ON renewal_history.document_id = documents.id
        LEFT JOIN family_members
            ON documents.family_member_id = family_members.id
        WHERE renewal_history.user_id = ?
        ORDER BY renewal_history.id DESC
    """, (session["user_id"],)).fetchall()

    conn.close()

    return render_template(
        "renewal_history.html",
        history=history
    )

# EXPIRY CALENDAR
@app.route("/expiry_calendar")
@login_required
def expiry_calendar():

    conn = get_db()

    documents = conn.execute("""
        SELECT id, document_name, category, expiry_date
        FROM documents
        WHERE user_id = ?
        ORDER BY expiry_date ASC
    """, (session["user_id"],)).fetchall()

    conn.close()

    return render_template(
        "expiry_calendar.html",
        documents=documents
    )
# RENEW DOCUMENT
@app.route("/renew_document/<int:document_id>", methods=["GET", "POST"])
@login_required
def renew_document(document_id):

    conn = get_db()

    doc = conn.execute("""
        SELECT * FROM documents
        WHERE id = ? AND user_id = ?
    """, (document_id, session["user_id"])).fetchone()

    if not doc:
        conn.close()
        flash("Document not found.", "danger")
        return redirect(url_for("my_documents"))

    if request.method == "POST":

        new_expiry_date = request.form.get(
            "new_expiry_date", ""
        ).strip()

        try:
            date.fromisoformat(new_expiry_date)
        except ValueError:
            conn.close()
            flash("Please enter a valid expiry date.", "danger")
            return redirect(url_for(
                "renew_document", document_id=document_id
            ))

        old_expiry_date = doc["expiry_date"]

        if new_expiry_date <= old_expiry_date:
            conn.close()
            flash("New expiry date must be later than the current expiry date.", "warning")
            return redirect(url_for(
                "renew_document", document_id=document_id
            ))

        renewal_date = date.today().isoformat()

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

        conn.commit()
        conn.close()

        flash("Document renewed successfully!", "success")
        return redirect(url_for("my_documents"))

    conn.close()

    return render_template("renew_document.html", doc=doc)



# DOWNLOAD DOCUMENT
@app.route("/download/<int:document_id>")
@login_required
def download_document(document_id):

    conn = get_db()

    doc = conn.execute("""
        SELECT file_name FROM documents
        WHERE id = ? AND user_id = ?
    """, (document_id, session["user_id"])).fetchone()

    conn.close()

    if not doc:
        flash("Document not found.")
        return redirect(url_for("my_documents"))

    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        doc["file_name"],
        as_attachment=True
    )


# DELETE DOCUMENT
@app.route("/delete/<int:document_id>", methods=["POST"])
@login_required
def delete_document(document_id):

    conn = get_db()

    doc = conn.execute("""
        SELECT file_name FROM documents
        WHERE id = ? AND user_id = ?
    """, (document_id, session["user_id"])).fetchone()

    if doc:
        file_path = os.path.join(
            UPLOAD_FOLDER, doc["file_name"]
        )

        if os.path.exists(file_path):
            os.remove(file_path)

        conn.execute("""
            DELETE FROM sent_reminders
            WHERE document_id = ?
        """, (document_id,))

        conn.execute("""
            DELETE FROM documents
            WHERE id = ? AND user_id = ?
        """, (document_id, session["user_id"]))

        conn.commit()
        flash("Document deleted successfully.")

    conn.close()

    return redirect(url_for("my_documents"))

# REPORTS
@app.route("/reports")
@login_required
def reports():

    conn = get_db()

    documents = conn.execute("""
        SELECT category, expiry_date
        FROM documents
        WHERE user_id = ?
    """, (session["user_id"],)).fetchall()

    category_stats = conn.execute("""
        SELECT
            COALESCE(category, 'Uncategorized') AS category,
            COUNT(*) AS total
        FROM documents
        WHERE user_id = ?
        GROUP BY category
        ORDER BY total DESC
    """, (session["user_id"],)).fetchall()

    conn.close()

    today = datetime.now(TIMEZONE).date()

    total = len(documents)
    expired = 0
    expiring_soon = 0
    valid = 0

    for doc in documents:

        expiry = date.fromisoformat(doc["expiry_date"])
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



# LOGOUT
@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("login"))


# GMAIL EXPIRY REMINDER FUNCTION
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
            JOIN users u ON d.user_id = u.id
            WHERE d.email_reminder = 1
        """).fetchall()

        today = datetime.now(TIMEZONE).date()

        for doc in documents:

            expiry = date.fromisoformat(doc["expiry_date"])
            days_left = (expiry - today).days

            selected_days = (doc["reminder_days"] or "").split(",")

            if str(days_left) not in selected_days:
                continue

            already_sent = conn.execute("""
                SELECT id FROM sent_reminders
                WHERE document_id = ? AND days_before = ?
            """, (doc["id"], days_left)).fetchone()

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

Your document '{doc['document_name']}' will expire in {days_left} days.

Expiry date: {expiry.strftime('%d-%m-%Y')}

Please plan your renewal before the expiry date.

Regards,
DocuAlert Team
""")

            try:
                with smtplib.SMTP("smtp.gmail.com", 587) as server:
                    server.starttls()
                    server.login(gmail_address, gmail_password)
                    server.send_message(message)

                conn.execute("""
                    INSERT OR IGNORE INTO sent_reminders
                    (document_id, days_before, sent_at)
                    VALUES (?, ?, ?)
                """, (
                    doc["id"],
                    days_left,
                    datetime.now(TIMEZONE).isoformat()
                ))

                conn.commit()

                print("Reminder sent:", doc["document_name"])

            except Exception as error:
                print("Email sending failed:", error)

    finally:
        conn.close()


# TEST REMINDER ROUTE
@app.route("/test-reminder")
@login_required
def test_reminder():
    send_expiry_reminders()
    flash("Reminder check completed!", "success")
    return redirect(url_for("dashboard"))


# START APPLICATION
# Initialize database when the application starts

init_db()

# DATABASE DEBUG INFORMATION
print("DATABASE PATH:", DB_PATH)

conn = get_db()

tables = conn.execute("""
    SELECT name
    FROM sqlite_master
    WHERE type = 'table'
""").fetchall()

print("DATABASE TABLES:", [row["name"] for row in tables])

conn.close()

if __name__ == "__main__":

    scheduler = BackgroundScheduler(
        timezone="Asia/Kolkata"
    )

    scheduler.add_job(
        send_expiry_reminders,
        trigger="cron",
        hour=9,
        minute=0,
        id="document_expiry_reminders",
        replace_existing=True
    )

    scheduler.start()

    print("DocuAlert reminder scheduler started!")
    print("Daily reminder time: 9:00 AM")

    app.run(
        host="127.0.0.1",
        port=8000,
        debug=True,
        use_reloader=False
    )