import os, sqlite3, smtplib
from datetime import date, datetime
from email.message import EmailMessage
from flask import Flask, render_template, request, redirect, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
from apscheduler.schedulers.background import BackgroundScheduler

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret")
DB = "docs.db"
REMIND_DAYS = [30, 15, 7, 1]          # days before expiry to send reminders
DOC_TYPES = ["Driving Licence", "Passport", "Insurance", "Warranty", "ID Card", "Other"]


def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, email TEXT UNIQUE, password TEXT);
    CREATE TABLE IF NOT EXISTS documents(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER, doc_type TEXT, doc_number TEXT,
        expiry_date TEXT, last_reminded INTEGER);
    """)
    con.commit(); con.close()


def days_left(expiry):
    return (datetime.strptime(expiry, "%Y-%m-%d").date() - date.today()).days


def status(d):
    if d < 0: return "Expired", "danger", "expired"
    if d <= 30: return "Expiring soon", "warning", "soon"
    return "Valid", "success", "valid"


def send_email(to, subject, body):
    user, pwd = os.environ.get("MAIL_USER"), os.environ.get("MAIL_PASS")
    if not user or not pwd:
        print(f"[EMAIL not configured] To: {to} | {subject}")
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, to, subject
    msg.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pwd)
        s.send_message(msg)


def check_reminders():
    con = db()
    rows = con.execute("""SELECT d.*, u.email, u.name FROM documents d
                          JOIN users u ON u.id = d.user_id""").fetchall()
    for r in rows:
        left = days_left(r["expiry_date"])
        if left in REMIND_DAYS and r["last_reminded"] != left:
            send_email(r["email"], f"Reminder: {r['doc_type']} expires in {left} day(s)",
                       f"Hi {r['name']},\n\nYour {r['doc_type']} ({r['doc_number']}) "
                       f"expires on {r['expiry_date']}. Please renew it in time.")
            con.execute("UPDATE documents SET last_reminded=? WHERE id=?", (left, r["id"]))
    con.commit(); con.close()


def login_required():
    return "user_id" in session


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        try:
            con = db()
            con.execute("INSERT INTO users(name,email,password) VALUES(?,?,?)",
                        (request.form["name"], request.form["email"],
                         generate_password_hash(request.form["password"])))
            con.commit(); con.close()
            flash("Registered! Please login.", "success")
            return redirect("/login")
        except sqlite3.IntegrityError:
            flash("Email already registered.", "danger")
    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        con = db()
        u = con.execute("SELECT * FROM users WHERE email=?", (request.form["email"],)).fetchone()
        con.close()
        if u and check_password_hash(u["password"], request.form["password"]):
            session["user_id"], session["name"] = u["id"], u["name"]
            return redirect("/")
        flash("Invalid email or password.", "danger")
    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


@app.route("/")
def dashboard():
    if not login_required(): return redirect("/login")
    q = request.args.get("q", "").strip().lower()
    flt = request.args.get("f", "all")
    con = db()
    rows = con.execute("SELECT * FROM documents WHERE user_id=? ORDER BY expiry_date",
                       (session["user_id"],)).fetchall()
    con.close()
    counts = {"valid": 0, "soon": 0, "expired": 0}
    docs = []
    for r in rows:
        d = days_left(r["expiry_date"])
        label, color, key = status(d)
        counts[key] += 1
        if flt != "all" and key != flt: continue
        if q and q not in f"{r['doc_type']} {r['doc_number']}".lower(): continue
        docs.append(dict(r, days=d, label=label, color=color, key=key))
    return render_template("dashboard.html", docs=docs, counts=counts,
                           total=len(rows), q=q, flt=flt)


@app.route("/add", methods=["GET", "POST"])
def add():
    if not login_required(): return redirect("/login")
    if request.method == "POST":
        con = db()
        con.execute("INSERT INTO documents(user_id,doc_type,doc_number,expiry_date) VALUES(?,?,?,?)",
                    (session["user_id"], request.form["doc_type"],
                     request.form["doc_number"], request.form["expiry_date"]))
        con.commit(); con.close()
        flash("Document added.", "success")
        return redirect("/")
    return render_template("add.html", types=DOC_TYPES, doc=None)


@app.route("/edit/<int:doc_id>", methods=["GET", "POST"])
def edit(doc_id):
    if not login_required(): return redirect("/login")
    con = db()
    doc = con.execute("SELECT * FROM documents WHERE id=? AND user_id=?",
                      (doc_id, session["user_id"])).fetchone()
    if not doc:
        con.close(); return redirect("/")
    if request.method == "POST":
        con.execute("""UPDATE documents SET doc_type=?, doc_number=?, expiry_date=?,
                       last_reminded=NULL WHERE id=? AND user_id=?""",
                    (request.form["doc_type"], request.form["doc_number"],
                     request.form["expiry_date"], doc_id, session["user_id"]))
        con.commit(); con.close()
        flash("Document updated.", "success")
        return redirect("/")
    con.close()
    return render_template("add.html", types=DOC_TYPES, doc=doc)


@app.route("/delete/<int:doc_id>")
def delete(doc_id):
    if not login_required(): return redirect("/login")
    con = db()
    con.execute("DELETE FROM documents WHERE id=? AND user_id=?", (doc_id, session["user_id"]))
    con.commit(); con.close()
    flash("Document deleted.", "secondary")
    return redirect("/")


if __name__ == "__main__":
    init_db()
    sched = BackgroundScheduler()
    sched.add_job(check_reminders, "cron", hour=9)   # runs daily at 9 AM
    sched.start()
    app.run(debug=False)
