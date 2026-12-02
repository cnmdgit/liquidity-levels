#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OKX Demo Trading (模拟盘) Execution Script for Liquidity Levels Strategy.

SAFETY GUARANTEES:
  1. Hardcodes header `x-simulated-trading: 1` on EVERY request (cannot touch live funds).
  2. Reads ONLY `OKX_DEMO_API_KEY`, `OKX_DEMO_API_SECRET`, `OKX_DEMO_PASSPHRASE`.
  3. Supports `--dry-run` on order commands to preview exact contract counts & tick rounding.
  4. Uses only Python standard library (zero pip dependencies).
"""

import argparse
import base64
import hashlib
import hmac
import io
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN

if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

OKX_BASE_URL = "https://www.okx.com"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OKXDemoTrader/1.0"


def get_demo_creds():
    # 1. Prefer Windows DPAPI encrypted file if present
    try:
        from setup_demo_creds import load_encrypted_creds
        creds = load_encrypted_creds()
        if creds and all(creds):
            return creds
    except Exception:
        pass

    # 2. Fallback to environment variables
    api_key = os.environ.get("OKX_DEMO_API_KEY", "").strip()
    secret = os.environ.get("OKX_DEMO_API_SECRET", "").strip()
    passphrase = os.environ.get("OKX_DEMO_PASSPHRASE", "").strip()
    if not (api_key and secret and passphrase):
        print(
            "错误: 未检测到 OKX 模拟盘凭证。\n"
            "请运行本地加密表单输入:\n"
            '  python scripts/setup_demo_creds.py\n'
            "或在 PowerShell 设置环境变量 OKX_DEMO_API_KEY / OKX_DEMO_API_SECRET / OKX_DEMO_PASSPHRASE。",
            file=sys.stderr,
        )
        sys.exit(1)
    return api_key, secret, passphrase


def okx_request(method, path, body=None, auth=True):
    method = method.upper()
    body_str = json.dumps(body, separators=(",", ":")) if body is not None else ""
    url = OKX_BASE_URL + path

    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "x-simulated-trading": "1",  # HARDCODED DEMO TRADING ONLY
    }

    if auth:
        api_key, secret, passphrase = get_demo_creds()
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        prehash = f"{ts}{method}{path}{body_str}"
        sig = base64.b64encode(
            hmac.new(secret.encode("utf-8"), prehash.encode("utf-8"), hashlib.sha256).digest()
        ).decode("utf-8")
        headers.update({
            "OK-ACCESS-KEY": api_key,
            "OK-ACCESS-SIGN": sig,
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": passphrase,
        })

    data = body_str.encode("utf-8") if body_str else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        try:
            return json.loads(err_body)
        except Exception:
            return {"code": str(e.code), "msg": err_body, "data": []}
    except Exception as e:
        return {"code": "-1", "msg": str(e), "data": []}


def round_step(value, step_str):
    d_val = Decimal(str(value))
    d_step = Decimal(str(step_str))
    quantized = (d_val / d_step).to_integral_value(rounding=ROUND_DOWN) * d_step
    return format(quantized.normalize(), "f")


def fetch_instrument_spec(symbol):
    inst_id = f"{symbol.upper()}-USDT-SWAP"
    res = okx_request("GET", f"/api/v5/public/instruments?instType=SWAP&instId={inst_id}", auth=False)
    if res.get("code") != "0" or not res.get("data"):
        raise RuntimeError(
            f"OKX 模拟盘未上线 {inst_id}（原因: {res.get('msg')}）。"
            f"可运行 `python okx_demo_trade.py pairs --filter {symbol.upper()}` 检查模拟盘支持的合约。"
        )
    d = res["data"][0]
    return {
        "instId": inst_id,
        "ctVal": float(d["ctVal"]),
        "lotSz": d["lotSz"],
        "minSz": float(d["minSz"]),
        "tickSz": d["tickSz"],
    }


def calc_contract_sz(usdt_notional, price, spec):
    raw_contracts = usdt_notional / (price * spec["ctVal"])
    sz_str = round_step(raw_contracts, spec["lotSz"])
    sz_float = float(sz_str)
    if sz_float < spec["minSz"]:
        raise ValueError(
            f"名义金额 ${usdt_notional} 在价格 ${price} 下换算为 {sz_str} 张，"
            f"低于最小下单量 {spec['minSz']} 张 (每张面值={spec['ctVal']} 币，约 ${spec['minSz']*spec['ctVal']*price:.2f})。"
        )
    actual_usdt = sz_float * spec["ctVal"] * price
    return sz_str, actual_usdt


# ============================================================
# Subcommands
# ============================================================

def cmd_status(_args):
    print("=== OKX 模拟盘账户状态 (x-simulated-trading: 1) ===")

    bal = okx_request("GET", "/api/v5/account/balance?ccy=USDT")
    if bal.get("code") == "0" and bal.get("data"):
        details = bal["data"][0].get("details", [])
        if details:
            d = details[0]
            print(
                f"• USDT 权益: ${float(d.get('eq') or 0):,.2f} | "
                f"可用余额: ${float(d.get('availBal') or 0):,.2f} | "
                f"未实现盈亏: ${float(d.get('upl') or 0):+,.2f}"
            )
    else:
        print(f"• 查询余额失败: {bal.get('msg')}")

    pos = okx_request("GET", "/api/v5/account/positions?instType=SWAP")
    print("\n• 当前永续合约持仓:")
    if pos.get("code") == "0":
        active = [p for p in pos.get("data", []) if float(p.get("pos") or 0) != 0]
        if not active:
            print("  (空仓)")
        for p in active:
            print(
                f"  - {p['instId']} [{p.get('posSide','net').upper()} {p.get('lever','?')}x {p.get('mgnMode')}] "
                f"张数={p['pos']} | 开仓均价=${p.get('avgPx')} | 标记价=${p.get('markPx')} | "
                f"强平价=${p.get('liqPx') or 'N/A'} | 浮盈=${float(p.get('upl') or 0):+,.2f}"
            )
    else:
        print(f"  查询持仓失败: {pos.get('msg')}")

    ords = okx_request("GET", "/api/v5/trade/orders-pending?instType=SWAP")
    print("\n• 当前未成交挂单:")
    if ords.get("code") == "0":
        data = ords.get("data", [])
        if not data:
            print("  (无挂单)")
        for o in data:
            print(
                f"  - {o['instId']} ordId={o['ordId']} | {o['side'].upper()}/{o.get('posSide','net')} "
                f"限价=${o['px']} | 张数={o['sz']} | 状态={o['state']}"
            )
    else:
        print(f"  查询挂单失败: {ords.get('msg')}")


def cmd_setup(args):
    sym = args.symbol.upper()
    inst_id = f"{sym}-USDT-SWAP"
    lever = args.lever
    if lever > 5 and not args.force:
        print("安全提示: 流动性策略建议低杠杆 (1x~5x)。如需超过 5x 请显式添加 --force。", file=sys.stderr)
        sys.exit(1)

    print(f"正在配置模拟盘 {inst_id}: 双向持仓 (long_short_mode) + 全仓 {lever}x 杠杆...")
    pm = okx_request("POST", "/api/v5/account/set-position-mode", {"posMode": "long_short_mode"})
    print(f"  - 持仓模式设置: code={pm.get('code')} msg={pm.get('msg') or 'OK'}")

    lv = okx_request(
        "POST",
        "/api/v5/account/set-leverage",
        {"instId": inst_id, "lever": str(lever), "mgnMode": "cross"},
    )
    print(f"  - 全仓杠杆设置: code={lv.get('code')} msg={lv.get('msg') or 'OK'}")


def build_limit_order_payload(spec, side_dir, price, usdt_notional, tp=None, sl=None):
    px_str = round_step(price, spec["tickSz"])
    sz_str, actual_usdt = calc_contract_sz(usdt_notional, float(px_str), spec)

    if side_dir == "long":
        order_side, pos_side = "buy", "long"
    elif side_dir == "short":
        order_side, pos_side = "sell", "short"
    else:
        raise ValueError("side 必须为 long 或 short")

    payload = {
        "instId": spec["instId"],
        "tdMode": "cross",
        "side": order_side,
        "posSide": pos_side,
        "ordType": "limit",
        "px": px_str,
        "sz": sz_str,
    }

    if tp is not None or sl is not None:
        algo = {}
        if tp is not None:
            algo["tpTriggerPx"] = round_step(tp, spec["tickSz"])
            algo["tpOrdPx"] = "-1"  # 市价止盈，确保成交
        if sl is not None:
            algo["slTriggerPx"] = round_step(sl, spec["tickSz"])
            algo["slOrdPx"] = "-1"  # 市价止损，防止插针漏单
        payload["attachAlgoOrds"] = [algo]

    return payload, actual_usdt


def submit_orders(payloads_with_meta, dry_run=False):
    for payload, actual_usdt in payloads_with_meta:
        tp_sl_info = ""
        if "attachAlgoOrds" in payload:
            a = payload["attachAlgoOrds"][0]
            tp_sl_info = f" | TP={a.get('tpTriggerPx', '-')} SL={a.get('slTriggerPx', '-')}"
        print(
            f"-> {payload['instId']} {payload['side'].upper()}/{payload['posSide']} "
            f"限价=${payload['px']} | 张数={payload['sz']} (名义≈${actual_usdt:,.2f}){tp_sl_info}"
        )
        if dry_run:
            print("   [DRY-RUN] 未实际提交，参数校验通过。")
            continue
        res = okx_request("POST", "/api/v5/trade/order", payload)
        if res.get("code") == "0" and res.get("data"):
            d = res["data"][0]
            print(f"   [已提交模拟盘] ordId={d.get('ordId')} sCode={d.get('sCode')} sMsg={d.get('sMsg') or 'OK'}")
        else:
            print(f"   [下单失败] code={res.get('code')} msg={res.get('msg')} data={res.get('data')}")


def cmd_limit(args):
    spec = fetch_instrument_spec(args.symbol)
    item = build_limit_order_payload(spec, args.side, args.price, args.usdt, tp=args.tp, sl=args.sl)
    submit_orders([item], dry_run=args.dry_run)


def cmd_ladder(args):
    spec = fetch_instrument_spec(args.symbol)
    prices = [float(p.strip()) for p in args.prices.split(",") if p.strip()]
    if not prices:
        print("错误: 请通过 --prices 提供至少一个逗号分隔的价格。", file=sys.stderr)
        sys.exit(1)
    items = [
        build_limit_order_payload(spec, args.side, px, args.usdt_each, tp=args.tp, sl=args.sl)
        for px in prices
    ]
    submit_orders(items, dry_run=args.dry_run)


def cmd_cancel(args):
    inst_id = f"{args.symbol.upper()}-USDT-SWAP"
    if args.ord_id:
        res = okx_request("POST", "/api/v5/trade/cancel-order", {"instId": inst_id, "ordId": args.ord_id})
        print(f"撤单结果: code={res.get('code')} msg={res.get('msg')} data={res.get('data')}")
        return

    ords = okx_request("GET", f"/api/v5/trade/orders-pending?instType=SWAP&instId={inst_id}")
    if ords.get("code") != "0":
        print(f"查询挂单失败: {ords.get('msg')}")
        return
    pending = ords.get("data", [])
    if not pending:
        print(f"{inst_id} 当前无待撤挂单。")
        return
    batch = [{"instId": inst_id, "ordId": o["ordId"]} for o in pending[:20]]
    res = okx_request("POST", "/api/v5/trade/cancel-batch-orders", batch)
    print(f"批量撤单 ({len(batch)} 笔): code={res.get('code')} msg={res.get('msg') or 'OK'}")


def cmd_close(args):
    inst_id = f"{args.symbol.upper()}-USDT-SWAP"
    payload = {"instId": inst_id, "mgnMode": "cross", "posSide": args.side}
    res = okx_request("POST", "/api/v5/trade/close-position", payload)
    print(f"市价全平 {inst_id} [{args.side}]: code={res.get('code')} msg={res.get('msg') or 'OK'} data={res.get('data')}")


def cmd_pairs(args):
    res = okx_request("GET", "/api/v5/public/instruments?instType=SWAP", auth=False)
    if res.get("code") != "0":
        print(f"查询失败: {res.get('msg')}")
        return
    ids = sorted([x["instId"] for x in res.get("data", []) if x["instId"].endswith("-USDT-SWAP")])
    if args.filter:
        f = args.filter.upper()
        ids = [x for x in ids if f in x]
    print(f"OKX 模拟盘可用 USDT 永续合约 ({len(ids)} 个):")
    print(", ".join(ids))


def main():
    parser = argparse.ArgumentParser(description="OKX 模拟盘永续合约交易工具 (x-simulated-trading: 1)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="查询模拟盘余额、持仓与挂单")

    p_pairs = sub.add_parser("pairs", help="查询 OKX 模拟盘支持的 USDT 永续合约列表")
    p_pairs.add_argument("--filter", default=None, help="按关键词过滤，如 BTC / ETH / SOL")

    p_setup = sub.add_parser("setup", help="设置双向持仓模式与低杠杆")
    p_setup.add_argument("--symbol", required=True, help="币种，如 BTC / HYPE / UNI")
    p_setup.add_argument("--lever", type=int, default=3, help="全仓杠杆倍数 (默认 3)")
    p_setup.add_argument("--force", action="store_true", help="允许超过 5x 杠杆")

    p_lim = sub.add_parser("limit", help="提交单笔限价单（可附带止盈止损）")
    p_lim.add_argument("--symbol", required=True)
    p_lim.add_argument("--side", choices=["long", "short"], required=True)
    p_lim.add_argument("--price", type=float, required=True, help="限价委托价")
    p_lim.add_argument("--usdt", type=float, required=True, help="名义仓位价值 (USDT)")
    p_lim.add_argument("--tp", type=float, default=None, help="止盈触发价 (可选)")
    p_lim.add_argument("--sl", type=float, default=None, help="止损触发价 (可选)")
    p_lim.add_argument("--dry-run", action="store_true", help="仅预演计算张数，不实际提交")

    p_lad = sub.add_parser("ladder", help="在多个流动性点位一键分档挂限价单")
    p_lad.add_argument("--symbol", required=True)
    p_lad.add_argument("--side", choices=["long", "short"], required=True)
    p_lad.add_argument("--prices", required=True, help="逗号分隔的分档价格，如 62068,64834")
    p_lad.add_argument("--usdt-each", type=float, required=True, help="每档名义仓位价值 (USDT)")
    p_lad.add_argument("--tp", type=float, default=None, help="统一止盈触发价 (可选)")
    p_lad.add_argument("--sl", type=float, default=None, help="统一止损触发价 (可选)")
    p_lad.add_argument("--dry-run", action="store_true", help="仅预演计算张数，不实际提交")

    p_can = sub.add_parser("cancel", help="撤销指定挂单或该币种全部挂单")
    p_can.add_argument("--symbol", required=True)
    p_can.add_argument("--ord-id", default=None, help="指定订单ID；省略则撤销该币种全部挂单")

    p_cls = sub.add_parser("close", help="市价平掉指定方向持仓")
    p_cls.add_argument("--symbol", required=True)
    p_cls.add_argument("--side", choices=["long", "short"], required=True)

    args = parser.parse_args()
    dispatch = {
        "status": cmd_status,
        "pairs": cmd_pairs,
        "setup": cmd_setup,
        "limit": cmd_limit,
        "ladder": cmd_ladder,
        "cancel": cmd_cancel,
        "close": cmd_close,
    }
    dispatch[args.cmd](args)


if __name__ == "__main__":
    main()
