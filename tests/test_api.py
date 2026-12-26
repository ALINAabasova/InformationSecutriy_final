import os
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from sysreport import api

KEY = {"X-API-Key": os.environ["API_KEY"]}
ROW = {"id": 1, "ts": datetime(2026, 12, 21, tzinfo=timezone.utc),
       "cpu": 10, "ram": 40, "disk": 50, "net_sent": 1, "net_recv": 2}


@pytest.fixture
def client(monkeypatch):
    calls = []

    def fake_query(request, sql, params=()):
        calls.append((sql, params))
        return [{"age": 3.0}] if "extract" in sql else [ROW]

    monkeypatch.setattr(api, "query", fake_query)
    client = TestClient(api.app)  # without "with": the pool is not opened
    client.calls = calls
    return client


@pytest.mark.parametrize("path", ["/metrics/current", "/metrics/history", "/anomalies"])
def test_data_needs_a_key(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.calls == []  # the database was not touched


def test_health_is_open(client):
    assert client.get("/health").json() == {"status": "ok", "last_metric_age_seconds": 3.0}


def test_current(client):
    body = client.get("/metrics/current", headers=KEY).json()
    assert body["cpu"] == 10 and body["ram"] == 40


def test_history_passes_period_and_limit(client):
    assert client.get("/metrics/history?minutes=5&limit=7", headers=KEY).status_code == 200
    assert client.calls[-1][1] == (5, 7)


@pytest.mark.parametrize("params", ["minutes=0", "limit=100000", "limit=1;DROP TABLE metrics"])
def test_bad_parameters_are_rejected(client, params):
    assert client.get(f"/metrics/history?{params}", headers=KEY).status_code == 422
