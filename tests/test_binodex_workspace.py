"""Regression scenarios from the BinoDex App mobile trading flow (DEMO only)."""
import asyncio
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pandas as pd
import pytest

import config
from database import db
from services import autotrader as at, money, sample_traders, strategy_health, trading_controls
from services.market_data import MarketData, Signal, _rsi, market
from webapp import api, ratelimit

pytestmark = pytest.mark.asyncio


def signal(pair="BTC/USDT"):
    return Signal(pair, "buy", 85, 100, 40, "pullback", "bullish turn", "price above", "price above", 1,
                  "test setup", atr=1, extra={"entry_candle": 1800000000})


@pytest.fixture
async def client(database, monkeypatch):
    monkeypatch.setattr(config, "DEV_MODE", True)
    monkeypatch.setattr(config, "BOT_TOKEN", "")
    monkeypatch.setattr(market, "_should_try_live", lambda: False)
    monkeypatch.setattr(market, "_live_ok", False)
    monkeypatch.setattr(market, "missing_pairs", [])
    monkeypatch.setattr(market, "_tickers", {})
    monkeypatch.setattr(market, "_tickers_ts", 0)
    monkeypatch.setattr(market, "analyze", AsyncMock(side_effect=lambda pair: signal(pair)))
    ratelimit.limiter.reset()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app), base_url="http://test",
                                 headers={"X-Dev-Uid": "70001"}) as c:
        yield c
    ratelimit.limiter.reset()


async def test_synthetic_profiles_have_diverse_history_and_idempotent_seed(client, monkeypatch):
    monkeypatch.setattr(sample_traders, "PROFILES", sample_traders.PROFILES[:3])
    await sample_traders.seed_profiles()
    assert await sample_traders.backfill(days=1) >= 90
    assert await sample_traders.backfill(days=1) == 0
    totals = [await db.user_stats(sample_traders.profile_id(i)) for i in range(3)]
    assert len({r['pnl'] for r in totals}) == 3
    assert all(0 < r['winrate'] < 100 for r in totals)
    rows = (await client.get('/api/copytrade')).json()['leaders']
    assert all(r['demo_only'] and r['synthetic'] for r in rows if r['id'] <= -101)


async def test_follow_opens_a_copy_and_double_tap_does_not_charge_twice(client, monkeypatch):
    monkeypatch.setattr(sample_traders, "PROFILES", sample_traders.PROFILES[:1])
    await sample_traders.seed_profiles()
    await sample_traders.backfill(days=1)
    await client.get('/api/user')
    before = (await db.get_user(70001))['mints']
    a, b = await asyncio.gather(client.post('/api/copytrade/-101/follow'), client.post('/api/copytrade/-101/follow'))
    assert a.status_code == b.status_code == 200
    assert a.json()['trade']['id'] == b.json()['trade']['id']
    assert len(await db.open_trades(70001)) == 1
    assert (await db.get_user(70001))['mints'] == before - 1
    assert a.json()['trade']['source'] == 'copy'


async def test_demo_leader_is_never_copied_on_mainnet(client):
    await client.get('/api/user')
    await sample_traders.seed_profiles()
    await db.update_user(70001, mode='mainnet')
    r = await client.post('/api/copytrade/-101/follow')
    assert r.status_code == 400
    assert await db.following(70001) == []


async def test_preferences_persist_and_invalid_timezone_is_rejected(client):
    body = {'timezone': 'Europe/Kyiv', 'hide_balance': True, 'confirm_orders': False,
            'default_leverage': 2, 'chart': {'height': 460, 'type': 'bars', 'grid': False,
                                           'indicators': ['macd', 'volume', 'bb']}}
    r = await client.post('/api/user/settings', json=body)
    assert r.status_code == 200
    saved = (await client.get('/api/user')).json()
    assert saved['settings']['chart']['height'] == 460
    assert saved['settings']['hide_balance'] is True
    assert saved['timezone'] == 'Europe/Kyiv'
    assert (await client.post('/api/user/settings', json={'timezone': 'Not/AZone'})).status_code == 400


