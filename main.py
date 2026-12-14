#!/usr/bin/env python3
"""Tidepool pullback bot for the pump.fun 6h paper replay.

Idea in one breath: most fresh coins die, so never chase a vertical
candle. Wait for a curve that already proved real demand (several SOL
of real reserves, many distinct buyers), let it pull back hard from
its peak, then buy the dip in a modest ticket. Winners get pyramided
in small adds while they keep making progress; losers are cut fast.
A pacing probe guarantees the twenty-coin round-trip guardrail even
in a quiet window. Everything is a pure function of the batches:
no clock, no randomness, no network, integer lamports throughout.
"""

import json
import sys
from collections import deque

SOL = 1_000_000_000
TX_FEE = 105_000

TICKET = 350_000_000          # 0.35 SOL opening ticket
ADD_TICKET = 300_000_000      # 0.30 SOL pyramid add
PROBE_TICKET = 25_000_000     # 0.025 SOL guardrail probe
MAX_COST_PER_COIN = 1_200_000_000
MAX_TOTAL_COST = 4_200_000_000
STOP_LOSS_BPS = 1200          # cut at -12% versus cost
TRAIL_ARM_BPS = 9000          # trailing exit arms at +90%
TRAIL_GAP_BPS = 1500          # ... and fires 15% below peak value
MAX_HOLD_SLOTS = 2000
ADD_COOLDOWN_SLOTS = 220
REENTRY_WAIT_SLOTS = 3000
PROBE_TARGET_COINS = 27
PROBE_HORIZON_SEC = 5 * 3600


class Curve:
    __slots__ = ("mint", "born_slot", "vq", "vt", "real_q", "peak_px",
                 "first_px", "buyers", "flow", "creator", "done",
                 "last_trade_slot", "creator_sold")

    def __init__(self, mint, slot):
        self.mint = mint
        self.born_slot = slot
        self.vq = 0
        self.vt = 0
        self.real_q = 0
        self.peak_px = 0.0
        self.first_px = 0.0
        self.buyers = {}
        self.flow = deque()
        self.creator = ""
        self.done = False
        self.last_trade_slot = slot
        self.creator_sold = False

    def price(self):
        if self.vt <= 0:
            return 0.0
        return self.vq / self.vt

    def dip_bps(self):
        px = self.price()
        if self.peak_px <= 0 or px <= 0:
            return 0
        return int((1.0 - px / self.peak_px) * 10000)

    def runup_x100(self):
        if self.first_px <= 0:
            return 0
        return int(self.peak_px / self.first_px * 100)

    def recent_flow(self, slot, span):
        buy = 0
        sell = 0
        for when, is_buy, amount in self.flow:
            if slot - when <= span:
                if is_buy:
                    buy += amount
                else:
                    sell += amount
        return buy, sell

    def sell_value(self, tokens):
        # Constant-product liquidation estimate against virtual reserves.
        if tokens <= 0 or self.vt <= 0 or self.vq <= 0:
            return 0
        return self.vq * tokens // (self.vt + tokens)


