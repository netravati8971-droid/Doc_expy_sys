
import sqlite3
import getpass
import truststore
import pg8000
from pathlib import Path

truststore.inject_into_ssl()

BASE_DIR = Path(__file__).resolve().parent
SOURCE_DB = BASE_DIR / "database_backup_before_migration.db"

TABLES = [
    "users",
    "family_members",
    "documents",
    "renewal_history",
    "sent_reminders",
    "password_reset_otps",
    "feedback",
    "support_messages",
]

if not SOURCE_DB.exists():
    raise FileNotFoundError(
        f"Backup database not found: {SOURCE_DB}"
    )

print("DocuAlert - SQLite to Supabase Migration")
print("Source:", SOURCE_DB.name)
password = getpass.getpass(
    "Enter your Supabase database password: "
).strip()
sqlite_conn = sqlite3.connect(SOURCE_DB)
sqlite_conn.row_factory = sqlite3.Row

pg_conn = None

try:
    pg_conn = pg8000.connect(
        host="aws-1-ap-northeast-1.pooler.supabase.com",
        port=5432,
        database="postgres",
        user="postgres.kqgbefigxgwodvracopp",
        password=password,
        ssl_context=True,
        timeout=30
    )

    pg_cursor = pg_conn.cursor()

    # Check that every destination table is empty.
    for table in TABLES:
        pg_cursor.execute(
            f'SELECT COUNT(*) FROM public."{table}"'
        )
        count = pg_cursor.fetchone()[0]

        if count != 0:
            raise RuntimeError(
                f"Destination table {table} is not empty. "
                "Migration stopped to protect existing data."
            )

    # Check source and destination columns match.
    for table in TABLES:
        source_columns = [
            row[1] for row in sqlite_conn.execute(
                f'PRAGMA table_info("{table}")'
            ).fetchall()
        ]

        pg_cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = %s
            ORDER BY ordinal_position
            """,
            (table,)
        )

        destination_columns = [
            row[0] for row in pg_cursor.fetchall()
        ]

        if source_columns != destination_columns:
            raise RuntimeError(
                f"Column mismatch in {table}.\n"
                f"SQLite: {source_columns}\n"
                f"Supabase: {destination_columns}"
            )

    print("\nAll destination tables are empty.")
    print("All table columns match.")
    print("\nStarting migration...")

    for table in TABLES:
        rows = sqlite_conn.execute(
            f'SELECT * FROM "{table}"'
        ).fetchall()

        if not rows:
            print(f"{table}: 0 records")
            continue

        columns = rows[0].keys()
        column_sql = ", ".join(
            f'"{column}"' for column in columns
        )
        placeholders = ", ".join(
            ["%s"] * len(columns)
        )

        sql = (
            f'INSERT INTO public."{table}" '
            f'({column_sql}) VALUES ({placeholders})'
        )

        for row in rows:
            pg_cursor.execute(sql, tuple(row))

        print(f"{table}: {len(rows)} records copied")

    # Update PostgreSQL ID sequences after preserving IDs.
    for table in TABLES:
        pg_cursor.execute(
            f"""
            SELECT setval(
                pg_get_serial_sequence(
                    'public.{table}', 'id'
                ),
                COALESCE(MAX(id), 1),
                MAX(id) IS NOT NULL
            )
            FROM public."{table}"
            """
        )

    pg_conn.commit()

    print("\nMigration completed successfully!")
    print("\nDestination record counts:")

    for table in TABLES:
        pg_cursor.execute(
            f'SELECT COUNT(*) FROM public."{table}"'
        )
        print(f"{table}: {pg_cursor.fetchone()[0]}")

except Exception as error:
    if pg_conn:
        pg_conn.rollback()

    print("\nMIGRATION FAILED")
    print(type(error).__name__, error)
    print("Supabase transaction rolled back.")

finally:
    sqlite_conn.close()

    if pg_conn:
        pg_conn.close()
