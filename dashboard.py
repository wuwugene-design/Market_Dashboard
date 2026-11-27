import requests
import akshare as ak
import pandas as pd
import os
from datetime import datetime, timezone, timedelta
from scipy.stats import percentileofscore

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
    "创业板50": "SZ399673", "创业板300": "SZ399012",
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
            if pe and pe != 0 and pct is not None:
                result[code] = {"pe": round(float(pe), 2), "pct": round(float(pct) * 100, 1)}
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
    if pe is None or pct is None:
        fallback = FALLBACK_DATA.get(name, {})
        pe = fallback.get('pe', 'NA')
        pct = fallback.get('pct', 'NA')
        note = f"<span style='color:#666666;font-size:11px;'>{fallback.get('note','')}</span>"
    else:
        note = ""
    return f"<div style='font-size:14px; color:#2a2a2a;'>{name}：PE {pe}，分位 {pct} {note}</div>{get_progress_bar(pct)}"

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

def build_report():
    html_lines = []
    all_codes = list(INDEX_SPOT_MAP.values()) + [info["code"] for info in STOCKS.values()] + [s["code"] for s in SECTOR_ETFS.values()]
    quotes = fetch_tencent_quotes(all_codes)
    dj_vals = fetch_danjuan_valuations()

    # 获取北京时间
    bj_time = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
    
    html_lines.append("<div style='background-color:#f2f2f7; padding: 12px; font-family: -apple-system, sans-serif;'>")
    # 顶部时间戳
    html_lines.append(f"<div style='text-align:center; font-size:12px; color:#8e8e93; margin-bottom:10px;'>数据更新时间：{bj_time} (每15分钟自动更新)</div>")

    card_style = "background-color: #ffffff; border-radius: 12px; padding: 16px; margin-bottom: 12px; border: 1px solid #e5e5ea;"
    title_style = "font-size: 15px; font-weight: 600; color: #1a1a1a; margin-bottom: 12px;"

    # 1. 核心宽基表现
    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>📊 核心宽基表现</div>")
    broad_names = ["上证指数", "深证成指", "沪深300", "全A指数", "科创50", "创业板指", "创业板50", "创业板300"]
    for name in broad_names:
        change = quotes.get(INDEX_SPOT_MAP[name], {}).get("change", 0.0)
        icon = "🔺" if change > 0 else ("🔻" if change < 0 else "➖")
        color = "#ff3b30" if change > 0 else ("#34c759" if change < 0 else "#2a2a2a")
        html_lines.append(f"<div style='font-size:14px; line-height:1.8; padding:4px 0; color:#2a2a2a;'>{name}：{icon} <span style='color:{color};font-weight:bold;'>{change:+.2f}%</span></div>")
    html_lines.append("</div>")

    # 2. 权重股归因
    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>🎯 核心权重股影响归因</div>")
    drag_list, pull_list, detail_html = [], [], []
    total_big_contrib = 0.0
    for name, info in STOCKS.items():
        change = quotes.get(info["code"], {}).get("change", 0.0)
        contribution = round(change * (info["weight"] / 100), 2)
        total_big_contrib += contribution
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

    # 3. 细分赛道贡献拆分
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

    # 4. 核心估值
    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>💰 核心估值分位</div>")
    for name in broad_names: html_lines.append(get_valuation_html(name, dj_vals))
    html_lines.append("</div>")

    # 5. 个股估值
    html_lines.append(f"<div style='{card_style}'><div style='{title_style}'>🏢 个股估值明细</div>")
    for name, info in STOCKS.items():
        pe = quotes.get(info["code"], {}).get("pe", "NA")
        hist_pct = get_stock_hist_percentile(info["code"])
        try:
            if float(pe) < 0: pe = "亏损"
        except: pass
        html_lines.append(f"<div style='font-size:14px; line-height:1.8; padding:4px 0; color:#2a2a2a;'>{name}：PE <b>{pe}</b>，历史分位 <b>{hist_pct}</b></div>")
    html_lines.append("</div>")

    html_lines.append("<div style='font-size: 11px; color: #666666; text-align: center; margin-top: 10px;'>风险提示：数据为复盘口径，不构成投资建议。投资需谨慎。</div>")
    html_lines.append("</div>")
    return "".join(html_lines)

def save_html(report_html):
    # 网页设置成每 5 分钟（300秒）自动刷新一次
    full_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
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
