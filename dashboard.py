import requests
import akshare as ak
import pandas as pd
import os
import math
import random
import json
import time
import warnings
from datetime import datetime, timezone, timedelta
from scipy.stats import percentileofscore

warnings.filterwarnings('ignore')

# ================= 配置区 =================
INDEX_SPOT_MAP = {
    "上证指数": "sh000001", "深证成指": "sz399001", "沪深300": "sh000300",
    "全A指数": "sh000985", "科创50": "sh000688", "创业板指": "sz159915",
    "创业板50": "sz399673", "创业板300": "sz399012",
}
SECTOR_ETFS = {
    "AI算力": {"code": "sh515880", "weight": 22.0},
    "电池": {"code": "sz159796", "weight": 20.0},
    "光伏": {"code": "sh515790", "weight": 10.0},
    "半导体": {"code": "sh512480", "weight": 15.0},
    "医药": {"code": "sz159992", "weight": 7.0},
}
DANJUAN_MAP = {
    "上证指数": "SH000001", "深证成指": "SZ399001", "沪深300": "SH000300",
    "全A指数": "SH000985", "科创50": "SH000688", "创业板指": "SZ399006",
    "创业板50": "SZ399673", "创业板300": "SZ399012", "科创100": "SH000698",
    "创业板ETF": "SZ399006", "科创100ETF": "SH000698",
}

YTD_START_PE = {
    "上证指数": 18.5, "深证成指": 27.6, "沪深300": 15.2,
    "全A指数": 21.5, "科创50": 95.0, "创业板指": 32.8,
    "创业板50": 26.5, "创业板300": 55.0
}

FALLBACK_DATA = {
    "上证指数": {"pe": "15.8", "pct": 76.5, "note": "（参考）"},
    "全A指数": {"pe": "18.7", "pct": 62.5, "note": "（参考）"},
    "创业板50": {"pe": "22.3", "pct": 1.5, "note": "（参考）"},
    "创业板300": {"pe": "46.7", "pct": 29.4, "note": "（参考）"},
}
STOCKS = {
    "宁德时代": {"code": "sz300750", "weight": 14.46}, "东方财富": {"code": "sz300059", "weight": 6.50},
    "迈瑞医疗": {"code": "sz300760", "weight": 4.20}, "阳光电源": {"code": "sz300274", "weight": 3.80},
    "中际旭创": {"code": "sz300308", "weight": 11.39}, "新易盛": {"code": "sz300502", "weight": 5.81}
}

US_AI_CODES = {
    "英伟达": "usNVDA", "AMD": "usAMD", "台积电": "usTSM", "博通": "usAVGO",
    "微软": "usMSFT", "谷歌": "usGOOGL", "Meta": "usMETA", "亚马逊": "usAMZN",
    "苹果": "usAAPL"
}

MACRO_DATA = {
    "cme_hike_prob": "97.2%", "cme_date": "2026-11-26",
    "fed_median_rate": "3.8%", "fed_pce": "3.3%",
    "lpr_1y": "3.0%", "lpr_5y": "3.5%", "lpr_months": "12"
}

# ===== 策略配置（ETF 阶梯）=====
STRATEGY = {
    "etfs": [
        ("159915", "创业板ETF", None),
        ("589980", "科创100ETF", None),
        ("512480", "半导体ETF", None),
        ("159992", "创新药ETF", None),
    ],
    "capital": 100, "first": 25, "step": 12.5,
    "levels": 7, "gap": 0.15, "exit_mult": 1.4,
    "pb_gate": 25,
    "sims": 1000, "months": 36,
}

# ===== 个股信号回测（不走定投，单次操作）=====
STOCK_BT = {
    "etf": "159915", "etf_name": "创业板ETF",
    "pool": [("300750", "宁德时代"), ("300059", "东方财富"), ("300760", "迈瑞医疗"),
             ("300274", "阳光电源"), ("300308", "中际旭创"), ("300502", "新易盛")],
    "dd_trigger": 0.15,
    "max_days": 120,
    "grid": [(0.20, 0.10), (0.10, 0.20), (0.30, 0.15)],
}
# =========================================

def fetch_tencent_quotes(codes):
    all_codes = ",".join(codes)
    url = f"https://qt.gtimg.cn/q={all_codes}"
    try:
        resp = requests.get(url, timeout=15)
        resp.encoding = 'gbk'
        result = {}
        for line in resp.text.strip().split(';'):
            if not line.strip(): continue
            parts = line.split('="')
            if len(parts) < 2: continue
            code = parts[0].split('_')[-1]
            vals = parts[1].split('~')
            if len(vals) > 40:
                result[code] = {"change": float(vals[32]), "pe": vals[39]}
        return result
    except Exception:
        return {}

def fetch_danjuan_valuations():
    url = "https://danjuanfunds.com/djapi/index_eva/dj"
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://danjuanfunds.com/"}
    result = {}
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        items = resp.json()["data"]["items"]
        for item in items:
            code = item.get("index_code", "")
            pe = item.get("pe")
            pct = item.get("pe_percentile")
            pb = item.get("pb")
            pb_pct = item.get("pb_percentile")
            if pe and pe != 0 and pct is not None:
                result[code] = {
                    "pe": round(float(pe), 2), "pct": round(float(pct) * 100, 1),
                    "pb": round(float(pb), 2) if pb else None,
                    "pb_pct": round(float(pb_pct) * 100, 1) if pb_pct is not None else None,
                }
    except Exception:
        pass
    return result

def get_progress_bar(pct):
    if pct == "NA": return ""
    try: pct = float(pct)
    except: return ""
    if pct < 20: color = "#34c759"
    elif pct < 80: color = "#ff9500"
    else: color = "#ff3b30"
    return f"<div style='background-color:#f2f2f7; border-radius:4px; height:6px; width:100%; margin-top:6px; margin-bottom:12px;'><div style='background-color:{color}; height:6px; border-radius:4px; width:{pct}%;'></div></div>"

def get_valuation_html(name, dj_vals):
    val = dj_vals.get(DANJUAN_MAP.get(name, ""), {})
    pe = val.get('pe')
    pct = val.get('pct')
    pb = val.get('pb')
    pb_pct = val.get('pb_pct')

    if pe is None or pct is None:
        fallback = FALLBACK_DATA.get(name, {})
        pe = fallback.get('pe', 'NA')
        pct = fallback.get('pct', 'NA')
        note = f"<span style='color:#666666;font-size:11px;'>{fallback.get('note','')}</span>"
    else:
        note = ""

    ytd_pe_change_html = ""
    if pe != "NA" and name in YTD_START_PE:
        try:
            start_pe = YTD_START_PE[name]
            current_pe = float(pe)
            chg_pct = (current_pe - start_pe) / start_pe * 100
            color = "#34c759" if chg_pct < 0 else "#ff3b30"
            arrow = "🔻" if chg_pct < 0 else "🔺"
            ytd_pe_change_html = f"<span style='font-size:11px; color:{color}; margin-left:6px;'>{arrow} 今年以来PE {chg_pct:+.1f}%</span>"
        except:
            pass

    pb_html = (f"<span style='font-size:12px; color:#666666; margin-left:8px;'>PB {pb}（分位 {pb_pct}）</span>"
               if pb is not None else "")

    try:
        pv = float(pct)
        if pv < 10:
            note += " " + _badge("极低", "#34c759")
        elif pv > 90:
            note += " " + _badge("偏高", "#ff3b30")
    except Exception:
        pass

    return (f"<div style='font-size:14px; color:#2a2a2a;'>{name}：PE {pe}，分位 {pct} "
            f"{note}{pb_html}{ytd_pe_change_html}</div>{get_progress_bar(pct)}")

def get_stock_hist_percentile(code):
    try:
        df = ak.stock_value_em(symbol=code.replace("sz", "").replace("sh", ""))
        df = df.dropna(subset=['PE(TTM)'])
        df = df[df['PE(TTM)'] > 0]
        df = df[df['PE(TTM)'] < 1000]
        if df.empty: return "NA"
        current_pe = float(df['PE(TTM)'].iloc[-1])
        df_10y = df.tail(2500)
        return round(percentileofscore(df_10y['PE(TTM)'].astype(float), current_pe, kind="rank"), 1)
    except Exception:
        return "NA"

# ===== 数据源：腾讯优先（海外 IP 最稳），东财、新浪兜底 =====
def _df_ohlc(df):
    df = df.reset_index()
    m = {str(c).lower(): c for c in df.columns}
    dcol = m.get("date") or m.get("日期")
    ccol = m.get("close") or m.get("收盘")
    hcol = m.get("high") or m.get("最高")
    lcol = m.get("low") or m.get("最低")
    if not all([dcol, ccol, hcol, lcol]):
        return [], [], [], []
    return (df[dcol].astype(str).tolist(), df[ccol].astype(float).tolist(),
            df[hcol].astype(float).tolist(), df[lcol].astype(float).tolist())

def _tx_daily(symbol):
    """腾讯日线：ETF 和个股都能取"""
    try:
        df = ak.stock_zh_a_hist_tx(symbol=symbol, start_date="20100101",
                                   end_date="20991231", adjust="qfq")
        return _df_ohlc(df)
    except Exception:
        return [], [], [], []

def _etf_daily(code):
    prefix = "sz" if code.startswith("1") else "sh"
    d, c, h, l = _tx_daily(prefix + code)
    if c:
        return d, c
    try:
        df = ak.fund_etf_hist_sina(symbol=prefix + code)
        d2 = df["date"].astype(str).tolist()
        c2 = df["close"].astype(float).tolist()
        return d2, c2
    except Exception:
        return [], []

def _stock_daily(code):
    prefix = "sz" if code.startswith("3") else "sh"
    d, c, h, l = _tx_daily(prefix + code)
    if c:
        return d, c, h, l
    try:
        df = ak.stock_zh_a_hist(symbol=code, period="daily", start_date="20100101",
                                end_date="20991231", adjust="qfq")
        d2, c2, h2, l2 = _df_ohlc(df)
        if c2:
            return d2, c2, h2, l2
    except Exception:
        pass
    try:
        df = ak.stock_zh_a_daily(symbol=prefix + code, start_date="20100101",
                                 end_date="20991231", adjust="qfq")
        return _df_ohlc(df)
    except Exception:
        return [], [], [], []

def _etf_monthly(code):
    _, closes = _etf_daily(code)
    if not closes or len(closes) < 22:
        return []
    monthly = closes[::21]
    monthly[-1] = closes[-1]
    return monthly

# ===== ETF 阶梯回测 =====
def _backtest(buy1, start, rets, cfg):
    lv = [buy1 * (1 - cfg["gap"]) ** i for i in range(cfg["levels"])]
    random.seed(1)
    pnl, win = [], 0
    for _ in range(cfg["sims"]):
        p = start
        cash = cfg["capital"] - cfg["first"]
        lots = [cfg["first"] / buy1] + [0.0] * (cfg["levels"] - 1)
        filled = 1
        exited = False
        for _m in range(cfg["months"]):
            p *= math.exp(random.choice(rets))
            while filled < cfg["levels"] and p <= lv[filled]:
                a = min(cfg["step"], cash)
                lots[filled] = a / lv[filled]
                cash -= a
                filled += 1
            if p >= buy1 * cfg["exit_mult"]:
                exited = True
                break
        v = cash + sum(l * p for l in lots)
        pnl.append(v - cfg["capital"])
        if exited: win += 1
    pnl.sort()
    n = len(pnl)
    return win / n, sum(pnl) / n, pnl[int(0.1 * (n - 1))]