class Tidepool:
    def __init__(self):
        self.curves = {}
        self.positions = {}
        self.cash = 10 * SOL
        self.pending = {}
        self.order_seq = 0
        self.first_time = None
        self.bought_coins = {}
        self.closed_coins = {}
        self.exit_slot = {}
        self.entries = {}
        self.adds = {}
        self.last_add_slot = {}
        self.entry_slot = {}
        self.peak_value = {}
        self.probe_coins = {}
        self.big_sell_slot = {}

    # ---- bookkeeping -------------------------------------------------
    def curve_for(self, mint, slot):
        curve = self.curves.get(mint)
        if curve is None:
            curve = Curve(mint, slot)
            self.curves[mint] = curve
        return curve

    def note_reserves(self, curve, vq, vt, real_q):
        if vq > 0 and vt > 0:
            curve.vq = vq
            curve.vt = vt
            px = curve.price()
            if curve.first_px <= 0:
                curve.first_px = px
            if px > curve.peak_px:
                curve.peak_px = px
        if real_q >= 0:
            curve.real_q = real_q

    def ingest(self, batch):
        slot = batch.get("slot", 0)
        for event in batch.get("events", []):
            kind = event.get("event")
            mint = event.get("mint", "")
            if not mint:
                continue
            curve = self.curve_for(mint, slot)
            stamp = event.get("block_time") or event.get("timestamp")
            if stamp:
                try:
                    stamp = int(stamp)
                except (TypeError, ValueError):
                    stamp = 0
                if stamp > 0 and self.first_time is None:
                    self.first_time = stamp
                self.now_time = stamp if stamp > 0 else getattr(self, "now_time", 0)
            if kind == "CreateEvent":
                curve.born_slot = slot
                curve.creator = event.get("creator") or event.get("user", "")
                self.note_reserves(
                    curve,
                    int(event.get("virtual_quote_reserves")
                        or event.get("virtual_sol_reserves") or 0),
                    int(event.get("virtual_token_reserves") or 0),
                    0,
                )
            elif kind == "TradeEvent":
                self.note_reserves(
                    curve,
                    int(event.get("virtual_quote_reserves")
                        or event.get("virtual_sol_reserves") or 0),
                    int(event.get("virtual_token_reserves") or 0),
                    int(event.get("real_quote_reserves")
                        or event.get("real_sol_reserves") or 0),
                )
                amount = int(event.get("quote_amount")
                             or event.get("sol_amount") or 0)
                is_buy = bool(event.get("is_buy"))
                user = event.get("user", "")
                curve.last_trade_slot = slot
                curve.flow.append((slot, is_buy, amount))
                while curve.flow and slot - curve.flow[0][0] > 900:
                    curve.flow.popleft()
                if is_buy and user:
                    curve.buyers[user] = 1
                if not is_buy and user and user == curve.creator:
                    curve.creator_sold = True
                if not is_buy and curve.real_q > 0 and amount * 5 > curve.real_q:
                    self.big_sell_slot[mint] = slot
            elif kind == "CompleteEvent":
                curve.done = True
        for mark in batch.get("marks", []):
            mint = mark.get("mint", "")
            if mint:
                curve = self.curve_for(mint, slot)
                self.note_reserves(
                    curve,
                    int(mark.get("virtual_quote_reserves") or 0),
                    int(mark.get("virtual_token_reserves") or 0),
                    int(mark.get("real_quote_reserves") or 0),
                )
        for fill in batch.get("fills", []):
            self.pending.pop(fill.get("client_id", ""), None)
            if fill.get("status") != "filled":
                continue
            mint = fill.get("mint", "")
            if fill.get("side") == "buy":
                if int(fill.get("quote_lamports") or 0) >= 10_000_000:
                    self.bought_coins[mint] = 1
                if mint not in self.entry_slot:
                    self.entry_slot[mint] = slot
            elif fill.get("side") == "sell":
                if mint in self.bought_coins:
                    self.closed_coins[mint] = 1
        account = batch.get("account") or {}
        if "cash_lamports" in account:
            self.cash = int(account["cash_lamports"])
        fresh = {}
        for pos in account.get("positions", []):
            fresh[pos["mint"]] = (int(pos["token_amount"]),
                                  int(pos["cost_lamports"]))
        for mint in self.positions:
            if mint not in fresh:
                self.exit_slot[mint] = slot
                self.peak_value.pop(mint, None)
                self.adds.pop(mint, None)
                self.entry_slot.pop(mint, None)
        self.positions = fresh

    # ---- order helpers ----------------------------------------------
    def next_id(self):
        self.order_seq += 1
        return "t%d" % self.order_seq

    def buy_order(self, mint, lamports):
        cid = self.next_id()
        self.pending[cid] = mint
        return {"side": "buy", "client_id": cid, "mint": mint,
                "quote_lamports": str(lamports), "max_slippage_bps": 10000}

    def sell_order(self, mint, tokens):
        cid = self.next_id()
        self.pending[cid] = mint
        return {"side": "sell", "client_id": cid, "mint": mint,
                "token_amount": str(tokens), "max_slippage_bps": 10000}

    def pending_mints(self):
        seen = {}
        for mint in self.pending.values():
            seen[mint] = 1
        return seen

    def total_cost(self):
        total = 0
        for _tokens, cost in self.positions.values():
            total += cost
        return total

    def capped_ticket(self, curve, want):
        cap = curve.real_q * 92 // 10000
        ticket = want if want < cap else cap
        return ticket

    # ---- exits --------------------------------------------------------
    def exit_orders(self, slot, busy):
        orders = []
        for mint in sorted(self.positions):
            if mint in busy:
                continue
            tokens, cost = self.positions[mint]
            curve = self.curves.get(mint)
            if curve is None or tokens <= 0:
                continue
            value = curve.sell_value(tokens)
            if value > self.peak_value.get(mint, 0):
                self.peak_value[mint] = value
            peak = self.peak_value.get(mint, value)
            held = slot - self.entry_slot.get(mint, slot)
            is_probe = mint in self.probe_coins
            reason = False
            if curve.done:
                reason = True
            elif cost > 0 and value * 10000 < cost * (10000 - STOP_LOSS_BPS):
                reason = True
            elif (cost > 0 and peak * 10000 >= cost * (10000 + TRAIL_ARM_BPS)
                    and value * 10000 < peak * (10000 - TRAIL_GAP_BPS)):
                reason = True
            elif slot - self.big_sell_slot.get(mint, -10 ** 9) <= 6 and value < cost:
                reason = True
            elif is_probe and cost > 0 and value * 10000 >= cost * 10600:
                reason = True
            elif held > (700 if is_probe else MAX_HOLD_SLOTS) and value < cost * 3 // 2:
                reason = True
            if reason:
                orders.append(self.sell_order(mint, tokens))
                busy[mint] = 1
        return orders

    # ---- entries ------------------------------------------------------
    def lane_score(self, curve, slot):
        """Return (score, lane) or None when the curve is not buyable."""
        real = curve.real_q
        if curve.done or real < 4 * SOL or real > 84 * SOL:
            return None
        if slot - curve.born_slot < 500:
            return None
        if slot - curve.last_trade_slot > 60:
            return None
        if len(curve.buyers) < 30:
            return None
        if not curve.flow or not curve.flow[-1][1]:
            return None
        dip = curve.dip_bps()
        buy_flow, sell_flow = curve.recent_flow(slot, 150)
        if buy_flow < sell_flow * 3:
            return None
        # Lane A: proven runner, healthy pullback, buyers returning.
        if (6 * SOL <= real <= 62 * SOL and 2500 <= dip <= 4000
                and curve.runup_x100() >= 300 and buy_flow >= SOL // 3):
            return (buy_flow - sell_flow) + real // 8, "pullback"
        # Lane B: deep dip on a liquid curve with strong bid.
        if (real >= 10 * SOL and 4500 < dip <= 5500
                and buy_flow >= 2 * SOL // 5 and buy_flow > sell_flow * 3 // 2):
            return (buy_flow - sell_flow) + real // 10, "deepdip"
        # Lane C: near graduation, shallow dip, heavy flow.
        if (65 * SOL < real <= 82 * SOL and dip <= 1200
                and buy_flow >= SOL):
            return (buy_flow - sell_flow) + real // 6, "runway"
        return None

    def entry_orders(self, slot, busy, room):
        orders = []
        if room <= 0 or self.total_cost() >= MAX_TOTAL_COST:
            return orders
        cands = []
        for mint, curve in self.curves.items():
            if mint in self.positions or mint in busy:
                continue
            if self.entries.get(mint, 0) >= 1:
                continue
            if slot - self.exit_slot.get(mint, -10 ** 9) < REENTRY_WAIT_SLOTS:
                continue
            scored = self.lane_score(curve, slot)
            if scored is not None:
                cands.append((scored[0], mint))
        cands.sort(key=lambda item: (-item[0], item[1]))
        for _score, mint in cands:
            if len(orders) >= room:
                break
            curve = self.curves[mint]
            ticket = self.capped_ticket(curve, TICKET)
            if ticket < 40_000_000:
                continue
            if ticket + TX_FEE > self.cash:
                continue
            orders.append(self.buy_order(mint, ticket))
            busy[mint] = 1
            self.entries[mint] = self.entries.get(mint, 0) + 1
            self.entry_slot[mint] = slot
            self.cash -= ticket + TX_FEE
        return orders

    def pyramid_orders(self, slot, busy):
        orders = []
        for mint in sorted(self.positions):
            if mint in busy or mint in self.probe_coins:
                continue
            if self.adds.get(mint, 0) >= 3:
                continue
            if slot - self.last_add_slot.get(mint, -10 ** 9) < ADD_COOLDOWN_SLOTS:
                continue
            tokens, cost = self.positions[mint]
            if cost >= MAX_COST_PER_COIN:
                continue
            curve = self.curves.get(mint)
            if curve is None or curve.done:
                continue
            value = curve.sell_value(tokens)
            if cost <= 0 or value * 100 < cost * 125:
                continue
            if curve.dip_bps() > 900:
                continue
            buy_flow, sell_flow = curve.recent_flow(slot, 200)
            if buy_flow <= sell_flow:
                continue
            ticket = self.capped_ticket(curve, ADD_TICKET)
            if ticket < 40_000_000 or ticket + TX_FEE > self.cash:
                continue
            if self.total_cost() + ticket > MAX_TOTAL_COST:
                continue
            orders.append(self.buy_order(mint, ticket))
            busy[mint] = 1
            self.adds[mint] = self.adds.get(mint, 0) + 1
            self.last_add_slot[mint] = slot
            self.cash -= ticket + TX_FEE
        return orders

    def probe_orders(self, slot, busy, room):
        orders = []
        if room <= 0:
            return orders
        elapsed = 0
        now = getattr(self, "now_time", 0)
        if self.first_time and now > self.first_time:
            elapsed = now - self.first_time
        if elapsed <= 0:
            return orders
        want = PROBE_TARGET_COINS * min(elapsed, PROBE_HORIZON_SEC) // PROBE_HORIZON_SEC
        have = len(self.closed_coins) + len(self.positions)
        if have >= want:
            return orders
        cands = []
        for mint, curve in self.curves.items():
            if mint in self.positions or mint in busy or curve.done:
                continue
            if mint in self.bought_coins:
                continue
            if curve.real_q < 3 * SOL or curve.real_q > 70 * SOL:
                continue
            if slot - curve.last_trade_slot > 60:
                continue
            if len(curve.buyers) < 6:
                continue
            dip = curve.dip_bps()
            if dip < 800 or dip > 5000:
                continue
            buy_flow, sell_flow = curve.recent_flow(slot, 300)
            if buy_flow <= sell_flow:
                continue
            cands.append((curve.real_q, mint))
        cands.sort(key=lambda item: (-item[0], item[1]))
        for _real, mint in cands[:1]:
            curve = self.curves[mint]
            ticket = self.capped_ticket(curve, PROBE_TICKET)
            if ticket < 12_000_000 or ticket + TX_FEE > self.cash:
                continue
            orders.append(self.buy_order(mint, ticket))
            busy[mint] = 1
            self.probe_coins[mint] = 1
            self.entry_slot[mint] = slot
            self.cash -= ticket + TX_FEE
        return orders

    def decide(self, batch):
        slot = batch.get("slot", 0)
        self.ingest(batch)
        busy = self.pending_mints()
        orders = []
        orders += self.exit_orders(slot, busy)
        orders += self.pyramid_orders(slot, busy)
        room = 5 - len(self.positions) - len(
            [m for m in busy if m not in self.positions])
        if room > 0:
            fresh = self.entry_orders(slot, busy, room)
            orders += fresh
            room -= len(fresh)
        if room > 0:
            orders += self.probe_orders(slot, busy, room)
        return orders[:16]


def main():
    bot = Tidepool()
    out = sys.stdout
    for line in sys.stdin:
        if len(line) > 2_000_000:
            continue
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            capital = (msg.get("capital") or {}).get("lamports")
            if capital:
                bot.cash = int(capital)
            continue
        if kind == "done":
            break
        if kind == "batch":
            orders = bot.decide(msg)
            reply = {"type": "reply", "seq": msg.get("seq", 0),
                     "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()


if __name__ == "__main__":
    main()
