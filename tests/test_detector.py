"""Detector logic with a fake database and a fake model."""
from datetime import datetime, timedelta, timezone

from sysreport.detector import Detector

START = datetime(2026, 12, 21, tzinfo=timezone.utc)


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakeDb:
    """Every sample is bad: cpu is always 100."""

    def __init__(self, samples):
        self.samples = [
            {"id": i + 1, "ts": START + timedelta(seconds=5 * i), "cpu": 100, "cpu_avg": 100,
             "ram": 50, "disk": 50, "net_sent": 1, "net_recv": 1}
            for i in range(samples)
        ]
        self.opened, self.closed = [], []
        self.last_alert_age = None

    def execute(self, sql, params=()):
        if "INSERT INTO anomalies" in sql:
            self.opened.append(params[0])
            return Result([{"id": len(self.opened), "started_at": params[1], "notified": False}])
        if "SET ended_at" in sql:
            self.closed.append(params[0])
        if "WHERE notified" in sql:
            return Result([{"age": self.last_alert_age}])
        if "id > %(last_id)s" in sql:
            return Result([r for r in self.samples if r["id"] > params["last_id"]][:1000])
        return Result([])


class FakeModel:
    threshold = -0.5

    def score(self, rows):
        return [-0.9] * len(rows)

    def reason(self, row):
        return "test"


def detector_after(samples, sleep_after=None):
    db = FakeDb(samples)
    if sleep_after:
        for sample in db.samples[sleep_after:]:
            sample["ts"] += timedelta(hours=8)
    detector = Detector(db, bot=None)
    detector.model = FakeModel()
    detector.process_new_samples()
    return db, detector


def test_long_load_is_one_open_incident():
    db, detector = detector_after(samples=100)
    assert len(db.opened) == 1 and db.closed == []
    assert detector.incident["started_at"] == START


def test_incident_longer_than_an_hour_becomes_the_new_normal():
    db, detector = detector_after(samples=800)
    assert db.closed == [START + timedelta(hours=1)]
    assert detector.incident is None and not detector.tracker.active
    assert detector.trained_at == float("-inf")  # the next step trains again


class FakeBot:
    def __init__(self):
        self.sent = 0

    def send(self, text):
        self.sent += 1


def alerts_after_restart(last_alert_age):
    db, bot = FakeDb(samples=5), FakeBot()
    db.last_alert_age = last_alert_age
    detector = Detector(db, bot)
    detector.incident = {
        "id": 1, "ts": START, "reason": "test", "cpu": 100, "ram": 50, "disk": 50,
        "net_sent": 1, "net_recv": 1, "score": -0.9, "threshold": -0.5, "notified": False,
    }
    detector.notify_if_needed()
    return bot.sent


def test_restart_does_not_reset_the_cooldown():
    assert alerts_after_restart(last_alert_age=60) == 0
    assert alerts_after_restart(last_alert_age=400) == 1
    assert alerts_after_restart(last_alert_age=None) == 1


def test_sleep_ends_the_incident_at_the_last_sample_before_it():
    db, detector = detector_after(samples=20, sleep_after=10)
    assert db.closed == [START + timedelta(seconds=45)]
    # The load goes on after waking up, so it is a new incident.
    assert len(db.opened) == 2
    assert detector.incident["started_at"] == START + timedelta(hours=8, seconds=50)
    assert detector.trained_at == 0.0  # sleep is not a reason to train again
