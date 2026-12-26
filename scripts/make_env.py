"""Create .env with random passwords and an API key."""
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET_NAMES = {
    "POSTGRES_PASSWORD", "COLLECTOR_DB_PASSWORD", "API_DB_PASSWORD",
    "DETECTOR_DB_PASSWORD", "API_KEY",
}


def main() -> None:
    target = ROOT / ".env"
    if target.exists():
        raise SystemExit(".env already exists, not touching it")
    lines = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        name = line.split("=", 1)[0]
        lines.append(f"{name}={secrets.token_hex(24)}" if name in SECRET_NAMES else line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target.chmod(0o600)
    print("Created .env. Now add TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")


if __name__ == "__main__":
    main()