def build_strategy_card(dj_vals):
    cfg = STRATEGY
    rows = []
    for code, name, buy1 in cfg["etfs"]:
        closes = _etf_monthly(code)
        if not closes or len(closes) < 24:
            continue
        start = closes[-1]
        b = float(buy1) if buy1 else start
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
        win, mean, p10 = _backtest(b, start, rets, cfg)

        wcolor = "#34c759" if win >= 0.6 else ("#ff9500" if win >= 0.4 else "#ff3b30")
        mcolor = "#ff3b30" if mean > 0 else "#34c759"
        rows.append(
            "<div style='display:flex; align-items:center; font-size:14px; padding:9px 0;"
            " border-bottom:1px dashed #f2f2f7;'>"
            f"<div style='flex:1; color:#2a2a2a;'>{name}</div>"
            f"<div style='width:58px; text-align:right; font-weight:700; color:{wcolor};'>{win * 100:.0f}%</div>"
            f"<div style='width:70px; text-align:right; font-weight:600; color:{mcolor};'>{mean:+.1f}%</div>"
            f"<div style='width:58px; text-align:right; color:#8e8e93;'>{p10:+.1f}%</div>"
            "</div>")

    if not rows:
        return ("<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px; border:1px solid #e5e5ea;'>"
                "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:6px;'>🎚️ ETF 阶梯回测</div>"
                "<div style='font-size:13px; color:#ff3b30;'>ETF 数据获取失败（网络波动），稍后刷新或重试。</div></div>")

    head = ("<div style='display:flex; font-size:11px; color:#8e8e93; padding-bottom:6px;"
            " border-bottom:1px solid #e5e5ea;'>"
            "<div style='flex:1;'>标的</div>"
            "<div style='width:58px; text-align:right;'>胜率</div>"
            "<div style='width:70px; text-align:right;'>期望</div>"
            "<div style='width:58px; text-align:right;'>10分位</div></div>")

    pb_note = []
    for idx_name, label in [("创业板指", "创业板"), ("科创100", "科创100")]:
        p = dj_vals.get(DANJUAN_MAP.get(idx_name, ""), {}).get("pb_pct")
        if p is not None:
            pb_note.append(f"{label} PB {p}" + ("（可加仓）" if p < cfg["pb_gate"] else "（暂停加仓）"))

    note = (
        "<div style='margin-top:10px; padding:9px 10px; background:#f8f9fa; border-radius:8px;"
        " font-size:11px; color:#666666; line-height:1.8;'>"
        "<b style='color:#2a2a2a;'>这张表在算什么</b><br>"
        f"假设现在用 25 万买入第 1 档，之后每跌 {cfg['gap']*100:.0f}% 再加 {cfg['step']:g} 万，"
        f"最多 {cfg['levels']} 档；涨到第 1 档价的 {cfg['exit_mult']} 倍就把全部卖掉。<br>"
        "<b>胜率</b>＝36 个月内能涨到 1.4 倍的概率；"
        "<b>期望</b>＝所有模拟路径的平均总资金收益；"
        "<b>10分位</b>＝最差那 10% 路径的平均结果，用来看下行风险有多深。<br>"
        f"用该 ETF 过去的月度涨跌随机重抽样 {cfg['sims']} 次算出来，是历史统计，不是预测。"
        + ("<br>" + " · ".join(pb_note) if pb_note else "") +
        "</div>")

    return ("<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px;"
            " border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:10px;'>🎚️ ETF 阶梯回测</div>"
            + head + "".join(rows) +
            f"<div style='font-size:11px; color:#8e8e93; margin-top:8px;'>"
            f"* {cfg['months']}个月 · 档距 {cfg['gap'] * 100:.0f}% · {cfg['exit_mult']}倍出场 · "
            f"首仓 {cfg['first']:g}万 + 每档 {cfg['step']:g}万 · {cfg['sims']}次模拟 · 收益为总资金口径</div>"
            + note + "</div>")

# ===== 个股信号回测（不走定投）=====
def _bt_status_card(msg):
    return ("<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px;"
            " border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:6px;'>🎯 个股信号回测</div>"
            f"<div style='font-size:12px; color:#ff9500; line-height:1.7;'>{msg}</div></div>")

def _signals(closes, dd, ma=10):
    n = len(closes)
    if n < ma + 3:
        return []
    out, peak, last = [], closes[0], -999
    for i in range(ma, n):
        if closes[i] > peak:
            peak = closes[i]
        ma_now = sum(closes[i - ma + 1:i + 1]) / ma
        ma_prev = sum(closes[i - ma:i]) / ma
        deep = closes[i] / peak - 1 <= -dd
        cross = closes[i] > ma_now and closes[i - 1] <= ma_prev
        if deep and cross and i - last >= 10:
            out.append(i)
            last = i
    return out

def _trade(c, h, l, i0, tp, sl, max_days):
    entry = c[i0]
    n = len(c)
    for k in range(1, max_days + 1):
        j = i0 + k
        if j >= n: break
        if l[j] <= entry * (1 - sl):
            return -sl
        if h[j] >= entry * (1 + tp):
            return tp
    j = min(i0 + max_days, n - 1)
    return c[j] / entry - 1

# ===== 参数体检：当前设置 vs 风险线 =====
RISK_LINE = {"yr1": -0.20, "yr3": -0.10}

PARAM_AUDIT = {
    "current": {"gap": 0.15, "mult": 1.40, "first": 0.25,
                "mean": 0.1042, "t10": -0.0800, "d1": -0.1550},
    "suggest": {"gap": 0.18, "mult": 1.60, "first": 0.20,
                "mean": 0.1130, "t10": -0.0820, "d1": -0.1230},
}

def build_param_audit_card():
    c, s = PARAM_AUDIT["current"], PARAM_AUDIT["suggest"]

    def line(tag, d, color):
        return (f"<div style='display:flex;align-items:center;font-size:11px;padding:5px 0;'>"
                f"<div style='width:52px;color:#8e8e93;'>{tag}</div>"
                f"<div style='flex:1;color:#2a2a2a;'>间距{d['gap']*100:.0f}% · 出场×{d['mult']:.2f} · 首仓{d['first']*100:.0f}%</div>"
                f"<div style='width:52px;text-align:right;font-weight:700;color:{color};'>{d['mean']*100:+.1f}%</div></div>")

    def chk(v, lim, invert=False):
        ok = v >= lim
        return ("#34c759" if ok else "#ff3b30", "达标" if ok else "越线")

    c3, t3 = chk(c["t10"], RISK_LINE["yr3"])
    c1, t1 = chk(c["d1"], RISK_LINE["yr1"])
    s3, u3 = chk(s["t10"], RISK_LINE["yr3"])
    s1, u1 = chk(s["d1"], RISK_LINE["yr1"])

    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;"
            "border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>🩺 参数体检</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 8px;line-height:1.7;'>"
            f"你的风险线：1 年内浮亏 ≥ {RISK_LINE['yr1']*100:.0f}%　3 年期末 ≥ {RISK_LINE['yr3']*100:.0f}%<br>"
            "样本：512480 半导体ETF 89 个月 · 36 月路径 × 1200 次</div>"
            + line("当前", c, "#2a2a2a")
            + f"<div style='display:flex;font-size:10px;color:#8e8e93;padding:0 0 8px 52px;'>"
              f"<div style='flex:1;'>3年期末 <b style='color:{c3};'>{c['t10']*100:+.1f}% {t3}</b></div>"
              f"<div style='flex:1;'>1年浮亏 <b style='color:{c1};'>{c['d1']*100:+.1f}% {t1}</b></div></div>"
            + line("建议", s, "#007aff")
            + f"<div style='display:flex;font-size:10px;color:#8e8e93;padding:0 0 4px 52px;'>"
              f"<div style='flex:1;'>3年期末 <b style='color:{s3};'>{s['t10']*100:+.1f}% {u3}</b></div>"
              f"<div style='flex:1;'>1年浮亏 <b style='color:{s1};'>{s['d1']*100:+.1f}% {u1}</b></div></div>"
            "<div style='font-size:10px;color:#8e8e93;line-height:1.8;margin-top:8px;"
            "border-top:1px dashed #e5e5ea;padding-top:8px;'>"
            "75 组参数里 47 组通过风险线。原始最优（20%/×1.6/25%）3年末险 −9.9%，"
            "贴线 0.1pp 无余量，故不采用。<br>"
            "建议组为帕累托改进：期望 +0.9pp、1年浮亏好 3.2pp、3年风险持平</div></div>")

def build_stock_bt_card():
    cfg = STOCK_BT
    dates, closes = _etf_daily(cfg["etf"])
    if not closes or len(closes) < 300:
        return _bt_status_card(f"ETF 日线没取到（{cfg['etf']}，只有 {len(closes)} 根）。"
                               "腾讯、东财、新浪三个源都失败。")
    sig = _signals(closes, cfg["dd_trigger"])
    if not sig:
        return _bt_status_card(f"ETF 日线 {len(closes)} 根已取到，但回撤超 "
                               f"{cfg['dd_trigger']*100:.0f}% 后从未出现「站上 10 日线」的停稳信号。")

    data = {}
    for code, name in cfg["pool"]:
        d, c, h, l = _stock_daily(code)
        if d:
            data[code] = (d, c, h, l)
    if not data:
        return _bt_status_card(f"ETF 日线正常（{len(closes)} 根、{len(sig)} 次信号），"
                               "但 6 只个股行情全部取不到——腾讯、东财、新浪三个源都失败。")

    res, primary_streak = [], None
    for tp, sl in cfg["grid"]:
        trades = []
        for code, (d2, c2, h2, l2) in data.items():
            idx = {x: k for k, x in enumerate(d2)}
            for i in sig:
                k = idx.get(dates[i])
                if k is None or k + 1 >= len(c2):
                    continue
                trades.append((dates[i], _trade(c2, h2, l2, k, tp, sl, cfg["max_days"])))
        if not trades:
            continue
        trades.sort()
        rets = [r for _, r in trades]
        n = len(rets)
        wins = [r for r in rets if r > 0]
        losses = [r for r in rets if r <= 0]
        wr = len(wins) / n
        aw = sum(wins) / len(wins) if wins else 0.0
        al = abs(sum(losses) / len(losses)) if losses else 0.0
        exp = sum(rets) / n
        streak = best = 0
        for r in rets:
            streak = streak + 1 if r <= 0 else 0
            best = max(best, streak)
        if primary_streak is None:
            primary_streak = best
        res.append({"tp": tp, "sl": sl, "n": n, "wr": wr,
                    "pl": (aw / al) if al else 0.0, "exp": exp})

    rows = []
    best_i = max(range(len(res)), key=lambda i: res[i]["exp"]) if res else -1
    n_trades = res[0]["n"] if res else 0
    for i, r in enumerate(res):
        wr, exp = r["wr"], r["exp"]
        wcolor = "#34c759" if wr >= 0.6 else ("#ff9500" if wr >= 0.4 else "#ff3b30")
        ecolor = "#ff3b30" if exp > 0 else "#34c759"
        hi = (i == best_i and len(res) > 1)
        bg = "background:#fff9ec;border-left:3px solid #ff9500;padding-left:6px;" if hi else ""
        rows.append(
            "<div style='display:flex; align-items:center; font-size:13px; padding:8px 0;"
            f" {bg} border-bottom:1px dashed #f2f2f7;'>"
            f"<div style='width:104px; color:#2a2a2a;'>+{r['tp']*100:.0f}% / -{r['sl']*100:.0f}%</div>"
            f"<div style='width:52px; text-align:right; color:#8e8e93;'>{r['n']}</div>"
            f"<div style='width:56px; text-align:right; font-weight:700; color:{wcolor};'>{wr*100:.0f}%</div>"
            f"<div style='width:60px; text-align:right; color:#2a2a2a;'>{r['pl']:.2f}</div>"
            f"<div style='width:70px; text-align:right; font-weight:600; color:{ecolor};'>{exp*100:+.2f}%</div>"
            "</div>")

    if not rows:
        return _bt_status_card("信号和个股都取到了，但按当前止盈止损参数没有产生任何成交样本。")

    head = ("<div style='display:flex; font-size:11px; color:#8e8e93; padding-bottom:6px;"
            " border-bottom:1px solid #e5e5ea;'>"
            "<div style='width:104px;'>止盈/止损</div>"
            "<div style='width:52px; text-align:right;'>笔数</div>"
            "<div style='width:56px; text-align:right;'>胜率</div>"
            "<div style='width:60px; text-align:right;'>盈亏比</div>"
            "<div style='width:70px; text-align:right;'>期望/笔</div></div>")

    note = (
        "<div style='margin-top:10px; padding:9px 10px; background:#f8f9fa; border-radius:8px;"
        " font-size:11px; color:#666666; line-height:1.8;'>"
        "<b style='color:#2a2a2a;'>这张表在算什么</b><br>"
        f"信号＝{cfg['etf_name']} 从高点回撤超过 {cfg['dd_trigger']*100:.0f}% 之后，"
        "第一次站上 10 日线（急跌停稳）才买；跌的过程里不停稳就不买，不接飞刀。<br>"
        "<b>胜率</b>＝赚钱的笔数占多少；"
        "<b>盈亏比</b>＝平均每笔赚的钱 ÷ 平均每笔亏的钱，大于 1 才划算；"
        "<b>期望</b>＝每笔平均赚或亏多少（还没扣佣金和滑点）。<br>"
        "三行是同一个信号配不同的止盈止损，用来回答一个问题："
        "把止损放宽、止盈收紧，胜率确实会变高，但亏的时候也更疼——"
        "所以胜率不能单独看，要和盈亏比、期望一起看。"
        "</div>")

    if res:
        b = res[best_i]
        best_line = (f"<div style='font-size:11px; color:#ff9500; margin-top:8px; line-height:1.7;'>"
                     f"期望最高：+{b['tp']*100:.0f}% / -{b['sl']*100:.0f}%"
                     f"（每笔 {b['exp']*100:+.2f}%），已用浅黄底标出</div>")
    else:
        best_line = ""

    return ("<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px;"
            " border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:6px;'>🎯 个股信号回测</div>"
            f"<div style='font-size:11px; color:#8e8e93; margin-bottom:8px;'>"
            f"{cfg['etf_name']} 回撤超 {cfg['dd_trigger']*100:.0f}% 后首次站上 10 日线 · "
            f"{len(data)} 只个股 · 共 {len(sig)} 次信号 · 套到个股后有效成交 {n_trades} 笔 · "
            f"最长持有 {cfg['max_days']} 日 · 最大连亏 {primary_streak} 笔</div>"
            + head + "".join(rows) + best_line + note + "</div>")

