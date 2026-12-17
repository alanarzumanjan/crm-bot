from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str = Field(min_length=1)
    # Telegram user ids of the masters, comma separated: "111,222"
    admin_ids: str = ""
    # older single-master setting, still accepted
    admin_id: int | None = None
    database_url: str = Field(min_length=1)
    # where half-finished conversations live; empty keeps them in memory (lost on restart)
    redis_url: str = ""
    timezone: str = "Europe/Riga"
    # shown to clients under Contacts; address also goes into confirmations and reminders
    business_name: str = ""
    business_address: str = ""
    business_phone: str = ""
    business_map_url: str = ""
    currency: str = "EUR"
    # how many days ahead clients can book
    booking_days: int = Field(default=14, ge=1)
    # the earliest booking is this many minutes from now
    min_lead_minutes: int = Field(default=60, ge=0)
    slot_step_minutes: int = Field(default=30, ge=5)
    # upcoming bookings one client may hold at once; 0 means no limit
    max_active_bookings: int = Field(default=2, ge=0)
    # clients can cancel or reschedule until this many minutes before the visit
    cancel_notice_minutes: int = Field(default=120, ge=0)

    @model_validator(mode="after")
    def check_admins(self) -> "Settings":
        if not self.admins:
            raise ValueError("set ADMIN_IDS to at least one Telegram user id")
        return self

    @property
    def admins(self) -> frozenset[int]:
        ids = {int(part) for part in self.admin_ids.replace(" ", "").split(",") if part}
        if self.admin_id is not None:
            ids.add(self.admin_id)
        return frozenset(ids)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()
