"""Settings, all from the environment with sane defaults for local runs."""
import os


class Settings:
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-secret-change-me")
    jwt_ttl_s: int = int(os.getenv("JWT_TTL_S", str(60 * 60 * 12)))
    database_path: str = os.getenv("DATABASE_PATH", "tomato.db")
    eval_mode: bool = os.getenv("EVAL_MODE", "false").lower() in {"1", "true", "yes"}
    webhook_secret: str = os.getenv("PAYMENT_WEBHOOK_SECRET", "whsec_aiopen_r2_test")
    dispatch_radius_m: float = float(os.getenv("DISPATCH_RADIUS_M", "3000"))
    offer_timeout_s: float = float(os.getenv("OFFER_TIMEOUT_S", "30"))
    rider_offline_after_s: float = float(os.getenv("RIDER_OFFLINE_AFTER_S", "60"))
    default_rider_capacity: int = int(os.getenv("RIDER_CAPACITY", "2"))
    rider_speed_mps: float = float(os.getenv("RIDER_SPEED_MPS", "6.0"))
    dispatch_retry_s: float = float(os.getenv("DISPATCH_RETRY_S", "10"))
    sse_idle_close_s: float = float(os.getenv("SSE_IDLE_CLOSE_S", "900"))
    login_per_min: int = int(os.getenv("RATE_LIMIT_LOGIN_PER_MIN", "60"))
    webhook_per_min: int = int(os.getenv("RATE_LIMIT_WEBHOOK_PER_MIN", "600"))


settings = Settings()