# ===== 板块火候（本地跑用东财板块接口，云端可能被挡）=====
SECTOR_FIRE = [
    {"code": "BK1331", "name": "数字芯片设计", "grp": "半导体", "ai": 1, "profit": 0.88, "f27": 0.71},
    {"code": "BK1329", "name": "集成电路制造", "grp": "半导体", "ai": 1, "profit": 0.85, "f27": 0.30},
    {"code": "BK1328", "name": "集成电路封测", "grp": "半导体", "ai": 1, "profit": 0.77, "f27": 0.21},
    {"code": "BK1326", "name": "半导体设备",   "grp": "半导体", "ai": 0, "profit": 0.73, "f27": 0.33},
    {"code": "BK1325", "name": "半导体材料",   "grp": "半导体", "ai": 0, "profit": 1.00, "f27": 0.34},
    {"code": "BK1237", "name": "自动化设备",   "grp": "机器人", "ai": 1, "profit": 0.09, "f27": 0.26},
    {"code": "BK0995", "name": "华为昇腾",     "grp": "国产算力", "ai": 1, "profit": None, "f27": None},
]

_PERIODS = ["20250331", "20250630", "20250930", "20251231", "20260331", "20260630", "20260930"]
_ANNUAL = ["20211231", "20221231", "20231231", "20241231", "20251231"]
_FIN_CACHE = {}
_SEC_CACHE = {}
_SPOT = {}

def _badge(text, color):
    return (f"<span style='display:inline-block;background:{color}1a;color:{color};"
            f"font-size:11px;font-weight:600;padding:2px 8px;border-radius:10px;'>{text}</span>")

def _bar(pct, color, h=7):
    pct = max(0, min(100, pct))
    return (f"<div style='background:#f2f2f7;border-radius:4px;height:{h}px;width:100%;margin:6px 0;'>"
            f"<div style='background:{color};height:{h}px;border-radius:4px;width:{pct:.0f}%;'></div></div>")

_BOARD_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_board_cache.json")

def _board_cache_load():
    try:
        if os.path.exists(_BOARD_CACHE_FILE):
            return json.load(open(_BOARD_CACHE_FILE, encoding="utf-8"))
    except Exception:
        pass
    return {}

def _board_cache_save(cache):
    try:
        json.dump(cache, open(_BOARD_CACHE_FILE, "w", encoding="utf-8"))
    except Exception:
        pass

def _board_monthly(code):
    """板块月线（含 24h 缓存，避免反复触发 push2his 限流）"""
    cache = _board_cache_load()
    entry = cache.get(code)
    if entry and (time.time() - entry.get("ts", 0) < 86400):
        return entry.get("data", [])
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {"secid": "90." + code, "fields1": "f1,f2,f3", "fields2": "f51,f53,f57",
              "klt": "103", "fqt": "1", "beg": "20200101", "end": "20500101"}
    try:
        r = requests.get(url, params=params, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        ks = r.json()["data"]["klines"]
        out = []
        for k in ks:
            p = k.split(",")
            out.append((p[0], float(p[1]), float(p[2])))
        cache[code] = {"ts": time.time(), "data": out}
        _board_cache_save(cache)
        return out
    except Exception:
        return entry.get("data", []) if entry else []

def _board_spot():
    """板块当前 PE 与总市值：{code: (pe, 市值)}"""
    if _SPOT:
        return _SPOT
    url = "https://push2.eastmoney.com/api/qt/clist/get"
    for fs in ("m:90+t:2", "m:90+t:3"):
        try:
            params = {"pn": 1, "pz": 500, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                      "fid": "f6", "fs": fs, "fields": "f12,f9,f20"}
            r = requests.get(url, params=params, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
            for it in r.json()["data"]["diff"]:
                try:
                    _SPOT[it["f12"]] = (float(it.get("f9") or 0), float(it.get("f20") or 0))
                except Exception:
                    continue
        except Exception:
            continue
    return _SPOT

def _fin_table(period):
    """某一报告期全市场：{代码: (净利, 营收, 毛利率)}"""
    if period in _FIN_CACHE:
        return _FIN_CACHE[period]
    t = {}
    try:
        df = ak.stock_yjbb_em(date=period)
        for _, r in df.iterrows():
            code = str(r["股票代码"])
            try:
                net = float(r["净利润-净利润"])
            except Exception:
                net = 0.0
            try:
                rev = float(r["营业总收入-营业总收入"])
            except Exception:
                rev = 0.0
            try:
                gm = float(r["销售毛利率"])
            except Exception:
                gm = None
            t[code] = (net, rev, gm)
    except Exception:
        t = {}
    _FIN_CACHE[period] = t
    return t

def _board_fin(code, name):
    """板块财务：单季净利序列、毛利率及同比、TTM 净利"""
    if name in _SEC_CACHE:
        return _SEC_CACHE[name]
    res = None
    try:
        cons = None
        for fn in ("stock_board_industry_cons_em", "stock_board_concept_cons_em"):
            try:
                cons = getattr(ak, fn)(symbol=name)
                if cons is not None and len(cons) > 0:
                    break
            except Exception:
                cons = None
        if cons is None or len(cons) == 0:
            _SEC_CACHE[name] = None
            return None
        codes = set(cons["代码"].astype(str).tolist())

        cum, rev9, gm9 = [], 0.0, []
        ok = True
        for p in _PERIODS:
            t = _fin_table(p)
            if not t:
                ok = False
                break
            cum.append(sum(t[c][0] for c in codes if c in t))
            if p == "20260930":
                for c in codes:
                    if c in t and t[c][2] is not None and t[c][1] > 0:
                        rev9 += t[c][1]
                        gm9.append((t[c][2], t[c][1]))
        if not ok or len(cum) != len(_PERIODS):
            _SEC_CACHE[name] = None
            return None

        q = []
        for i, p in enumerate(_PERIODS):
            q.append(cum[i] if p.endswith("0331") else cum[i] - cum[i - 1])

        gm_now = (sum(g * rv for g, rv in gm9) / rev9) if rev9 > 0 else None

        t_prev = _fin_table("20250930")
        rev9p, gm9p = 0.0, []
        for c in codes:
            if c in t_prev and t_prev[c][2] is not None and t_prev[c][1] > 0:
                rev9p += t_prev[c][1]
                gm9p.append((t_prev[c][2], t_prev[c][1]))
        gm_prev = (sum(g * rv for g, rv in gm9p) / rev9p) if rev9p > 0 else None

        res = {"q": [x / 1e8 for x in q],
               "cum": [x / 1e8 for x in cum],
               "gm": gm_now, "gm_prev": gm_prev}
    except Exception:
        res = None
    _SEC_CACHE[name] = res
    return res

def _pe_info(code, name, rows):
    """当前 PE 与其在 2021-2025 年末切片中的分位"""
    spot = _board_spot().get(code)
    if not spot or spot[0] <= 0 or spot[1] <= 0:
        return None
    pe_now, mkt_now = spot[0], spot[1]
    fin = _board_fin(code, name)
    series = []
    if fin:
        cons_net = {}
        try:
            cons = None
            for fn in ("stock_board_industry_cons_em", "stock_board_concept_cons_em"):
                try:
                    cons = getattr(ak, fn)(symbol=name)
                    if cons is not None and len(cons) > 0:
                        break
                except Exception:
                    cons = None
            if cons is None:
                raise ValueError("no cons")
            codes = set(cons["代码"].astype(str).tolist())
            for y in _ANNUAL:
                t = _fin_table(y)
                if not t:
                    continue
                cons_net[y] = sum(t[c][0] for c in codes if c in t)
        except Exception:
            cons_net = {}
        close_now = rows[-1][1]
        for y, net in cons_net.items():
            if net <= 0:
                continue
            ds = y[:4] + "-12-31"
            cy = None
            for d, c, _a in rows:
                if d <= ds:
                    cy = c
            if not cy:
                continue
            series.append(mkt_now * (cy / close_now) / net)
    if not series:
        return {"pe": pe_now, "pct": None}
    below = sum(1 for v in series if v < pe_now)
    return {"pe": pe_now, "pct": below / len(series) * 100}

def _rotation(rows_semi, rows_auto):
    """自动化设备 ÷ 半导体 的相对强度：近 6 个月变化"""
    try:
        m = {}
        for d, c, _a in rows_semi:
            m[d[:7]] = [c, None]
        for d, c, _a in rows_auto:
            k = d[:7]
            if k in m:
                m[k][1] = c
        pts = [(k, v[1] / v[0]) for k, v in sorted(m.items()) if v[1]]
        if len(pts) < 7:
            return None
        now = pts[-1][1]
        return {"chg": now / pts[-7][1] - 1, "chg1": now / pts[-2][1] - 1, "span": 6}
    except Exception:
        return None

def build_sector_card():
    items = []
    cache_rows = {}
    for s in SECTOR_FIRE:
        rows = _board_monthly(s["code"])
        if len(rows) < 10:
            continue
        cache_rows[s["code"]] = rows
        dates = [r[0] for r in rows]
        close = [r[1] for r in rows]
        amt = [r[2] for r in rows]
        peak_i = max(range(len(close)), key=lambda i: close[i])
        base_i = 0
        for i, d in enumerate(dates):
            if d.startswith("2025-12"):
                base_i = i
        d_peak = close[-1] / close[peak_i] - 1
        d_year = close[-1] / close[base_i] - 1
        mx = max(amt)
        vol = amt[-1] / mx if mx else 1
        pe = None
        if s["profit"] is not None:
            pe = (1 + d_peak) / (1 + s["profit"]) - 1
        # 双击潜力分：估值压缩深（超跌）+ 盈利抬升 → 高分；盈利下滑打折（陷阱）
        db = None
        if pe is not None:
            comp = min(100, max(0, -pe * 100))
            db = comp if s["profit"] > 0 else comp * 0.4
        ok = [vol <= 0.30, d_year <= 0]
        if pe is not None:
            ok.append(pe <= -0.55)
        items.append({"name": s["name"], "grp": s.get("grp", ""), "ai": s["ai"],
                      "d_peak": d_peak, "d_year": d_year, "vol": vol, "pe": pe,
                      "db": db, "profit": s["profit"],
                      "hit": sum(ok), "all": len(ok),
                      "fin": _board_fin(s["code"], s["name"]),
                      "pei": _pe_info(s["code"], s["name"], rows),
                      "f27": s.get("f27")})

    if not items:
        return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;"
                "border:1px solid #e5e5ea;'>"
                "<div style='font-size:15px;font-weight:600;color:#1a1a1a;margin-bottom:6px;'>🧭 板块火候</div>"
                "<div style='font-size:12px;color:#ff9500;line-height:1.7;'>"
                "板块接口没取到（东财，海外 IP 常被挡）。本地跑可以正常显示。</div></div>")

    def kpi(val, label, color, sub=""):
        s2 = f"<div style='font-size:9px;color:#8e8e93;margin-top:1px;'>{sub}</div>" if sub else ""
        return (f"<div style='flex:1;text-align:center;'>"
                f"<div style='font-size:17px;font-weight:700;color:{color};line-height:1.25;'>{val}</div>"
                f"<div style='font-size:9px;color:#8e8e93;'>{label}</div>{s2}</div>")

    body = ""
    prev_grp = None
    for it in items:
        if it["grp"] and it["grp"] != prev_grp:
            body += (f"<div style='font-size:10px;color:#8e8e93;letter-spacing:1px;"
                     f"padding:10px 0 1px;'>{it['grp']}</div>")
            prev_grp = it["grp"]

        fin = it["fin"]
        if fin and fin["gm"] is not None:
            gm = fin["gm"]
            arrow = ""
            if fin["gm_prev"] is not None:
                d = gm - fin["gm_prev"]
                arrow = "↑" if d > 0.3 else ("↓" if d < -0.3 else "→")
            c_gm = "#34c759" if gm >= 25 else ("#ff9500" if gm >= 15 else "#ff3b30")
            gm_txt = f"{gm:.1f}%{arrow}"
        else:
            c_gm, gm_txt = "#8e8e93", "—"

        if fin and len(fin["q"]) >= 5:
            q = fin["q"]
            yoy = (q[-1] / q[-5] - 1) if q[-5] > 0 else None
            if yoy is None:
                c_gr, gr_txt = "#8e8e93", "—"
            else:
                c_gr = "#ff3b30" if yoy > 0 else "#34c759"
                gr_txt = f"{yoy*100:+.0f}%"
            seq = "→".join(f"{v:.0f}" for v in q[-4:])
        else:
            c_gr, gr_txt, seq = "#8e8e93", "—", "—"

        pei = it["pei"]
        if pei and pei["pe"]:
            pe_v = pei["pe"]
            c_pe = "#34c759" if pe_v <= 30 else ("#ff9500" if pe_v <= 60 else "#ff3b30")
            pe_txt = f"{pe_v:.0f}x"
            sub_pe = (f"分位{pei['pct']:.0f}" if pei["pct"] is not None else "")
        else:
            c_pe, pe_txt, sub_pe = "#8e8e93", "—", ""

        if it["hit"] == it["all"]:
            c_hit = "#34c759"
        elif it["hit"] >= it["all"] - 1:
            c_hit = "#ff9500"
        else:
            c_hit = "#ff3b30"

        nm = it["name"] + ("·AI" if it["ai"] else "")
        db_html = ""
        if it["db"] is not None:
            if it["db"] >= 70:
                c_db, db_tag = "#ff3b30", "🔥双击前夜"
            elif it["db"] >= 45:
                c_db, db_tag = "#ff9500", "⭐接近"
            else:
                c_db, db_tag = "#8e8e93", "观望"
            if it["profit"] is not None and it["profit"] <= 0:
                db_tag += " ⚠️"
            db_html = f"<span style='color:{c_db};font-weight:700;'>双击潜力 {it['db']:.0f}分 {db_tag}</span>"
        f27_html = ""
        if it["f27"] is not None:
            if it["f27"] >= 0.5:
                c_f, f_tag = "#34c759", "2027高增"
            elif it["f27"] >= 0.2:
                c_f, f_tag = "#ff9500", "2027中增"
            elif it["f27"] >= 0:
                c_f, f_tag = "#8e8e93", "2027低增"
            else:
                c_f, f_tag = "#ff3b30", "2027下滑"
            f27_html = f"<span style='color:{c_f};'>· {f_tag}</span>"
        body += (
            "<div style='border-bottom:1px dashed #f2f2f7;padding:9px 0 8px;'>"
            "<div style='display:flex;align-items:center;'>"
            f"<div style='flex:1;font-size:13px;color:#2a2a2a;font-weight:{600 if it['ai'] else 400};'>{nm}</div>"
            f"<div style='font-size:11px;font-weight:700;color:{c_hit};'>{it['hit']}/{it['all']}</div></div>"
            "<div style='display:flex;align-items:flex-start;margin-top:4px;'>"
            + kpi(gm_txt, "质量 毛利率", c_gm)
            + kpi(gr_txt, "增速 净利同比", c_gr)
            + kpi(pe_txt, "估值 PE", c_pe, sub_pe)
            + "</div>"
            f"<div style='font-size:9px;color:#8e8e93;margin-top:4px;'>"
            f"单季净利 {seq}亿　缩量{it['vol']*100:.0f}%　距峰{it['d_peak']*100:.0f}%　"
            f"年初{it['d_year']*100:+.0f}%　{db_html}{f27_html}</div>"
            "</div>")

    semi_rows = cache_rows.get("BK1036") or _board_monthly("BK1036") or cache_rows.get("BK1329")
    auto_rows = cache_rows.get("BK1237")
    rot = _rotation(semi_rows, auto_rows) if semi_rows and auto_rows else None
    if rot:
        up = rot["chg"] > 0
        c_rot = "#ff9500" if up else "#8e8e93"
        d1 = rot.get("chg1", 0)
        rot_txt = (f"机器人÷半导体 近{rot['span']}月 "
                   f"<b style='color:{c_rot};'>{rot['chg']*100:+.1f}%</b>"
                   f"　近1月 <b style='color:{'#ff9500' if d1>0 else '#8e8e93'};'>{d1*100:+.1f}%</b>"
                   f"　{'热钱在往机器人流' if up else '热钱还在半导体'}")
    else:
        rot_txt = "机器人÷半导体 相对强度：数据不足"

    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;"
            "border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>🧭 板块火候 · AI 链</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:3px 0 6px;'>"
            "上面看值不值得买（质量·增速·估值），下面看什么时候买（单季净利·缩量·位置）</div>"
            + body +
            f"<div style='font-size:10px;color:#666;margin-top:9px;padding:7px 9px;background:#f8f9fa;"
            f"border-radius:8px;line-height:1.7;'>🔄 轮动观察：{rot_txt}</div>"
            "<div style='font-size:10px;color:#8e8e93;line-height:1.8;margin-top:8px;'>"
            "质量＝加权毛利率，箭头为同比变化；增速＝单季净利同比（对上年同季）<br>"
            "估值＝东财板块 PE，分位＝在 2021–2025 各年末切片中的位置（粗粒度）<br>"
            "缩量≤30% / 年初≤0 / 估值压缩≤−55% 计入达标<br>"
            "<b>双击潜力</b>＝估值压缩深度（超跌）×盈利抬升：压缩越深＋盈利越涨分越高；盈利下滑打折并标⚠️（防戴维斯双杀陷阱）<br>"
            "profit＝2026 三季报实际增速（东财业绩报表，代表股合成）；"
            "f27＝2027 预期增速（同花顺一致预期，按机构覆盖数加权；机构越多越可信，暴增股分歧大易滞后低估）</div></div>")

