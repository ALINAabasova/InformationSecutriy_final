"""REST API. It only reads the database."""
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.security import APIKeyHeader
from psycopg import OperationalError
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel

API_KEY = os.environ["API_KEY"]
if len(API_KEY) < 16:
    raise RuntimeError("API_KEY is too short, use at least 16 characters")


class Metric(BaseModel):
    ts: datetime
    cpu: float
    ram: float
    disk: float
    net_sent: float
    net_recv: float


class Anomaly(Metric):
    id: int
    started_at: datetime
    ended_at: datetime | None
    score: float
    threshold: float
    reason: str
    notified: bool


class Health(BaseModel):
    status: str
    last_metric_age_seconds: float | None


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = ConnectionPool(
        os.environ["DATABASE_URL"], min_size=1, max_size=5, timeout=5, open=False,
        kwargs={"row_factory": dict_row, "autocommit": True},
        check=ConnectionPool.check_connection,
    )
    app.state.pool.open()
    yield
    app.state.pool.close()


app = FastAPI(
    title="System Report API Pro",
    description="Состояние системы, история метрик и найденные аномалии.",
    version="1.0.0",
    lifespan=lifespan,
)


def query(request: Request, sql: str, params: tuple = ()) -> list[dict]:
    try:
        with request.app.state.pool.connection() as conn:
            return conn.execute(sql, params).fetchall()
    except (OperationalError, PoolTimeout):
        raise HTTPException(503, "Database is not available") from None


key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def check_key(key: Annotated[str | None, Security(key_header)]) -> None:
    # compare_digest takes the same time for any wrong key.
    if key is None or not secrets.compare_digest(key.encode(), API_KEY.encode()):
        raise HTTPException(401, "Wrong or missing X-API-Key")


Protected = [Depends(check_key)]
Minutes = Annotated[int, Query(ge=1, le=60 * 24 * 30, description="За сколько последних минут")]
Limit = Annotated[int, Query(ge=1, le=5000, description="Сколько записей максимум")]


@app.get("/health")
def health(request: Request) -> Health:
    """Открыт без ключа. Показывает, жива ли база и идёт ли сбор метрик."""
    age = query(request, "SELECT extract(epoch FROM now() - max(ts))::float AS age FROM metrics")[0]["age"]
    fresh = age is not None and age < 60
    return Health(status="ok" if fresh else "no fresh metrics", last_metric_age_seconds=age)


@app.get("/metrics/current", dependencies=Protected)
def current(request: Request) -> Metric:
    """Последний замер."""
    rows = query(request, "SELECT * FROM metrics ORDER BY id DESC LIMIT 1")
    if not rows:
        raise HTTPException(404, "No metrics yet")
    return rows[0]


@app.get("/metrics/history", dependencies=Protected)
def history(request: Request, minutes: Minutes = 60, limit: Limit = 720) -> list[Metric]:
    """История за период, сначала новые."""
    return query(
        request,
        "SELECT * FROM metrics WHERE ts > now() - make_interval(mins => %s) ORDER BY ts DESC LIMIT %s",
        (minutes, limit),
    )


@app.get("/anomalies", dependencies=Protected)
def anomalies(request: Request, minutes: Minutes = 60 * 24, limit: Limit = 100) -> list[Anomaly]:
    """Найденные аномалии, сначала новые."""
    return query(
        request,
        "SELECT * FROM anomalies WHERE ts > now() - make_interval(mins => %s) ORDER BY ts DESC LIMIT %s",
        (minutes, limit),
    )
