"""What every cloud service needs: database pool, health checks, error handling and login check."""
import logging
from contextlib import asynccontextmanager
from typing import Annotated

import jwt
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel

from .config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

pool = ConnectionPool(
    min_size=1, max_size=5, open=False, timeout=5, max_lifetime=600,
    check=ConnectionPool.check_connection,  # replaces broken connections after a database failover
    kwargs={"host": settings.db_host, "port": settings.db_port, "dbname": settings.db_name,
            "user": settings.db_user, "password": settings.db_password, "sslmode": settings.db_sslmode,
            "connect_timeout": 5, "row_factory": dict_row})


def create_app(name: str) -> FastAPI:
    log = logging.getLogger(name)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        pool.open()
        yield
        pool.close()

    app = FastAPI(title=name, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(psycopg.OperationalError)
    @app.exception_handler(PoolTimeout)
    def database_down(_: Request, e: Exception):
        # 503 means "try again later". The fog node keeps its data and repeats the request.
        log.error("database problem: %s", e)
        return JSONResponse({"detail": "database not available, try again"}, 503)

    @app.get("/healthz")
    def healthz():
        """The load balancer checks this. It does not touch the database on purpose:
        a database failover must not make AWS replace every healthy container."""
        return {"status": "ok", "service": name}

    @app.get("/readyz")
    def readyz():
        with pool.connection() as con:
            con.execute("SELECT 1")
        return {"status": "ready", "service": name}

    return app


class Doctor(BaseModel):
    id: str
    name: str
    hospitals: list[str]


def current_doctor(authorization: Annotated[str, Header()] = "") -> Doctor:
    """Checks the signed token that the auth service created at login."""
    try:
        claims = jwt.decode(authorization.removeprefix("Bearer "), settings.jwt_secret, algorithms=["HS256"],
                            options={"require": ["exp", "sub"]})
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Please sign in again") from None
    return Doctor(id=claims["sub"], name=claims["name"], hospitals=claims["hospitals"])


CurrentDoctor = Annotated[Doctor, Depends(current_doctor)]