def build_macro_mapping_card(quotes, sector_etfs):
    m = MACRO_DATA
    html = "<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px; border:1px solid #e5e5ea;'>"
    html += "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:12px;'>🌐 宏观定价与中美AI映射验证</div>"

    html += (
        f"<div style='font-size:13px; line-height:1.9; color:#2a2a2a; padding:6px 0; border-bottom:1px dashed #f2f2f7;'>"
        f"🇺🇸 <b>美联储：加息定价已近乎充分</b>"
        f"<span style='color:#666; font-size:11px;'>（CME FedWatch，{m['cme_date']}）</span><br>"
        f"<span style='color:#666; font-size:12px;'>12月加息概率 <b style='color:#ff3b30;'>{m['cme_hike_prob']}</b> ｜ "
        f"点阵图年底利率中值 {m['fed_median_rate']} ｜ 核心PCE预测 {m['fed_pce']}</span></div>"
    )

    html += (
        f"<div style='font-size:13px; line-height:1.9; color:#2a2a2a; padding:6px 0; border-bottom:1px dashed #f2f2f7;'>"
        f"🇨🇳 <b>中国央行：LPR按兵不动，基调“适度宽松”</b><br>"
        f"<span style='color:#666; font-size:12px;'>1年期LPR {m['lpr_1y']} ｜ 5年期以上LPR {m['lpr_5y']} ｜ 已连续{m['lpr_months']}个月持平</span></div>"
    )

    us_changes = []
    us_html = "<div style='margin-top:8px; font-size:13px; color:#2a2a2a;'><b>🇺🇸 美股AI核心（最新收盘）</b><br><div style='margin-top:6px; display:flex; flex-wrap:wrap; gap:6px;'>"
    for name, code in US_AI_CODES.items():
        chg = quotes.get(code, {}).get("change", 0.0)
        us_changes.append(chg)
        color = "#ff3b30" if chg > 0 else ("#34c759" if chg < 0 else "#2a2a2a")
        us_html += f"<span style='background:#f8f9fa; padding:2px 8px; border-radius:4px;'>{name} <span style='color:{color}; font-weight:bold;'>{chg:+.2f}%</span></span>"
    us_html += "</div></div>"
    html += us_html

    ai_etf_change = quotes.get(sector_etfs["AI算力"]["code"], {}).get("change", 0.0)
    semi_etf_change = quotes.get(sector_etfs["半导体"]["code"], {}).get("change", 0.0)
    zjxc_change = quotes.get("sz300308", {}).get("change", 0.0)
    xys_change = quotes.get("sz300502", {}).get("change", 0.0)

    us_hw_avg = sum(us_changes[:4]) / 4 if len(us_changes) >= 4 else 0.0

    if us_hw_avg > 0 and ai_etf_change > 0:
        status, status_color = "✅ 中美AI硬件共振", "#34c759"
    elif us_hw_avg < 0 and ai_etf_change > 0:
        status, status_color = "⚠️ A股走出独立韧性", "#ff9500"
    elif us_hw_avg > 0 and ai_etf_change < 0:
        status, status_color = "⚠️ A股未跟随美股上涨", "#ff3b30"
    else:
        status, status_color = "🔻 中美AI硬件同步回调", "#34c759"

    html += (
        f"<div style='margin-top:12px; padding-top:10px; border-top:1px dashed #e5e5ea; font-size:13px; line-height:1.9; color:#2a2a2a;'>"
        f"<b>🇨🇳 A股上游硬件（实时）</b>：<br>"
        f"<div style='margin-top:6px; background:#f8f9fa; padding:8px; border-radius:6px;'>"
        f"AI算力ETF：<span style='color:{'#ff3b30' if ai_etf_change>0 else '#34c759'}; font-weight:bold;'>{ai_etf_change:+.2f}%</span> | "
        f"半导体ETF：<span style='color:{'#ff3b30' if semi_etf_change>0 else '#34c759'}; font-weight:bold;'>{semi_etf_change:+.2f}%</span><br>"
        f"中际旭创：<span style='color:{'#ff3b30' if zjxc_change>0 else '#34c759'}; font-weight:bold;'>{zjxc_change:+.2f}%</span> | "
        f"新易盛：<span style='color:{'#ff3b30' if xys_change>0 else '#34c759'}; font-weight:bold;'>{xys_change:+.2f}%</span></div>"
        f"<div style='margin-top:10px; font-weight:bold; color:{status_color}; font-size:13px;'>{status}</div>"
        f"<div style='font-size:11px; color:#666; margin-top:4px;'>* 状态基于美股AI硬件均值（{us_hw_avg:+.2f}%）与A股AI算力ETF（{ai_etf_change:+.2f}%）对比</div>"
        f"</div>"
    )
    html += "</div>"
    return html

