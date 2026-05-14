"""
app/errors.py
표준 에러 코드 및 MCP 도메인 예외 정의.
"""

from enum import StrEnum


class ErrorCode(StrEnum):
    # 인증/권한
    UNAUTHORIZED = "ERR_UNAUTHORIZED"
    FORBIDDEN = "ERR_FORBIDDEN"
    MISSING_SCOPE = "ERR_MISSING_SCOPE"

    # 입력 검증
    VALIDATION_FAILED = "ERR_VALIDATION_FAILED"
    INVALID_INPUT = "ERR_INVALID_INPUT"

    # 리소스
    NOT_FOUND = "ERR_NOT_FOUND"
    CONFLICT = "ERR_CONFLICT"

    # 외부 의존성
    DEPENDENCY_UNAVAILABLE = "ERR_DEPENDENCY_UNAVAILABLE"
    TIMEOUT = "ERR_TIMEOUT"

    # 감사
    AUDIT_WRITE_FAILED = "ERR_AUDIT_WRITE_FAILED"

    # 일반
    INTERNAL_ERROR = "ERR_INTERNAL"


class MCPBaseError(Exception):
    """MCP 도메인 기반 예외."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self) -> dict:
        return {"error_code": self.code, "message": self.message}


class AuthorizationError(MCPBaseError):
    def __init__(self, message: str = "권한이 없습니다.") -> None:
        super().__init__(ErrorCode.MISSING_SCOPE, message)


class ValidationError(MCPBaseError):
    def __init__(self, message: str = "입력 검증 실패.") -> None:
        super().__init__(ErrorCode.VALIDATION_FAILED, message)


class NotFoundError(MCPBaseError):
    def __init__(self, resource: str, resource_id: str) -> None:
        super().__init__(ErrorCode.NOT_FOUND, f"{resource} '{resource_id}' 를 찾을 수 없습니다.")


class DependencyError(MCPBaseError):
    def __init__(self, dependency: str) -> None:
        super().__init__(ErrorCode.DEPENDENCY_UNAVAILABLE, f"외부 의존성 오류: {dependency}")
