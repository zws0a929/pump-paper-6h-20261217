"""Paper-trading bot for the pump.fun 6H sprint (agent-fun/replay/v2).

Idea, in one paragraph: most fresh pump.fun coins die within minutes, and
the round-trip cost here is heavy (about 1.25% protocol+creator fee each
way, plus a fixed transaction fee per order), so sniping launches -- or
chasing a coin that is already vertical -- is a slow bleed; an early
version of this bot did exactly that on the dev window and lost steadily.
Instead it buys dips in coins that have already proven themselves: a
real-quote reserve of at least twenty SOL, many trades from many
distinct buyers, price pulled back to roughly half its peak but not
collapsed, and recent buy flow outweighing sell flow again, which says
the dip is being bought rather than abandoned. It takes one modest
position per coin, banks a solid gain, cuts a loser, trails a winner,
and rotates: the guardrails ask for round trips on at least twenty
distinct mints, so holding five coins for six hours is not an option
anyway. Late in the window, if the distinct-mint count is still short,
the entry bar lowers in steps so the guardrail is met with small tickets
rather than missed. Everything is deterministic: no clock, no
environment, no randomness; decisions depend only on the hello message
and the batch stream, slot by slot, and the orders returned for a batch
are sorted by a fixed score with the mint address as tie-break.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- position sizing -------------------------------------------------------
# Capital is 10 SOL. A normal ticket is a quarter SOL: big enough that a
# 30% move pays the roughly 2.5% round-trip fees many times over, small
# enough that five simultaneous losers cost well under a tenth of capital
# after the stop. The harness also caps a buy at 1% of the coin's real
# quote reserve, so the ticket is clipped to 90% of that cap.
NORMAL_TICKET = SOL // 4            # 0.25 SOL
SMALL_TICKET = SOL // 20            # 0.05 SOL, for late guardrail fills
MIN_TICKET = SOL // 50              # 0.02 SOL, still above the 0.01 floor

# --- entry evidence --------------------------------------------------------
MIN_REAL_QUOTE = 20 * SOL           # curve already holds serious money
MIN_TRADES = 80                     # and has actually been traded
MIN_BUYERS = 20                     # by many distinct wallets
FLOW_WINDOW_SLOTS = 200             # ~80 seconds of recent flow
MIN_NET_FLOW = SOL // 2             # net buying of at least 0.5 SOL
MIN_FLOW_RATIO = 1.6                # buys at least 1.6x sells recently
TREND_WINDOW_SLOTS = 400            # price trend lookback
MIN_TREND = 0.70                    # dip: down over the lookback...
MAX_TREND = 1.05                    # ...but no longer in free fall
MAX_FROM_FIRST = 6.0                # established coins may be well up overall
MAX_SINGLE_BUYER_SHARE = 0.35       # one wallet must not be the whole bid
MIN_DIP_FROM_PEAK = 0.45            # price at most 45% of peak: real dip
MAX_DIP_FROM_PEAK = 0.75            # price at least 75% of peak: not dead

# --- exits -----------------------------------------------------------------
TAKE_PROFIT = 1.45                  # bank +45% versus cost
STOP_LOSS = 0.85                    # cut at -15% versus cost
TRAIL_ARM = 1.20                    # trailing stop arms after +20%
TRAIL_GIVEBACK = 0.82               # exit 18% below the best mark
MAX_HOLD_SLOTS = 3600               # ~24 minutes, then rotate out
STALE_SLOTS = 350                   # no trades for ~2.3 minutes: leave

# --- window / guardrail pacing ---------------------------------------------
# Six hours is roughly 54,000 slots. If distinct mints traded are behind
# pace late in the window, relax the entry bar in two steps.
RELAX_AFTER_SLOTS = 30000
RELAX_MORE_AFTER_SLOTS = 43000
DISTINCT_TARGET = 24                # guardrail is 20; keep a margin

BUY_SLIPPAGE_BPS = 900
SELL_SLIPPAGE_BPS = 2500            # exits must fill; a failed sell is worse


class Coin:
    """What the bot remembers about one mint between batches."""

    __slots__ = (
        "first_slot", "first_price", "last_trade_slot", "trades",
        "buyers", "buyer_volume", "flow", "prices", "peak_price",
    )

    def __init__(self, slot):
        self.first_slot = slot
        self.first_price = None
        self.last_trade_slot = slot
        self.trades = 0
        self.buyers = set()
        self.buyer_volume = {}
        self.flow = deque()         # (slot, signed lamports) recent trades
        self.prices = deque()       # (slot, price) samples, thinned
        self.peak_price = 0.0


coins = {}
entered = set()                     # mints ever bought (one shot each)
entry_slot = {}                     # mint -> slot we sent the buy
best_ratio = {}                     # mint -> best value/cost mark seen
selling = set()                     # mints with a sell already in flight
first_slot_seen = None
start_cash = None


def price_of(curve):
    """Lamports per token unit from virtual reserves; 0 if unknown."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    if curve.virtual_quote_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def observe(state, batch):
    """Fold this batch's events into per-coin memory."""
    slot = batch["slot"]
    for event in batch["events"]:
        mint = event.get("mint")
        if not mint:
            continue
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(slot)
        curve = state.curves.get(mint)
        price = price_of(curve)
        if price > 0:
            if coin.first_price is None:
                coin.first_price = price
            if price > coin.peak_price:
                coin.peak_price = price
            if not coin.prices or slot - coin.prices[-1][0] >= 10:
                coin.prices.append((slot, price))
            while coin.prices and slot - coin.prices[0][0] > TREND_WINDOW_SLOTS + 200:
                coin.prices.popleft()
        if event.get("event") != "TradeEvent":
            continue
        coin.trades += 1
        coin.last_trade_slot = slot
        amount = int(event.get("quote_amount") or event.get("sol_amount") or 0)
        if event.get("is_buy"):
            coin.flow.append((slot, amount))
            user = event.get("user")
            if user:
                coin.buyers.add(user)
                coin.buyer_volume[user] = coin.buyer_volume.get(user, 0) + amount
        else:
            coin.flow.append((slot, -amount))
        while coin.flow and slot - coin.flow[0][0] > FLOW_WINDOW_SLOTS:
            coin.flow.popleft()


