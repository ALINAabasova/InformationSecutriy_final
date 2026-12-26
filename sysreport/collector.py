"""Collector: reads system metrics every few seconds and saves them to PostgreSQL."""
import logging
import os
import time
from dataclasses import dataclass

import psutil
import psycopg

log = logging.getLogger("collector")

# Local and virtual interfaces would count the same traffic twice.
SKIP_INTERFACES = ("lo", "docker", "br-", "veth")

INSERT = """
    INSERT INTO metrics (cpu, ram, disk, net_sent, net_recv)
    VALUES (%s, %s, %s, %s, %s)
"""


@dataclass
class NetCounters:
    sent: int
    recv: int
    at: float  # monotonic seconds


def read_net() -> NetCounters:
    sent = recv = 0
    for name, counters in psutil.net_io_counters(pernic=True).items():
        if not name.startswith(SKIP_INTERFACES):
            sent += counters.bytes_sent
            recv += counters.bytes_recv
    return NetCounters(sent, recv, time.monotonic())


def net_rate(old: NetCounters, new: NetCounters) -> tuple[float, float]:
    """psutil gives totals since boot. We need bytes per second."""
    seconds = new.at - old.at
    if seconds <= 0:
        return 0.0, 0.0
    # Counters can reset (network restart). Then the difference is negative.
    return max(new.sent - old.sent, 0) / seconds, max(new.recv - old.recv, 0) / seconds


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    url = os.environ["DATABASE_URL"]
    interval = float(os.getenv("COLLECT_INTERVAL_SECONDS", "5"))
    if interval <= 0:
        raise SystemExit("COLLECT_INTERVAL_SECONDS must be more than 0")

    psutil.cpu_percent()  # the first call always returns 0, so throw it away
    previous = read_net()
    log.info("started, interval %s s", interval)

    while True:
        try:
            with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
                while True:
                    time.sleep(interval)
                    current = read_net()
                    sent, recv = net_rate(previous, current)
                    previous = current
                    conn.execute(INSERT, (
                        psutil.cpu_percent(),
                        psutil.virtual_memory().percent,
                        psutil.disk_usage(os.path.abspath(os.sep)).percent,
                        sent,
                        recv,
                    ))
        except psycopg.OperationalError as error:
            log.warning("database is not available (%s), retry in 5 s", type(error).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()
