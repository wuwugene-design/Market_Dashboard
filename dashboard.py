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

# ===== 策略配置：全部可调 =====
# 走 ETF：回测序列用实际持有的 ETF，买一填 ETF 成交价（元）；填 None = 用现价
STRATEGY = {
    "targets": [("159915", "创业板ETF", None), ("589980", "科创100ETF", None)],
    "capital": 100, "first": 25, "step": 12.5,
    "levels": 7, "gap": 0.15, "exit_mult": 1.4,
    "pb_gate": 25,          # PB 分位 >= 此值则暂停加仓；None = 关闭
    "sims": 1000, "months": 36,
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

# ===== 策略：ETF 月度序列（防滞后 + 防封锁） =====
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

def _win_rate(buy1, start, rets, cfg):
    lv = [buy1 * (1 - cfg["gap"]) ** i for i in range(cfg["levels"])]
    random.seed(1)
    win = 0
    for _ in range(cfg["sims"]):
        p = start
        cash = cfg["capital"] - cfg["first"]
        lots = [cfg["first"] / buy1] + [0.0] * (cfg["levels"] - 1)
        filled = 1
        for _m in range(cfg["months"]):
            p *= math.exp(random.choice(rets))
            while filled < cfg["levels"] and p <= lv[filled]:
                a = min(cfg["step"], cash)
                lots[filled] = a / lv[filled]
                cash -= a
                filled += 1
            if p >= buy1 * cfg["exit_mult"]:
                win += 1
                break
    return win / cfg["sims"]

def build_strategy_card(dj_vals):
    cfg = STRATEGY
    rows = []
    for code, name, buy1 in cfg["targets"]:
        closes = _etf_monthly(code)
        if not closes or len(closes) < 24:
            continue
        start = closes[-1]
        b = float(buy1) if buy1 else start
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
        win = _win_rate(b, start, rets, cfg)

        pb_pct = dj_vals.get(DANJUAN_MAP.get(name, ""), {}).get("pb_pct")
        allow = pb_pct is None or pb_pct < cfg["pb_gate"]
        gate = "可加仓" if allow else f"暂停加仓（闸门 {cfg['pb_gate']}）"
        pb_txt = f"PB分位 {pb_pct} · {gate}" if pb_pct is not None else f"PB分位 NA · {gate}"

        exit_pt = b * cfg["exit_mult"]
        years = cfg["months"] / 12
        if start >= exit_pt:
            need_txt = "现价已在 1.4 线上方"
        else:
            need = (exit_pt / start) ** (1 / years) - 1
            need_txt = f"{int(years)}年需年化 {need * 100:.1f}%"

        color = "#34c759" if win >= 0.6 else ("#ff9500" if win >= 0.4 else "#ff3b30")
        rows.append(
            "<div style='display:flex; justify-content:space-between; align-items:center;"
            " padding:10px 0; border-bottom:1px dashed #f2f2f7;'>"
            f"<div><div style='font-size:14px; color:#2a2a2a; font-weight:600;'>{name}</div>"
            f"<div style='font-size:11px; color:#8e8e93; margin-top:3px; line-height:1.6;'>"
            f"买一 {b:.2f} · 1.4线 {exit_pt:.2f} · 现价 {start:.2f} 元<br>"
            f"{pb_txt} · {need_txt}</div></div>"
            f"<div style='font-size:26px; font-weight:700; color:{color};'>{win * 100:.0f}%</div></div>")

    if not rows:
        return ("<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px; border:1px solid #e5e5ea;'>"
                "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:6px;'>🎚️ 当前买点胜率</div>"
                "<div style='font-size:13px; color:#ff3b30;'>ETF 数据获取失败（网络波动），稍后刷新或重试。</div></div>")

    return ("<div style='background:#fff; border-radius:12px; padding:16px; margin-bottom:12px;"
            " border:1px solid #e5e5ea;'>"
            "<div style='font-size:15px; font-weight:600; color:#1a1a1a; margin-bottom:6px;'>🎚️ 当前买点胜率</div>"
            + "".join(rows) +
            f"<div style='font-size:11px; color:#8e8e93; margin-top:8px;'>"
            f"* {cfg['months']} 个月内从现价触及 1.4 线的模拟概率"
            f"（{cfg['sims']} 次，档距 {cfg['gap'] * 100:.0f}%）</div></div>")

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
        html_lines.append(f"<div style='font-size:14px; line-height:1.8; padding:4px 0; color:#2a2a2a;'>{name}：{icon} <span style='color:{color};font-weight:bold;'>{change:+.2f}%</span></div>")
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

    # 🌟 策略胜率卡片
    html_lines.append(build_strategy_card(dj_vals))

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
