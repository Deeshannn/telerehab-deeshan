"""Auth service: checks e-mail and password, gives out a signed token."""
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException
from pydantic import BaseModel, Field

from common.config import settings
from common.web import CurrentDoctor, create_app, pool

app = create_app("auth")
hasher = PasswordHasher()
DUMMY_HASH = hasher.hash("used when the user does not exist, so that both cases take equally long")
WRONG = HTTPException(401, "Wrong e-mail or password")


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


def password_ok(password_hash: str, password: str) -> bool:
    try:
        return hasher.verify(password_hash, password)
    except VerificationError:
        return False


@app.post("/api/auth/login")
def login(body: Login):
    with pool.connection() as con:
        user = con.execute("SELECT * FROM auth.users WHERE email=%s AND active", (body.email.lower(),)).fetchone()
        now = datetime.now(timezone.utc)
        if user and user["locked_until"] and user["locked_until"] > now:
            raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes.")
        ok = password_ok(user["password_hash"] if user else DUMMY_HASH, body.password) and user is not None
        if user:
            failed = 0 if ok else user["failed_logins"] + 1
            locked = now + timedelta(minutes=15) if failed >= 5 else None
            con.execute("UPDATE auth.users SET failed_logins=%s, locked_until=%s WHERE id=%s",
                        (0 if locked else failed, locked, user["id"]))
    if not ok:
        raise WRONG
    token = jwt.encode({"sub": str(user["id"]), "name": user["name"], "hospitals": user["hospitals"],
                        "exp": now + timedelta(hours=settings.token_hours)}, settings.jwt_secret, "HS256")
    return {"token": token, "name": user["name"], "hospitals": user["hospitals"]}


@app.get("/api/auth/me")
def me(doctor: CurrentDoctor):
    return doctor
