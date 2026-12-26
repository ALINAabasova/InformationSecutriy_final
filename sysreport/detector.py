"""Detector: scores new samples, saves incidents and sends Telegram alerts."""
import logging
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row

from sysreport import telegram
from sysreport.incidents import Event, IncidentTracker
from sysreport.model import FEATURES, AnomalyModel, format_rate

log = logging.getLogger("detector")

POLL_SECONDS = 5

# A longer pause between samples means the computer slept or was turned off.
MAX_GAP = timedelta(minutes=1)

# Below this the threshold depends on one or two random outliers.
SMALLEST_TRAIN_SET = 300

CPU_AVG = """
    avg(cpu) OVER (
        ORDER BY ts RANGE BETWEEN interval '30 seconds' PRECEDING AND CURRENT ROW
    ) AS cpu_avg
"""

# Samples that belong to short incidents are left out, or the model would learn
# that an overloaded system is normal. Long ones stay: they are the new normal.
TRAIN_QUERY = f"""
    SELECT * FROM (
        SELECT *, {CPU_AVG} FROM metrics WHERE ts > now() - make_interval(hours => %s)
    ) m
    WHERE NOT EXISTS (
        SELECT 1 FROM anomalies a
        WHERE m.ts BETWEEN a.started_at AND COALESCE(a.ended_at, now())
          AND COALESCE(a.ended_at, now()) - a.started_at < make_interval(secs => %s)
    )
"""

# The inner query takes one extra minute of history for the average.
NEW_SAMPLES_QUERY = f"""
    SELECT * FROM (
        SELECT *, {CPU_AVG} FROM metrics
        WHERE ts >= (SELECT min(ts) FROM metrics WHERE id > %(last_id)s) - interval '1 minute'
    ) m
    WHERE id > %(last_id)s ORDER BY id LIMIT 1000
"""


def values(row: dict) -> list[float]:
    return [row[name] for name in FEATURES]


def alert_text(incident: dict, zone: ZoneInfo) -> str:
    return (
        "⚠️ Необычное поведение системы\n"
        f"Время: {incident['ts'].astimezone(zone):%d.%m.%Y %H:%M:%S}\n"
        f"Причина: {incident['reason']}\n\n"
        f"CPU: {incident['cpu']:.0f}%\n"
        f"RAM: {incident['ram']:.0f}%\n"
        f"Диск: {incident['disk']:.0f}%\n"
        f"Сеть: ↑ {format_rate(incident['net_sent'])}, ↓ {format_rate(incident['net_recv'])}\n"
        f"Score: {incident['score']:.3f} (порог {incident['threshold']:.3f})"
    )


