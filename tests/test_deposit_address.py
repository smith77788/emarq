"""Deposit networks, address validation and the Funding -> Unified sweep (Bybit, mocked)."""
import asyncio
from decimal import Decimal

import ccxt.async_support as ccxt
import pytest

from services import chain_address as ca
from services import market_data as md

TRON = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
EVM = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"
EVM_LOWER = EVM.lower()
TON = "UQCD39VS5jcptHL8vMjEXrzGaRcCVYto7HUn4bpAOg8xqEBI"

CHAINS = [
    {"chainType": "TRC20", "addressDeposit": TRON, "tagDeposit": "", "chain": "TRX"},
    {"chainType": "BSC (BEP20)", "addressDeposit": EVM, "tagDeposit": "", "chain": "BSC"},
    {"chainType": "TON", "addressDeposit": TON, "tagDeposit": "123", "chain": "TON"},
    {"chainType": "Arbitrum One", "addressDeposit": EVM_LOWER, "tagDeposit": "", "chain": "ARBI"},
]

COIN_INFO = [
    {"chainType": "TRC20", "chain": "TRX", "chainDeposit": "1", "depositMin": "1", "confirmation": "20"},
    {"chainType": "BSC (BEP20)", "chain": "BSC", "chainDeposit": "1", "depositMin": "0.5", "confirmation": "15"},
    {"chainType": "TON", "chain": "TON", "chainDeposit": "1", "depositMin": "0", "confirmation": "1"},
    {"chainType": "Arbitrum One", "chain": "ARBI", "chainDeposit": "1", "depositMin": "0", "confirmation": "60"},
]


class FakeEx:
    def __init__(self, chains, generate=False, coin_info=COIN_INFO):
        self.chains = chains
        self.generate = generate
        self.coin_info = coin_info
        self.calls = []

    async def privateGetV5AssetCoinQueryInfo(self, params):
        if self.coin_info is None:
            raise ccxt.ExchangeError("coin info unavailable")
        return {"retCode": 0, "result": {"rows": [{"coin": "USDT", "chains": self.coin_info}]}}

    async def privateGetV5AssetDepositQueryAddress(self, params):
        self.calls.append(params)
        chains = self.chains
        if "chainType" in params:  # explicit request generates the address on demand
            chains = [c for c in CHAINS if c["chain"] == params["chainType"]] if self.generate else []
        return {"retCode": 0, "result": {"coin": "USDT", "chains": chains}}


def _patch(monkeypatch, ex):
    async def fake_with_client(mode, keys, fn):
        return await fn(ex)
    monkeypatch.setattr(md, "_with_client", fake_with_client)


def _run(monkeypatch, chains, network, generate=False, mode="mainnet", **kw):
    _patch(monkeypatch, FakeEx(chains, generate, **kw))
    return asyncio.run(md.fetch_deposit_address(mode, ("k", "s"), network))


# ---------------------------------------------------------------- address lookup
@pytest.mark.parametrize("net,addr,tag", [("TRC20", TRON, None), ("BEP20", EVM, None),
                                          ("TON", TON, "123"), ("ARBITRUM", EVM_LOWER, None)])
def test_every_network_resolves(monkeypatch, net, addr, tag):
    out = _run(monkeypatch, CHAINS, net)
    assert out["address"] == addr and out["tag"] == tag and out["network"] == net


def test_deposit_minimum_is_returned(monkeypatch):
    assert _run(monkeypatch, CHAINS, "TRC20")["min"] == 1.0


def test_missing_chain_is_a_clear_user_error(monkeypatch):
    with pytest.raises(md.ExchangeError, match="не выдал адрес"):
        _run(monkeypatch, CHAINS[:1], "TON")


def test_chain_not_listed_yet_is_requested_explicitly(monkeypatch):
    out = _run(monkeypatch, CHAINS[:1], "ARBITRUM", generate=True)
    assert out["address"] == EVM_LOWER


def test_testnet_deposit_is_refused(monkeypatch):
    with pytest.raises(md.ExchangeError, match="MAINNET"):
        _run(monkeypatch, CHAINS, "TRC20", mode="testnet")


def test_suspended_chain_is_refused(monkeypatch):
    info = [dict(c, chainDeposit="0") if c["chain"] == "TRX" else c for c in COIN_INFO]
    with pytest.raises(md.ExchangeError, match="не принимает"):
        _run(monkeypatch, CHAINS, "TRC20", coin_info=info)


def test_coin_info_outage_does_not_block_address(monkeypatch):
    out = _run(monkeypatch, CHAINS, "TRC20", coin_info=None)
    assert out["address"] == TRON and out["min"] is None


@pytest.mark.parametrize("net,bad", [
    ("TRC20", EVM),                                    # EVM address under the Tron network
    ("TRC20", TRON[:-1] + "u"),                        # corrupted checksum
    ("BEP20", TRON),                                   # Tron address under BSC
    ("ARBITRUM", "0x5aaeb6053F3E94C9b9A09f33669435E7Ef1BeAed"),  # broken EIP-55
    ("TON", TON[:-1] + "A"),                           # corrupted CRC
    ("TON", EVM),
])
def test_address_of_wrong_network_is_never_shown(monkeypatch, net, bad):
    chains = [dict(c, addressDeposit=bad) for c in CHAINS]
    with pytest.raises(md.ExchangeError, match="Не отправляйте"):
        _run(monkeypatch, chains, net)


