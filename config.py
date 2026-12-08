from pathlib import Path

CORE_API_VERSION = 1

BASE_DIR = Path(__file__).parent.resolve()
JOBS_DIR = BASE_DIR / "jobs"
try:
    from scripts_core.paths import TOKENS_DIR
except ImportError:
    TOKENS_DIR = BASE_DIR / "state" / "tokens"
CREDENTIALS_FILE = TOKENS_DIR / "crosspost_credentials.json"

PORT = 19890
HOST = "127.0.0.1"
