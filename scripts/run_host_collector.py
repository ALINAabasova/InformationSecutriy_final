"""Run the collector directly on the laptop (see docker-compose.host.yml)."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def read_env() -> dict[str, str]:
    values = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip()
    return values


if __name__ == "__main__":
    env = read_env()
    os.environ["DATABASE_URL"] = (
        f"postgresql://collector:{env['COLLECTOR_DB_PASSWORD']}@127.0.0.1:5433/sysreport"
    )
    os.environ.setdefault("COLLECT_INTERVAL_SECONDS", env.get("COLLECT_INTERVAL_SECONDS", "5"))

    from sysreport.collector import main

    main()
