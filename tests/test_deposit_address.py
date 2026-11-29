import asyncio

import pytest

from services import market_data as md

CHAINS = [
    {"chainType": "TRC20", "addressDeposit": "TXa", "tagDeposit": "", "chain": "TRX"},
    {"chainType": "BEP20(BSC)", "addressDeposit": "0xb", "tagDeposit": "", "chain": "BSC"},
    {"chainType": "TON", "addressDeposit": "UQc", "tagDeposit": "123", "chain": "TON"},
    {"chainType": "Arbitrum One", "addressDeposit": "0xd", "tagDeposit": "", "chain": "ARBI"},
]


class FakeEx:
    def __init__(self, chains, generate=False):
        self.chains = chains
        self.generate = generate

        self.calls = []

    async def privateGetV5AssetDepositQueryAddress(self, params):
        self.calls.append(params)
        chains = self.chains
        if "chainType" in params:  # explicit request generates the address on demand
            chains = [c for c in CHAINS if c["chain"] == params["chainType"]] if self.generate else []
        return {"retCode": 0, "result": {"coin": "USDT", "chains": chains}}


def _run(monkeypatch, chains, network, generate=False):
    async def fake_with_client(mode, keys, fn):
        return await fn(FakeEx(chains, generate))
    monkeypatch.setattr(md, "_with_client", fake_with_client)
    return asyncio.run(md.fetch_deposit_address("mainnet", ("k", "s"), network))


@pytest.mark.parametrize("net,addr,tag", [("TRC20", "TXa", None), ("BEP20", "0xb", None),
                                          ("TON", "UQc", "123"), ("ARBITRUM", "0xd", None)])
def test_every_network_resolves(monkeypatch, net, addr, tag):
    out = _run(monkeypatch, CHAINS, net)
    assert out["address"] == addr and out["tag"] == tag and out["network"] == net


def test_missing_chain_is_a_clear_user_error(monkeypatch):
    with pytest.raises(md.ExchangeError, match="не выдал адрес"):
        _run(monkeypatch, CHAINS[:1], "TON")


def test_chain_not_listed_yet_is_requested_explicitly(monkeypatch):
    out = _run(monkeypatch, CHAINS[:1], "ARBITRUM", generate=True)
    assert out["address"] == "0xd"
