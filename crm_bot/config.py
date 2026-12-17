from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str = Field(min_length=1)
    admin_id: int
    database_url: str = Field(min_length=1)
    timezone: str = "Europe/Riga"
    currency: str = "EUR"
    # how many days ahead clients can book
    booking_days: int = Field(default=14, ge=1)
    # the earliest booking is this many minutes from now
    min_lead_minutes: int = Field(default=60, ge=0)
    slot_step_minutes: int = Field(default=30, ge=5)
    # clients can cancel or reschedule until this many minutes before the visit
    cancel_notice_minutes: int = Field(default=120, ge=0)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()
