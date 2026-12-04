#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DIAMO backtest for QUAD-ASYMMETRIC-GOLD-SRV.mq5  (V5 Asymmetric Quad, 4 engines on M15)

Usage:
    python quad_backtest.py data.csv --capital 1000
    python quad_backtest.py data.csv --capital 500 --from "2026-01-01 00:00" --to "2026-06-30 23:59"

Input : gold candles exported from MetaTrader (CSV / TXT), 1-minute is best (5 or 15 minutes also work).
Output: summary in the console + <input>_trades.csv + <input>_summary.txt

The robot logic is ported 1:1: Keltner / Ichimoku / Donchian / MACD engines on M15, H4 ADX filter,
chop switch, volatility cap, risk-% lot sizing from the BALANCE (compounding), 2-step pyramiding
at 1.5R / 2.5R, 50% partial close at 2R and the 3-step trailing stop.
--from / --to are in Tehran time. Default window = the whole file.
"""

import argparse
import calendar
import math
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone

# =====================================================================
#                              SETTINGS
#   (defaults = QUAD-ASYMMETRIC-settings.txt of the robot; every value can be changed in the panel)
# =====================================================================

SERVER_UTC_OFFSET = 2        # hours, winter value (2 means GMT+2)
SERVER_DST = "US"            # "US" / "EU" / ""  (not used when the file has Unix/UTC times)

DEFAULTS = dict(
    capital=1000.0,          # starting capital ($)
    base_risk=1.1,           # base_risk
    pyr1_risk=2.0,           # pyr1_risk
    pyr2_risk=1.0,           # pyr2_risk
    max_at_risk=3,           # max_at_risk
    chop_max=40.0,           # chop_max
    h4_adx_min=25.0,         # h4_adx_min
    volcap=1.4,              # volcap
    robot_min_lot=0.001,     # InpMinLot
    robot_max_lot=50.0,      # InpMaxLot
    broker_min_lot=0.01,     # SYMBOL_VOLUME_MIN
    broker_max_lot=100.0,    # SYMBOL_VOLUME_MAX
    lot_step=0.01,           # SYMBOL_VOLUME_STEP
    engines=(True, True, True, False),  # Keltner, Ichimoku, Donchian, MACD (use_kel/ich/don/mac)
    spread_pips=0.0,         # 1 pip = 0.1 (gold)
    slippage_pips=0.0,       # extra loss on every stop-loss exit
    commission=0.0,          # $ per lot, per closed lot
    contract=100.0,          # oz per lot
    leverage=100.0,
    stopout=50.0,            # margin level % at which the broker closes trades
    # ---- optional filters / loss cutting (off = exactly like the robot) ----
    blocked_hours=(3, 6, 7, 9, 10, 12, 13, 18, 21, 23),   # server hours (0-23) with no NEW entries
    blocked_weekdays=(),     # server weekdays (0=Mon ... 6=Sun) with no NEW entries
    allow_buy=True,
    allow_sell=True,
    time_stop_bars=0,        # close a lone base trade after N M15 candles ...
    time_stop_r=0.5,         # ... if it has not reached this many R (0 bars = off)
    early_be_r=0.0,          # move the stop to break-even at this R (0 = off)
    # ---- stop-loss / take-profit distance (x ATR14 of the last closed M15 candle) ----
    sl_atr=2.0,              # robot: 2
    tp_atr=8.0,              # robot: 8   (1R = the stop-loss distance)
    # ---- lot sizing: "risk" (robot) / "step" / "pct_free" ----
    sizing_mode="risk",
    lot_per_step=0.01,       # "step": lots added per step
    margin_per_step=1000.0,  # "step": free margin $ per step
    free_margin_pct=0.5,     # "pct_free": % of the free margin used as margin by every entry
)
ENGINE_NAMES = ("Keltner", "Ichimoku", "Donchian", "MACD")
ENGINE_TAGS = ("KEL", "ICH", "DON", "MAC")
PIP = 0.1
MIN_BARS = 250               # the robot needs 250 M15 candles (CopyRates)

# =====================================================================
#                              CODE
# =====================================================================

DAY_S = 86400

try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Asia/Tehran")
except Exception:
    _TZ = timezone(timedelta(hours=3, minutes=30))


def fmt_local(ts, fmt="%Y-%m-%d %H:%M"):
    return datetime.fromtimestamp(ts, _TZ).strftime(fmt)


def parse_local(s):
    s = s.strip()
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, f).replace(tzinfo=_TZ).timestamp()
        except ValueError:
            pass
    raise SystemExit("Bad date: %r  (use: YYYY-MM-DD HH:MM, Tehran time)" % s)


# ---------------------------- server offset ----------------------------

def _nth_sunday(y, m, n):
    if n > 0:
        d = date(y, m, 1)
        first = d + timedelta(days=(6 - d.weekday()) % 7)
        return first + timedelta(days=7 * (n - 1))
    last = date(y, m, calendar.monthrange(y, m)[1])
    return last - timedelta(days=(last.weekday() - 6) % 7)


_off_cache = {}


def server_offset_hours(y, m, d):
    key = (y, m, d)
    v = _off_cache.get(key)
    if v is not None:
        return v
    off = SERVER_UTC_OFFSET
    dd = date(y, m, d)
    if SERVER_DST == "US":
        if _nth_sunday(y, 3, 2) <= dd < _nth_sunday(y, 11, 1):
            off += 1
    elif SERVER_DST == "EU":
        if _nth_sunday(y, 3, -1) <= dd < _nth_sunday(y, 10, -1):
            off += 1
    _off_cache[key] = off
    return off


# ----------------------------- CSV reading -----------------------------

DT_RE = re.compile(r'(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})(?:[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?')
TM_RE = re.compile(r'^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?')
TZ_RE = re.compile(r'(Z|[+-]\d{2}:?\d{2})\s*$')


def _to_float(x):
    return float(x.strip().replace(',', '.'))


def _decimals(x):
    x = x.strip().replace(',', '.')
    return len(x.split('.')[1]) if '.' in x else 0


def _parse_ts(date_s, time_s):
    """returns UTC seconds"""
    if time_s is None:
        s = date_s.strip()
        if s.isdigit() and len(s) >= 10:
            v = int(s)
            return v // 1000 if len(s) >= 13 else v
        m = DT_RE.search(s)
        if not m:
            raise ValueError("time?")
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm, ss = int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0)
        naive = calendar.timegm((y, mo, d, hh, mm, ss))
        z = TZ_RE.search(s[m.end():]) if s[m.end():].strip() else None
        if z:
            g = z.group(1)
            if g == 'Z':
                return naive
            sign = 1 if g[0] == '+' else -1
            g = g[1:].replace(':', '')
            return naive - sign * (int(g[:2]) * 3600 + int(g[2:]) * 60)
        return naive - server_offset_hours(y, mo, d) * 3600
    m = DT_RE.search(date_s)
    t = TM_RE.match(time_s)
    if not m or not t:
        raise ValueError("date/time?")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    naive = calendar.timegm((y, mo, d, int(t.group(1)), int(t.group(2)), int(t.group(3) or 0)))
    return naive - server_offset_hours(y, mo, d) * 3600


def read_bars(path):
    raw = open(path, 'rb').read()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        text = raw.decode('utf-16')
    else:
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('cp1252')
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise SystemExit("File is empty")
    delim = max(['\t', ';', ','], key=lines[0].count)
    first = [c.strip() for c in lines[0].split(delim)]
    has_header = not re.match(r'^\d', first[0])

    i_date = i_time = None
    i_o, i_h, i_l, i_c = 2, 3, 4, 5
    start = 0
    if has_header:
        names = [c.strip('<>').lower() for c in first]

        def find(*keys):
            for k in keys:
                if k in names:
                    return names.index(k)
            return None
        i_date = find('date')
        i_time = find('time', 'datetime', 'timestamp', 'date/time')
        i_o, i_h, i_l, i_c = find('open'), find('high'), find('low'), find('close')
        if None in (i_o, i_h, i_l, i_c) or i_time is None:
            raise SystemExit("Could not find time/open/high/low/close columns in the header")
        start = 1
    else:
        cells = [c.strip() for c in lines[0].split(delim)]
        if len(cells) >= 6 and TM_RE.match(cells[1]) and DT_RE.search(cells[0]):
            i_date, i_time = 0, 1
            i_o, i_h, i_l, i_c = 2, 3, 4, 5
        else:
            i_time = 0
            i_o, i_h, i_l, i_c = 1, 2, 3, 4

    bars = []
    digits = 0
    bad = 0
    for n, ln in enumerate(lines[start:]):
        cells = ln.split(delim)
        try:
            if i_date is not None:
                t = _parse_ts(cells[i_date], cells[i_time])
            else:
                t = _parse_ts(cells[i_time], None)
            o, h, l, c = (_to_float(cells[i_o]), _to_float(cells[i_h]),
                          _to_float(cells[i_l]), _to_float(cells[i_c]))
        except (ValueError, IndexError):
            bad += 1
            continue
        if n < 500:
            digits = max(digits, _decimals(cells[i_c]), _decimals(cells[i_o]))
        bars.append((t, o, h, l, c))
    if not bars:
        raise SystemExit("No candles could be read from the file")
    bars.sort(key=lambda b: b[0])
    out = [bars[0]]
    for b in bars[1:]:
        if b[0] != out[-1][0]:
            out.append(b)
    return out, (digits if digits else 2), bad



# ----------------------------- data preparation -----------------------------

def _tr(h, l, pc):
    return max(h - l, abs(h - pc), abs(l - pc))


def _srv_local(t):
    d = datetime.fromtimestamp(t, timezone.utc)
    return t + server_offset_hours(d.year, d.month, d.day) * 3600


def prepare(bars):
    """M15 candles + every indicator the robot reads (done once per file)."""
    diffs = sorted(bars[i + 1][0] - bars[i][0] for i in range(min(len(bars) - 1, 3000)))
    tf_s = diffs[len(diffs) // 2] if diffs else 60
    if tf_s > 900:
        raise SystemExit("The candle file must be 15 minutes or smaller (1-minute is best). "
                         "This file looks like %d-minute candles." % (tf_s // 60))
    T, H, L, C, B0, B1 = [], [], [], [], [], []
    cur = None
    for k, (t, o, h, l, c) in enumerate(bars):
        b = t - t % 900
        if cur != b:
            if cur is not None:
                B1.append(k)
            T.append(b)
            H.append(h)
            L.append(l)
            C.append(c)
            B0.append(k)
            cur = b
        else:
            if h > H[-1]:
                H[-1] = h
            if l < L[-1]:
                L[-1] = l
            C[-1] = c
    B1.append(len(bars))
    n = len(T)
    TR = [0.0] * n
    for m in range(1, n):
        TR[m] = _tr(H[m], L[m], C[m - 1])
    ATR = [0.0] * n
    s = 0.0
    for m in range(1, n):
        s += TR[m]
        if m > 14:
            s -= TR[m - 14]
        if m >= 14:
            ATR[m] = s / 14.0
    # MACD 12,26,9 (MT5: EMAs start at the first price, signal line = SMA of the main line)
    a12, a26 = 2.0 / 13, 2.0 / 27
    e12 = e26 = C[0]
    macd = [0.0] * n
    for m in range(n):
        e12 = a12 * C[m] + (1 - a12) * e12
        e26 = a26 * C[m] + (1 - a26) * e26
        macd[m] = e12 - e26
    sig = [0.0] * n
    s = 0.0
    for m in range(n):
        s += macd[m]
        if m >= 9:
            s -= macd[m - 9]
        sig[m] = s / min(m + 1, 9)
    # H4 candles (aligned to server midnight) + ADX(14) like the MT5 indicator
    h4 = []          # [key, high, low, close]
    h4_idx = {}
    for t, o, h, l, c in bars:
        key = _srv_local(t) // 14400
        if h4 and h4[-1][0] == key:
            r = h4[-1]
            if h > r[1]:
                r[1] = h
            if l < r[2]:
                r[2] = l
            r[3] = c
        else:
            h4_idx[key] = len(h4)
            h4.append([key, h, l, c])
    adx_v = [0.0] * len(h4)
    al = 2.0 / 15
    pd = nd = ax = 0.0
    for i in range(1, len(h4)):
        k, hh, ll, cc = h4[i]
        _, ph, pl, pc = h4[i - 1]
        pos, neg = hh - ph, pl - ll
        if pos < 0:
            pos = 0.0
        if neg < 0:
            neg = 0.0
        if pos > neg:
            neg = 0.0
        elif pos < neg:
            pos = 0.0
        else:
            pos = neg = 0.0
        tr = _tr(hh, ll, pc)
        pdi = 100.0 * pos / tr if tr else 0.0
        ndi = 100.0 * neg / tr if tr else 0.0
        pd = pdi * al + pd * (1 - al)
        nd = ndi * al + nd * (1 - al)
        sm = pd + nd
        dx = 100.0 * abs(pd - nd) / sm if sm else 0.0
        ax = dx * al + ax * (1 - al)
        adx_v[i] = ax
    ADX = [None] * n          # ADX of the last CLOSED H4 candle at the open of every M15 candle
    for m in range(n):
        i = h4_idx.get(_srv_local(T[m]) // 14400)
        if i is not None and i >= 1:
            ADX[m] = adx_v[i - 1]
    return dict(tf_s=tf_s, T=T, H=H, L=L, C=C, B0=B0, B1=B1, TR=TR, ATR=ATR, macd=macd, sig=sig,
                ADX=ADX, n=n, n_h4=len(h4))


# ------------------------------- the simulation -------------------------------

class Pos:
    __slots__ = ("id", "m", "sell", "entry", "sl", "tp", "vu", "vu0", "pyr", "kind", "t_open",
                 "pnl", "sl_moved", "risk0", "lot0", "last_fill", "bal_open", "grp", "adx", "chop", "j_open")


class Trade:
    __slots__ = ("id", "eng", "side", "kind", "t_open", "t_close", "entry", "exit", "lot", "pnl",
                 "reason", "r", "bal_after", "grp", "adx", "chop", "risk0")


class Result:
    pass


def run(bars, digits, ws, we, cfg=None, prep=None):
    c = dict(DEFAULTS)
    if cfg:
        c.update(cfg)
    P = prep or prepare(bars)
    T, H, L, C, B0, B1 = P["T"], P["H"], P["L"], P["C"], P["B0"], P["B1"]
    ATR, TR, MACD, SIG, ADX, n15 = P["ATR"], P["TR"], P["macd"], P["sig"], P["ADX"], P["n"]

    pip = PIP
    spr = c["spread_pips"] * pip
    slip = c["slippage_pips"] * pip
    CT = c["contract"]
    lev = max(1.0, c["leverage"])
    stopout = c["stopout"]
    comm = c["commission"]
    vstp = c["lot_step"]
    vdig = 3 if vstp < 0.01 else 2
    UN = 10 ** vdig
    bmin = c["broker_min_lot"]
    vmin_calc = max(c["robot_min_lot"], bmin)
    vmax_calc = min(c["robot_max_lot"], c["broker_max_lot"])
    bmin_u = int(round(bmin * UN))
    en = c["engines"]
    risk_base, risk_p1, risk_p2 = c["base_risk"], c["pyr1_risk"], c["pyr2_risk"]
    max_risk = int(c["max_at_risk"])
    chop_max, adx_min, volcap = c["chop_max"], c["h4_adx_min"], c["volcap"]
    blk_h = set(int(x) for x in c["blocked_hours"])
    blk_d = set(int(x) for x in c["blocked_weekdays"])
    ts_bars, ts_r, be_r = int(c["time_stop_bars"]), float(c["time_stop_r"]), float(c["early_be_r"])
    sl_atr, tp_atr = float(c["sl_atr"]), float(c["tp_atr"])
    r_ratio = sl_atr / tp_atr          # 1R = TP distance * r_ratio  (robot: TP/4)
    mode = c["sizing_mode"]
    lot_step_sz, marg_step, fm_pct = float(c["lot_per_step"]), float(c["margin_per_step"]), float(c["free_margin_pct"])

    bal = float(c["capital"])
    eng = [[], [], [], []]
    allpos = []
    trades = []
    curve = [(ws, bal)]               # (time, balance) after every realized event
    st = dict(next_id=0, used=0.0, cur_atr=0.0, cur_j=0, time_stops=0, blocked_n=0, now_t=ws, last_bid=None, last_t=ws,
              peak_eq=bal, min_eq=bal, min_eq_t=ws, dd=0.0, dd_t=ws, dd_pct=0.0, dd_pct_t=ws,
              dd_pct_abs=0.0, peak_marg=0.0, peak_marg_t=ws, min_ml=None, min_ml_t=ws,
              stopouts=0, rejected=0, partials=0, pyr1=0, pyr2=0, base_n=0, forced_min=0,
              risk_forced_sum=0.0, base_lots=[], base_dist=[], wiped=False, bal_peak=bal)
    months = {}
    mcur = [None]

    def month_key(t):
        return fmt_local(t, "%Y-%m")

    def mrec(t):
        k = month_key(t)
        if mcur[0] != k:
            if mcur[0] is not None:
                months[mcur[0]]["end"] = bal
            if k not in months:
                months[k] = dict(start=bal, end=bal, peak=bal, dd=0.0, dd_pct=0.0)
            mcur[0] = k
        return months[k]

    # ---------- helpers ----------
    def calc_lot(sl_dist, risk_pct):
        if sl_dist <= 0 or bal <= 0:
            return vmin_calc
        raw = (bal * (risk_pct / 100.0)) / (sl_dist * CT)
        if vstp > 0:
            raw = math.floor(raw / vstp + 1e-9) * vstp
        return round(max(vmin_calc, min(raw, vmax_calc)), vdig)

    def calc_lot2(sl_dist, risk_pct, price, bid, is_base):
        """lot for a new trade by the chosen sizing method (pyramid steps keep the robot's risk ratio to the base)"""
        if mode == "risk":
            return calc_lot(sl_dist, risk_pct)
        fm = bal + floating(bid, bid + spr) - st["used"]
        if fm < 0:
            fm = 0.0
        if mode == "step":
            raw = max(1, math.floor(fm / marg_step + 1e-9)) * lot_step_sz if marg_step > 0 else lot_step_sz
        else:
            per_lot = CT * price / lev
            raw = (fm * fm_pct / 100.0) / per_lot if per_lot > 0 else 0.0
        if not is_base and risk_base > 0:
            raw *= risk_pct / risk_base
        if vstp > 0:
            raw = math.floor(raw / vstp + 1e-9) * vstp
        return round(max(vmin_calc, min(raw, vmax_calc)), vdig)

    def floating(bid, ask):
        f = 0.0
        for p in allpos:
            lots = p.vu / UN
            f += ((p.entry - ask) if p.sell else (bid - p.entry)) * lots * CT
        return f

    def acct(bid, t):
        """equity / margin bookkeeping at one price point"""
        ask = bid + spr
        eq = bal + floating(bid, ask)
        used = st["used"]
        if eq > st["peak_eq"]:
            st["peak_eq"] = eq
        if eq < st["min_eq"]:
            st["min_eq"], st["min_eq_t"] = eq, t
        d = st["peak_eq"] - eq
        if d > st["dd"]:
            st["dd"], st["dd_t"] = d, t
        if st["peak_eq"] > 0:
            dp = d * 100.0 / st["peak_eq"]
            if dp > st["dd_pct"]:
                st["dd_pct"], st["dd_pct_t"], st["dd_pct_abs"] = dp, t, d
        mr = mcur[0] and months[mcur[0]]
        if mr:
            if eq > mr["peak"]:
                mr["peak"] = eq
            if mr["peak"] > 0:
                dp = (mr["peak"] - eq) * 100.0 / mr["peak"]
                if dp > mr["dd_pct"]:
                    mr["dd_pct"] = dp
            if mr["peak"] - eq > mr["dd"]:
                mr["dd"] = mr["peak"] - eq
        if used > 0:
            if used > st["peak_marg"]:
                st["peak_marg"], st["peak_marg_t"] = used, t
            ml = eq * 100.0 / used
            if st["min_ml"] is None or ml < st["min_ml"]:
                st["min_ml"], st["min_ml_t"] = ml, t
            return eq, ml
        return eq, None

    def close_pos(p, vu, fill, reason, t):
        nonlocal bal
        lots = vu / UN
        pnl = ((p.entry - fill) if p.sell else (fill - p.entry)) * lots * CT - comm * lots
        bal += pnl
        p.pnl += pnl
        p.last_fill = fill
        st["used"] -= lots * CT * p.entry / lev
        if st["used"] < 1e-9:
            st["used"] = 0.0
        p.vu -= vu
        if bal > st["bal_peak"]:
            st["bal_peak"] = bal
        curve.append((t, bal))
        if p.vu <= 0:
            allpos.remove(p)
            eng[p.m].remove(p)
            tr = Trade()
            tr.id, tr.eng, tr.side, tr.kind = p.id, p.m, ("SELL" if p.sell else "BUY"), p.kind
            tr.t_open, tr.t_close, tr.entry, tr.exit, tr.lot = p.t_open, t, p.entry, fill, p.lot0
            tr.pnl = p.pnl
            if reason == "SL" and p.sl_moved:
                reason = "TRAIL"
            tr.reason = reason
            tr.r = (p.pnl / p.risk0) if p.risk0 > 0 else 0.0
            tr.bal_after = bal
            tr.grp, tr.adx, tr.chop, tr.risk0 = p.grp, p.adx, p.chop, p.risk0
            trades.append(tr)

    def open_pos(m, sell, lot, price, sl, tp, kind, bid, t, risk_dist, grp=None, adx=0.0, chop_v=0.0):
        """returns the position or None (not enough free margin)"""
        vu = int(round(lot * UN))
        need = (vu / UN) * CT * price / lev
        eq = bal + floating(bid, bid + spr)
        if need > eq - st["used"]:
            st["rejected"] += 1
            return None
        p = Pos()
        st["next_id"] += 1
        p.id, p.m, p.sell, p.entry, p.sl, p.tp = st["next_id"], m, sell, price, sl, tp
        p.vu = p.vu0 = vu
        p.pyr = kind != "BASE"
        p.kind, p.t_open, p.pnl, p.sl_moved = kind, t, 0.0, False
        p.lot0 = vu / UN
        p.risk0 = abs(price - sl) * p.lot0 * CT if sl else 0.0
        p.last_fill = price
        p.grp = grp if grp is not None else p.id
        p.adx, p.chop, p.j_open = adx, chop_v, st["cur_j"]
        eng[m].append(p)
        allpos.append(p)
        st["used"] += need
        return p

    def dgt(x):
        return round(x, digits)

    # ---------- management of the open trades (ManageAllEngines) ----------
    def manage(bid, ask, t):
        catr = st["cur_atr"]
        for m in range(4):
            ps = eng[m]
            if not ps:
                continue
            base = ps[0]
            b_open, b_tp, b_sl, b_sell = base.entry, base.tp, base.sl, base.sell
            dist = abs(b_tp - b_open) * r_ratio
            if dist <= 0:
                dist = sl_atr * catr
            curR = ((b_open - ask) if b_sell else (bid - b_open)) / dist
            cnt = len(ps)
            if risk_p1 > 0 and cnt == 1 and curR >= 1.5:
                be = dgt(b_open)
                if (not b_sell) and (bid - be) > 0:
                    if be > b_sl:
                        base.sl, base.sl_moved = be, True
                    q = open_pos(m, False, calc_lot2(dist, risk_p1, ask, bid, False), ask, be, b_tp, "PYR1", bid, t, dist, base.grp, base.adx, base.chop)
                    if q:
                        cnt += 1
                        st["pyr1"] += 1
                elif b_sell and (be - ask) > 0:
                    if b_sl == 0 or be < b_sl:
                        base.sl, base.sl_moved = be, True
                    q = open_pos(m, True, calc_lot2(dist, risk_p1, bid, bid, False), bid, be, b_tp, "PYR1", bid, t, dist, base.grp, base.adx, base.chop)
                    if q:
                        cnt += 1
                        st["pyr1"] += 1
            if risk_p2 > 0 and cnt == 2 and curR >= 2.5:
                ref = base.sl if base in ps else dgt(b_open)
                if (not b_sell) and (bid - ref) > 0:
                    q = open_pos(m, False, calc_lot2(dist, risk_p2, ask, bid, False), ask, ref, b_tp, "PYR2", bid, t, dist, base.grp, base.adx, base.chop)
                    if q:
                        cnt += 1
                        st["pyr2"] += 1
                elif b_sell and (ref - ask) > 0:
                    q = open_pos(m, True, calc_lot2(dist, risk_p2, bid, bid, False), bid, ref, b_tp, "PYR2", bid, t, dist, base.grp, base.adx, base.chop)
                    if q:
                        cnt += 1
                        st["pyr2"] += 1
            bo = dgt(b_open)
            for p in list(ps):
                # optional: cut a lone base trade that goes nowhere
                if ts_bars > 0 and len(ps) == 1 and not p.pyr and curR < ts_r \
                        and st["cur_j"] - p.j_open >= ts_bars:
                    close_pos(p, p.vu, ask if p.sell else bid, "TIME", t)
                    st["time_stops"] += 1
                    continue
                # optional: earlier break-even
                if be_r > 0 and curR >= be_r:
                    if (not p.sell) and bo > p.sl and (bid - bo) > 0:
                        p.sl, p.sl_moved = bo, True
                    elif p.sell and (p.sl == 0 or bo < p.sl) and (bo - ask) > 0:
                        p.sl, p.sl_moved = bo, True
                # 50% partial close at 2R (the robot repeats it every loop until the lot is small)
                if curR >= 2.0 and not p.pyr:
                    while p.vu >= bmin_u * 2:
                        cv = int(math.floor(p.vu * 0.5 + 0.5))
                        if cv >= bmin_u and (p.vu - cv) >= bmin_u:
                            close_pos(p, cv, bid if not p.sell else ask, "PART", t)
                            st["partials"] += 1
                        else:
                            break
                mult = 0.70 if curR >= 2.0 else (0.85 if curR >= 1.5 else 2.0)
                if not p.sell:
                    nsl = dgt(bid - mult * catr)
                    if curR >= 1.5 and nsl < bo:
                        nsl = bo
                    if nsl > p.sl and (bid - nsl) > 0:
                        p.sl, p.sl_moved = nsl, True
                else:
                    nsl = dgt(ask + mult * catr)
                    if curR >= 1.5 and nsl > bo:
                        nsl = bo
                    if (p.sl == 0 or nsl < p.sl) and (nsl - ask) > 0:
                        p.sl, p.sl_moved = nsl, True

    def tick(bid, jump, t):
        ask = bid + spr
        for p in list(allpos):
            if p not in allpos:
                continue
            if p.sell:
                if p.sl and ask >= p.sl:
                    fill = ask if jump else p.sl
                    close_pos(p, p.vu, fill + slip, "SL", t)
                    continue
                if p.tp and ask <= p.tp:
                    close_pos(p, p.vu, ask if jump else p.tp, "TP", t)
                    continue
            else:
                if p.sl and bid <= p.sl:
                    fill = bid if jump else p.sl
                    close_pos(p, p.vu, fill - slip, "SL", t)
                    continue
                if p.tp and bid >= p.tp:
                    close_pos(p, p.vu, bid if jump else p.tp, "TP", t)
                    continue
        if allpos:
            manage(bid, ask, t)
        st["last_bid"], st["last_t"] = bid, t
        if allpos:
            eq, ml = acct(bid, t)
            # broker stop-out: close the worst trades until the margin level is back above the limit
            guard = 0
            while allpos and ml is not None and ml <= stopout and guard < 50:
                guard += 1
                worst = min(allpos, key=lambda q: ((q.entry - ask) if q.sell else (bid - q.entry)) * q.vu)
                close_pos(worst, worst.vu, ask if worst.sell else bid, "STOPOUT", t)
                st["stopouts"] += 1
                eq, ml = acct(bid, t) if allpos else (bal, None)
        else:
            acct(bid, t)

    def levels(p0, p1):
        """prices (bid) between p0 and p1 where something can happen, in travel order"""
        lo, hi = (p0, p1) if p1 > p0 else (p1, p0)
        out = set()
        for m in range(4):
            ps = eng[m]
            if not ps:
                continue
            b = ps[0]
            dist = abs(b.tp - b.entry) * r_ratio
            if dist <= 0:
                dist = sl_atr * st["cur_atr"]
            for k in (1.5, 2.0, 2.5):
                out.add(b.entry - k * dist - spr if b.sell else b.entry + k * dist)
        for p in allpos:
            if p.sl:
                out.add(p.sl - spr if p.sell else p.sl)
            if p.tp:
                out.add(p.tp - spr if p.sell else p.tp)
        lv = [x for x in out if lo < x < hi]
        lv.sort(reverse=(p1 < p0))
        return lv

    def walk(k, skip_open, t):
        _t, o, h, l, cl = bars[k]
        if not skip_open and abs(o - st["last_bid"]) > 1e-12:
            tick(o, True, t)
        cur = o
        pts = (l, h, cl) if cl >= o else (h, l, cl)
        for tgt in pts:
            if not allpos:
                st["last_bid"] = cl
                return
            if tgt != cur:
                for q in levels(cur, tgt):
                    tick(q, False, t)
                    if not allpos:
                        break
                if allpos:
                    tick(tgt, False, t)
                cur = tgt
        st["last_bid"] = cl

    # ---------- indicator helpers on the M15 series ----------
    def ema(p, shift, j):
        a = 2.0 / (p + 1.0)
        s_ = shift + 3 * p
        e = C[j - s_]
        for i in range(s_ - 1, shift - 1, -1):
            e = a * C[j - i] + (1.0 - a) * e
        return e

    def mid(period, shift, j):
        a = j - shift - period + 1
        b = j - shift + 1
        return (max(H[a:b]) + min(L[a:b])) / 2.0

    def chop(j):
        s_ = sum(TR[j - 14:j])
        mx = max(H[j - 14:j])
        mn = min(L[j - 14:j])
        if mx - mn <= 0 or s_ <= 0:
            return 100.0
        return 100.0 * (math.log10(s_ / (mx - mn)) / math.log10(14.0))

    def at_risk_count():
        cnt = 0
        for m in range(4):
            for p in eng[m]:
                if (not p.sell and p.sl < p.entry) or (p.sell and (p.sl == 0 or p.sl > p.entry)):
                    cnt += 1
                    break
        return cnt

    def entries(j, bid, t):
        a1, a2 = ATR[j - 1], ATR[j - 2]
        chop_now = chop(j)
        if not (a1 > 0 and chop_now < chop_max):
            return
        if blk_h or blk_d:
            lt = _srv_local(t)
            if ((lt // 3600) % 24) in blk_h or ((lt // 86400 + 3) % 7) in blk_d:
                st["blocked_n"] += 1
                return
        ask = dgt(bid + spr)
        bid = dgt(bid)
        dist = sl_atr * a1
        lot = calc_lot2(dist, risk_base, ask, bid, True)
        adx = ADX[j] if ADX[j] is not None else 0.0
        at_risk = at_risk_count()
        c1, c2 = C[j - 1], C[j - 2]
        e50 = None

        def go(m, sell, tag):
            nonlocal at_risk
            if (sell and not c["allow_sell"]) or ((not sell) and not c["allow_buy"]):
                return
            price = bid if sell else ask
            sl = dgt(price + dist) if sell else dgt(price - dist)
            tp = dgt(price - tp_atr * a1) if sell else dgt(price + tp_atr * a1)
            q = open_pos(m, sell, lot, price, sl, tp, "BASE", bid, t, dist, None, adx, chop_now)
            if q:
                at_risk += 1
                st["base_n"] += 1
                st["base_lots"].append(q.lot0)
                st["base_dist"].append(dist)
                raw_risk = (q.lot0 * dist * CT) * 100.0 / bal if bal > 0 else 0.0
                if mode == "risk" and q.lot0 * dist * CT > bal * risk_base / 100.0 * 1.05:
                    st["forced_min"] += 1
                    st["risk_forced_sum"] += raw_risk

        # 1. Keltner
        if en[0] and at_risk < max_risk and not eng[0] and adx >= adx_min:
            sA = sum(ATR[j - 100:j]) / 100.0
            if a1 <= volcap * sA:
                e20_1, e20_2 = ema(20, 1, j), ema(20, 2, j)
                e50 = ema(50, 1, j)
                if c1 > e20_1 + 2.0 * a1 and c2 <= e20_2 + 2.0 * a2 and c1 > e50:
                    go(0, False, "KEL")
                elif c1 < e20_1 - 2.0 * a1 and c2 >= e20_2 - 2.0 * a2 and c1 < e50:
                    go(0, True, "KEL")
        # 2. Ichimoku
        if en[1] and at_risk < max_risk and not eng[1]:
            t1, k1 = mid(9, 1, j), mid(26, 1, j)
            t2, k2 = mid(9, 2, j), mid(26, 2, j)
            sa1 = (mid(9, 27, j) + mid(26, 27, j)) / 2.0
            sb1 = mid(52, 27, j)
            ctop, cbot = max(sa1, sb1), min(sa1, sb1)
            if t1 > k1 and t2 <= k2 and c1 > ctop:
                go(1, False, "ICH")
            elif t1 < k1 and t2 >= k2 and c1 < cbot:
                go(1, True, "ICH")
        # 3. Donchian 20
        if en[2] and at_risk < max_risk and not eng[2] and adx >= adx_min:
            if e50 is None:
                e50 = ema(50, 1, j)
            hi1, lo1 = max(H[j - 21:j - 1]), min(L[j - 21:j - 1])
            hi2, lo2 = max(H[j - 22:j - 2]), min(L[j - 22:j - 2])
            if c1 > hi1 and c2 <= hi2 and c1 > e50:
                go(2, False, "DON")
            elif c1 < lo1 and c2 >= lo2 and c1 < e50:
                go(2, True, "DON")
        # 4. MACD
        if en[3] and at_risk < max_risk and not eng[3] and adx >= adx_min:
            if e50 is None:
                e50 = ema(50, 1, j)
            m1, s1, m2, s2 = MACD[j - 1], SIG[j - 1], MACD[j - 2], SIG[j - 2]
            if m1 > s1 and m2 <= s2 and c1 > e50:
                go(3, False, "MAC")
            elif m1 < s1 and m2 >= s2 and c1 < e50:
                go(3, True, "MAC")

    # ---------- main loop ----------
    j0 = 0
    while j0 < n15 and T[j0] + 900 <= ws:
        j0 += 1
    st["last_bid"] = bars[B0[j0]][1] if j0 < n15 else 0.0
    for j in range(j0, n15):
        if T[j] > we:
            break
        k0 = B0[j]
        k1 = B1[j]
        t0 = bars[k0][0]
        if t0 > we:
            break
        mrec(t0)
        if j < MIN_BARS - 1:
            continue
        st["cur_atr"] = ATR[j - 1]
        st["cur_j"] = j
        bid0 = bars[k0][1]
        if allpos:
            tick(bid0, True, t0)
        else:
            st["last_bid"] = bid0
        if t0 >= ws and bal > 0:
            entries(j, bid0, t0)
            if allpos:
                acct(bid0, t0)
        if allpos:
            for k in range(k0, k1):
                if bars[k][0] > we:
                    break
                walk(k, k == k0, bars[k][0])
                if not allpos:
                    break
        if bal <= 0 and not allpos:
            st["wiped"] = True
            break

    # ---------- end of the window: close what is still open at the last price ----------
    last = st["last_bid"]
    n_open_end = len(allpos)
    for p in list(allpos):
        close_pos(p, p.vu, (last + spr) if p.sell else last, "END", st["last_t"])
    if mcur[0] is not None:
        months[mcur[0]]["end"] = bal
    st["min_eq"] = min(st["min_eq"], bal)

    R = Result()
    R.trades = trades
    R.curve = curve
    R.months = months
    R.final = bal
    R.capital = float(c["capital"])
    R.st = st
    R.n_open_end = n_open_end
    R.cfg = c
    R.ws, R.we = ws, we
    R.digits = digits
    return R


# ------------------------------- where does it lose -------------------------------

def entry_groups(R):
    """one row per ENTRY (base trade + its pyramid steps): when / how it was opened and its result in R and $"""
    base = {t.id: t for t in R.trades if t.kind == "BASE"}
    g = {}
    for t in R.trades:
        b = base.get(t.grp)
        if b is None:
            continue
        r = g.get(t.grp)
        if r is None:
            lt = _srv_local(b.t_open)
            r = g[t.grp] = dict(t=b.t_open, hour=(lt // 3600) % 24, wd=(lt // 86400 + 3) % 7, side=b.side,
                                eng=b.eng, adx=b.adx, chop=b.chop, pnl=0.0, risk=b.risk0)
        r["pnl"] += t.pnl
    for r in g.values():
        r["r"] = (r["pnl"] / r["risk"]) if r["risk"] > 0 else 0.0
    return list(g.values())


# ------------------------------- output -------------------------------

TRADE_COLS = ("id,engine,side,kind,open_time,close_time,entry,exit,lot,reason,pnl,r,balance_after,group,h4_adx,chop")


def trade_rows(R):
    rows = []
    for t in sorted(R.trades, key=lambda x: (x.t_close, x.id)):
        rows.append([t.id, ENGINE_NAMES[t.eng], t.side, t.kind, fmt_local(t.t_open), fmt_local(t.t_close),
                     "%.*f" % (R.digits, t.entry), "%.*f" % (R.digits, t.exit), "%g" % t.lot, t.reason,
                     "%.2f" % t.pnl, "%.2f" % t.r, "%.2f" % t.bal_after, t.grp, "%.1f" % t.adx, "%.1f" % t.chop])
    return rows


def summary_text(R):
    tr = R.trades
    w = [t for t in tr if t.pnl > 0]
    lo = [t for t in tr if t.pnl <= 0]
    gw = sum(t.pnl for t in w)
    gl = -sum(t.pnl for t in lo)
    st = R.st
    L = []
    L.append("QUAD-ASYMMETRIC-GOLD-SRV backtest  |  window (Tehran): %s -> %s" % (fmt_local(R.ws), fmt_local(R.we)))
    L.append("Starting capital : %10.2f $" % R.capital)
    L.append("FINAL BALANCE    : %10.2f $   (%+.2f $  =  %+.1f %%)" % (
        R.final, R.final - R.capital, (R.final - R.capital) * 100.0 / R.capital if R.capital else 0))
    L.append("Trades (each lot step counted once): %d   win %.1f%%   profit factor %s" % (
        len(tr), (len(w) * 100.0 / len(tr)) if tr else 0, ("%.2f" % (gw / gl)) if gl > 0 else "-"))
    L.append("Max drawdown (floating included): -%.2f $  /  -%.1f %%" % (st["dd"], st["dd_pct"]))
    L.append("Lowest equity: %.2f $   peak margin used: %.2f $   stop-outs: %d   orders refused (no margin): %d" % (
        st["min_eq"], st["peak_marg"], st["stopouts"], st["rejected"]))
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="QUAD-ASYMMETRIC-GOLD-SRV backtest")
    ap.add_argument("file", nargs="?")
    ap.add_argument("--capital", type=float, default=DEFAULTS["capital"])
    ap.add_argument("--from", dest="t_from")
    ap.add_argument("--to", dest="t_to")
    ap.add_argument("--offset", type=float)
    ap.add_argument("--dst", choices=["US", "EU", "none"])
    ap.add_argument("--spread", type=float, default=0.0)
    args = ap.parse_args()
    global SERVER_UTC_OFFSET, SERVER_DST
    if args.offset is not None:
        SERVER_UTC_OFFSET = args.offset
    if args.dst:
        SERVER_DST = "" if args.dst == "none" else args.dst
    path = args.file
    if not path:
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            path = filedialog.askopenfilename(title="Choose the candle file (CSV/TXT)",
                                              filetypes=[("CSV / TXT", "*.csv *.txt"), ("All files", "*.*")])
            root.destroy()
        except Exception:
            path = input("Path of the candle file: ").strip().strip('"')
    if not path:
        raise SystemExit("No file chosen")
    bars, digits, bad = read_bars(path)
    ws = parse_local(args.t_from) if args.t_from else bars[0][0]
    we = parse_local(args.t_to) if args.t_to else bars[-1][0]
    R = run(bars, digits, ws, we, dict(capital=args.capital, spread_pips=args.spread))
    text = summary_text(R)
    base = os.path.splitext(path)[0]
    with open(base + "_trades.csv", "w", encoding="utf-8-sig", newline="") as f:
        f.write(TRADE_COLS + "\n")
        for r in trade_rows(R):
            f.write(",".join(str(x) for x in r) + "\n")
    with open(base + "_summary.txt", "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
