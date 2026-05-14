"""
app/settings.py
환경 변수 및 .env 파일에서 설정을 로드한다.
접두사 MCP_ 를 사용한다.
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MCP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 서비스 메타데이터
    service_name: str = "mcp-server-howto"
    service_version: str = "1.0.0"
    environment: str = "local"

    # 서버 바인딩
    host: str = "0.0.0.0"
    port: int = 8000

    # 인증 (local 개발 시 false 허용)
    auth_required: bool = False
    auth_issuer_url: str | None = None
    auth_resource_server_url: str | None = None
    required_scopes: list[str] = Field(default_factory=lambda: ["mcp:user"])

    # 감사 DB
    audit_enabled: bool = True
    audit_db_dsn: str = "postgresql://mcp_user:mcp_pass_2024@localhost:5432/mcp_audit"
    audit_hmac_secret: str = "REPLACE_WITH_RANDOM_64_HEX_CHARS"

    # Redis
    redis_url: str | None = "redis://localhost:6379/0"

    # 외부 호출 타임아웃
    external_timeout_seconds: float = 10.0


settings = Settings()
