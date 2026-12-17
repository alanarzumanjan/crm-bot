"""User-facing texts. Translations live in locales/<lang>.json."""

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from crm_bot.models import LANGUAGES

LANGUAGE_NAMES = {"lv": "Latviešu", "ru": "Русский", "en": "English"}
DEFAULT = "en"

_DIR = Path(__file__).parent / "locales"
TEXTS: dict[str, dict] = {
    lang: json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8")) for lang in LANGUAGES
}


def t(lang: str, key: str, **kwargs) -> str:
    texts = TEXTS.get(lang, TEXTS[DEFAULT])
    return texts[key].format(**kwargs)


def fmt_date(lang: str, moment: datetime) -> str:
    weekday = TEXTS.get(lang, TEXTS[DEFAULT])["weekdays"][moment.weekday()]
    return f"{weekday} {moment:%d.%m}"


def fmt_time(moment: datetime) -> str:
    return f"{moment:%H:%M}"


def fmt_price(price: Decimal, currency: str) -> str:
    amount = f"{price:.0f}" if price == price.to_integral_value() else f"{price:.2f}"
    return f"{amount} {currency}"


def with_address(text: str, address: str) -> str:
    return f"{text}\n{address}" if address else text
