
import sqlite3

conn = sqlite3.connect("database.db")

tables = conn.execute("""
    SELECT name FROM sqlite_master
    WHERE type='table'
""").fetchall()

print("\nDATABASE TABLES:")
for table in tables:
    print("-", table[0])

print("\nRECORD COUNTS:")

for table in [
    "users",
    "documents",
    "family_members",
    "renewal_history",
    "sent_reminders"
]:
    try:
        count = conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]
        print(f"{table}: {count}")
    except sqlite3.Error:
        print(f"{table}: Not found")
print("\nDOCUMENT FILE MAPPING:")

rows = conn.execute("""
    SELECT id, document_name, file_name
    FROM documents
""").fetchall()

for row in rows:
    print(
        "ID:", row[0],
        "| Document:", row[1],
        "| File:", row[2]
    )
import os

print("\nFILE BACKUP VERIFICATION:")

rows = conn.execute(
    "SELECT file_name FROM documents"
).fetchall()

for row in rows:
    filename = row[0]
    original = os.path.join("uploads", filename)
    backup = os.path.join("uploads_backup_before_migration", filename)

    print(
        filename,
        "| Original:", os.path.exists(original),
        "| Backup:", os.path.exists(backup)
    )
print("\nLOCAL SQLITE TABLE STRUCTURE:")

for table in [
    "users",
    "documents",
    "family_members",
    "password_reset_otps",
    "renewal_history",
    "sent_reminders",
    "feedback",
    "support_messages"
]:
    print(f"\n{table}:")
    try:
        columns = conn.execute(
            f"PRAGMA table_info({table})"
        ).fetchall()

        for column in columns:
            print(column[1], "-", column[2])
    except sqlite3.Error as e:
        print("Error:", e)
conn.close()
import sqlite3

conn = sqlite3.connect("database.db")

tables = [
    "users",
    "documents",
    "family_members",
    "renewal_history",
    "sent_reminders",
    "password_reset_otps",
    "feedback",
    "support_messages"
]

print("\nLOCAL DATABASE RECORD COUNTS:")

for table in tables:
    count = conn.execute(
        f"SELECT COUNT(*) FROM {table}"
    ).fetchone()[0]

    print(f"{table}: {count}")

conn.close()