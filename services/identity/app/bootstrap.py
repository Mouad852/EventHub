"""Create the first local administrator without changing an existing account."""
import os
import psycopg
from app.repository import IdentityRepository


def main():
    url, email, password = (os.getenv(name) for name in ("IDENTITY_DATABASE_URL", "IDENTITY_ADMIN_EMAIL", "IDENTITY_ADMIN_PASSWORD"))
    if not url or not email or not password or len(password) < 12:
        raise RuntimeError("Set IDENTITY_DATABASE_URL, IDENTITY_ADMIN_EMAIL and a password of at least 12 characters")
    with psycopg.connect(url) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(734928103)")
        if conn.execute("SELECT 1 FROM identity_users WHERE role='administrator' LIMIT 1").fetchone():
            print("Administrator already exists; no changes made")
            return
        if conn.execute("SELECT 1 FROM identity_users WHERE email=%s", (email.strip().lower(),)).fetchone():
            raise RuntimeError("Bootstrap email belongs to an existing non-admin account")
        # Use the same transaction and lock as the existence checks.
        from uuid import uuid4
        from app.repository import HASHER
        conn.execute("INSERT INTO identity_users(user_id,email,display_name,password_hash,role) VALUES (%s,%s,%s,%s,'administrator')", (uuid4(),email.strip().lower(),"Local administrator",HASHER.hash(password)))
    print("Initial administrator created")


if __name__ == "__main__":
    main()
