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
    # ETF 名称 → 对应指数，用于取 PB 分位
    "创业板ETF": "SZ399006", "科创100ETF": "SH000698",
}

# 🌟 年初基准PE（2026年1月2日），用于计算今年以来估值消化幅度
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
# ETF 是趋势锚点，个股弹性另算；回测序列用 ETF 前复权价，买一填成交价（元），None = 用现价
STRATEGY = {
    "etfs": [
        ("159915", "创业板ETF", None),
        ("589980", "科创100ETF", None),
        ("512480", "半导体ETF", None),
        ("159992", "创新药ETF", None),
    ],
    "capital": 100, "first": 25, "step": 12.5,
    "levels": 7, "gap": 0.15, "exit_mult": 1.4,
    "pb_gate": 25,          # PB 分位 >= 此值则暂停加仓；None = 关闭
    "sims": 1000, "months": 36,
}

# ===== 个股信号回测（不走定投，单次操作）=====
STOCK_BT = {
    "etf": "159915", "etf_name": "创业板ETF",
    "pool": [("300750", "宁德时代"), ("300059", "东方财富"), ("300760", "迈瑞医疗"),
             ("300274", "阳光电源"), ("300308", "中际旭创"), ("300502", "新易盛")],
    "dd_trigger": 0.15,      # ETF 从历史高点回撤 15% 以上才算深跌区间
    "max_days": 120,         # 最长持有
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

# 🌟 获取估值 HTML（包含今年以来PE变化 + PB）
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

# ===== ETF 阶梯回测 =====
def _etf_monthly(code):
    closes = []
    try:
        df = ak.fund_etf_hist_em(symbol=code, period="daily", start_date="20100101",
                                 end_date="20991231", adjust="qfq")
        closes = [float(x) for x in df["收盘"].tolist()]
    except Exception:
        try:
            prefix = "sz" if code.startswith("1") else "sh"
            df = ak.fund_etf_hist_sina(symbol=prefix + code)
            closes = [float(x) for x in df["close"].tolist()]
        except Exception:
            return []
    if len(closes) < 22:
        return []
    monthly = closes[::21]
    monthly[-1] = closes[-1]      # 最后一个点强制用最新收盘，避免滞后最多 20 个交易日
    return monthly

def _backtest(buy1, start, rets, cfg):
    """返回 (胜率, 期望收益%, 10分位%)，收益为总资金口径"""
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
def _etf_daily(code):
    try:
        df = ak.fund_etf_hist_em(symbol=code, period="daily", start_date="20100101",
                                 end_date="20991231", adjust="qfq")
        return df["日期"].astype(str).tolist(), df["收盘"].astype(float).tolist()
    except Exception:
        return [], []

def _stock_daily(code):
    try:
        df = ak.stock_zh_a_hist(symbol=code, period="daily", start_date="20100101",
                                end_date="20991231", adjust="qfq")
        return (df["日期"].astype(str).tolist(), df["收盘"].astype(float).tolist(),
                df["最高"].astype(float).tolist(), df["最低"].astype(float).tolist())
    except Exception:
        return [], [], [], []

def _signals(closes, dd, ma=10):
    """深跌区间里首次站上 10 日线 = 急跌停稳，才发信号"""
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
        if l[j] <= entry * (1 - sl):      # 同日双触发按止损算，保守
            return -sl
        if h[j] >= entry * (1 + tp):
            return tp
    j = min(i0 + max_days, n - 1)
    return c[j] / entry - 1

def build_stock_bt_card():
    cfg = STOCK_BT
    dates, closes = _etf_daily(cfg["etf"])
    if not closes or len(closes) < 300:
        return ""
    sig = _signals(closes, cfg["dd_trigger"])
    if not sig:
        return ""

    data = {}
    for code, name in cfg["pool"]:
        d, c, h, l = _stock_daily(code)
        if d:
            data[code] = (d, c, h, l)
    if not data:
        return ""

    rows, primary_streak = [], None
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
        wcolor = "#34c759" if wr >= 0.6 else ("#ff9500" if wr >= 0.4 else "#ff3b30")
        ecolor = "#ff3b30" if exp > 0 else "#34c759"
        rows.append(
            "<div style='display:flex; align-items:center; font-size:13px; padding:8px 0;"
            " border-bottom:1px dashed #f2f2f7;'>"
            f"<div style='width:104px; color:#2a2a2a;'>+{tp*100:.0f}% / -{sl*100:.0f}%</div>"
            f"<div style='width:52px; text-align:right; color:#8e8e93;'>{n}</div>"
            f"<div style='width:56px; text-align:right; font-weight:700; color:{wcolor};'>{wr*100:.0f}%</div>"
            f"<div style='width:60px; text-align:right; color:#2a2a2a;'>{aw/al:.2f}</div>"
            f"<div style='width:70px; text-align:right; font-weight:600; color:{ecolor};'>{exp*100:+.2f}%</div>"
            "</div>")

    if not rows:
        return ""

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

    return ("<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px;"
            " border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:6px;'>🎯 个股信号回测</div>"
            f"<div style='font-size:11px; color:#8e8e93; margin-bottom:8px;'>"
            f"{cfg['etf_name']} 回撤超 {cfg['dd_trigger']*100:.0f}% 后首次站上 10 日线 · "
            f"{len(data)} 只个股 · 最长持有 {cfg['max_days']} 日 · 共 {len(sig)} 次信号 · "
            f"最大连亏 {primary_streak} 笔</div>"
            + head + "".join(rows) + note + "</div>")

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
