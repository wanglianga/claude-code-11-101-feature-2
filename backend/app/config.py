"""应用配置。所有环境变量均带本地开发默认值。"""
import os
from functools import lru_cache


class Settings:
    app_name: str = "高速养护占道作业协同平台（虚构模拟）"
    database_url: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101",
    )
    jwt_secret: str = os.getenv("JWT_SECRET", "highway101-dev-secret-change-me")
    jwt_alg: str = "HS256"
    jwt_expire_hours: int = int(os.getenv("JWT_EXPIRE_HOURS", "12"))
    # 作业区前后强制防护距离（米）
    protection_padding_m: int = 150
    # 固定控制单元边长（米）
    control_unit_m: int = 100


@lru_cache
def get_settings() -> Settings:
    return Settings()