def build_hot_sector_card(hs300_change):
    try:
        df = ak.stock_board_industry_name_em()
        df = df[['板块名称', '涨跌幅', '换手率', '总市值']].copy()
        df.columns = ['板块', '涨跌幅', '换手率', '总市值']
        for col in ['涨跌幅', '换手率', '总市值']:
            df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)
        df['成交额'] = df['总市值'] * (df['换手率'] / 100)
        total_amount = df['成交额'].sum()
        df['成交额占比'] = df['成交额'] / total_amount if total_amount > 0 else 0
        df['相对涨幅'] = df['涨跌幅'] - hs300_change
        def minmax(series):
            if series.max() == series.min(): return 50.0
            return (series - series.min()) / (series.max() - series.min() + 1e-9) * 100
        df['score_amount'] = minmax(df['成交额占比']) * 0.40
        df['score_turnover'] = minmax(df['换手率']) * 0.35
        df['score_change'] = minmax(df['相对涨幅']) * 0.25
        df['总分'] = df['score_amount'] + df['score_turnover'] + df['score_change']
        top10 = df.nlargest(10, '总分')
        html = "<div style='background-color:#ffffff; border-radius: 12px; padding: 16px; margin-bottom: 12px; border: 1px solid #e5e5ea;'>"
        html += "<div style='font-size: 15px; font-weight: 600; color: #1a1a1a; margin-bottom: 12px;'>🔥 热门行业板块（量·换手·涨幅）</div>"
        for _, row in top10.iterrows():
            color = "#ff3b30" if row['涨跌幅'] > 0 else ("#34c759" if row['涨跌幅'] < 0 else "#2a2a2a")
            icon = "🔺" if row['涨跌幅'] > 0 else ("🔻" if row['涨跌幅'] < 0 else "➖")
            html += (
                f"<div style='font-size:14px; line-height:1.8; padding:6px 0; border-bottom:1px dashed #f2f2f7; color:#2a2a2a;'>"
                f"<b>{row['板块']}</b>　热度 <b>{row['总分']:.0f}</b>　"
                f"{icon} <span style='color:{color};font-weight:bold;'>{row['涨跌幅']:+.2f}%</span>　"
                f"<span style='color:#666666; font-size:12px;'>成交占比 {row['成交额占比']*100:.1f}% | 换手率 {row['换手率']:.1f}%</span></div>"
            )
        html += "</div>"
        return html
    except Exception:
        try:
            df = ak.stock_board_industry_summary_ths()
            df = df[['板块', '涨跌幅', '总成交额']].copy()
            df['涨跌幅'] = pd.to_numeric(df['涨跌幅'], errors='coerce').fillna(0)
            df['总成交额'] = pd.to_numeric(df['总成交额'], errors='coerce').fillna(0)
            total_amount = df['总成交额'].sum()
            df['成交额占比'] = df['总成交额'] / total_amount
            df['相对涨幅'] = df['涨跌幅'] - hs300_change
            def minmax(series):
                if series.max() == series.min(): return 50.0
                return (series - series.min()) / (series.max() - series.min() + 1e-9) * 100
            df['总分'] = minmax(df['成交额占比']) * 0.60 + minmax(df['相对涨幅']) * 0.40
            top10 = df.nlargest(10, '总分')
            html = "<div style='background-color:#ffffff; border-radius: 12px; padding: 16px; margin-bottom: 12px; border: 1px solid #e5e5ea;'>"
            html += "<div style='font-size: 15px; font-weight: 600; color: #1a1a1a; margin-bottom: 12px;'>🔥 热门行业板块（量·涨幅）</div>"
            for _, row in top10.iterrows():
                color = "#ff3b30" if row['涨跌幅'] > 0 else ("#34c759" if row['涨跌幅'] < 0 else "#2a2a2a")
                icon = "🔺" if row['涨跌幅'] > 0 else ("🔻" if row['涨跌幅'] < 0 else "➖")
                html += (
                    f"<div style='font-size:14px; line-height:1.8; padding:6px 0; border-bottom:1px dashed #f2f2f7; color:#2a2a2a;'>"
                    f"<b>{row['板块']}</b>　热度 <b>{row['总分']:.0f}</b>　"
                    f"{icon} <span style='color:{color};font-weight:bold;'>{row['涨跌幅']:+.2f}%</span>　"
                    f"<span style='color:#666666; font-size:12px;'>成交占比 {row['成交额占比']*100:.1f}%</span></div>"
                )
            html += "</div>"
            return html
        except Exception:
            return "<div style='background-color:#ffffff; border-radius: 12px; padding: 16px; margin-bottom: 12px; border: 1px solid #e5e5ea;'><div style='font-size: 15px; font-weight: 600; color: #1a1a1a; margin-bottom: 12px;'>🔥 热门行业板块</div><div style='color:#ff3b30; font-size:14px;'>由于海外网络限制，无法获取行业板块数据。</div></div>"

# ===== 公司业绩跟踪（独立页面 track.html）=====
STOCK_TRACK = [
    ("国产算力 · 华为链", [
        ("000628", "高新发展"), ("002261", "拓维信息"), ("000034", "神州数码"),
        ("600410", "华胜天成"), ("002463", "沪电股份"),
    ]),
    ("集成电路封测", [
        ("600584", "长电科技"), ("002156", "通富微电"),
        ("002185", "华天科技"), ("688362", "甬矽电子"),
    ]),
    ("半导体设备", [
        ("002371", "北方华创"), ("688012", "中微公司"), ("688072", "拓荆科技"),
    ]),
    ("半导体材料", [
        ("688126", "沪硅产业"), ("300666", "江丰电子"), ("688019", "安集科技"),
    ]),
    ("数字芯片设计", [
        ("688256", "寒武纪"), ("688041", "海光信息"), ("603986", "兆易创新"),
    ]),
    ("集成电路制造", [
        ("688981", "中芯国际"), ("688347", "华虹公司"),
    ]),
    ("自动化设备", [
        ("300124", "汇川技术"), ("002747", "埃斯顿"), ("300607", "拓斯达"),
    ]),
]

_ZCFZ_CACHE = {}
_RPT_CACHE = {}

def _zcfz_table(period):
    """某期全市场合同负债：{代码: 元}"""
    if period in _ZCFZ_CACHE:
        return _ZCFZ_CACHE[period]
    t = {}
    try:
        df = ak.stock_zcfz_em(date=period)
        col = None
        for c in df.columns:
            if "合同负债" in str(c):
                col = c
                break
        if col is not None:
            for _, r in df.iterrows():
                try:
                    t[str(r["股票代码"])] = float(r[col])
                except Exception:
                    continue
    except Exception:
        t = {}
    _ZCFZ_CACHE[period] = t
    return t

def _deep_reports(code, min_pages=6):
    """东财个股研报。窗口从 2025-01-01 起，只留 >= min_pages 页的深度报告。
    返回 dict：status = ok / only_short / none"""
    if code in _RPT_CACHE:
        return _RPT_CACHE[code]
    allr, res = [], {"list": [], "status": "none", "total": 0, "max_pages": 0}
    try:
        url = "https://reportapi.eastmoney.com/report/list"
        params = {"industryCode": "*", "pageSize": 50, "industry": "*", "rating": "",
                  "ratingChange": "", "beginTime": "2025-01-01", "endTime": "2026-12-31",
                  "pageNo": 1, "qType": 0, "code": code, "pageNum": 1}
        r = requests.get(url, params=params, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        for it in (r.json().get("data") or []):
            try:
                pg = int(it.get("attachPages") or 0)
            except Exception:
                pg = 0
            allr.append({"title": (it.get("title") or "")[:40],
                         "org": it.get("orgSName") or "",
                         "date": (it.get("publishDate") or "")[:10],
                         "pages": pg,
                         "url": "https://data.eastmoney.com/report/zw_stock.jshtml?encodeUrl=" + (it.get("encodeUrl") or ""),
                         "rating": it.get("emRatingName") or ""})
        deep = [x for x in allr if x["pages"] >= min_pages]
        deep.sort(key=lambda x: (-x["pages"], x["date"]))
        mx = max([x["pages"] for x in allr], default=0)
        if deep:
            res = {"list": deep[:3], "status": "ok", "total": len(allr), "max_pages": mx}
        elif allr:
            res = {"list": [], "status": "only_short", "total": len(allr), "max_pages": mx}
        else:
            res = {"list": [], "status": "none", "total": 0, "max_pages": 0}
    except Exception:
        res = {"list": [], "status": "error", "total": 0, "max_pages": 0}
    _RPT_CACHE[code] = res
    return res

# ===== 研报预测验证（人工核验后累积）=====
# (股票代码, 预测年份, 机构, 分析师, 预测归母净利/亿, 实际归母净利/亿)
REPORT_SCORE = [
    ("002371", 2024, "群益证券", "朱吉X",       58.00, 56.22),
    ("600584", 2024, "万联证券", "夏清X",       21.88, 16.09),
    ("600584", 2024, "开源证券", "罗X",         24.75, 16.09),
    ("002463", 2024, "信达证券", "莫文X",       24.95, 25.87),
    ("002463", 2024, "开源证券", "罗X",         20.76, 25.87),
    ("002156", 2024, "华安证券", "陈耀X",        8.19,  6.78),
    ("300124", 2024, "华安证券", "张志X",       57.07, 42.85),
    ("688012", 2024, "国信证券", "胡X",         20.51, 16.16),
    ("002261", 2024, "民生证券", "吕X",          1.86, -1.00),
    ("002463", 2025, "信达证券", "莫文X",       37.11, 38.22),
    ("002371", 2025, "华安证券", "陈耀X",       77.12, 55.22),
    ("002156", 2025, "华安证券", "陈耀X",       10.20, 12.19),
    ("688012", 2025, "华安证券", "陈耀X",       24.76, 21.11),
    ("601138", 2025, "信达证券", "莫文X",      345.20, 352.86),
    ("300433", 2025, "信达证券", "莫文X",       52.51, 40.18),
    ("688521", 2025, "信达证券", "莫文X",       -2.89, -5.28),
]

_STOCK_NAME = {c: n for _, lst in STOCK_TRACK for c, n in lst}

def _band(forecast, actual):
    """三档判定，按误差范围表述，避免评价性词汇。"""
    if actual is None or actual == 0:
        return ("无法判断", "#8e8e93")
    if (actual < 0 < forecast) or (actual > 0 > forecast):
        return (">30%", "#ff3b30")
    e = forecast / actual - 1
    if abs(e) <= 0.10:
        return ("≤10%", "#34c759")
    if abs(e) <= 0.30:
        return ("10~30%", "#ff9500")
    return (">30%", "#ff3b30")

def build_score_html():
    """研报预测验证块：逐条对照 + 分析师准确度排行"""
    if not REPORT_SCORE:
        return ""

    rows = ""
    for code, year, org, who, fc, ac in sorted(REPORT_SCORE, key=lambda x: (x[0], x[1])):
        label, color = _band(fc, ac)
        nm = _STOCK_NAME.get(code, code)
        ac_txt = f"{ac:.1f}亿" if ac is not None else "—"
        rows += ("<div style='display:flex;align-items:center;padding:7px 0;"
                 "border-bottom:1px dashed #f2f2f7;font-size:12px;'>"
                 f"<div style='flex:1;color:#2a2a2a;'>{nm} <span style='color:#8e8e93;'>{year}</span></div>"
                 f"<div style='width:88px;color:#8e8e93;text-align:right;'>{who}@{org[:2]}</div>"
                 f"<div style='width:52px;text-align:right;color:#2a2a2a;'>{fc:.1f}亿</div>"
                 f"<div style='width:52px;text-align:right;color:#8e8e93;'>{ac_txt}</div>"
                 f"<div style='width:40px;text-align:right;font-weight:700;color:{color};'>{label}</div>"
                 "</div>")

    agg = {}
    for code, year, org, who, fc, ac in REPORT_SCORE:
        label, _ = _band(fc, ac)
        a = agg.setdefault((who, org), {"≤10%": 0, "10~30%": 0, ">30%": 0, "无法判断": 0, "n": 0})
        a[label] += 1
        a["n"] += 1
    rank = sorted(agg.items(), key=lambda kv: (-(kv[1]["≤10%"] / kv[1]["n"]), kv[1][">30%"]))

    rank_html = ""
    for (who, org), a in rank:
        good, n = a["≤10%"], a["n"]
        color = "#34c759" if good == n else ("#ff9500" if good > 0 or a["10~30%"] > 0 else "#ff3b30")
        dots = "".join(["●"] * good + ["◐"] * a["10~30%"] + ["○"] * a[">30%"])
        rank_html += ("<div style='display:flex;align-items:center;padding:6px 0;"
                      "border-bottom:1px dashed #f2f2f7;font-size:12px;'>"
                      f"<div style='flex:1;color:#2a2a2a;'>{who} <span style='color:#8e8e93;font-size:10px;'>{org}</span></div>"
                      f"<div style='width:80px;text-align:right;color:{color};letter-spacing:2px;'>{dots}</div>"
                      f"<div style='width:50px;text-align:right;color:#8e8e93;'>{good}/{n}</div></div>")

    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;"
            "border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>📏 研报预测偏差</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 10px;line-height:1.7;'>"
            "拿年报后（4–5月）的全年预测，对实际完成的归母净利<br>"
            "档位：误差 ≤10%（绿）／10~30%（橙）／>30%（红）</div>"
            "<div style='display:flex;font-size:10px;color:#8e8e93;padding-bottom:5px;"
            "border-bottom:1px solid #e5e5ea;'>"
            "<div style='flex:1;'>个股</div><div style='width:88px;text-align:right;'>分析师</div>"
            "<div style='width:52px;text-align:right;'>预测</div>"
            "<div style='width:52px;text-align:right;'>实际</div>"
            "<div style='width:40px;text-align:right;'>判定</div></div>"
            + rows +
            "<div style='font-size:11px;font-weight:600;color:#1a1a1a;margin:14px 0 6px;'>"
            "分析师准确度（按团队算，不按机构）</div>"
            "<div style='display:flex;font-size:10px;color:#8e8e93;padding-bottom:5px;"
            "border-bottom:1px solid #e5e5ea;'>"
            "<div style='flex:1;'>分析师</div><div style='width:80px;text-align:right;'>战绩</div>"
            "<div style='width:50px;text-align:right;'>≤10%/总</div></div>"
            + rank_html +
            f"<div style='font-size:10px;color:#8e8e93;line-height:1.8;margin-top:10px;'>"
            f"已核验 {len(REPORT_SCORE)} 组 · 大机构有多个独立团队，按机构合并算会失真<br>"
            f"● ≤10%　◐ 10~30%　○ >30%</div></div>")