async def test_conditional_ticket_executes_once_and_cancelled_ticket_never_fills(client):
    await client.get('/api/user')
    quote = await market.price('BTC/USDT')
    body = {'pair': 'BTC/USDT', 'side': 'buy', 'amount': '10', 'order_type': 'below',
            'trigger_price': str(quote * 2), 'expiration': '1m'}
    r = await client.post('/api/trade', json=body)
    assert r.status_code == 200, r.text
    ticket = r.json()['order']
    await trading_controls.process_tickets()
    await trading_controls.process_tickets()
    assert len(await db.open_trades(70001)) == 1
    saved = await db.fetchone('SELECT * FROM order_tickets WHERE id = ?', (ticket['id'],))
    assert saved['status'] == 'filled' and saved['trade_id']
    r = await client.post('/api/trade', json={**body, 'side': 'sell'})
    oid = r.json()['order']['id']
    assert (await client.delete(f'/api/orders/{oid}')).status_code == 200
    await trading_controls.process_tickets()
    assert len(await db.open_trades(70001)) == 1


async def test_ticket_ownership_and_conflicting_transition(client):
    await client.get('/api/user')
    r = await client.post('/api/trade', json={'pair': 'BTC/USDT', 'side': 'buy', 'amount': '10',
                         'order_type': 'above', 'trigger_price': '999999'})
    oid = r.json()['order']['id']
    assert (await client.delete(f'/api/orders/{oid}', headers={'X-Dev-Uid': '70002'})).status_code == 404
    assert await db.transition_ticket(oid, 70001, 'waiting', 'executing')
    assert (await client.delete(f'/api/orders/{oid}')).status_code == 409
    assert not await db.transition_ticket(oid, 70001, 'waiting', 'cancelled')


async def test_tp_sl_edit_preserves_ownership_and_cannot_widen_risk(client):
    trade = (await client.post('/api/trade', json={'pair': 'BTC/USDT', 'side': 'buy', 'amount': 10})).json()['trade']
    price = await market.price('BTC/USDT')
    body = {'tp': trade['tp'], 'sl': str(price * .999)}
    r = await client.post(f"/api/trade/{trade['id']}/protection", json=body)
    assert r.status_code == 200, r.text
    assert r.json()['trade']['sl'] > trade['sl']
    assert (await client.post(f"/api/trade/{trade['id']}/protection", json=body,
                             headers={'X-Dev-Uid': '70002'})).status_code == 400
    body['sl'] = str(price * .5)
    assert (await client.post(f"/api/trade/{trade['id']}/protection", json=body)).status_code == 400


async def test_history_is_filtered_per_account_and_source(client):
    await client.get('/api/user')
    for mode, source in [('demo', 'manual'), ('mainnet', 'auto'), ('demo', 'training')]:
        await db.create_trade(user_id=70001, mode=mode, pair='BTC/USDT', side='buy', stake=10, qty=1,
                              entry=100, exit_price=101, pnl=1, pnl_pct=10, status='closed',
                              source=source, closed_at=time.time())
    d = (await client.get('/api/trades/history?source=manual')).json()
    assert d['stats']['trades'] == 1 and d['trades'][0]['mode'] == 'demo'
    d = (await client.get('/api/trades/history?mode=mainnet')).json()
    assert d['stats']['trades'] == 1 and d['trades'][0]['source'] == 'auto'
    assert (await client.get('/api/trades/history?source=bad')).status_code == 400


async def test_legacy_63_percent_drawdown_is_blocked_even_without_saved_peak(client):
    await client.get('/api/user')
    await db.update_user(70001, demo_balance=3700)
    state = await at.risk_state(await db.get_user(70001), 'demo')
    assert state['drawdown'] == 63 and state['killed']
    r = await client.post('/api/trade', json={'pair': 'BTC/USDT', 'side': 'buy', 'amount': 10})
    assert r.status_code == 400 and 'Kill switch' in r.text


