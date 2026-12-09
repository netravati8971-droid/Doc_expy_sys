
import getpass
import truststore

truststore.inject_into_ssl()

import pg8000

print("DocuAlert - Supabase Connection Test")

import getpass

password = getpass.getpass(
    "Enter your Supabase database password: "
).strip()
print("Password entered. Connecting...")

try:
    conn = pg8000.connect(
        host="aws-1-ap-northeast-1.pooler.supabase.com",
        port=5432,
        database="postgres",
        user="postgres.kqgbefigxgwodvracopp",
        password=password,
        ssl_context=True,
        timeout=20
    )

    cursor = conn.cursor()
    cursor.execute("SELECT current_database(), current_user")

    result = cursor.fetchone()
    print("SUCCESS: Connected to Supabase!")
    print("Database:", result[0])
    print("User:", result[1])

    cursor.close()
    conn.close()

except Exception as error:
    print("CONNECTION FAILED")
    print(type(error).__name__, error)