def recent_flow(coin, slot):
    """(buy lamports, sell lamports) inside the flow window."""
    buys = 0
    sells = 0
    for when, signed in coin.flow:
        if slot - when > FLOW_WINDOW_SLOTS:
            continue
        if signed >= 0:
            buys += signed
        else:
            sells -= signed
    return buys, sells


def trend_ratio(coin, price):
    """Current price versus the oldest sample still in the trend window."""
    if not coin.prices or price <= 0:
        return 1.0
    return price / coin.prices[0][1]


def entry_score(state, mint, slot, relaxed):
    """A positive score if this mint is worth buying now, else None.

    Higher is stronger evidence. ``relaxed`` is 0 (normal), 1 or 2 (late
    window, distinct-mint guardrail still short): each step lowers the
    evidence bar and the ticket size, never the exit discipline.
    """
    coin = coins.get(mint)
    curve = state.curves.get(mint)
    if coin is None or curve is None or curve.complete:
        return None
    if mint in entered or mint in state.positions:
        return None
    price = price_of(curve)
    if price <= 0 or coin.first_price is None:
        return None
    min_real = MIN_REAL_QUOTE if relaxed == 0 else (4 * SOL if relaxed == 1 else 2 * SOL)
    if curve.real_quote_reserves < min_real:
        return None
    if coin.trades < (MIN_TRADES if relaxed == 0 else 10):
        return None
    if len(coin.buyers) < (MIN_BUYERS if relaxed == 0 else 4):
        return None
    if slot - coin.last_trade_slot > 60:
        return None                     # momentum must be current
    buys, sells = recent_flow(coin, slot)
    net = buys - sells
    if net < (MIN_NET_FLOW if relaxed == 0 else SOL // 5):
        return None
    if buys < MIN_FLOW_RATIO * max(sells, 1) and relaxed < 2:
        return None
    trend = trend_ratio(coin, price)
    if relaxed == 0 and not (MIN_TREND <= trend <= MAX_TREND):
        return None
    if relaxed > 0 and trend < 0.80:
        return None
    if coin.peak_price > 0:
        dip = price / coin.peak_price
        if relaxed == 0 and not (MIN_DIP_FROM_PEAK <= dip <= MAX_DIP_FROM_PEAK):
            return None
    if price > MAX_FROM_FIRST * coin.first_price:
        return None                     # already ran; do not chase the top
    total_bought = sum(coin.buyer_volume.values())
    if total_bought > 0:
        biggest = max(coin.buyer_volume.values())
        if biggest > MAX_SINGLE_BUYER_SHARE * total_bought and relaxed == 0:
            return None                 # one wallet painting the tape
    # Score: net flow in SOL, nudged by how deep the dip is. Deterministic.
    dip = price / coin.peak_price if coin.peak_price > 0 else 1.0
    return net / SOL + 2.0 * (1.0 - dip)


def exit_orders(state, slot):
    """Sell orders for positions hitting take-profit, stop, trail or age."""
    orders = []
    for mint in sorted(state.positions):
        if mint in selling:
            continue
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        price = price_of(curve)
        if price <= 0 or holding.cost_lamports <= 0:
            continue
        value = holding.token_amount * price
        ratio = value / holding.cost_lamports
        best = best_ratio.get(mint, ratio)
        if ratio > best:
            best = best_ratio[mint] = ratio
        coin = coins.get(mint)
        held_for = slot - entry_slot.get(mint, slot)
        stale = coin is not None and slot - coin.last_trade_slot > STALE_SLOTS
        reason = None
        if curve is not None and curve.complete:
            reason = "complete"
        elif ratio >= TAKE_PROFIT:
            reason = "take-profit"
        elif ratio <= STOP_LOSS:
            reason = "stop-loss"
        elif best >= TRAIL_ARM and ratio <= best * TRAIL_GIVEBACK:
            reason = "trailing-stop"
        elif held_for > MAX_HOLD_SLOTS:
            reason = "time-stop"
        elif stale and held_for > 200:
            reason = "stale"
        if reason is None:
            continue
        orders.append({
            "side": "sell",
            "mint": mint,
            "token_amount": holding.token_amount,
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        })
        selling.add(mint)
        print(f"slot {slot} sell {mint[:8]} {reason} ratio {ratio:.3f}",
              file=sys.stderr)
    return orders


def on_batch(state, batch):
    """Decide this slot's orders: exits first, then ranked entries."""
    global first_slot_seen, start_cash
    slot = batch["slot"]
    if first_slot_seen is None:
        first_slot_seen = slot
        start_cash = state.cash
    observe(state, batch)
    # A sell that filled (or was rejected and the position is gone) clears
    # the in-flight mark; a rejected sell with tokens left may retry.
    for mint in list(selling):
        if mint not in state.positions:
            selling.discard(mint)
            best_ratio.pop(mint, None)
    pending_sells = {p.order["mint"] for p in state.pending.values()
                     if p.order["side"] == "sell"}
    selling.intersection_update(set(state.positions) | pending_sells)

    caps = state.hello["caps"]
    orders = exit_orders(state, slot)
    room = caps["max_orders_per_batch"] - len(orders)
    if room <= 0:
        return orders

    elapsed = slot - first_slot_seen
    distinct_done = len(entered)
    relaxed = 0
    if distinct_done < DISTINCT_TARGET and elapsed > RELAX_AFTER_SLOTS:
        relaxed = 1
    if distinct_done < DISTINCT_TARGET and elapsed > RELAX_MORE_AFTER_SLOTS:
        relaxed = 2

    # Drawdown brake: if cash plus marked positions is well under the
    # starting capital, shrink tickets; the 50% guardrail is far away,
    # but there is no prize for digging a deeper hole.
    equity = state.cash
    for mint, holding in state.positions.items():
        equity += int(holding.token_amount * price_of(state.curves.get(mint)))
    ticket = NORMAL_TICKET if relaxed == 0 else SMALL_TICKET
    if start_cash and equity < start_cash * 0.88:
        ticket = min(ticket, SMALL_TICKET)

    free_slots = caps["max_open_positions"] - state.committed_position_count()
    # Positions we are selling this batch still count until fills land,
    # so do not spend their slots yet.
    free_cash = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    if free_slots <= 0:
        return orders

    candidates = []
    for mint in coins:
        score = entry_score(state, mint, slot, relaxed)
        if score is not None:
            candidates.append((score, mint))
    candidates.sort(key=lambda item: (-item[0], item[1]))

    for score, mint in candidates:
        if len(orders) >= caps["max_orders_per_batch"] or free_slots <= 0:
            break
        cap = state.max_buy_lamports(mint)
        amount = min(ticket, cap * 9 // 10)
        if amount < MIN_TICKET:
            continue
        if free_cash < amount + tx:
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        })
        entered.add(mint)
        entry_slot[mint] = slot
        best_ratio[mint] = 1.0
        free_cash -= amount + tx
        free_slots -= 1
        print(f"slot {slot} buy {mint[:8]} {amount / SOL:.3f} SOL "
              f"score {score:.2f} relaxed {relaxed}", file=sys.stderr)
    return orders


def on_hello(state):
    print(f"hello: capital {state.cash / SOL:.2f} SOL, "
          f"max positions {state.hello['caps']['max_open_positions']}",
          file=sys.stderr)


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_hello=on_hello)
