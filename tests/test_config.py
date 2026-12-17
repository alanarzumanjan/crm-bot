import pytest
from pydantic import ValidationError

from crm_bot.config import Settings


def settings(**kwargs) -> Settings:
    return Settings(_env_file=None, bot_token="1:x", database_url="postgresql+asyncpg://x", **kwargs)


def test_admin_ids_list():
    assert settings(admin_ids="111, 222,").admins == {111, 222}


def test_single_admin_id_still_works():
    assert settings(admin_id=111).admins == {111}
    assert settings(admin_id=111, admin_ids="222").admins == {111, 222}


def test_at_least_one_admin_is_required():
    with pytest.raises(ValidationError):
        settings()
    with pytest.raises(ValidationError):
        settings(admin_ids="abc")