async def test_bad_performance_pauses_auto_but_excludes_training(client):
    await client.get('/api/user')
    for i in range(20):
        await db.create_trade(user_id=70001, mode='demo', pair='BTC/USDT', side='buy', stake=10, qty=1,
            entry=100, exit_price=99, pnl=-1, status='closed', source='auto', closed_at=time.time() - i,
            opened_at=time.time() - i - 60)
    h = await strategy_health.report(70001, 'demo')
    assert h['blocked'] and h['winrate'] == 0 and h['short_hold_count'] == 20
    with pytest.raises(at.TradeError, match='паузе'):
        await at.open_trade(70001, pair='BTC/USDT', side='buy', level_id=1, expiration='1m', source='auto', signal=signal())
    await db.create_trade(user_id=70001, mode='demo', pair='BTC/USDT', side='buy', stake=10, qty=1,
        entry=100, exit_price=200, pnl=100, status='closed', source='training', closed_at=time.time())
    assert (await strategy_health.report(70001, 'demo'))['winrate'] == 0


async def test_signal_cannot_be_reentered_after_close_and_auto_horizon_is_not_one_minute(client):
    await client.get('/api/user')
    await db.update_user(70001, demo_progress=5)
    trade = await at.open_trade(70001, pair='BTC/USDT', side='buy', level_id=1, expiration='1m', source='auto', signal=signal())
    assert trade['expires_at'] - trade['opened_at'] >= 14399
    await at.finalize_trade(trade, trade['entry'], 'manual')
    with pytest.raises(at.TradeError, match='сигнал уже исполнен'):
        await at.open_trade(70001, pair='BTC/USDT', side='buy', level_id=1, expiration='1m', source='auto', signal=signal())


async def test_fast_training_completes_all_five_levels_and_keeps_exact_ledger(client, monkeypatch):
    await client.get('/api/user')
    monkeypatch.setattr(at, '_scan_with_progress', AsyncMock(return_value=signal()))
    async def settle(trade_id, timeout):
        trade = await db.get_trade(trade_id)
        assert trade['expires_at'] - trade['opened_at'] <= at.DEMO_CYCLE_SECONDS + 1
        return await at.finalize_trade(trade, trade['entry'], 'expiry')
    monkeypatch.setattr(at, 'wait_trade', settle)
    summaries = []
    ui = SimpleNamespace(**{name: AsyncMock() for name in ['scanning', 'signal_found', 'no_setup', 'session_started',
                                                          'cycle_done', 'finished', 'failed', 'progress']})
    for level in config.LEVELS:
        await db.update_user(70001, level=level.id)
        await at.start_session(70001, ui)
        task = at._sessions[70001].task
        await task
        summary = ui.finished.call_args.args[0]
        assert summary['level_passed'] and summary['status'] == 'finished'
        summaries.append(summary)
    assert (await db.get_user(70001))['demo_progress'] == 5
    assert ui.progress.await_count > 30
    assert not ui.failed.called
    rows = await db.trade_history(70001, limit=200)
    assert len(rows) == sum(lv.cycles for lv in config.LEVELS)
    assert all(r['source'] == 'training' for r in rows)
    balance = money.D((await db.get_user(70001))['demo_balance'])
    assert abs(balance - (money.D(config.DEMO_START_BALANCE) + money.total(r['pnl'] for r in rows))) < Decimal('.000001')
    assert (await strategy_health.report(70001, 'demo'))['trades'] == 0


async def test_rsi_does_not_call_a_monotonic_rally_neutral():
    assert _rsi(pd.Series(range(100))).iloc[-1] == 100
    assert _rsi(pd.Series([10] * 100)).iloc[-1] == 50
    assert _rsi(pd.Series(range(100, 0, -1))).iloc[-1] == 0


async def test_catalog_only_exposes_trading_linear_usdt_contracts():
    m = MarketData()
    valid = {'active': True, 'linear': True, 'swap': True, 'settle': 'USDT', 'info': {'status': 'Trading'}}
    assert m.active_contract(valid)
    assert not m.active_contract({**valid, 'info': {'status': 'Settling'}})
    assert not m.active_contract({**valid, 'settle': 'USDC'})
    assert not m.active_contract({**valid, 'swap': False})
    assert 'GRAM/USDT' in m.candidates and 'TON/USDT' not in m.candidates