# ===== 第三方数据源地图（研报里真正值钱的部分）=====
# (数据源, 提供什么, 出现在谁的报告里, 可信度)
DATA_MAP = [
    ("Marvell",        "定制 XPU 市场 CAGR 47%、XPU 附加组件 90%、云厂商 capex", "芯原·莫文X", "高"),
    ("SEMI",           "全球晶圆厂设备（WFE）销售额", "北方华创·国金", "高"),
    ("Gartner",        "全球集成电路封测市场规模", "通富·华安", "高"),
    ("Yole Group",     "全球先进封装市场规模、晶圆级封装占比", "长电·万联", "高"),
    ("Prismark",       "AI 服务器/HPC 用 PCB 复合增长率", "沪电·信达", "高"),
    ("IDC",            "全球 AI 总投资规模与 CAGR", "长电·万联", "高"),
    ("芯思想研究院",    "全球委外封测营收、OSAT 市占率排名", "长电·万联", "中"),
    ("中国经济信息社",  "全球半导体 IP 市场规模", "芯原·莫文X", "中"),
    ("Counterpoint",   "AI 芯片需求结构", "通富·华安", "中"),
    ("睿工业",         "中国工业自动化市场规模", "汇川·华安", "中"),
    ("NE 时代",        "新能源车电控/电驱市占率", "汇川·华安", "中"),
]

def build_datamap_html():
    """把研报引用的第三方数据源摊开：这些才是能直接采信的部分"""
    if not DATA_MAP:
        return ""
    rows = ""
    for src, what, who, grade in DATA_MAP:
        gc = "#34c759" if grade == "高" else "#ff9500"
        rows += ("<div style='padding:7px 0;border-bottom:1px dashed #f2f2f7;'>"
                 "<div style='display:flex;align-items:center;font-size:12px;'>"
                 f"<div style='flex:1;color:#2a2a2a;font-weight:600;'>{src}</div>"
                 f"<div style='color:{gc};font-weight:700;'>{grade}</div></div>"
                 f"<div style='font-size:10px;color:#8e8e93;line-height:1.6;margin-top:2px;'>"
                 f"{what}<br>出自：{who}</div></div>")
    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;"
            "border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>📚 报告里的第三方数据源</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 10px;line-height:1.7;'>"
            "研报真正的价值，是把这些海外付费数据库翻成中文<br>"
            "这部分可以直接采信；研报自己算的预测，打七折看</div>"
            + rows +
            "<div style='font-size:10px;color:#8e8e93;line-height:1.8;margin-top:10px;'>"
            "可信度「高」＝国际主流机构，口径稳定、被广泛引用<br>"
            "「中」＝国内研究机构或行业协会，口径可能有调整</div></div>")

# ===== 分析师绑定：谁盯哪只票，可信到什么程度 =====
ANALYST_BIND = [
    {"code": "002463", "name": "沪电股份", "who": "莫文X", "org": "信达证券",
     "rec": "2/2 ≤10%", "use": "预测直接用，误差约 −3%", "why": "PCB 是他主链"},
    {"code": "601138", "name": "工业富联", "who": "莫文X", "org": "信达证券",
     "rec": "1/1 ≤10%", "use": "预测直接用，误差约 −2%", "why": "服务器代工，与 PCB 同链"},
    {"code": "300433", "name": "蓝思科技", "who": "莫文X", "org": "信达证券",
     "rec": "1/1 >30%", "use": "只看数据，预测打七折", "why": "消费电子，非其主链"},
    {"code": "688521", "name": "芯原股份", "who": "莫文X", "org": "信达证券",
     "rec": "1/1 >30%", "use": "只看数据，预测参考性低", "why": "亏损标的"},
    {"code": "600584", "name": "长电科技", "who": "陈耀X", "org": "华安证券",
     "rec": "1/1 ≤10%", "use": "预测直接用，误差约 +2%", "why": "封测是他主链"},
    {"code": "688008", "name": "澜起科技", "who": "陈耀X", "org": "华安证券",
     "rec": "1/1 ≤10%", "use": "预测直接用，误差约 +3%", "why": "芯片设计，与封测同链"},
    {"code": "002156", "name": "通富微电", "who": "陈耀X", "org": "华安证券",
     "rec": "2/2 10~30%", "use": "预测打七折", "why": "封测，偏差常在 10~30%"},
    {"code": "688012", "name": "中微公司", "who": "周尔X", "org": "东吴证券",
     "rec": "1/1 ≤10%", "use": "预测直接用，误差约 +4%", "why": "半导体设备是他主链"},
    {"code": "002747", "name": "埃斯顿", "who": "周尔X", "org": "东吴证券",
     "rec": "1/1 >30%", "use": "只看数据，预测参考性低", "why": "机器人非其主链"},
    {"code": "300124", "name": "汇川技术", "who": "曾朵X", "org": "东吴证券",
     "rec": "1/1 10~30%", "use": "预测打七折", "why": "工控主链，偏差约 17%"},
]

def build_bind_html():
    if not ANALYST_BIND:
        return ""
    ok = [b for b in ANALYST_BIND if "≤10%" in b["rec"]]
    rows = ""
    for b in ANALYST_BIND:
        good = "≤10%" in b["rec"]
        color = "#34c759" if good else "#ff9500"
        rows += ("<div style='padding:8px 0;border-bottom:1px dashed #f2f2f7;'>"
                 "<div style='display:flex;align-items:center;font-size:12px;'>"
                 f"<div style='flex:1;color:#2a2a2a;font-weight:600;'>{b['name']}</div>"
                 f"<div style='color:{color};font-weight:700;'>{b['who']} · {b['rec']}</div></div>"
                 f"<div style='font-size:10px;color:#8e8e93;line-height:1.6;margin-top:2px;'>"
                 f"{b['use']}　（{b['why']}）</div></div>")
    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;"
            "border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>🎯 跟踪绑定</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 10px;line-height:1.7;'>"
            f"误差≤10% 的 {len(ok)} 只：预测可直接用 · 其余的只用数据和产业链信息</div>"
            + rows +
            "<div style='font-size:10px;color:#8e8e93;line-height:1.8;margin-top:10px;'>"
            "绑定规则：分析师只在「主链」内偏差小，离开主链偏差显著放大</div></div>")

