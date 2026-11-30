"""Таймзона лида для рассылки по ЛОКАЛЬНОМУ времени (не по Киеву на всех).

Пуш уходит лиду в его утро/вечер по МЕСТНОМУ времени. Приоритет резолва tz:
    1) leads.country (ISO-3166 alpha-2, если поймали по IP/лендингу)
    2) leads.lang (локаль UI, best-effort)
    3) UTC fallback

ИНВАРИАНТ (анти-палево): скрин НИКОГДА не должен показывать время ПОЗЖЕ, чем сейчас
на телефоне лида. Для мультипоясных стран (US/RU/CA/BR/MX/AU) берём САМЫЙ ЗАПАДНЫЙ
пояс: житель запада видит точь-в-точь, восток — скрин уходит в ПРОШЛОЕ (верибельно),
будущего нет ни у кого. Квиет-часы 23:00–08:00 local не трогаем.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

QUIET_START_HOUR = 23
QUIET_END_HOUR = 8
_UTC = ZoneInfo("UTC")

# lang → IANA tz (по крупнейшей гео-массе языка, не канонической стране).
LANG_TZ: dict[str, str] = {
    "ru": "Europe/Kyiv", "uk": "Europe/Kyiv", "en": "UTC", "en-NG": "Africa/Lagos",
    "hi": "Asia/Kolkata", "ph": "Asia/Manila", "id": "Asia/Jakarta",
    "vi": "Asia/Ho_Chi_Minh", "th": "Asia/Bangkok", "ar": "Asia/Riyadh",
    "tr": "Europe/Istanbul", "pt": "America/Sao_Paulo", "es": "America/Mexico_City",
    "fr": "Europe/Paris", "de": "Europe/Berlin", "pl": "Europe/Warsaw",
    "nl": "Europe/Amsterdam", "sv": "Europe/Stockholm", "it": "Europe/Rome",
    "ja": "Asia/Tokyo", "ko": "Asia/Seoul", "cs": "Europe/Prague",
    "fi": "Europe/Helsinki", "da": "Europe/Copenhagen", "bn": "Asia/Dhaka",
    "ur": "Asia/Karachi", "sw": "Africa/Nairobi", "fa": "Asia/Tehran",
    "am": "Africa/Addis_Ababa", "mk": "Europe/Skopje", "sr": "Europe/Belgrade",
    "he": "Asia/Jerusalem", "hu": "Europe/Budapest", "el": "Europe/Athens",
    "ro": "Europe/Bucharest", "ms": "Asia/Kuala_Lumpur",
}

# ISO alpha-2 → IANA tz. Мультипоясные страны → самый западный пояс (см. инвариант).
GEO_TZ: dict[str, str] = {
    "IN": "Asia/Kolkata", "PK": "Asia/Karachi", "BD": "Asia/Dhaka", "PH": "Asia/Manila",
    "ID": "Asia/Jakarta", "VN": "Asia/Ho_Chi_Minh", "TH": "Asia/Bangkok",
    "MY": "Asia/Kuala_Lumpur", "SG": "Asia/Singapore", "NG": "Africa/Lagos",
    "KE": "Africa/Nairobi", "ZA": "Africa/Johannesburg", "EG": "Africa/Cairo",
    "MA": "Africa/Casablanca", "SA": "Asia/Riyadh", "AE": "Asia/Dubai",
    "IR": "Asia/Tehran", "IL": "Asia/Jerusalem", "TR": "Europe/Istanbul",
    "RU": "Europe/Kaliningrad", "UA": "Europe/Kyiv", "BY": "Europe/Minsk",
    "KZ": "Asia/Almaty", "UZ": "Asia/Tashkent", "PL": "Europe/Warsaw",
    "DE": "Europe/Berlin", "FR": "Europe/Paris", "IT": "Europe/Rome",
    "ES": "Europe/Madrid", "PT": "Europe/Lisbon", "NL": "Europe/Amsterdam",
    "GB": "Europe/London", "CZ": "Europe/Prague", "SE": "Europe/Stockholm",
    "FI": "Europe/Helsinki", "DK": "Europe/Copenhagen", "GR": "Europe/Athens",
    "RO": "Europe/Bucharest", "HU": "Europe/Budapest", "MK": "Europe/Skopje",
    "RS": "Europe/Belgrade", "ET": "Africa/Addis_Ababa",
    "US": "America/Los_Angeles", "CA": "America/Vancouver", "BR": "America/Rio_Branco",
    "MX": "America/Tijuana", "AR": "America/Argentina/Buenos_Aires", "CO": "America/Bogota",
    "CL": "America/Santiago", "PE": "America/Lima", "AU": "Australia/Perth",
    "NZ": "Pacific/Auckland", "JP": "Asia/Tokyo", "KR": "Asia/Seoul", "CN": "Asia/Shanghai",
    # гео реальных лидов MINT, которых не было (23.11.2026) — иначе фолбэк по языку
    # (Гаити fr → Париж = пуши ночью по местному)
    "TJ": "Asia/Dushanbe", "KG": "Asia/Bishkek", "GH": "Africa/Accra", "AO": "Africa/Luanda",
    "AM": "Asia/Yerevan", "VE": "America/Caracas", "EE": "Europe/Tallinn", "CM": "Africa/Douala",
    "MZ": "Africa/Maputo", "LT": "Europe/Vilnius", "MT": "Europe/Malta", "HR": "Europe/Zagreb",
    "BW": "Africa/Gaborone", "AZ": "Asia/Baku", "NP": "Asia/Kathmandu", "UG": "Africa/Kampala",
    "SY": "Asia/Damascus", "PR": "America/Puerto_Rico", "NO": "Europe/Oslo", "LV": "Europe/Riga",
    "IE": "Europe/Dublin", "HT": "America/Port-au-Prince", "EC": "America/Guayaquil",
    "DO": "America/Santo_Domingo", "CV": "Atlantic/Cape_Verde", "CH": "Europe/Zurich",
    "AT": "Europe/Vienna", "AL": "Europe/Tirane",
}


def resolve_tz_name(lang: str | None, geo: str | None) -> str:
    """IANA-имя таймзоны лида (строкой — удобно как ключ-бакет). Фолбэк UTC."""
    if geo:
        code = geo.strip().upper()
        if code in GEO_TZ:
            return GEO_TZ[code]
    if lang:
        name = lang.strip()
        if name in LANG_TZ:
            return LANG_TZ[name]
        bare = name.split("-", 1)[0]
        if bare in LANG_TZ:
            return LANG_TZ[bare]
    return "UTC"


def resolve_lead_tz(lang: str | None, geo: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(resolve_tz_name(lang, geo))
    except Exception:  # noqa: BLE001
        return _UTC


def is_quiet_local(now_utc: datetime, tz: ZoneInfo) -> bool:
    """True, если local-время в окне тишины 23:00–08:00."""
    h = now_utc.astimezone(tz).hour
    return h >= QUIET_START_HOUR or h < QUIET_END_HOUR
