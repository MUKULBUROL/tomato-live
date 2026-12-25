import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("DATABASE_PATH", os.path.join(tempfile.mkdtemp(), "test.db"))
os.environ.setdefault("EVAL_MODE", "true")
os.environ.setdefault("JWT_SECRET", "test-secret")

from app.config import settings  # noqa: E402

settings.database_path = os.environ["DATABASE_PATH"]
settings.eval_mode = True
settings.offer_timeout_s = 2.0
settings.dispatch_retry_s = 0.5
settings.rider_offline_after_s = 60.0