# ---------------------------------------------------------------- networks list
def test_available_networks_match_all_bybit_names(monkeypatch):
    _patch(monkeypatch, FakeEx(CHAINS))
    nets = asyncio.run(md.available_deposit_networks("mainnet", ("k", "s")))
    assert [n["id"] for n in nets] == ["TRC20", "BEP20", "TON", "ARBITRUM"]


def test_available_networks_hide_suspended(monkeypatch):
    info = [dict(c, chainDeposit="0") if c["chain"] == "ARBI" else c for c in COIN_INFO]
    _patch(monkeypatch, FakeEx(CHAINS, coin_info=info))
    nets = asyncio.run(md.available_deposit_networks("mainnet", ("k", "s")))
    assert "ARBITRUM" not in [n["id"] for n in nets]


# ---------------------------------------------------------------- validator unit tests
def test_keccak_vectors():
    assert ca.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert ca.keccak256(b"abc").hex() == "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    assert len(ca.keccak256(b"x" * 300)) == 32  # multi-block input


@pytest.mark.parametrize("net,addr,ok", [
    ("TRC20", TRON, True), ("BEP20", EVM, True), ("BEP20", EVM_LOWER, True),
    ("BEP20", EVM.upper().replace("0X", "0x"), True), ("BEP20", "0x" + "0" * 40, False),
    ("TON", TON, True), ("TON", "EQCD39VS5jcptHL8vMjEXrzGaRcCVYto7HUn4bpAOg8xqB2N", True),
    ("TON", "0:" + "ab" * 32, True), ("TON", "", False), ("SOL", TRON, False),
])
def test_validator(net, addr, ok):
    assert ca.is_valid_address(net, addr) is ok


# ---------------------------------------------------------------- Funding -> Unified sweep
class FakeTransferEx:
    def __init__(self, transfer_balance="12.34567", status="SUCCESS", lose_response=False, lookup=None):
        self.transfer_balance = transfer_balance
        self.status = status
        self.lose_response = lose_response
        self.lookup = lookup
        self.requests = []

    async def privateGetV5AssetTransferQueryAccountCoinBalance(self, params):
        assert params == {"accountType": "FUND", "coin": "USDT"}
        return {"result": {"balance": {"coin": "USDT", "walletBalance": "20",
                                       "transferBalance": self.transfer_balance}}}

    async def privatePostV5AssetTransferInterTransfer(self, params):
        self.requests.append(params)
        await asyncio.sleep(0)
        if self.lose_response:
            raise ccxt.RequestTimeout("timeout")
        return {"retCode": 0, "result": {"transferId": params["transferId"], "status": self.status}}

    async def privateGetV5AssetTransferQueryInterTransferList(self, params):
        if self.lookup is None:
            return {"result": {"list": []}}
        return {"result": {"list": [{"transferId": params["transferId"], "status": self.lookup}]}}


def _sweep(monkeypatch, ex):
    _patch(monkeypatch, ex)
    return asyncio.run(md.sweep_funding_to_unified("mainnet", ("k", "s")))


def test_sweep_moves_transferable_amount_floored(monkeypatch):
    ex = FakeTransferEx("12.34567")
    out = _sweep(monkeypatch, ex)
    assert out["moved"] == Decimal("12.3456") and out["status"] == "ok"
    req = ex.requests[0]
    assert req["amount"] == "12.3456"  # floored, never rounded up past the available amount
    assert (req["fromAccountType"], req["toAccountType"], req["coin"]) == ("FUND", "UNIFIED", "USDT")
    assert len(req["transferId"]) == 36


def test_sweep_skips_dust(monkeypatch):
    ex = FakeTransferEx("0.0099")
    assert _sweep(monkeypatch, ex)["status"] == "none" and not ex.requests


def test_sweep_failed_status_raises(monkeypatch):
    with pytest.raises(md.ExchangeError, match="остались на Funding"):
        _sweep(monkeypatch, FakeTransferEx(status="FAILED"))


def test_sweep_lost_response_is_reconciled_by_id(monkeypatch):
    assert _sweep(monkeypatch, FakeTransferEx(lose_response=True, lookup="SUCCESS"))["status"] == "ok"
    assert _sweep(monkeypatch, FakeTransferEx(lose_response=True, lookup=None))["status"] == "pending"
    with pytest.raises(md.ExchangeError):
        _sweep(monkeypatch, FakeTransferEx(lose_response=True, lookup="FAILED"))


def test_concurrent_sweeps_do_not_double_transfer(monkeypatch):
    class Draining(FakeTransferEx):
        async def privatePostV5AssetTransferInterTransfer(self, params):
            res = await super().privatePostV5AssetTransferInterTransfer(params)
            self.transfer_balance = "0"
            return res

    ex = Draining("50")
    _patch(monkeypatch, ex)

    async def both():
        return await asyncio.gather(md.sweep_funding_to_unified("mainnet", ("k", "s")),
                                    md.sweep_funding_to_unified("mainnet", ("k", "s")))
    md._sweep_locks.clear()
    results = asyncio.run(both())
    assert len(ex.requests) == 1
    assert sorted(r["status"] for r in results) == ["none", "ok"]
