#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Liquidity Levels Analyzer (流动性交易找点位引擎)
Based on derivatives microstructure:
  1. OKX / Hyperliquid / Binance public APIs: Perp & Spot volume, Funding Rate, OI, Basis, Orderbook Walls, 4H Klines
  2. Deribit public Options API (BTC/ETH): Call/Put OI Walls (Gamma suppression), Near-term Max Pain, ATM IV
  3. Estimated Liquidation Clusters (from Volume-Profile entry zones x common leverage tiers) + Swing BSL/SSL + VWAP
  4. Resonance Clustering & Asymmetric Execution / Logic Stop-Loss Output

100% free public APIs (no API key required). Optional COINGLASS_API_KEY hook reserved for future upgrade.
"""

import io
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone

# Ensure UTF-8 output on Windows consoles
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
CONFIG_PATH = os.path.join(SKILL_DIR, "config.json")

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LiquidityLevelsSkill/1.0"


def http_get_json(url, timeout=12, headers=None):
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_post_json(url, payload, timeout=12):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fmt_price(p):
    if p is None:
        return "N/A"
    if p >= 1000:
        return f"{p:,.1f}"
    if p >= 10:
        return f"{p:,.3f}"
    return f"{p:,.4f}"


def fmt_usd(v):
    if v is None:
        return "N/A"
    av = abs(v)
    sign = "-" if v < 0 else ""
    if av >= 1e9:
        return f"{sign}${av/1e9:.2f}B"
    if av >= 1e6:
        return f"{sign}${av/1e6:.2f}M"
    if av >= 1e3:
        return f"{sign}${av/1e3:.1f}K"
    return f"{sign}${av:.0f}"


# ============================================================
# 1. Exchange Data Fetchers (OKX primary, Hyperliquid/Binance supplement)
# ============================================================

def fetch_okx_market(symbol):
    """Fetch perp & spot ticker, funding, OI, orderbook, and 4H klines from OKX."""
    sym = symbol.upper()
    swap_id = f"{sym}-USDT-SWAP"
    spot_id = f"{sym}-USDT"
    out = {"exchange": "OKX", "symbol": sym, "swap_id": swap_id, "spot_id": spot_id}

    # Swap ticker
    try:
        t = http_get_json(f"https://www.okx.com/api/v5/market/ticker?instId={swap_id}")
        if t.get("code") == "0" and t.get("data"):
            d = t["data"][0]
            out["perp_price"] = float(d["last"])
            out["perp_vol_24h_usd"] = float(d.get("volCcy24h") or 0) * out["perp_price"]
            out["high_24h"] = float(d["high24h"])
            out["low_24h"] = float(d["low24h"])
            open24 = float(d["open24h"])
            out["chg_24h_pct"] = (out["perp_price"] - open24) / open24 * 100 if open24 else 0.0
    except Exception as e:
        out["swap_err"] = str(e)

    # Spot ticker
    try:
        ts = http_get_json(f"https://www.okx.com/api/v5/market/ticker?instId={spot_id}")
        if ts.get("code") == "0" and ts.get("data"):
            d = ts["data"][0]
            out["spot_price"] = float(d["last"])
            out["spot_vol_24h_usd"] = float(d.get("volCcy24h") or 0)
    except Exception:
        out["spot_price"] = None
        out["spot_vol_24h_usd"] = None

    # Funding rate
    try:
        fr = http_get_json(f"https://www.okx.com/api/v5/public/funding-rate?instId={swap_id}")
        if fr.get("code") == "0" and fr.get("data"):
            d = fr["data"][0]
            out["funding_rate"] = float(d["fundingRate"])
            out["next_funding_rate"] = float(d["nextFundingRate"]) if d.get("nextFundingRate") else None
    except Exception:
        out["funding_rate"] = None

    # Open Interest
    try:
        oi = http_get_json(f"https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId={swap_id}")
        if oi.get("code") == "0" and oi.get("data"):
            d = oi["data"][0]
            # oiUsd is available in OKX v5
            if d.get("oiUsd"):
                out["oi_usd"] = float(d["oiUsd"])
            elif d.get("oiCcy") and out.get("perp_price"):
                out["oi_usd"] = float(d["oiCcy"]) * out["perp_price"]
    except Exception:
        out["oi_usd"] = None

    # Orderbook (deep 400 levels)
    try:
        bk = http_get_json(f"https://www.okx.com/api/v5/market/books?instId={swap_id}&sz=400")
        if bk.get("code") == "0" and bk.get("data"):
            d = bk["data"][0]
            # Need contract face value (ctVal) to convert contracts -> USD
            ct_val = 1.0
            try:
                inst = http_get_json(f"https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId={swap_id}")
                if inst.get("code") == "0" and inst.get("data"):
                    ct_val = float(inst["data"][0].get("ctVal") or 1.0)
            except Exception:
                pass
            out["ct_val"] = ct_val
            out["bids"] = [(float(x[0]), float(x[1]) * ct_val * float(x[0])) for x in d.get("bids", [])]
            out["asks"] = [(float(x[0]), float(x[1]) * ct_val * float(x[0])) for x in d.get("asks", [])]
    except Exception:
        out["bids"] = []
        out["asks"] = []

    # 4H Klines (120 bars = 20 days)
    try:
        kl = http_get_json(f"https://www.okx.com/api/v5/market/candles?instId={swap_id}&bar=4H&limit=120")
        if kl.get("code") == "0" and kl.get("data"):
            # OKX returns newest first; reverse to chronological
            candles = []
            for row in reversed(kl["data"]):
                # [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
                candles.append({
                    "ts": int(row[0]),
                    "o": float(row[1]),
                    "h": float(row[2]),
                    "l": float(row[3]),
                    "c": float(row[4]),
                    "vol_usd": float(row[7]),
                })
            out["klines_4h"] = candles
    except Exception:
        out["klines_4h"] = []

    return out


def fetch_hyperliquid_supplement(symbol):
    """Fetch Hyperliquid perp OI, funding, volume (especially important for HYPE)."""
    sym = symbol.upper()
    try:
        res = http_post_json("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs"})
        if not isinstance(res, list) or len(res) < 2:
            return None
        universe = res[0].get("universe", [])
        ctxs = res[1]
        for idx, meta in enumerate(universe):
            if meta.get("name", "").upper() == sym:
                ctx = ctxs[idx]
                mark = float(ctx.get("markPx") or 0)
                oi_coin = float(ctx.get("openInterest") or 0)
                return {
                    "hl_mark_price": mark,
                    "hl_oi_usd": oi_coin * mark,
                    "hl_vol_24h_usd": float(ctx.get("dayNtlVlm") or 0),
                    "hl_funding_1h": float(ctx.get("funding") or 0),
                    "hl_funding_8h_equiv": float(ctx.get("funding") or 0) * 8,
                }
    except Exception:
        return None
    return None


def fetch_binance_supplement(symbol):
    """Fetch Binance Futures OI & 24h perp/spot vol for cross-exchange context (BTC, UNI, etc.)."""
    sym = f"{symbol.upper()}USDT"
    out = {}
    try:
        t = http_get_json(f"https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={sym}", timeout=8)
        out["bn_perp_vol_24h_usd"] = float(t.get("quoteVolume") or 0)
        mark = float(t.get("lastPrice") or 0)
        oi = http_get_json(f"https://fapi.binance.com/fapi/v1/openInterest?symbol={sym}", timeout=8)
        out["bn_oi_usd"] = float(oi.get("openInterest") or 0) * mark
    except Exception:
        pass
    try:
        ts = http_get_json(f"https://api.binance.com/api/v3/ticker/24hr?symbol={sym}", timeout=8)
        out["bn_spot_vol_24h_usd"] = float(ts.get("quoteVolume") or 0)
    except Exception:
        pass
    return out if out else None


# ============================================================
# 2. Deribit Options Analyzer (BTC / ETH Gamma Walls & Max Pain)
# ============================================================

def fetch_deribit_options(symbol):
    """Fetch full Deribit options book summary for BTC or ETH (free public API)."""
    sym = symbol.upper()
    if sym not in ("BTC", "ETH"):
        return None
    try:
        res = http_get_json(
            f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={sym}&kind=option",
            timeout=15,
        )
        items = res.get("result", [])
        if not items:
            return None
    except Exception as e:
        return {"error": str(e)}

    now = datetime.now(timezone.utc)
    spot = None
    call_oi_by_strike = defaultdict(float)
    put_oi_by_strike = defaultdict(float)
    expiry_oi = defaultdict(float)
    expiry_contracts = defaultdict(list)
    atm_ivs = []

    for it in items:
        oi = float(it.get("open_interest") or 0)
        if oi <= 0:
            continue
        u_px = it.get("underlying_price")
        if u_px and spot is None:
            spot = float(u_px)
        name = it.get("instrument_name", "")
        parts = name.split("-")
        if len(parts) != 4:
            continue
        _, exp_str, strike_str, cp = parts
        try:
            strike = float(strike_str)
            exp_dt = datetime.strptime(exp_str, "%d%b%y").replace(tzinfo=timezone.utc)
        except Exception:
            continue

        dte = max((exp_dt - now).total_seconds() / 86400.0, 0.1)
        # Weight nearer-term options higher for Gamma impact (within 45 days)
        gamma_weight = 1.0 / math.sqrt(max(dte, 1.0)) if dte <= 60 else 0.15

        if cp == "C":
            call_oi_by_strike[strike] += oi * gamma_weight
        elif cp == "P":
            put_oi_by_strike[strike] += oi * gamma_weight

        if 1.0 <= dte <= 35.0:
            expiry_oi[exp_str] += oi
            expiry_contracts[exp_str].append((strike, cp, oi))

        mark_iv = it.get("mark_iv")
        if mark_iv and u_px and abs(strike - float(u_px)) / float(u_px) <= 0.03 and 5 <= dte <= 35:
            atm_ivs.append(float(mark_iv))

    if not spot:
        return None

    # Top Call Walls above spot (within +25%)
    call_walls = [
        (k, v) for k, v in call_oi_by_strike.items() if spot * 1.003 <= k <= spot * 1.25
    ]
    call_walls.sort(key=lambda x: x[1], reverse=True)

    # Top Put Walls below spot (within -25%)
    put_walls = [
        (k, v) for k, v in put_oi_by_strike.items() if spot * 0.75 <= k <= spot * 0.997
    ]
    put_walls.sort(key=lambda x: x[1], reverse=True)

    # Max Pain for largest near-term expiry (1-35 DTE)
    max_pain = None
    major_exp = None
    if expiry_oi:
        major_exp = max(expiry_oi.items(), key=lambda x: x[1])[0]
        contracts = expiry_contracts[major_exp]
        strikes = sorted({c[0] for c in contracts if spot * 0.7 <= c[0] <= spot * 1.3})
        best_pain = None
        for test_px in strikes:
            pain = 0.0
            for k, cp, oi in contracts:
                if cp == "C" and test_px > k:
                    pain += (test_px - k) * oi
                elif cp == "P" and test_px < k:
                    pain += (k - test_px) * oi
            if best_pain is None or pain < best_pain:
                best_pain = pain
                max_pain = test_px

    atm_iv = sum(atm_ivs) / len(atm_ivs) if atm_ivs else None

    return {
        "spot": spot,
        "call_walls": call_walls[:4],
        "put_walls": put_walls[:4],
        "major_expiry": major_exp,
        "max_pain": max_pain,
        "atm_iv": atm_iv,
    }


# ============================================================
# 3. Liquidity Pool & Signal Computations
# ============================================================

def compute_vwap_and_emas(klines):
    if not klines:
        return {}
    # 7-day VWAP (42 x 4H bars)
    recent = klines[-42:]
    num = sum(((c["h"] + c["l"] + c["c"]) / 3.0) * c["vol_usd"] for c in recent)
    den = sum(c["vol_usd"] for c in recent)
    vwap_7d = num / den if den > 0 else recent[-1]["c"]

    closes = [c["c"] for c in klines]

    def ema(vals, period):
        if len(vals) < period:
            return None
        k = 2.0 / (period + 1)
        e = sum(vals[:period]) / period
        for v in vals[period:]:
            e = v * k + e * (1 - k)
        return e

    return {
        "vwap_7d": vwap_7d,
        "ema20_4h": ema(closes, 20),
        "ema50_4h": ema(closes, 50),
    }


def detect_swing_liquidity(klines, current_price):
    """Detect untouched swing highs (BSL) and swing lows (SSL) on 4H candles."""
    bsl = []
    ssl = []
    n = len(klines)
    if n < 10:
        return bsl, ssl

    window = 3
    for i in range(window, n - window):
        h = klines[i]["h"]
        l = klines[i]["l"]
        if all(h >= klines[j]["h"] for j in range(i - window, i + window + 1)):
            # Check if still mostly untouched above current price
            if h > current_price * 1.003:
                later_max = max(k["h"] for k in klines[i + 1 :])
                if later_max <= h * 1.004:
                    bsl.append((h, klines[i]["vol_usd"]))
        if all(l <= klines[j]["l"] for j in range(i - window, i + window + 1)):
            if l < current_price * 0.997:
                later_min = min(k["l"] for k in klines[i + 1 :])
                if later_min >= l * 0.996:
                    ssl.append((l, klines[i]["vol_usd"]))

    return bsl, ssl


def estimate_liquidation_clusters(klines, current_price, total_oi_usd, is_btc=True):
    """
    Estimate liquidation pools from recent 4H Volume Profile anchor nodes x leverage tiers
    (50x ~1.9%, 25x ~3.8%, 20x ~4.8%, 10x ~9.2%).
    Returns (up_clusters, down_clusters, asymmetry_dict).
    """
    if not klines:
        return [], [], {}

    # Use last 60 4H bars (~10 days) for active leveraged positions
    recent = klines[-60:]
    step_pct = 0.004 if is_btc else 0.008
    bucket_size = current_price * step_pct

    # Build volume profile nodes
    vp = defaultdict(float)
    total_vol = 0.0
    for idx, c in enumerate(recent):
        # Recency weight: newer positions more likely still open
        recency = 0.4 + 0.6 * (idx / max(len(recent) - 1, 1))
        typical = (c["h"] + c["l"] + c["c"]) / 3.0
        b = round(typical / bucket_size) * bucket_size
        w_vol = c["vol_usd"] * recency
        vp[b] += w_vol
        total_vol += w_vol

    if total_vol <= 0:
        return [], [], {}

    # Project liquidation prices from top 15 volume nodes
    top_nodes = sorted(vp.items(), key=lambda x: x[1], reverse=True)[:15]
    # Leverage tiers: (leverage, liq_distance_pct, weight)
    tiers = [
        (50, 0.019, 0.25),
        (25, 0.038, 0.35),
        (20, 0.048, 0.20),
        (10, 0.092, 0.20),
    ]

    liq_up = defaultdict(float)
    liq_down = defaultdict(float)
    oi_scale = total_oi_usd if total_oi_usd else total_vol * 0.15

    for node_px, node_vol in top_nodes:
        share = node_vol / total_vol
        for lev, dist, w in tiers:
            # Shorts entered at node_px liquidate above
            short_liq = node_px * (1.0 + dist)
            if current_price * 1.004 <= short_liq <= current_price * 1.18:
                b = round(short_liq / bucket_size) * bucket_size
                liq_up[b] += share * w * oi_scale * 0.5

            # Longs entered at node_px liquidate below
            long_liq = node_px * (1.0 - dist)
            if current_price * 0.82 <= long_liq <= current_price * 0.996:
                b = round(long_liq / bucket_size) * bucket_size
                liq_down[b] += share * w * oi_scale * 0.5

    # Compute ±3% and ±6% asymmetry
    up_3 = sum(v for k, v in liq_up.items() if k <= current_price * 1.03)
    dn_3 = sum(v for k, v in liq_down.items() if k >= current_price * 0.97)
    up_6 = sum(v for k, v in liq_up.items() if k <= current_price * 1.06)
    dn_6 = sum(v for k, v in liq_down.items() if k >= current_price * 0.94)

    up_top = sorted(liq_up.items(), key=lambda x: x[1], reverse=True)[:6]
    dn_top = sorted(liq_down.items(), key=lambda x: x[1], reverse=True)[:6]

    asym = {
        "up_3pct_est": up_3,
        "dn_3pct_est": dn_3,
        "up_6pct_est": up_6,
        "dn_6pct_est": dn_6,
    }
    return up_top, dn_top, asym


def detect_orderbook_walls(bids, asks, current_price, is_btc=True):
    """Aggregate orderbook into buckets and flag outlier bid/ask walls + ±2% depth."""
    if not bids or not asks:
        return [], [], 0.0, 0.0

    bid_depth_2pct = sum(usd for px, usd in bids if px >= current_price * 0.98)
    ask_depth_2pct = sum(usd for px, usd in asks if px <= current_price * 1.02)

    bucket_pct = 0.003 if is_btc else 0.006
    bsize = current_price * bucket_pct

    ask_b = defaultdict(float)
    for px, usd in asks:
        if px <= current_price * 1.08:
            k = round(px / bsize) * bsize
            ask_b[k] += usd

    bid_b = defaultdict(float)
    for px, usd in bids:
        if px >= current_price * 0.92:
            k = round(px / bsize) * bsize
            bid_b[k] += usd

    def top_walls(bdict):
        if not bdict:
            return []
        avg = sum(bdict.values()) / len(bdict)
        walls = [(k, v) for k, v in bdict.items() if v >= avg * 1.8]
        walls.sort(key=lambda x: x[1], reverse=True)
        return walls[:3]

    return top_walls(ask_b), top_walls(bid_b), bid_depth_2pct, ask_depth_2pct


def cluster_resonance_levels(candidates, current_price, is_btc=True, max_levels=5):
    """
    Merge nearby signal levels into resonance zones.
    candidates: list of (price, category, usd_val_or_None, weight)
    Independent categories count toward resonance stars (1~3 stars).
    """
    if not candidates:
        return []
    tol_pct = 0.007 if is_btc else 0.014
    candidates_sorted = sorted(candidates, key=lambda x: x[0])

    clusters = []
    for px, cat, usd_val, w in candidates_sorted:
        placed = False
        for cl in clusters:
            if abs(px - cl["px"]) / cl["px"] <= tol_pct:
                tot_w = cl["w"] + w
                cl["px"] = (cl["px"] * cl["w"] + px * w) / tot_w
                cl["w"] = tot_w
                if cat in cl["cats"]:
                    if usd_val is not None:
                        cl["cats"][cat] = (cl["cats"][cat] or 0.0) + usd_val
                else:
                    cl["cats"][cat] = usd_val
                placed = True
                break
        if not placed:
            clusters.append({"px": px, "w": w, "cats": {cat: usd_val}})

    for cl in clusters:
        tags = []
        for cat, val in cl["cats"].items():
            tags.append(f"{cat}({fmt_usd(val)})" if val is not None else cat)
        cl["tags"] = tags
        cl["n_cats"] = len(cl["cats"])
        cl["score"] = cl["n_cats"] * 10 + cl["w"]
        cl["dist_pct"] = (cl["px"] - current_price) / current_price * 100

    top = sorted(clusters, key=lambda x: x["score"], reverse=True)[:max_levels]
    return top


# ============================================================
# 4. Full Symbol Analysis & Report Formatting
# ============================================================

def analyze_symbol(symbol):
    sym = symbol.upper()
    is_btc = sym in ("BTC", "ETH")

    okx = fetch_okx_market(sym)
    hl = fetch_hyperliquid_supplement(sym)
    bn = fetch_binance_supplement(sym)
    opts = fetch_deribit_options(sym)

    price = okx.get("perp_price") or (hl.get("hl_mark_price") if hl else None)
    if not price:
        return {"symbol": sym, "error": f"Failed to fetch live price for {sym}"}

    # Combine cross-exchange OI & volume for better context
    total_oi = (okx.get("oi_usd") or 0) + (hl.get("hl_oi_usd") or 0 if hl else 0) + (bn.get("bn_oi_usd") or 0 if bn else 0)
    total_perp_vol = (okx.get("perp_vol_24h_usd") or 0) + (hl.get("hl_vol_24h_usd") or 0 if hl else 0) + (bn.get("bn_perp_vol_24h_usd") or 0 if bn else 0)
    total_spot_vol = (okx.get("spot_vol_24h_usd") or 0) + (bn.get("bn_spot_vol_24h_usd") or 0 if bn else 0)
    perp_spot_ratio = (total_perp_vol / total_spot_vol) if total_spot_vol > 0 else None

    spot_px = okx.get("spot_price")
    basis_pct = ((price - spot_px) / spot_px * 100) if spot_px else None

    klines = okx.get("klines_4h", [])
    tech = compute_vwap_and_emas(klines)
    bsl, ssl = detect_swing_liquidity(klines, price)
    liq_up, liq_dn, asym = estimate_liquidation_clusters(klines, price, total_oi, is_btc=is_btc)
    ask_walls, bid_walls, bid_d2, ask_d2 = detect_orderbook_walls(okx.get("bids", []), okx.get("asks", []), price, is_btc=is_btc)

    # Collect upside & downside candidate signals
    up_cands = []
    dn_cands = []

    for px, val in liq_up:
        up_cands.append((px, "估算空头清算池", val, 3.0))
    for px, val in liq_dn:
        dn_cands.append((px, "估算多头清算池", val, 3.0))

    for px, _ in bsl:
        up_cands.append((px, "4H前高流动性(BSL)", None, 2.2))
    for px, _ in ssl:
        dn_cands.append((px, "4H前低流动性(SSL)", None, 2.2))

    for px, usd in ask_walls:
        up_cands.append((px, "OKX盘口卖墙", usd, 2.0))
    for px, usd in bid_walls:
        dn_cands.append((px, "OKX盘口买墙", usd, 2.0))

    if opts and not opts.get("error"):
        for k, _ in opts.get("call_walls", []):
            up_cands.append((k, "Deribit期权Call Wall(Gamma压制)", None, 3.5))
        for k, _ in opts.get("put_walls", []):
            dn_cands.append((k, "Deribit期权Put Wall(期权支撑)", None, 3.5))

    # Strict directional filter so cross-exchange spot/perp spread never misplaces a level
    up_cands = [c for c in up_cands if c[0] > price * 1.003]
    dn_cands = [c for c in dn_cands if c[0] < price * 0.997]

    up_zones = sorted(cluster_resonance_levels(up_cands, price, is_btc=is_btc, max_levels=5), key=lambda x: x["px"], reverse=True)
    dn_zones = sorted(cluster_resonance_levels(dn_cands, price, is_btc=is_btc, max_levels=5), key=lambda x: x["px"], reverse=True)

    # Suitability & regime assessment (with extreme-volatility circuit breaker)
    notes = []
    score = 50
    circuit_breaker = False

    if perp_spot_ratio is not None:
        if perp_spot_ratio >= 5.0:
            score += 20
            notes.append(f"合约/现货成交比 {perp_spot_ratio:.1f}x（合约清算主导，适合吃流动性）")
        elif perp_spot_ratio >= 2.5:
            score += 10
            notes.append(f"合约/现货成交比 {perp_spot_ratio:.1f}x（衍生品活跃度中等）")
        else:
            score -= 10
            notes.append(f"合约/现货成交比 {perp_spot_ratio:.1f}x（现货主导，防单边趋势碾压）")

    depth_2pct = bid_d2 + ask_d2
    if depth_2pct >= 5e6:
        score += 15
    elif depth_2pct < 5e5:
        score -= 20
        notes.append(f"OKX ±2%盘口深度仅 {fmt_usd(depth_2pct)}（流动性偏薄，警惕画门/插针失真）")

    chg_24h = okx.get("chg_24h_pct")
    vwap_7d = tech.get("vwap_7d")
    vwap_dev_pct = ((price - vwap_7d) / vwap_7d * 100) if vwap_7d else 0.0
    iv = opts.get("atm_iv") if (opts and not opts.get("error")) else None

    # 1) Extreme panic / crash circuit breaker (IV >= 85% or |24h| >= 8%)
    if iv is not None:
        if iv >= 85.0:
            score -= 40
            circuit_breaker = True
            notes.append(f"🚨 熔断预警: Deribit ATM IV={iv:.1f}% (≥85% 极端恐慌/去杠杆期)，普通双边接针极易被穿透，建议暂停逆势接单！")
        elif iv >= 70.0:
            score -= 15
            notes.append(f"⚠️ 高波动警戒: Deribit ATM IV={iv:.1f}% (70%~85%)，务必减半仓位并放宽止损")
        elif iv < 42.0:
            notes.append(f"Deribit ATM IV={iv:.1f}%（波动率偏压缩，注意变盘放量风险）")
        else:
            notes.append(f"Deribit ATM IV={iv:.1f}%（波动率正常，区间振幅充足）")

    if chg_24h is not None and abs(chg_24h) >= 8.0:
        score -= 30
        circuit_breaker = True
        notes.append(f"🚨 单边剧烈波动: 24h 涨跌幅 {chg_24h:+.2f}% (≥8%)，旧区间已失效，切勿逆势硬接飞刀！")

    # 2) Trend / VWAP deviation asymmetric filter
    fr = okx.get("funding_rate")
    bias_hint = "中性双边区间博弈（上沿分档空 / 下沿分档多）"
    if circuit_breaker and vwap_dev_pct <= -5.0:
        bias_hint = "🚨 极端下行熔断：禁止下方逆势接多！仅建议纯空仓观望，或极轻仓等反弹至上方清算池/Call Wall做空（待 IV<70% 且企稳再恢复双边）"
    elif circuit_breaker and vwap_dev_pct >= 5.0:
        bias_hint = "🚨 极端上行熔断：禁止上方逆势摸顶做空！仅建议纯空仓观望，或等回踩下方支撑池轻仓做多"
    elif vwap_dev_pct <= -5.0 and (chg_24h is not None and chg_24h <= -3.0):
        score -= 10
        bias_hint = f"偏空非对称过滤（现价低于 7D VWAP {vwap_dev_pct:.1f}%）：下方慎接飞刀，优先等反弹至上方空头清算池/阻力区做空"
    elif vwap_dev_pct >= 5.0 and (chg_24h is not None and chg_24h >= 3.0):
        score -= 10
        bias_hint = f"偏多非对称过滤（现价高于 7D VWAP +{vwap_dev_pct:.1f}%）：上方慎逆势摸顶，优先回踩下方支撑池做多"
    elif fr is not None:
        if fr > 0.0003:
            bias_hint = "多头费率偏高（下方多头清算池更肥，优先逢高在上方清算池/期权墙空，下方慎接飞刀）"
        elif fr < -0.0002:
            bias_hint = "负费率空头拥挤（上方空头挤压风险大，优先在下方清算池接多，上方慎盲目摸顶）"

    if asym.get("dn_6pct_est", 0) > asym.get("up_6pct_est", 0) * 1.4:
        notes.append("±6%估算清算不对称：下方多头池更厚，警惕向下扫流动性")
    elif asym.get("up_6pct_est", 0) > asym.get("dn_6pct_est", 0) * 1.4:
        notes.append("±6%估算清算不对称：上方空头池更厚，警惕向上轧空扫流动性")

    score = max(0, min(100, score))
    if circuit_breaker:
        suitability = "极端熔断/暂停双边 🚨"
    elif score >= 70:
        suitability = "高适配 ✅"
    elif score >= 45:
        suitability = "中等适配 ⚠️"
    else:
        suitability = "低适配/慎用 ❌"

    return {
        "symbol": sym,
        "price": price,
        "spot_price": spot_px,
        "chg_24h_pct": okx.get("chg_24h_pct"),
        "basis_pct": basis_pct,
        "funding_rate_okx": fr,
        "hl": hl,
        "total_oi_usd": total_oi,
        "okx_oi_usd": okx.get("oi_usd"),
        "perp_spot_ratio": perp_spot_ratio,
        "depth_2pct_usd": depth_2pct,
        "tech": tech,
        "options": opts,
        "asym": asym,
        "up_zones": up_zones,
        "dn_zones": dn_zones,
        "suitability": suitability,
        "score": score,
        "bias_hint": bias_hint,
        "notes": notes,
    }


def print_report(r):
    if r.get("error"):
        print(f"\n=== {r['symbol']} 错误: {r['error']} ===")
        return

    sym = r["symbol"]
    px = r["price"]
    chg = r.get("chg_24h_pct")
    chg_s = f"{chg:+.2f}%" if chg is not None else "N/A"
    fr = r.get("funding_rate_okx")
    fr_s = f"{fr*100:+.4f}%/8h" if fr is not None else "N/A"
    basis = r.get("basis_pct")
    basis_s = f"{basis:+.3f}%" if basis is not None else "N/A"
    ratio = r.get("perp_spot_ratio")
    ratio_s = f"{ratio:.2f}x" if ratio is not None else "N/A"

    print("=" * 72)
    print(f"【{sym} 流动性点位报告】 现价: ${fmt_price(px)} ({chg_s}) | 适配度: {r['suitability']} ({r['score']}分)")
    print("-" * 72)
    print(f"• 微观结构: 跨所OI={fmt_usd(r['total_oi_usd'])} (OKX={fmt_usd(r['okx_oi_usd'])}) | 合约/现货比={ratio_s}")
    hl = r.get("hl")
    if hl:
        print(f"• Hyperliquid补充: OI={fmt_usd(hl['hl_oi_usd'])} | 24h量={fmt_usd(hl['hl_vol_24h_usd'])} | 8h等效费率={hl['hl_funding_8h_equiv']*100:+.4f}%")
    print(f"• 资金费率(OKX): {fr_s} | 期现基差: {basis_s} | OKX ±2%盘口深度: {fmt_usd(r['depth_2pct_usd'])}")

    tech = r.get("tech", {})
    if tech.get("vwap_7d"):
        print(f"• 成本锚点: 7D VWAP=${fmt_price(tech['vwap_7d'])} | 4H EMA20=${fmt_price(tech.get('ema20_4h'))} | EMA50=${fmt_price(tech.get('ema50_4h'))}")

    opts = r.get("options")
    if opts and not opts.get("error"):
        mp = fmt_price(opts.get("max_pain"))
        iv = f"{opts['atm_iv']:.1f}%" if opts.get("atm_iv") else "N/A"
        print(f"• Deribit期权: 近月主到期({opts.get('major_expiry')}) MaxPain=${mp} | ATM IV={iv}")

    asym = r.get("asym", {})
    if asym:
        print(
            f"• 估算爆仓不对称: +3%空头={fmt_usd(asym['up_3pct_est'])} vs -3%多头={fmt_usd(asym['dn_3pct_est'])} | "
            f"+6%空头={fmt_usd(asym['up_6pct_est'])} vs -6%多头={fmt_usd(asym['dn_6pct_est'])}"
        )

    print("\n▲ 上方流动性池（空头爆仓 / 阻力 / 多单止盈 / 空单分档埋伏区）:")
    if not r["up_zones"]:
        print("  (暂无显著上方流动性池)")
    for z in r["up_zones"]:
        stars = "★" * min(len(z["tags"]), 3)
        print(f"  ${fmt_price(z['px']):>10} ({z['dist_pct']:+5.2f}%)  {stars:<3}  {' + '.join(z['tags'])}")

    print(f"\n  >>> 当前价格: *${fmt_price(px)} <<<\n")

    print("▼ 下方流动性池（多头爆仓 / 支撑 / 空单止盈 / 多单分档埋伏区）:")
    if not r["dn_zones"]:
        print("  (暂无显著下方流动性池)")
    for z in r["dn_zones"]:
        stars = "★" * min(len(z["tags"]), 3)
        print(f"  ${fmt_price(z['px']):>10} ({z['dist_pct']:+5.2f}%)  {stars:<3}  {' + '.join(z['tags'])}")

    print("\n• 执行与风控提示:")
    print(f"  - 方向偏好: {r['bias_hint']}")
    for n in r["notes"]:
        print(f"  - 盘面观察: {n}")
    print("  - 逻辑止损提醒: 若放量有效突破最外层共振区(如Call/Put Wall)且现货基差/资金流同步转单边，立即按逻辑止损，切勿无底线扛单。")
    print(f"SUMMARY: {sym} ${fmt_price(px)} | {r['suitability']} | TopUp={fmt_price(r['up_zones'][-1]['px']) if r['up_zones'] else 'N/A'} | TopDn={fmt_price(r['dn_zones'][0]['px']) if r['dn_zones'] else 'N/A'}")


def main():
    symbols = []
    if len(sys.argv) > 1:
        symbols = [s.strip().upper() for s in sys.argv[1:] if s.strip()]
    elif os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
            symbols = cfg.get("symbols", ["BTC", "HYPE", "UNI"])
    else:
        symbols = ["BTC", "HYPE", "UNI"]

    print(f"分析时间 (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}")
    for sym in symbols:
        res = analyze_symbol(sym)
        print_report(res)


if __name__ == "__main__":
    main()
