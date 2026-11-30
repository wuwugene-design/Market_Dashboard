import requests
import akshare as ak
import pandas as pd
import os
import math
import random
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
        df = ak.fund_etf_hist_em(symbol=code, period="daily", start_date="20100101",
                                 end_date="20991231", adjust="qfq")
        return df["日期"].astype(str).tolist(), df["收盘"].astype(float).tolist()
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
    {"code": "BK1331", "name": "数字芯片设计", "grp": "半导体", "ai": 1, "profit": None, "f27": None},
    {"code": "BK1329", "name": "集成电路制造", "grp": "半导体", "ai": 1, "profit": None, "f27": None},
    {"code": "BK1328", "name": "集成电路封测", "grp": "半导体", "ai": 1, "profit": 0.77, "f27": None},
    {"code": "BK1326", "name": "半导体设备",   "grp": "半导体", "ai": 0, "profit": None, "f27": None},
    {"code": "BK1325", "name": "半导体材料",   "grp": "半导体", "ai": 0, "profit": None, "f27": None},
    {"code": "BK1237", "name": "自动化设备",   "grp": "机器人", "ai": 1, "profit": None, "f27": None},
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

def _board_monthly(code):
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
        return out
    except Exception:
        return []

def _board_spot():
    """板块当前 PE 与总市值：{code: (pe, 市值)}"""
    if _SPOT:
        return _SPOT
    try:
        url = "https://push2.eastmoney.com/api/qt/clist/get"
        params = {"pn": 1, "pz": 500, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                  "fid": "f6", "fs": "m:90+t:2", "fields": "f12,f9,f20"}
        r = requests.get(url, params=params, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        for it in r.json()["data"]["diff"]:
            try:
                _SPOT[it["f12"]] = (float(it.get("f9") or 0), float(it.get("f20") or 0))
            except Exception:
                continue
    except Exception:
        _SPOT = {}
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
        cons = ak.stock_board_industry_cons_em(symbol=name)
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
            cons = ak.stock_board_industry_cons_em(symbol=name)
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
        ok = [vol <= 0.30, d_year <= 0]
        if pe is not None:
            ok.append(pe <= -0.55)
        items.append({"name": s["name"], "grp": s.get("grp", ""), "ai": s["ai"],
                      "d_peak": d_peak, "d_year": d_year, "vol": vol, "pe": pe,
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
            f"年初{it['d_year']*100:+.0f}%</div>"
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
            "缩量≤30% / 年初≤0 计入达标；估值压缩需手填 profit 方可计算</div></div>")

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

    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>💰 核心估值分位（含今年以来PE变动）</div>")
    for name in broad_names: html_lines.append(get_valuation_html(name, dj_vals))
    html_lines.append("</div>")

    html_lines.append(build_sector_card())
    html_lines.append(build_strategy_card(dj_vals))
    html_lines.append(build_stock_bt_card())

    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>🏢 个股估值明细</div>")
    for name, info in STOCKS.items():
        pe = quotes.get(info["code"], {}).get("pe", "NA")
        hist_pct = get_stock_hist_percentile(info["code"])
        try:
            if float(pe) < 0: pe = "亏损"
        except: pass
        html_lines.append(f"<div style='font-size:14px; line-height:1.8; padding:4px 0; color:#2a2a2a;'>{name}：PE <b>{pe}</b>，历史分位 <b>{hist_pct}</b></div>")
    html_lines.append("</div>")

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
    <title>全市场复盘面板</title>
    <style>body {{ margin: 0; background-color: #f2f2f7; }}</style>
</head>
<body>
    {report_html}
</body>
</html>"""

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(full_html)

if __name__ == "__main__":
    report = build_report()
    save_html(report)
    print("网页生成完毕：index.html")