async def test_unrealised_demo_loss_is_included_in_drawdown(client, monkeypatch):
    await client.get('/api/user')
    await db.create_trade(user_id=70001, mode='demo', pair='BTC/USDT', side='buy', stake=5000,
                          qty=100, leverage=2, entry=100, sl=60, tp=180, status='open')
    monkeypatch.setattr(market, 'tickers', AsyncMock(return_value={'BTC/USDT': {'last': 70, 'source': 'offline'}}))
    state = await at.risk_state(await db.get_user(70001), 'demo')
    assert state['balance'] == 10000 and state['equity'] < 7000
    assert state['drawdown'] > 30 and state['killed']


async def test_telegram_signal_has_no_code_copy_control_and_progress_has_steps(client):
    from bot import handlers, keyboards
    await client.get('/api/user')
    user = await db.get_user(70001)
    sent = []
    async def send(*args, **kwargs):
        sent.append((args[1], kwargs))
        return SimpleNamespace(edit_text=AsyncMock(), edit_reply_markup=AsyncMock())
    ui = handlers.TelegramSessionUI(SimpleNamespace(send_message=send), 70001, user)
    await ui.progress({'step': 3, 'cycle': 1, 'total': 3, 'detail': 'Позиция открыта'})
    await ui.signal_found(signal(), 1)
    assert 'Сигнал и риск' in sent[0][0] and 'Контроль TP/SL' in sent[0][0]
    assert '<pre>' not in sent[1][0] and 'Учебный пример' in sent[1][0]
    assert not any(b.copy_text for row in keyboards.signal_kb('example').inline_keyboard for b in row)


async def test_a_restart_never_resends_an_uncertain_trigger_ticket(client, monkeypatch):
    await client.get('/api/user')
    result = await client.post('/api/trade', json={'pair': 'BTC/USDT', 'side': 'buy', 'amount': 10,
                              'order_type': 'above', 'trigger_price': 1})
    oid = result.json()['order']['id']
    await db.transition_ticket(oid, 70001, 'waiting', 'executing')
    open_mock = AsyncMock()
    monkeypatch.setattr(at, 'open_trade', open_mock)
    await trading_controls.process_tickets()
    row = await db.fetchone('SELECT * FROM order_tickets WHERE id = ?', (oid,))
    assert row['status'] == 'review' and not open_mock.called


async def test_an_offline_feed_cannot_execute_a_mainnet_trigger(client, monkeypatch):
    await client.get('/api/user')
    user = await db.get_user(70001)
    ticket = await trading_controls.queue_entry({**user, 'mode': 'mainnet'},
        {'pair': 'BTC/USDT', 'side': 'buy', 'order_type': 'above', 'trigger_price': '1',
         'amount': '10', 'level': 1, 'expiration': '1m'})
    open_mock = AsyncMock()
    monkeypatch.setattr(at, 'open_trade', open_mock)
    await trading_controls.process_tickets()
    saved = await db.fetchone('SELECT status FROM order_tickets WHERE id = ?', (ticket['id'],))
    assert saved['status'] == 'waiting' and not open_mock.called


async def test_system_demo_strategies_can_run_their_configured_levels(client):
    for uid, _name, level in db.SYSTEM_STRATEGIES:
        user = await db.get_user(uid)
        assert await at.unlocked_levels(user, config.MODE_DEMO) >= level


async def test_failed_scan_does_not_consume_orbis(client, monkeypatch):
    await client.get('/api/user')
    before = (await db.get_user(70001))['mints']
    monkeypatch.setattr(at, '_scan_with_progress', AsyncMock(side_effect=at.TradeError('No feed')))
    ui = SimpleNamespace(**{name: AsyncMock() for name in ['progress', 'failed', 'finished']})
    await at.start_session(70001, ui)
    await at._sessions[70001].task
    assert (await db.get_user(70001))['mints'] == before
    assert not await db.open_trades(70001)
