"""Request bodies (validated by Pydantic)."""
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=32)
    password: str = Field(min_length=8, max_length=72)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


class ReserveIn(BaseModel):
    show_id: int
    seat_ids: list[int] = Field(min_length=1, max_length=20)


class PayIn(BaseModel):
    method: str = "CARD"
    card_number: str = Field(default="", max_length=32)
    vpa: str = Field(default="", max_length=80)
    scenario: str = Field(default="normal", pattern="^(normal|decline|timeout)$")


class ReviewIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=1000)


class SupportIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    message: str = Field(min_length=3, max_length=3000)
    booking_id: int | None = None


class ResolveIn(BaseModel):
    resolution: str = Field(default="", max_length=1000)


class ScanIn(BaseModel):
    token: str = Field(min_length=3, max_length=200)


class ShowIn(BaseModel):
    movie_id: int
    screen_id: int
    start_time: datetime
    prices: dict[str, int] = Field(default_factory=dict)

    @field_validator("prices")
    @classmethod
    def _valid_prices(cls, v):
        allowed = {"ECONOMY", "STANDARD", "PREMIUM", "RECLINER"}
        for key, price in v.items():
            if key not in allowed or not 0 <= price <= 20000:
                raise ValueError("invalid price table")
        return v