class Detector:
    def __init__(self, conn: psycopg.Connection, bot: telegram.Telegram | None) -> None:
        self.conn = conn
        self.bot = bot
        self.window_hours = int(os.getenv("TRAIN_WINDOW_HOURS", "24"))
        self.min_samples = int(os.getenv("MIN_TRAIN_SAMPLES", "1500"))
        if self.min_samples < SMALLEST_TRAIN_SET:
            log.warning("MIN_TRAIN_SAMPLES is too small, using %s", SMALLEST_TRAIN_SET)
            self.min_samples = SMALLEST_TRAIN_SET
        self.retrain_seconds = float(os.getenv("RETRAIN_HOURS", "6")) * 3600
        self.quantile = float(os.getenv("THRESHOLD_QUANTILE", "0.005"))
        self.cooldown = float(os.getenv("ALERT_COOLDOWN_SECONDS", "300"))
        self.max_incident = timedelta(hours=float(os.getenv("MAX_INCIDENT_HOURS", "1")))
        self.zone = ZoneInfo(os.getenv("DISPLAY_TIMEZONE", "Asia/Bishkek"))

        self.model: AnomalyModel | None = None
        self.trained_at = 0.0
        self.next_train_check = 0.0
        # Remember the last alert, or a restart would reset the cooldown.
        last_alert_age = conn.execute(
            "SELECT extract(epoch FROM now() - max(ts))::float AS age FROM anomalies WHERE notified"
        ).fetchone()["age"]
        self.last_attempt = (
            float("-inf") if last_alert_age is None else time.monotonic() - last_alert_age
        )
        self.first_bad_at: datetime | None = None

        # After a restart continue the incident that was not finished.
        self.incident = conn.execute(
            "SELECT * FROM anomalies WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.tracker = IncidentTracker(
            int(os.getenv("BAD_SAMPLES_IN_ROW", "3")), active=self.incident is not None
        )
        last = conn.execute("SELECT id, ts FROM metrics ORDER BY id DESC LIMIT 1").fetchone()
        self.last_id = last["id"] if last else 0
        self.last_ts: datetime | None = last["ts"] if last else None

    def train_if_needed(self) -> None:
        now = time.monotonic()
        if self.model and (self.incident or now - self.trained_at < self.retrain_seconds):
            return
        if now < self.next_train_check:
            return
        self.next_train_check = now + 60
        rows = self.conn.execute(
            TRAIN_QUERY, (self.window_hours, self.max_incident.total_seconds())
        ).fetchall()
        if len(rows) < self.min_samples:
            log.info("collecting data for training: %s of %s samples", len(rows), self.min_samples)
            return
        self.model = AnomalyModel([values(row) for row in rows], self.quantile)
        self.trained_at = now
        log.info("model trained on %s samples, threshold %.3f", len(rows), self.model.threshold)

    def process_new_samples(self) -> None:
        rows = self.conn.execute(NEW_SAMPLES_QUERY, {"last_id": self.last_id}).fetchall()
        if not rows:
            return
        scores = self.model.score([values(row) for row in rows]) if self.model else [None] * len(rows)
        for row, score in zip(rows, scores, strict=True):
            self.reset_after_gap(row)
            self.last_id, self.last_ts = row["id"], row["ts"]
            if score is not None:
                self.handle(row, float(score))
                if self.incident and row["ts"] - self.incident["started_at"] >= self.max_incident:
                    self.accept_new_normal(row)
                    return  # the rest is scored by the new model

    def reset_after_gap(self, row: dict) -> None:
        """Samples before and after a pause are not "in a row". Without this a night
        of sleep would look like an incident that lasted for hours."""
        if self.last_ts is None or row["ts"] - self.last_ts <= MAX_GAP:
            return
        if self.incident:
            self.close_incident({"ts": self.last_ts})
        self.tracker = IncidentTracker(self.tracker.needed)
        self.first_bad_at = None

    def handle(self, row: dict, score: float) -> None:
        is_bad = score < self.model.threshold
        if not self.tracker.active:
            if not is_bad:
                self.first_bad_at = None
            elif self.first_bad_at is None:
                self.first_bad_at = row["ts"]

        event = self.tracker.update(is_bad)
        if event is Event.OPEN:
            self.open_incident(row, score)
        elif event is Event.CLOSE:
            self.close_incident(row)

    def close_incident(self, row: dict) -> None:
        self.conn.execute(
            "UPDATE anomalies SET ended_at = %s WHERE id = %s", (row["ts"], self.incident["id"])
        )
        log.info("incident %s is over", self.incident["id"])
        self.incident = self.first_bad_at = None

    def accept_new_normal(self, row: dict) -> None:
        """The system has changed for good, for example a new service was started.
        Without this the incident would stay open forever and hide new ones."""
        log.warning("incident %s lasts too long, learning it as normal", self.incident["id"])
        self.close_incident(row)
        self.tracker = IncidentTracker(self.tracker.needed)
        self.trained_at = float("-inf")  # train again right now
        self.next_train_check = 0.0

    def open_incident(self, row: dict, score: float) -> None:
        reason = self.model.reason(values(row))
        self.incident = self.conn.execute(
            """
            INSERT INTO anomalies (ts, started_at, score, threshold,
                                   cpu, ram, disk, net_sent, net_recv, reason)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (row["ts"], self.first_bad_at, score, self.model.threshold,
             row["cpu"], row["ram"], row["disk"], row["net_sent"], row["net_recv"], reason),
        ).fetchone()
        log.warning("incident %s: score %.3f, %s", self.incident["id"], score, reason)

    def notify_if_needed(self) -> None:
        """At most one message per cooldown. If sending failed or the cooldown
        blocked it, we try again while the incident is still going on."""
        now = time.monotonic()
        if not self.bot or not self.incident or self.incident["notified"]:
            return
        if now - self.last_attempt < self.cooldown:
            return
        try:
            self.bot.send(alert_text(self.incident, self.zone))
        except telegram.TelegramError as error:
            log.error("alert was not sent: %s", error)
            self.last_attempt = now - self.cooldown + 30  # retry in 30 s
            return
        self.last_attempt = now
        self.incident["notified"] = True
        self.conn.execute("UPDATE anomalies SET notified = true WHERE id = %s", (self.incident["id"],))
        log.info("alert for incident %s sent", self.incident["id"])

    def step(self) -> None:
        self.train_if_needed()
        self.process_new_samples()
        self.notify_if_needed()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    bot = telegram.from_env()
    if bot is None:
        log.warning("Telegram is not configured, incidents go only to the database")
    while True:
        try:
            with psycopg.connect(
                os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row, connect_timeout=5
            ) as conn:
                detector = Detector(conn, bot)
                while True:
                    detector.step()
                    time.sleep(POLL_SECONDS)
        except psycopg.OperationalError as error:
            log.warning("database is not available (%s), retry in 5 s", type(error).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()
