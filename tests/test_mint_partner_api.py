"""Partner API auth: key hygiene and clear failures instead of crashes."""
import importlib.util
import sys
from pathlib import Path

import httpx
import pytest

_PATH = Path(__file__).resolve().parents[1] / "mint" / "bot" / "services" / "partner_api.py"
_spec = importlib.util.spec_from_file_location("mint_partner_api_under_test", _PATH)
pa = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = pa  # dataclass(slots=True) looks the module up
_spec.loader.exec_module(pa)


def _api(key, handler):
    api = pa.PartnerApi("https://partner.test/v1", key)
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    async def enter():
        await api.__aenter__()
        headers = api._client.headers
        await api._client.aclose()
        api._client = httpx.AsyncClient(headers=headers, transport=httpx.MockTransport(wrapped))
        return api
    return enter, seen


@pytest.mark.parametrize("raw", ["binp_abc", " binp_abc\n", '"binp_abc"', "Bearer binp_abc"])
def test_key_normalized(raw):
    assert pa.normalize_key(raw) == "binp_abc"


@pytest.mark.asyncio
async def test_sends_bearer_and_parses_data():
    enter, seen = _api(" Bearer binp_abc ", lambda r: httpx.Response(200, json={"code": 200, "data": {"clicks": 5}}))
    api = await enter()
    try:
        assert (await api.stats_overall()).clicks == 5
    finally:
        await api.__aexit__()
    assert seen[0].headers["Authorization"] == "Bearer binp_abc"


@pytest.mark.asyncio
async def test_rejected_key_raises_auth_error_without_retry():
    enter, seen = _api("binp_bad", lambda r: httpx.Response(401, text="Unauthorized"))
    api = await enter()
    try:
        with pytest.raises(pa.PartnerApiAuthError, match="401"):
            await api.stats_trader(42)
    finally:
        await api.__aexit__()
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_missing_key_fails_fast():
    enter, seen = _api("", lambda r: httpx.Response(200, json={}))
    api = await enter()
    try:
        with pytest.raises(pa.PartnerApiAuthError, match="not set"):
            await api.stats_today()
    finally:
        await api.__aexit__()
    assert seen == []


@pytest.mark.asyncio
async def test_non_json_error_is_partner_error_not_crash():
    enter, _ = _api("binp_abc", lambda r: httpx.Response(502, text="<html>bad gateway</html>"))
    api = await enter()
    try:
        with pytest.raises(pa.PartnerApiError, match="502"):
            await api.stats_today()
    finally:
        await api.__aexit__()


@pytest.mark.asyncio
async def test_trader_not_found_message_kept():
    enter, _ = _api("binp_abc", lambda r: httpx.Response(404, json={"code": 404, "message": "Trader not found"}))
    api = await enter()
    try:
        with pytest.raises(pa.PartnerApiError, match="Trader not found"):
            await api.stats_trader(7)
    finally:
        await api.__aexit__()
