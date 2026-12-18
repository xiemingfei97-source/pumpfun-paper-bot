"""Deterministic paper-trading bot for Pump.fun 6H Paper Sprint.

Strategy: buy newly created coins only after early trade activity confirms
interest (several trades and real quote reserves building), small fixed stake,
then exit on take-profit, stop-loss, curve completion risk, or time stop.
Paper money only; no network, no randomness, no external files.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

SOL = makefun_bot.LAMPORTS_PER_SOL
STAKE = SOL // 12            # ~0.083 SOL per coin
MIN_CAP = SOL // 100         # size cap must allow at least 0.01 SOL
MIN_REAL_QUOTE = SOL // 2    # curve must have >=0.5 SOL real reserves
MIN_TRADES = 4               # early activity filter
TAKE_PROFIT = 1.6            # +60%
STOP_LOSS = 0.62             # -38%
MAX_HOLD_SLOTS = 6000        # time stop (~40 min at 0.4s/slot)
SLIPPAGE_BPS = 3000

seen = {}        # mint -> first slot seen
decided = set()  # mints already bought or skipped for good
entry = {}       # mint -> (entry_price, entry_slot)


def price(curve):
    if curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def on_batch(state, batch):
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    orders = []
    limit = caps["max_orders_per_batch"]

    # Exits first.
    for mint in sorted(state.positions):
        if len(orders) >= limit:
            break
        pos = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or pos.token_amount <= 0:
            continue
        p = price(curve)
        ep, eslot = entry.get(mint, (None, state.slot))
        if ep is None and p:
            entry[mint] = (p, state.slot)
            continue
        ratio = (p / ep) if (p and ep) else 1.0
        aged = state.slot - eslot
        if curve.complete or ratio >= TAKE_PROFIT or ratio <= STOP_LOSS or aged >= MAX_HOLD_SLOTS:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            entry.pop(mint, None)

    # Entries.
    for e in batch["events"]:
        mint = e["mint"]
        if e["event"] == "CreateEvent" and mint not in seen:
            seen[mint] = state.slot
        if mint in decided or mint in state.positions:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.trades < MIN_TRADES or curve.real_quote_reserves < MIN_REAL_QUOTE:
            # Give it a window to build activity, then skip for good.
            if mint in seen and state.slot - seen[mint] > 3000:
                decided.add(mint)
            continue
        cap = state.max_buy_lamports(mint)
        if cap < MIN_CAP:
            continue
        decided.add(mint)
        amount = min(cap, STAKE)
        if len(orders) >= limit or slots <= 0 or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": SLIPPAGE_BPS})
        p = price(curve)
        if p:
            entry[mint] = (p, state.slot)
        free -= amount + tx
        slots -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
