"""Domain errors that the API layer turns into clean HTTP responses."""
from datetime import datetime, timezone


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra

    def to_dict(self) -> dict:
        return {"code": self.code, "detail": self.message, **self.extra}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