def build_track_html():
    """第二张网页：板块 → 热门个股 → 业绩跟踪"""
    rows_html = ""
    for group, stocks in STOCK_TRACK:
        rows_html += (f"<div style='font-size:13px;font-weight:700;color:#1a1a1a;"
                      f"margin:18px 0 6px;padding-left:8px;border-left:3px solid #ff9500;'>{group}</div>")
        for code, name in stocks:
            cum, rev_list, gm_list = [], [], []
            ok = True
            for p in _PERIODS:
                t = _fin_table(p)
                if not t or code not in t:
                    ok = False
                    break
                n, rv, gm = t[code]
                cum.append(n)
                rev_list.append(rv)
                gm_list.append(gm)
            if not ok or len(cum) != len(_PERIODS):
                rows_html += (f"<div style='padding:10px 0;border-bottom:1px dashed #f2f2f7;'>"
                              f"<b>{name}</b> <span style='color:#8e8e93;font-size:11px;'>{code}</span>"
                              f"<div style='font-size:11px;color:#8e8e93;'>财务数据没取到</div></div>")
                continue

            def single(seq, i):
                return seq[i] if p_is_q1(i) else seq[i] - seq[i - 1]

            def p_is_q1(i):
                return _PERIODS[i].endswith("0331")

            q = [single(cum, i) for i in range(len(cum))]
            qr = [single(rev_list, i) for i in range(len(rev_list))]

            def pct(a, b):
                if b is None or b == 0:
                    return None
                return a / b - 1

            yoy_q = pct(q[-1], q[-5]) if len(q) >= 5 else None
            mom_q = pct(q[-1], q[-2]) if len(q) >= 2 and q[-2] != 0 else None
            yoy_r = pct(qr[-1], qr[-5]) if len(qr) >= 5 else None
            gm = gm_list[-1]
            gm_yoy = (gm - gm_list[-5]) if (gm is not None and gm_list[-5] is not None) else None

            zc = _zcfz_table("20260930")
            zc_prev = _zcfz_table("20250930")
            cl = zc.get(code)
            cl_yoy = pct(cl, zc_prev.get(code)) if (cl and zc_prev.get(code)) else None

            def cell(v, good_when_pos=True, unit="%"):
                if v is None:
                    return "<span style='color:#c7c7cc;'>—</span>"
                n = round(v * 100)
                if n == 0:
                    n = 0
                col = "#ff3b30" if n > 0 else ("#34c759" if n < 0 else "#8e8e93")
                return f"<span style='color:{col};font-weight:700;'>{n:+.0f}%</span>"

            gm_txt = (f"{gm:.1f}%" if gm is not None else "—")
            gm_arrow = ""
            if gm_yoy is not None:
                gm_arrow = "↑" if gm_yoy > 0.3 else ("↓" if gm_yoy < -0.3 else "→")

            rp = _deep_reports(code)
            if rp["status"] == "ok":
                rpt_html = ""
                for one in rp["list"]:
                    rpt_html += (f"<div style='font-size:10px;line-height:1.7;'>"
                                 f"<a href='{one['url']}' style='color:#007aff;text-decoration:none;'>{one['title']}</a>"
                                 f"<span style='color:#8e8e93;'> · {one['org']} · {one['date']} · "
                                 f"<b>{one['pages']}页</b></span></div>")
            elif rp["status"] == "only_short":
                rpt_html = (f"<div style='font-size:10px;color:#ff9500;line-height:1.7;'>"
                            f"⚠ 2025 年以来 {rp['total']} 篇研报，全部不足 6 页"
                            f"（最长 {rp['max_pages']} 页），无深度报告可看</div>")
            elif rp["status"] == "error":
                rpt_html = ("<div style='font-size:10px;color:#c7c7cc;'>研报接口没取到</div>")
            else:
                rpt_html = (f"<div style='font-size:10px;color:#ff9500;line-height:1.7;'>"
                            f"⚠ 东财研报库 2025 年以来没有该股的任何研报</div>")

            rows_html += (
                "<div style='padding:11px 0;border-bottom:1px dashed #f2f2f7;'>"
                f"<div style='font-size:14px;font-weight:600;color:#2a2a2a;'>"
                f"{name} <span style='color:#8e8e93;font-size:11px;font-weight:400;'>{code}</span></div>"
                "<div style='display:flex;margin:6px 0 4px;'>"
                f"<div style='flex:1;text-align:center;'><div style='font-size:9px;color:#8e8e93;'>营收同比</div>"
                f"<div style='font-size:14px;'>{cell(yoy_r)}</div></div>"
                f"<div style='flex:1;text-align:center;'><div style='font-size:9px;color:#8e8e93;'>净利同比</div>"
                f"<div style='font-size:14px;'>{cell(yoy_q)}</div></div>"
                f"<div style='flex:1;text-align:center;'><div style='font-size:9px;color:#8e8e93;'>净利环比</div>"
                f"<div style='font-size:14px;'>{cell(mom_q)}</div></div>"
                f"<div style='flex:1;text-align:center;'><div style='font-size:9px;color:#8e8e93;'>合同负债同比</div>"
                f"<div style='font-size:14px;'>{cell(cl_yoy)}</div></div>"
                f"<div style='flex:1;text-align:center;'><div style='font-size:9px;color:#8e8e93;'>毛利率</div>"
                f"<div style='font-size:14px;font-weight:700;color:#2a2a2a;'>{gm_txt}{gm_arrow}</div></div>"
                "</div>"
                f"<div style='font-size:9px;color:#8e8e93;margin-top:4px;'>深度研报</div>{rpt_html}"
                "</div>")

    score_html = build_score_html()
    datamap_html = build_datamap_html()
    bind_html = build_bind_html()
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>公司业绩跟踪</title>
<meta property="og:type" content="website">
<meta property="og:title" content="公司业绩跟踪 · 全市场复盘面板">
<meta property="og:description" content="按板块分组的公司业绩跟踪：单季业绩、同比环比、深度研报，每日自动更新">
<meta property="og:image" content="https://wuwugene-design.github.io/Market_Dashboard/cover.png">
<meta property="og:url" content="https://wuwugene-design.github.io/Market_Dashboard/track.html">
<meta name="twitter:card" content="summary_large_image">
<script async src="//busuanzi.ibruce.info/busuanzi/2.3/busuanzi.pure.mini.js"></script>
<style>
body{{margin:0;padding:12px;background:#f2f2f7;font-family:-apple-system,'PingFang SC',sans-serif;}}
.wrap{{max-width:520px;margin:0 auto;}}
.card{{background:#fff;border-radius:12px;padding:16px;border:1px solid #e5e5ea;}}
a{{-webkit-tap-highlight-color:transparent;}}
</style></head><body><div class="wrap">
<div style="background:#fff;border-radius:12px;padding:14px 16px;margin-bottom:12px;border:1px solid #e5e5ea;">
<div style="font-size:16px;font-weight:700;color:#1a1a1a;">📈 公司业绩跟踪</div>
<div style="font-size:11px;color:#8e8e93;margin-top:4px;line-height:1.7;">
按板块分组 · 业绩取单季（累计相减）· 同比对上年同季 · 环比对上季<br>
深度研报＝东财研报库中页数 ≥6 的，按页数排序取前 3；短报告已过滤</div>
</div>
<div class="card">{rows_html}
<div style="font-size:10px;color:#8e8e93;line-height:1.8;margin-top:14px;">
合同负债＝预收款类负债，用作在手订单的代理指标；部分公司缺失属正常<br>
券商 EPS 预测未展示（口径差异大），深度研报里有原始数据，自行判断</div>
</div>
{bind_html}
{datamap_html}
{score_html}
<div style="text-align:center;margin:14px 0 6px;">
<a href="index.html" style="font-size:13px;color:#007aff;text-decoration:none;">← 返回主看板</a></div>
<div id="stats_box" style="display:none;text-align:center;font-size:11px;color:#b0b0b5;padding:2px 0 24px;">
<span id="busuanzi_container_site_pv" style="display:none;">总访问 <span id="busuanzi_value_site_pv"></span> 次</span>
<span style="margin:0 8px;">·</span>
<span id="busuanzi_container_site_uv" style="display:none;">访客 <span id="busuanzi_value_site_uv"></span> 人</span></div>
<script>if(location.search.indexOf('stats=1')>=0){{var s=document.getElementById('stats_box');if(s)s.style.display='';}}</script>
</div></body></html>"""

# ===== 周期位置卡片：各细分盈利在加速/减速/过峰/转负哪个期 =====
CYCLE_STOCKS = [
    ("封测", "长电科技", "600584"),
    ("设备", "北方华创", "002371"),
    ("数字芯片", "海光信息", "688041"),
    ("存储·消费", "兆易创新", "603986"),
]

def _cycle_phase(yoy_prev, yoy, qoq):
    if yoy is None:
        return ("—", "#8e8e93")
    if yoy < 0:
        return ("转负", "#ff3b30")
    if qoq is not None and qoq < -0.05:
        return ("过峰", "#ff9500")
    if qoq is not None and qoq > 0.05:
        return ("加速", "#34c759")
    return ("减速", "#ff9500")

def build_cycle_card():
    rows = ""
    for grp, name, code in CYCLE_STOCKS:
        cum = []
        for p in _PERIODS:
            t = _fin_table(p)
            row = t.get(code) if t else None
            cum.append(row[0] / 1e8 if row else None)
        if len(cum) < 6 or any(v is None for v in cum[-5:]):
            continue
        single = []
        for i, v in enumerate(cum):
            single.append(v if i == 0 else (v - cum[i-1] if cum[i-1] is not None else None))
        i = len(single) - 1
        yoy = single[i] / single[i-4] - 1 if single[i-4] else None
        qoq = single[i] / single[i-1] - 1 if single[i-1] else None
        yoy_prev = single[i-1] / single[i-5] - 1 if single[i-5] else None
        phase, c_ph = _cycle_phase(yoy_prev, yoy, qoq)
        yt = "%+.0f%%" % (yoy*100) if yoy is not None else "—"
        qt = "%+.0f%%" % (qoq*100) if qoq is not None else "—"
        rows += ("<div style='display:flex;align-items:center;padding:7px 0;border-bottom:1px dashed #f2f2f7;font-size:13px;'>"
                 f"<div style='flex:1;color:#2a2a2a;'><b>{name}</b> <span style='color:#8e8e93;font-size:11px;'>{grp}</span></div>"
                 f"<div style='width:70px;text-align:right;color:#8e8e93;'>单季同比 <b style='color:#2a2a2a;'>{yt}</b></div>"
                 f"<div style='width:70px;text-align:right;color:#8e8e93;'>环比 <b style='color:#2a2a2a;'>{qt}</b></div>"
                 f"<div style='width:52px;text-align:right;font-weight:700;color:{c_ph};'>{phase}</div></div>")
    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>🔄 周期位置（盈利）</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 10px;'>"
            "单季同比（滞后）＋环比（领先）；环比先掉头＝过峰信号，同比转负＝底部信号</div>"
            "<div style='display:flex;font-size:10px;color:#8e8e93;padding-bottom:5px;border-bottom:1px solid #e5e5ea;'>"
            "<div style='flex:1;'>细分</div><div style='width:70px;text-align:right;'>盈利增速</div>"
            "<div style='width:70px;text-align:right;'>方向</div><div style='width:52px;text-align:right;'>阶段</div></div>"
            + rows + "</div>")

# ===== 需求两条线卡片：AI/服务器 vs 消费类（现货价＝需求领先信号） =====
DEMAND_LINES = [
    {"name": "AI/服务器", "price": "GPU租金", "chg": "跌40%", "status": "开始过峰", "c": "#ff9500",
     "ev": "英伟达+103%·云capex+75%至$730亿，但11/19出口管制后租金松动"},
    {"name": "消费类", "price": "NAND现货", "chg": "跌20%", "status": "已过峰", "c": "#ff3b30",
     "ev": "手机承受不起涨价，现货先跌，合约价23个月首跌"},
]

def build_demand_card():
    rows = ""
    for d in DEMAND_LINES:
        rows += ("<div style='padding:8px 0;border-bottom:1px dashed #f2f2f7;'>"
                 f"<div style='font-size:13px;color:#2a2a2a;'><b>{d['name']}</b> "
                 f"<span style='color:{d['c']};font-weight:700;'>{d['status']}</span> "
                 f"<span style='color:#8e8e93;font-size:11px;'>（{d['price']} {d['chg']}）</span></div>"
                 f"<div style='font-size:10px;color:#8e8e93;margin-top:2px;'>{d['ev']}</div></div>")
    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>🧭 需求两条线（AI vs 消费）</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 10px;'>"
            "现货价＝需求领先信号（先于盈利变化）；GPU租金对应AI需求、NAND现货对应消费需求</div>"
            + rows + "</div>")

# ===== 产能周期卡片：产能爬坡时间表 + 供给弹性分化 =====
CAPACITY_RAMP = [
    ("美光", "Idaho ID1+铜锣", "2027年中"),
    ("SK海力士", "龙仁Y1", "2027下半年"),
    ("台积电", "亚利桑那N3", "2027Q3"),
    ("长江存储", "武汉三厂", "2027爬坡"),
    ("长鑫存储", "DRAM扩产", "2027年42万片"),
]

def build_capacity_card():
    rows = ""
    for v, p, t in CAPACITY_RAMP:
        rows += ("<div style='display:flex;align-items:center;padding:5px 0;border-bottom:1px dashed #f2f2f7;font-size:12px;'>"
                 f"<div style='flex:1;color:#2a2a2a;'><b>{v}</b> <span style='color:#8e8e93;font-size:10px;'>{p}</span></div>"
                 f"<div style='color:#ff9500;font-weight:600;'>{t}</div></div>")
    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>🏭 产能周期（慢变量）</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 8px;'>"
            "2027 是产能集中释放年；买点（盈利转负）≈ 2027-2028，股价提前约半年见底</div>"
            "<div style='font-size:10px;color:#8e8e93;padding-bottom:4px;border-bottom:1px solid #e5e5ea;'>"
            "分厂商投产时间表</div>"
            + rows +
            "<div style='font-size:10px;color:#8e8e93;margin-top:8px;line-height:1.6;'>"
            "供给弹性：<b>DRAM低</b>（HBM占用+建厂慢）→过峰晚 ｜ <b>NAND高</b>（层数迁移）→过峰早（已过峰）</div>"
            "</div>")

# ===== 宏观温度计卡片：国债/金价/美加息/利差/人民币 =====
MACRO_THERMOMETER = [
    {"name": "中国10年国债", "value": "1.55%", "note": "历史新低", "c": "#34c759"},
    {"name": "金价", "value": "4800美元", "note": "历史新高", "c": "#ff3b30"},
    {"name": "美联储", "value": "12月加息25bp", "note": "终端4.625%", "c": "#ff3b30"},
    {"name": "中美利差", "value": "倒挂350bp", "note": "近纪录361bp", "c": "#ff9500"},
    {"name": "人民币", "value": "升值4.7%", "note": "贸易顺差撑住", "c": "#34c759"},
]

def _fetch_macro():
    """自动抓取宏观数据：国债/利差/汇率/金价（美联储手动）"""
    items = []
    try:
        start = (datetime.now() - timedelta(days=7)).strftime("%Y%m%d")
        df = ak.bond_zh_us_yield_em(start_date=start)
        if len(df):
            r = df.iloc[-1]
            cn10 = float(r["中国国债收益率10年"]); us10 = float(r["美国国债收益率10年"])
            sp = (cn10 - us10) * 100
            items.append({"name": "中国10年国债", "value": "%.2f%%" % cn10, "note": "历史新低", "c": "#34c759"})
            items.append({"name": "中美利差", "value": "倒挂%.0fbp" % abs(sp), "note": "美债%.2f%%" % us10, "c": "#ff9500"})
    except Exception:
        pass
    try:
        df = ak.fx_spot_quote()
        row = df[df["货币对"] == "USD/CNY"]
        if len(row):
            items.append({"name": "人民币", "value": "%.2f" % float(row.iloc[0]["买报价"]), "note": "USD/CNY", "c": "#34c759"})
    except Exception:
        pass
    try:
        df = ak.spot_hist_sge(symbol="Au99.99")
        if len(df):
            items.append({"name": "金价(上金所)", "value": "%.0f元/克" % float(df.iloc[-1]["close"]), "note": "Au99.99", "c": "#ff3b30"})
    except Exception:
        pass
    items.append({"name": "美联储", "value": "12月加息25bp", "note": "终端4.625%", "c": "#ff3b30"})
    return items

def build_macro_thermometer_card():
    items = _fetch_macro()
    if len(items) < 3:
        items = MACRO_THERMOMETER  # 抓取失败，静态兜底
    rows = ""
    for d in items:
        rows += ("<div style='display:flex;align-items:center;padding:6px 0;border-bottom:1px dashed #f2f2f7;font-size:13px;'>"
                 f"<div style='flex:1;color:#2a2a2a;'>{d['name']}</div>"
                 f"<div style='font-weight:700;color:{d['c']};'>{d['value']}</div>"
                 f"<div style='width:90px;text-align:right;color:#8e8e93;font-size:10px;'>{d['note']}</div></div>")
    return ("<div style='background:#fff;border-radius:12px;padding:16px;margin-bottom:12px;border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px;font-weight:600;color:#1a1a1a;'>🌡️ 宏观温度计</div>"
            "<div style='font-size:11px;color:#8e8e93;margin:4px 0 10px;'>"
            "国债/金价/美加息/利差/汇率，五个宏观温度计一起看（自动抓取，美联储手动）</div>"
            + rows +
            "<div style='font-size:10px;color:#8e8e93;margin-top:8px;line-height:1.6;'>"
            "利差倒挂＝外流压力，但人民币靠贸易顺差＝缓冲；合起来是「资金偏紧＋风险偏好低」的宏观底色</div>"
            "</div>")

def section(title):
    return f"<div style='font-size:13px;font-weight:700;color:#1a1a1a;margin:22px 0 6px;padding-left:10px;border-left:4px solid #ff9500;letter-spacing:1px;'>{title}</div>"

def build_report():
    html_lines = []
    all_codes = list(INDEX_SPOT_MAP.values()) + [info["code"] for info in STOCKS.values()] + [s["code"] for s in SECTOR_ETFS.values()] + list(US_AI_CODES.values())
    quotes = fetch_tencent_quotes(all_codes)
    dj_vals = fetch_danjuan_valuations()

    bj_time = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')

    html_lines.append("<div style='background-color:#f2f2f7; padding: 12px; font-family: -apple-system, sans-serif;'>")
    html_lines.append(f"<div style='text-align:center; font-size:12px; color:#8e8e93; margin-bottom:10px;'>数据更新时间：{bj_time} (每15分钟自动更新)</div>")

    card_style = "background-color: #ffffff; border-radius: 12px; padding: 16px; margin-bottom: 12px; border: 1px solid #e5e5ea;"
    title_style = "font-size: 15px; font-weight: 600; color: #1a1a1a; margin-bottom: 12px;"

    html_lines.append(section("📈 今日市场"))
    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>📊 核心宽基表现</div>")
    broad_names = ["上证指数", "深证成指", "沪深300", "全A指数", "科创50", "创业板指", "创业板50", "创业板300"]
    for name in broad_names:
        change = quotes.get(INDEX_SPOT_MAP[name], {}).get("change", 0.0)
        icon = "🔺" if change > 0 else ("🔻" if change < 0 else "➖")
        color = "#ff3b30" if change > 0 else ("#34c759" if change < 0 else "#2a2a2a")
        big = abs(change) >= 5
        fs = "17px" if big else "14px"
        fw = "700" if big else "600"
        bg = "background:#fff5f5;border-radius:6px;padding:4px 6px;margin:2px 0;" if big else "padding:4px 0;"
        html_lines.append(f"<div style='font-size:{fs}; line-height:1.7; {bg} color:#2a2a2a;'>{name}：{icon} <span style='color:{color};font-weight:{fw};'>{change:+.2f}%</span></div>")
    html_lines.append("</div>")

    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>🎯 核心权重股影响归因</div>")
    drag_list, pull_list, detail_html = [], [], []
    for name, info in STOCKS.items():
        change = quotes.get(info["code"], {}).get("change", 0.0)
        contribution = round(change * (info["weight"] / 100), 2)
        if contribution > 0.05: pull_list.append((name, contribution))
        elif contribution < -0.05: drag_list.append((name, contribution))
        suffix = " <span style='background:#ffe5e5; color:#ff3b30; font-size:10px; padding:2px 6px; border-radius:4px;'>估值偏高</span>" if name in ["中际旭创", "新易盛"] else ""
        color = "#ff3b30" if change > 0 else ("#34c759" if change < 0 else "#2a2a2a")
        action_text = f"拉升 <span style='color:{color};'>{contribution:+.2f}%</span>" if contribution > 0.05 else (f"拖累 <span style='color:{color};'>{contribution:+.2f}%</span>" if contribution < -0.05 else f"影响微弱 ({contribution:+.2f}%)")
        detail_html.append(f"<div style='font-size:14px; line-height:1.8; padding:6px 0; border-bottom:1px dashed #f2f2f7; color:#2a2a2a;'><b>{name}</b>：涨跌 <span style='color:{color};'>{change:+.2f}%</span>，权重 {info['weight']}%，{action_text}{suffix}</div>")

    drag_list.sort(key=lambda x: x[1]); pull_list.sort(key=lambda x: x[1], reverse=True)
    if pull_list: html_lines.append(f"<div style='background:#ffe5e5; padding:10px; margin-bottom:8px; border-radius:8px; font-weight:bold; color:#ff3b30;'>🚀 拉升主力：{'，'.join([f'{x[0]}(+{x[1]}%)' for x in pull_list[:2]])}</div>")
    if drag_list: html_lines.append(f"<div style='background:#e5f8ea; padding:10px; margin-bottom:8px; border-radius:8px; font-weight:bold; color:#34c759;'>🚨 砸盘主力：{'，'.join([f'{x[0]}({x[1]}%)' for x in drag_list[:2]])}</div>")
    if not pull_list and not drag_list: html_lines.append("<div style='background:#f2f2f7; padding:10px; margin-bottom:8px; border-radius:8px; font-weight:bold; color:#666666;'>⚖️ 核心权重股基本按兵不动</div>")
    html_lines.extend(detail_html)
    html_lines.append("</div>")

    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>🧩 细分赛道贡献拆分（估算）</div>")
    cyb_change = quotes.get("sz159915", {}).get("change", 0.0)
    sector_total = 0.0
    for sector, cfg in SECTOR_ETFS.items():
        etf_change = quotes.get(cfg["code"], {}).get("change", 0.0)
        contrib = round(etf_change * (cfg["weight"] / 100), 2)
        sector_total += contrib
        color = "#ff3b30" if contrib > 0 else ("#34c759" if contrib < 0 else "#2a2a2a")
        icon = "🔺" if contrib > 0 else ("🔻" if contrib < 0 else "➖")
        html_lines.append(f"<div style='font-size:14px; line-height:1.8; padding:4px 0; color:#2a2a2a;'>{sector}：{icon} <span style='color:{color};font-weight:bold;'>{contrib:+.2f}%</span><span style='color:#666666; font-size:11px;'> (ETF {etf_change:+.2f}% × 权重{cfg['weight']}%)</span></div>")
    other = round(cyb_change - sector_total, 2)
    other_color = "#ff3b30" if other > 0 else ("#34c759" if other < 0 else "#2a2a2a")
    html_lines.append(f"<div style='margin-top:8px; padding-top:8px; border-top:1px dashed #e5e5ea; font-size:14px; color:#2a2a2a;'>长尾/其他成分：{'🔺' if other > 0 else ('🔻' if other < 0 else '➖')} <span style='color:{other_color}; font-weight:bold;'>{other:+.2f}%</span></div>")
    html_lines.append("</div>")

    hs300_change = quotes.get("sh000300", {}).get("change", 0.0)
    html_lines.append(build_hot_sector_card(hs300_change))

    html_lines.append(section("🧭 周期-盈利-需求"))
    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>💰 核心估值分位（含今年以来PE变动）</div>")
    for name in broad_names: html_lines.append(get_valuation_html(name, dj_vals))
    html_lines.append("</div>")

    html_lines.append(build_sector_card())
    html_lines.append(build_cycle_card())
    html_lines.append(build_demand_card())
    html_lines.append(build_capacity_card())
    html_lines.append(section("🎚️ 策略回测"))
    html_lines.append(build_strategy_card(dj_vals))
    html_lines.append(build_param_audit_card())
    html_lines.append(build_stock_bt_card())

    html_lines.append(section("🔍 个股与宏观"))
    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>🏢 个股估值明细</div>")
    for name, info in STOCKS.items():
        pe = quotes.get(info["code"], {}).get("pe", "NA")
        hist_pct = get_stock_hist_percentile(info["code"])
        try:
            if float(pe) < 0: pe = "亏损"
        except: pass
        html_lines.append(f"<div style='font-size:14px; line-height:1.8; padding:4px 0; color:#2a2a2a;'>{name}：PE <b>{pe}</b>，历史分位 <b>{hist_pct}</b></div>")
    html_lines.append("</div>")

    html_lines.append(build_macro_thermometer_card())
    html_lines.append(build_macro_mapping_card(quotes, SECTOR_ETFS))

    html_lines.append("<div style='font-size: 11px; color: #666666; text-align: center; margin-top: 10px;'>风险提示：数据为复盘口径，不构成投资建议。投资需谨慎。</div>")
    html_lines.append("</div>")
    return "".join(html_lines)

def save_html(report_html):
    full_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
    <meta http-equiv="Pragma" content="no-cache">
    <meta http-equiv="Expires" content="0">
    <meta http-equiv="refresh" content="300">
    <title>全市场复盘面板 · 半导体 ETF 阶梯策略</title>
    <meta property="og:type" content="website">
    <meta property="og:title" content="全市场复盘面板 · 半导体 ETF 阶梯策略">
    <meta property="og:description" content="核心宽基、半导体/机器人板块火候、ETF 阶梯参数体检、公司业绩跟踪，每日自动更新">
    <meta property="og:image" content="https://wuwugene-design.github.io/Market_Dashboard/cover.png">
    <meta property="og:url" content="https://wuwugene-design.github.io/Market_Dashboard/">
    <meta name="twitter:card" content="summary_large_image">
    <script async src="//busuanzi.ibruce.info/busuanzi/2.3/busuanzi.pure.mini.js"></script>
    <style>body {{ margin: 0; background-color: #f2f2f7; }}</style>
</head>
<body>
    {report_html}
</body>
</html>"""

    nav = ("<div style='text-align:center;padding:6px 0 0;'>"
           "<a href='track.html' style='font-size:13px;color:#007aff;text-decoration:none;'>"
           "\U0001F4C8 公司业绩跟踪 \u2192</a></div>"
           "<div id='stats_box' style='display:none;text-align:center;font-size:11px;color:#b0b0b5;padding:2px 0 26px;'>"
           "<span id='busuanzi_container_site_pv' style='display:none;'>总访问 <span id='busuanzi_value_site_pv'></span> 次</span>"
           "<span style='margin:0 8px;'>·</span>"
           "<span id='busuanzi_container_site_uv' style='display:none;'>访客 <span id='busuanzi_value_site_uv'></span> 人</span></div>"
           "<script>if(location.search.indexOf('stats=1')>=0){var s=document.getElementById('stats_box');if(s)s.style.display='';}</script>")
    full_html = full_html.replace("</body>", nav + "</body>")
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(full_html)
    try:
        with open("track.html", "w", encoding="utf-8") as f:
            f.write(build_track_html())
        print("\u516c\u53f8\u8ddf\u8e2a\u9875\u751f\u6210\uff1atrack.html")
    except Exception as e:
        print("track.html \u751f\u6210\u5931\u8d25:", e)

if __name__ == "__main__":
    report = build_report()
    save_html(report)
    print("网页生成完毕：index.html")
