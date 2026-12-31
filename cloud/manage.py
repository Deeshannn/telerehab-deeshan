"""Administration commands. Run them inside any cloud service container:

  python manage.py migrate
  python manage.py create-doctor --email a@b.lk --name "Dr. Silva" --hospitals PGH,MAH
  python manage.py create-fog --id fog-pgh --hospital PGH --name "Peradeniya General Hospital"
"""
import argparse
import hashlib
import secrets
from pathlib import Path

import psycopg
from argon2 import PasswordHasher

from common.config import settings as s

p = argparse.ArgumentParser()
sub = p.add_subparsers(dest="command", required=True)
sub.add_parser("migrate")
d = sub.add_parser("create-doctor")
d.add_argument("--email", required=True)
d.add_argument("--name", required=True)
d.add_argument("--hospitals", required=True)
f = sub.add_parser("create-fog")
f.add_argument("--id", required=True)
f.add_argument("--hospital", required=True)
f.add_argument("--name", required=True)
a = p.parse_args()

with psycopg.connect(host=s.db_host, port=s.db_port, dbname=s.db_name, user=s.db_user,
                     password=s.db_password, sslmode=s.db_sslmode, connect_timeout=30) as con:
    if a.command == "migrate":
        con.execute("SELECT pg_advisory_xact_lock(1)")
        con.execute("CREATE TABLE IF NOT EXISTS public.migrations "
                    "(name text PRIMARY KEY, at timestamptz DEFAULT now())")
        done = {r[0] for r in con.execute("SELECT name FROM public.migrations")}
        for file in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
            if file.name not in done:
                con.execute(file.read_text())
                con.execute("INSERT INTO public.migrations (name) VALUES (%s)", (file.name,))
                print("applied", file.name)
        print("database is up to date")
    elif a.command == "create-doctor":
        password = secrets.token_urlsafe(12)
        con.execute("INSERT INTO auth.users (email, name, password_hash, hospitals) VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT (email) DO UPDATE SET name=excluded.name, password_hash=excluded.password_hash, "
                    "hospitals=excluded.hospitals, failed_logins=0, locked_until=NULL",
                    (a.email.lower(), a.name, PasswordHasher().hash(password), a.hospitals.split(",")))
        print(f"doctor {a.email} password: {password}")
    else:
        key = secrets.token_urlsafe(32)
        con.execute("INSERT INTO sync.fog_nodes (fog_id, hospital_code, hospital_name, key_hash) VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT (fog_id) DO UPDATE SET key_hash=excluded.key_hash, "
                    "hospital_name=excluded.hospital_name",
                    (a.id, a.hospital, a.name, hashlib.sha256(key.encode()).hexdigest()))
        print(f"CLOUD_FOG_ID={a.id}\nCLOUD_KEY={key}")
