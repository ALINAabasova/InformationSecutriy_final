import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("API_KEY", "test-key-0123456789")
os.environ.setdefault("DATABASE_URL", "postgresql://unused")
