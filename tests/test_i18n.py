import string
from datetime import datetime
from decimal import Decimal

import pytest

from crm_bot.i18n import TEXTS, fmt_date, fmt_price, t


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_all_languages_have_the_same_keys():
    keys = {lang: set(texts) for lang, texts in TEXTS.items()}
    assert keys["lv"] == keys["en"] == keys["ru"]


@pytest.mark.parametrize("lang", ["lv", "ru"])
def test_placeholders_match_english(lang):
    for key, text in TEXTS["en"].items():
        if isinstance(text, str):
            assert placeholders(TEXTS[lang][key]) == placeholders(text), key


def test_seven_weekdays():
    assert all(len(texts["weekdays"]) == 7 for texts in TEXTS.values())


def test_unknown_language_falls_back_to_english():
    assert t("de", "btn_back") == "Back"


def test_formatting():
    assert fmt_date("en", datetime(2027, 1, 11, 10)) == "Mon 11.01"
    assert fmt_date("lv", datetime(2027, 1, 15, 10)) == "Pk 15.01"
    assert fmt_price(Decimal("15.00"), "EUR") == "15 EUR"
    assert fmt_price(Decimal("12.50"), "EUR") == "12.50 EUR"
