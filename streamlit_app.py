"""Sniper Integrated — 股票觀察整合系統 (原型)

整合來源:
  - sniper-v142: 台股+美股策略表、較強的 AI 均線演算 (高低點+穿越扣分+費波加分)、
    短均線回測勝率、yfinance 連線 fallback、6 種戰情判定
  - Sniper-X-V150 (已修 SSL 版): 台股籌碼探針 ChipCrawler (三大法人/融資/借券)、
    連買天數判讀、雙刀流判定。verify=False 已移除。
新增:
  - 觀察清單總覽: 一次掃全部自選股, 一列一檔, 警示優先排序
  - 警示: 跌破/站上短長均、接近短均、近3日黃金/死亡交叉、量增量縮、大漲大跌
  - 總覽可下載 CSV; 籌碼在總覽為選配 (每檔約 15 次交易所請求, 預設關閉, 單檔詳情一定顯示)
台股資料源: 有富果 API key 時優先用富果 (日K還原價+即時報價+三大法人), 失敗自動退回 yfinance/交易所探針; 美股用 yfinance。
金鑰放 Streamlit secrets 的 FUGLE_API_KEY 或環境變數 FUGLE_API_KEY, 絕不寫進程式碼/GitHub。
注意: 觀察參考, 非投資建議。籌碼為盤後資料, 日期以面板標示為準。
"""
import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from scipy.signal import argrelextrema
import requests
import csv
import os
import re
from datetime import date, timedelta
from io import StringIO

VERSION = "Sniper Integrated V1"   # 版本只定義這一次, 避免 v142/V150 的版本錯亂重演
st.set_page_config(page_title=VERSION, layout="wide")

# 密碼門 (選配): secrets 有設 APP_PASSWORD 時, 輸入正確才跑, 保護富果額度不被路人消耗。
# 密碼只存在 Streamlit secrets, 不在程式碼/GitHub, 訪客看不到也拿不到。
try:
    _app_pw = str(st.secrets.get("APP_PASSWORD", ""))
except Exception:
    _app_pw = ""
if _app_pw and not st.session_state.get("authed"):
    st.title(f"🔒 {VERSION}")
    _entered = st.text_input("請輸入密碼", type="password")
    if _entered:
        import hmac
        if hmac.compare_digest(_entered, _app_pw):
            st.session_state["authed"] = True
            st.rerun()
        else:
            st.error("密碼錯誤")
    st.stop()
st.markdown("""
    <style>
    [data-testid="stMetricValue"] { font-size: 1.2rem !important; }
    [data-testid="stMetricLabel"] { font-size: 0.9rem !important; }
    </style>
    """, unsafe_allow_html=True)

# ============================================================
# 1. 策略表 (v142: 台股約80檔 + 美股約40檔, 含名稱表)
# ============================================================
US_STRATEGIES = {
    'NVDA': (19, 58), 'MSFT': (21, 53), 'TSLA': (17, 58), 'GOOGL': (26, 55),
    'AMZN': (19, 47), 'META': (24, 76), 'AAPL': (19, 58), 'TSM': (19, 64),
    'INTC': (27, None), 'AMD': (22, 96), 'ADBE': (25, 63), 'ASML': (24, 51),
    'QCOM': (25, 64), 'NFLX': (23, 65), 'COST': (18, 56), 'MA': (33, None),
    'V': (22, 56), 'HD': (17, 53), 'ZTS': (28, 56), 'TTD': (23, None),
    'JNJ': (26, None), 'IBM': (19, None), 'AVGO': (24, None),
    '^DJI': (20, 45), '^GSPC': (19, 55), '^RUT': (22, 56), '^IXIC': (20, None), '^SOX': (20, None),
    'UNH': (26, 59), 'ULTA': (26, None), 'AMG': (22, None), 'AJG': (23, None),
    'BKNG': (23, None), 'NVO': (26, 57), 'IBP': (20, None), 'PAYC': (20, None),
    'URI': (22, None), 'GIB': (21, None), 'CTAS': (19, None), 'CHE': (24, None)
}

TW_STRATEGIES = {
    '1210': (26, 48), '1216': (26, None), '1477': (25, None), '1514': (None, 51),
    '2006': (21, 48), '2301': (18, 53), '2303': (21, 48), '2308': (27, 97),
    '2313': (20, 61), '2317': (18, 57), '2324': (19, 57), '2327': (20, None),
    '2330': (17, 57), '2337': (28, None), '2344': (31, None), '2345': (28, 60),
    '2352': (19, 59), '2353': (17, 63), '2354': (34, None), '2356': (23, 58),
    '2357': (21, None), '2360': (21, None), '2362': (23, None), '2368': (22, 60),
    '2376': (None, 29), '2377': (18, None), '2379': (26, None), '2382': (23, 57),
    '2383': (18, 50), '2385': (20, 55), '2395': (22, 49), '2404': (29, None),
    '2408': (23, 43), '2409': (18, 52), '2428': (24, 59), '2439': (18, 74),
    '2454': (29, 60), '2472': (24, 48), '2496': (29, None), '2603': (35, None),
    '2727': (28, 46), '2753': (29, 52), '2755': (22, 53), '2891': (18, 47),
    '3005': (21, 62), '3017': (21, 55), '3029': (20, 43), '3036': (18, 53),
    '3037': (35, 70), '3081': (20, 60), '3130': (22, 36), '3231': (26, 76),
    '3443': (18, 67), '3583': (21, 50), '3706': (23, None), '4987': (25, None),
    '5904': (21, 57), '6138': (21, None), '6146': (25, 67), '6176': (22, None),
    '6191': (25, None), '6192': (29, None), '6197': (23, 48), '6201': (34, None),
    '6239': (23, 48), '6279': (19, 53), '6284': (24, 56), '6285': (21, 59),
    '6409': (23, 50), '6667': (26, 44), '6669': (28, 58), '6721': (17, 41),
    '6728': (19, 48), '6805': (18, None), '8210': (25, None), '8367': (22, 55),
    '9939': (17, 57)
}

TW_NAMES = {
    '1210': '大成', '1216': '統一', '1477': '聚陽', '1514': '亞力', '2006': '東和鋼鐵',
    '2301': '光寶', '2303': '聯電', '2308': '台達電', '2313': '華通', '2317': '鴻海',
    '2324': '仁寶', '2327': '國巨', '2330': '台積電', '2337': '旺宏', '2344': '華邦電',
    '2345': '智邦', '2352': '佳世達', '2353': '宏碁', '2354': '鴻準', '2356': '英業達',
    '2357': '華碩', '2360': '致茂', '2362': '藍天', '2368': '金像電', '2376': '技嘉',
    '2377': '微星', '2379': '瑞昱', '2382': '廣達', '2383': '台光電', '2385': '群光',
    '2395': '研華', '2404': '漢唐', '2408': '南亞科', '2409': '友達', '2428': '興勤',
    '2439': '美律', '2454': '聯發科', '2472': '立隆電', '2496': '卓越', '2603': '長榮',
    '2727': '王品', '2753': '八方雲集', '2755': '揚秦', '2891': '中信金', '3005': '神基',
    '3017': '奇鋐', '3029': '零壹', '3036': '文曄', '3037': '欣興', '3081': '聯亞',
    '3130': '104', '3231': '緯創', '3443': '創意', '3583': '辛耘', '3706': '神達',
    '4987': '科誠', '5904': '寶雅', '6138': '茂達', '6146': '耕興', '6176': '瑞儀',
    '6191': '精誠科', '6192': '巨路', '6197': '佳必琪', '6201': '亞弘電', '6239': '力成',
    '6279': '胡連', '6284': '佳邦', '6285': '啟碁', '6409': '旭準', '6667': '信紘科',
    '6669': '緯穎', '6721': '信實', '6728': '上洋', '6805': '富世達', '8210': '勤誠',
    '8367': '建新國際', '9939': '宏全'
}


# ============================================================
# 1.5 富果 Fugle MarketData API (台股)
# 文件: https://developer.fugle.tw/docs/data/http-api/getting-started/
# 認證: header X-API-KEY; 歷史K單次區間須小於1年, 故2年分兩段抓。
# 三大法人 ownership 屬開發者以上方案, 403 時自動退回 V150 交易所探針。
# ============================================================
FUGLE_BASE = "https://api.fugle.tw/marketdata/v1.0/stock"

def fugle_api_key():
    try:
        key = st.secrets.get("FUGLE_API_KEY", "")
        if key: return str(key)
    except Exception:
        pass
    return os.environ.get("FUGLE_API_KEY", "")

def _fugle_get(path, params=None):
    """回傳 (json或None, status)。429/403/401 都不重試, 交給呼叫端退回備援。"""
    key = fugle_api_key()
    if not key: return None, 0
    try:
        res = requests.get(f"{FUGLE_BASE}{path}", params=params or {},
                           headers={"X-API-KEY": key}, timeout=10)
        if res.status_code == 200: return res.json(), 200
        return None, res.status_code
    except Exception:
        return None, -1

@st.cache_data(ttl=3600)
def fetch_fugle_daily(symbol, has_key):
    """近2年日K (還原價)。has_key 只用來讓金鑰剛設定時快取失效, 不含金鑰本身。"""
    if not has_key: return pd.DataFrame()
    today = date.today(); frames = []
    for start, end in [(today - timedelta(days=729), today - timedelta(days=365)),
                       (today - timedelta(days=364), today)]:
        data, status = _fugle_get(f"/historical/candles/{symbol}", {
            "from": start.isoformat(), "to": end.isoformat(), "timeframe": "D",
            "adjusted": "true", "fields": "open,high,low,close,volume", "sort": "asc"})
        if not data or not data.get("data"): return pd.DataFrame()
        frames.append(pd.DataFrame(data["data"]))
    df = pd.concat(frames).drop_duplicates(subset="date").sort_values("date")
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").rename(columns={
        "open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"})
    return df[["Open", "High", "Low", "Close", "Volume"]].astype(float)

@st.cache_data(ttl=60)
def fetch_fugle_quote(symbol, has_key):
    if not has_key: return {}
    data, status = _fugle_get(f"/intraday/quote/{symbol}")
    return data or {}

def merge_quote_into_daily(df, quote):
    """歷史K盤後才更新, 盤中把今日即時報價併成今日K棒, 讓均線/警示是即時的。"""
    if df.empty or not quote or not quote.get("date") or not quote.get("openPrice"):
        return df
    qdate = pd.Timestamp(quote["date"]); df = df.copy()
    close = quote.get("closePrice") or quote.get("lastPrice")
    if not close: return df
    vol_lots = (quote.get("total") or {}).get("tradeVolume") or 0  # 報價量為張, 日K量為股
    row = {"Open": quote["openPrice"], "High": quote.get("highPrice") or close,
           "Low": quote.get("lowPrice") or close, "Close": close,
           "Volume": float(vol_lots) * 1000}
    if qdate > df.index[-1]:
        df.loc[qdate] = row
    elif qdate == df.index[-1]:
        for k, v in row.items():
            if k == "High": df.loc[qdate, k] = max(df.loc[qdate, k], v)
            elif k == "Low": df.loc[qdate, k] = min(df.loc[qdate, k], v)
            elif k == "Volume": df.loc[qdate, k] = max(df.loc[qdate, k], v)
            else: df.loc[qdate, k] = v
    return df

@st.cache_data(ttl=3600)
def fetch_fugle_institutional(symbol, has_key):
    """近45天三大法人 (張)。方案不支援 (403) 或無資料時回空 list, 呼叫端退回探針。"""
    if not has_key: return []
    today = date.today()
    data, status = _fugle_get(f"/ownership/institutional-trades/{symbol}", {
        "from": (today - timedelta(days=45)).isoformat(), "to": today.isoformat(), "sort": "desc"})
    if not data or not data.get("data"): return []
    out = []
    for d in data["data"][:5]:
        out.append({"date": d["date"],
                    "inst": (round(d["foreign"]["net"] / 1000),
                             round(d["trust"]["net"] / 1000),
                             round(d["dealer"]["net"] / 1000))})
    return out

# ============================================================
# 2. 核心演算法 (v142)
# ============================================================
@st.cache_data(ttl=600)
def fetch_data_robust(ticker_symbol):
    try:
        df = yf.Ticker(ticker_symbol).history(period="2y")
        if not df.empty: return df
    except Exception: pass
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"})
    try:
        df = yf.Ticker(ticker_symbol, session=session).history(period="2y")
        if not df.empty: return df
    except Exception: pass
    return pd.DataFrame()

def find_best_ma(df, start_day, end_day):
    """v142 版: 同時看局部高低點 + 穿越過多扣分 + 費波那契加分 (比 V150 只看低點完整)。"""
    closes = df['Close'].values; lows = df['Low'].values; highs = df['High'].values
    n = len(df); best_ma = start_day; best_score = -np.inf
    fib_nums = {21, 34, 55, 89}
    for ma_len in range(start_day, end_day + 1):
        ma_values = df['Close'].rolling(window=ma_len).mean().values
        if n < ma_len + 10: continue
        valid = slice(ma_len, n)
        l_slice, h_slice, ma_slice = lows[valid], highs[valid], ma_values[valid]
        total_error = 0; point_count = 0
        min_idxs = argrelextrema(l_slice, np.less, order=3)[0]
        max_idxs = argrelextrema(h_slice, np.greater, order=3)[0]
        if len(min_idxs) > 0:
            total_error += (np.abs(l_slice[min_idxs] - ma_slice[min_idxs]) / ma_slice[min_idxs]).sum()
            point_count += len(min_idxs)
        if len(max_idxs) > 0:
            total_error += (np.abs(h_slice[max_idxs] - ma_slice[max_idxs]) / ma_slice[max_idxs]).sum()
            point_count += len(max_idxs)
        avg_error = (total_error / point_count) if point_count > 0 else 0.05
        score = 100 - (avg_error * 3000) + (ma_len - start_day) * 0.8
        above = closes[valid] > ma_slice
        crosses = int(np.sum(above[1:] != above[:-1]))   # 修正 v142 用 np.roll 時第一天繞回的問題
        if crosses / (len(ma_slice) / 20.0) > 3.0: score -= 100
        if ma_len in fib_nums: score += 10
        if score > best_score: best_score = score; best_ma = ma_len
    return best_ma

def resolve_ma_params(stock_id, strat, df):
    """大師參數優先 (硬規則): 策略表有值就用大師的, AI 只補缺的那一個, 永不覆蓋。
    例如 2330=(17,57) 兩者皆大師; 1216=(26,None) 短用大師26、長才用AI演算;
    不在策略表的代號 (如 8046) 短長才都用AI演算。"""
    p_short, p_long = strat.get(stock_id, (None, None))
    final_s = p_short if p_short else find_best_ma(df, 16, 25)
    final_l = p_long if p_long else find_best_ma(df, 45, 70)
    src_s = "👑大師" if p_short else "🤖AI"
    src_l = "👑大師" if p_long else "🤖AI"
    return final_s, final_l, f"短{src_s}{final_s} / 長{src_l}{final_l}"

def backtest_stats(df, ma_days):
    ma = df['Close'].rolling(window=ma_days).mean()
    actions = (df['Close'] > ma).astype(int).diff()
    wins = 0; total = 0; holding = False; entry = 0
    for i in range(1, len(df)):
        p = df['Close'].iloc[i]
        if actions.iloc[i] == 1 and not holding: entry = p; holding = True
        elif actions.iloc[i] == -1 and holding:
            if p > entry: wins += 1
            total += 1; holding = False
    return (wins / total * 100) if total > 0 else 0, total

def trend_of(price, ms_v, ml_v):
    if price > ms_v > ml_v: return "🔥 強勢多頭 (抱緊)"
    if ms_v >= price >= ml_v: return "⚠️ 多頭回檔 (買點)"
    if ms_v >= ml_v >= price: return "⚡ 跌破防線 (轉弱)"
    if price > ms_v and ms_v <= ml_v: return "🛡️ 底部反彈 (搶短)"
    if ml_v >= ms_v >= price: return "❄️ 絕對空頭 (觀望)"
    return "🧩 均線糾結 (震盪)"

def alerts_of(df):
    """回傳 (警示文字, 優先級) 優先級越小越需要先看。"""
    out = []; prio = 9
    c, ms, ml = df['Close'], df['MS'], df['ML']
    if c.iloc[-2] >= ms.iloc[-2] and c.iloc[-1] < ms.iloc[-1]: out.append("跌破短均"); prio = min(prio, 1)
    if c.iloc[-2] >= ml.iloc[-2] and c.iloc[-1] < ml.iloc[-1]: out.append("跌破長均"); prio = min(prio, 0)
    if c.iloc[-2] <= ms.iloc[-2] and c.iloc[-1] > ms.iloc[-1]: out.append("站上短均"); prio = min(prio, 2)
    if c.iloc[-2] <= ml.iloc[-2] and c.iloc[-1] > ml.iloc[-1]: out.append("站上長均"); prio = min(prio, 2)
    diff = (ms - ml).tail(4).values
    if len(diff) == 4 and np.any((diff[:-1] <= 0) & (diff[1:] > 0)): out.append("近3日黃金交叉"); prio = min(prio, 2)
    if len(diff) == 4 and np.any((diff[:-1] >= 0) & (diff[1:] < 0)): out.append("近3日死亡交叉"); prio = min(prio, 1)
    bias = (c.iloc[-1] - ms.iloc[-1]) / ms.iloc[-1] * 100
    if abs(bias) <= 2: out.append("接近短均±2%"); prio = min(prio, 3)
    vol_ratio = df['Volume'].iloc[-1] / df['Volume'].tail(21).iloc[:-1].mean() if len(df) > 21 else 1
    if vol_ratio >= 1.8: out.append(f"量增{vol_ratio:.1f}倍"); prio = min(prio, 3)
    elif vol_ratio <= 0.5: out.append("量縮")
    chg = (c.iloc[-1] / c.iloc[-2] - 1) * 100
    if chg >= 5: out.append("大漲"); prio = min(prio, 3)
    if chg <= -5: out.append("大跌"); prio = min(prio, 1)
    return ("、".join(out) if out else "—"), prio

# ============================================================
# 3. 籌碼探針 (V150 已修 SSL 版) + 判讀
# ============================================================
@st.cache_data(ttl=86400)
def get_taiwan_stock_name(stock_id):
    try:
        url = f"https://tw.stock.yahoo.com/quote/{stock_id}"
        res = requests.get(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}, timeout=2)
        if "<title>" in res.text:
            full_title = res.text.split("<title>")[1].split("</title>")[0]
            name = full_title.split("(")[0].replace("個別股行情", "").replace("公司資料", "").strip()
            return name
    except: pass
    return "未知股票"

class ChipCrawler:
    def __init__(self, stock_id, is_otc=False):
        self.stock_id = str(stock_id).strip()
        self.is_otc = is_otc 
        self.headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}

    def get_trend_summary(self, dates, lookback_days=5):
        history = []
        for d in dates:
            if len(history) >= lookback_days: break
            margin = self._get_margin(d)
            inst = self._get_inst(d)
            sbl = self._get_sbl(d)
            if margin or inst or sbl:
                history.append({'date': d, 'margin': margin, 'inst': inst, 'sbl': sbl})
        return history

    def _get_margin(self, date_obj):
        date_str = date_obj.strftime('%Y%m%d')
        if self.is_otc:
            roc_date = f"{date_obj.year - 1911}/{date_obj.month:02d}/{date_obj.day:02d}"
            url = f"https://www.tpex.org.tw/web/stock/margin_trading/margin_balance/margin_bal_result.php?l=zh-tw&o=csv&d={roc_date}&s=0,asc,0"
        else:
            url = f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={date_str}&selectType=ALL&response=csv"
        try:
            res = requests.get(url, headers=self.headers, timeout=4)
            content = res.content.decode('big5', errors='ignore')
            reader = csv.reader(StringIO(content))
            for row in reader:
                if row and self.stock_id in row[0]:
                    def clean(v): return int(str(v).replace(',', '').strip())
                    if self.is_otc: return clean(row[6]), (clean(row[6]) - clean(row[2])), clean(row[14]), (clean(row[14]) - clean(row[10]))
                    else: return clean(row[6]), (clean(row[6]) - clean(row[5])), clean(row[12]), (clean(row[12]) - clean(row[11]))
            return None
        except: return None

    def _get_inst(self, date_obj):
        date_str = date_obj.strftime('%Y%m%d')
        if self.is_otc:
            roc_date = f"{date_obj.year - 1911}/{date_obj.month:02d}/{date_obj.day:02d}"
            url = f"https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php?l=zh-tw&o=csv&se=EW&t=D&d={roc_date}"
        else:
            url = f"https://www.twse.com.tw/rwd/zh/fund/T86?date={date_str}&selectType=ALL&response=json"
        try:
            res = requests.get(url, headers=self.headers, timeout=4)
            if self.is_otc:
                content = res.content.decode('big5', errors='ignore')
                reader = csv.reader(StringIO(content))
                for row in reader:
                    if row and self.stock_id in row[0]:
                        def clean(v): return int(str(v).replace(',', '').strip()) // 1000
                        return clean(row[10]), clean(row[13]), (clean(row[14]) + clean(row[15]))
            else:
                data = res.json()
                if data['stat'] == 'OK':
                    df = pd.DataFrame(data['data'], columns=data['fields'])
                    row = df[df['證券代號'] == self.stock_id]
                    if not row.empty:
                        rec = row.iloc[0]
                        def clean(v): return int(v.replace(',', '').strip()) // 1000
                        d_val = clean(rec.get('自營商買賣超股數', '0')) if '自營商買賣超股數' in rec else clean(rec.get('自營商買賣超股數(自行買賣)', '0')) + clean(rec.get('自營商買賣超股數(避險)', '0'))
                        return clean(rec['外陸資買賣超股數(不含外資自營商)']), clean(rec['投信買賣超股數']), d_val
            return None
        except: return None

    def _get_sbl(self, date_obj):
        date_str = date_obj.strftime('%Y%m%d')
        if self.is_otc:
            roc_date = f"{date_obj.year - 1911}/{date_obj.month:02d}/{date_obj.day:02d}"
            url = f"https://www.tpex.org.tw/web/stock/margin_trading/margin_sbl/margin_sbl_result.php?l=zh-tw&o=csv&d={roc_date}"
        else:
            url = f"https://www.twse.com.tw/rwd/zh/marginTrading/TWT93U?date={date_str}&response=csv"
        try:
            res = requests.get(url, headers=self.headers, timeout=4)
            content = res.content.decode('big5', errors='ignore')
            reader = csv.reader(StringIO(content))
            for row in reader:
                if row and self.stock_id in row[0]:
                    def clean(v): return int(str(v).replace(',', '').strip()) // 1000 
                    return clean(row[12]), (clean(row[12]) - clean(row[8]))
            return None
        except: return None

@st.cache_data(ttl=3600)
def chip_history_cached(stock_id, is_otc, date_strs, use_fugle):
    """回傳 (history, 來源說明)。三大法人優先富果 (1次請求), 融資/借券富果沒有, 仍用 V150 探針。"""
    crawler = ChipCrawler(stock_id, is_otc)
    if use_fugle:
        inst_rows = fetch_fugle_institutional(stock_id, bool(fugle_api_key()))
        if inst_rows:
            hist = []
            for r in inst_rows:
                d = pd.Timestamp(r['date'])
                hist.append({'date': r['date'], 'inst': r['inst'],
                             'margin': crawler._get_margin(d), 'sbl': crawler._get_sbl(d)})
            return hist, "三大法人: 富果; 融資/借券: 交易所探針"
    dates = [pd.Timestamp(d) for d in date_strs]
    hist = crawler.get_trend_summary(dates, lookback_days=5)
    return ([{'date': h['date'].strftime('%Y-%m-%d'), 'margin': h['margin'],
              'inst': h['inst'], 'sbl': h['sbl']} for h in hist],
            "三大法人/融資/借券: 交易所探針")

def chip_judgement(history, trend):
    """V150 判讀: 連買天數 + 外資真假買 + 雙刀流。回傳 (籌碼訊息, 修正後戰情)。"""
    if not history: return "籌碼無資料", trend
    def streak(key, idx):
        n = 0
        for d in history:
            if d[key] and d[key][idx] > 0: n += 1
            else: break
        return n
    trust_streak = streak('inst', 1); foreign_streak = streak('inst', 0); margin_streak = streak('margin', 1)
    latest = history[0]
    f, t, _d = latest['inst'] if latest['inst'] else (0, 0, 0)
    m_bal, m_chg, s_bal, s_chg = latest['margin'] if latest['margin'] else (0, 0, 0, 0)
    sbl_bal, sbl_chg = latest['sbl'] if latest['sbl'] else (0, 0)
    msg = "🟢 籌碼中性"
    if f > 0 and sbl_chg < 0: msg = "🚀 外資真買 (多單+回補)"
    elif f > 0 and sbl_chg > 200: msg = "⚠️ 外資假買 (現貨+避險)"
    elif trust_streak >= 3: msg = f"🔥 投信鎖股 (連買{trust_streak}日)"
    elif foreign_streak >= 3: msg = f"💰 外資波盤 (連買{foreign_streak}日)"
    elif margin_streak >= 3 and ("空頭" in trend or "轉弱" in trend): msg = f"💀 散戶接刀 (資連增{margin_streak}日)"
    elif t > 400: msg = "🚀 投信大買"
    elif f > 800: msg = "💰 外資敲進"
    elif m_chg > 400 and f < -400: msg = "📉 主力出貨 (散戶接手)"
    if ("多頭" in trend or "買點" in trend) and (t > 0 or f > 0) and "假買" not in msg:
        trend = "🏆 雙刀流：多頭確認"
    elif ("空頭" in trend or "轉弱" in trend) and (m_chg > 0 or sbl_chg > 0):
        trend = "💀 雙刀流：空頭警報"
    return msg, trend

# ============================================================
# 4. 單檔分析 (總覽與詳情共用)
# ============================================================
@st.cache_data(ttl=300)
def analyze(stock_id, is_tw, use_fugle):
    symbol = f"{stock_id}.TW" if is_tw else stock_id
    df = pd.DataFrame(); source = "yfinance"; quote = {}
    if is_tw and use_fugle:
        df = fetch_fugle_daily(stock_id, bool(fugle_api_key()))
        if not df.empty:
            quote = fetch_fugle_quote(stock_id, True)
            df = merge_quote_into_daily(df, quote)
            source = "富果"
            symbol = stock_id + (".TWO" if quote.get("exchange") == "TPEx" else ".TW")
    if df.empty:
        df = fetch_data_robust(symbol)
        if df.empty and is_tw:
            symbol = f"{stock_id}.TWO"; df = fetch_data_robust(symbol)
    if df.empty or len(df) < 80: return None, pd.DataFrame()
    strat = TW_STRATEGIES if is_tw else US_STRATEGIES
    final_s, final_l, param_source = resolve_ma_params(stock_id, strat, df)
    df = df.copy()
    df['MS'] = df['Close'].rolling(window=final_s).mean()
    df['ML'] = df['Close'].rolling(window=final_l).mean()
    last, prev = float(df['Close'].iloc[-1]), float(df['Close'].iloc[-2])
    ms_v, ml_v = float(df['MS'].iloc[-1]), float(df['ML'].iloc[-1])
    win, cnt = backtest_stats(df, final_s)
    alert, prio = alerts_of(df)
    def ret(n): return round((last / float(df['Close'].iloc[-1 - n]) - 1) * 100, 2)
    row = {
        '代號': stock_id, '名稱': (quote.get('name') or TW_NAMES.get(stock_id, stock_id)) if is_tw else stock_id,
        '日期': str(df.index[-1].date()), '收盤': round(last, 2),
        '漲跌%': round((last / prev - 1) * 100, 2),
        '短均': final_s, '距短均%': round((last - ms_v) / ms_v * 100, 1),
        '長均': final_l, '距長均%': round((last - ml_v) / ml_v * 100, 1),
        '戰情': trend_of(last, ms_v, ml_v), '警示': alert, '_prio': prio,
        '短均勝率%': round(win), '5日%': ret(5), '20日%': ret(20),
        '參數來源': param_source,
        '資料源': source, '_symbol': symbol, '_is_otc': symbol.endswith('.TWO'),
    }
    return row, df

# ============================================================
# 5. 介面: 觀察清單總覽 + 單檔詳情
# ============================================================
st.sidebar.header(f"🕹️ {VERSION}")
market_mode = st.sidebar.radio("市場", ["🇹🇼 台股", "🇺🇸 美股"], horizontal=True)
is_tw = "🇹🇼" in market_mode
default_list = ['2330', '2317', '2303', '3231', '3037'] if is_tw else ['NVDA', 'TSLA', 'AMD']
lists_key = "lists_" + market_mode          # {清單名: [代號,...]}, 台股/美股分開存
if lists_key not in st.session_state:
    st.session_state[lists_key] = {"預設清單": default_list}
lists = st.session_state[lists_key]
pending = st.session_state.pop("pending_list_" + market_mode, None)
if pending in lists: st.session_state["sel_list_" + market_mode] = pending
list_name = st.sidebar.selectbox("選擇觀察清單", list(lists.keys()), key="sel_list_" + market_mode)

def parse_codes(text):
    """貼上整段文字自動抽代號: 逗號/空白/換行分隔, '2330 台積電' 這種也行。"""
    found = re.findall(r"\d{4,6}[A-Za-z]?|[A-Za-z]{1,5}(?:\.[A-Za-z])?", text or "")
    out = []
    for c in found:
        c = c.upper()
        if c not in out: out.append(c)
    return out

with st.sidebar.expander("🗂️ 管理清單 (新增/貼上匯入)"):
    new_name = st.text_input("新清單名稱", key="new_list_name", placeholder="例如: AI伺服器 / 持股")
    if st.button("建立新清單") and new_name.strip() and new_name.strip() not in lists:
        lists[new_name.strip()] = []
        st.session_state["pending_list_" + market_mode] = new_name.strip()
        st.rerun()
    paste = st.text_area("貼上代號 (逗號/空白/換行皆可)", key="paste_codes",
                         placeholder="2330, 2317, 3037\n或一行一個, 可帶中文名稱")
    col_a, col_b = st.columns(2)
    if col_a.button("加入目前清單"):
        for c in parse_codes(paste):
            if c not in lists[list_name]: lists[list_name].append(c)
        st.rerun()
    if col_b.button("取代目前清單"):
        lists[list_name] = parse_codes(paste)
        st.rerun()
    up = st.file_uploader("或上傳清單檔 (.txt/.csv)", type=["txt", "csv"], key="up_list")
    if up is not None and st.button("匯入上傳檔案"):
        lists[list_name] = parse_codes(up.read().decode("utf-8", errors="ignore"))
        st.rerun()
    st.download_button("⬇️ 下載目前清單 (.txt)", "\n".join(lists[list_name]),
                       file_name=f"{list_name}.txt", mime="text/plain")
    if len(lists) > 1 and st.button("🗑️ 刪除目前清單"):
        del lists[list_name]
        st.session_state["pending_list_" + market_mode] = list(lists.keys())[0]
        st.rerun()
    st.caption("清單存在目前瀏覽器 session, 重新整理會重置; 下載 .txt 備份, 下次貼回或上傳即可。")

def add_stock():
    if st.session_state.get("new_in"):
        v = st.session_state.new_in.strip().upper()
        if v and v not in lists[list_name]:
            lists[list_name].append(v)
    st.session_state.new_in = ""

st.sidebar.text_input("加入單一代號", key="new_in", on_change=add_stock)
watch = st.sidebar.multiselect(f"「{list_name}」內容 (點 x 移除)", lists[list_name], lists[list_name])
lists[list_name] = watch
sort_mode = st.sidebar.selectbox("總覽排序", ["警示優先", "漲跌幅", "距短均%"])
has_fugle = bool(fugle_api_key())
st.sidebar.caption("富果 API: 已設定 ✅" if has_fugle else "富果 API: 未設定 (台股將用 yfinance)")
use_fugle = st.sidebar.checkbox("台股優先用富果行情", value=has_fugle, disabled=not has_fugle) if is_tw else False
chip_in_table = st.sidebar.checkbox("總覽含籌碼判讀 (台股, 較慢)", value=False) if is_tw else False
k_days = st.sidebar.select_slider("詳情K棒天數", options=[30, 60, 120, 240], value=60)
if st.sidebar.button("🔄 清除快取重新抓"):
    st.cache_data.clear(); st.rerun()

st.title(f"📡 {VERSION} — 股票觀察")
st.caption(f"目前清單: {list_name}（{len(watch)} 檔）")
if not watch:
    st.info("觀察清單是空的, 從左側加入代號。")
else:
    rows, frames = [], {}
    bar = st.progress(0, text="掃描觀察清單中...")
    for i, code in enumerate(watch):
        row, df = analyze(code, is_tw, use_fugle)
        if row:
            if is_tw and row['名稱'] == code:
                row['名稱'] = get_taiwan_stock_name(code)
            if chip_in_table:
                hist, _src = chip_history_cached(code, row['_is_otc'],
                        tuple(d.strftime('%Y-%m-%d') for d in df.index[-12:][::-1]), use_fugle)
                msg, row['戰情'] = chip_judgement(hist, row['戰情'])
                row['籌碼'] = msg
                row['籌碼日期'] = hist[0]['date'] if hist else "—"
            rows.append(row); frames[code] = df
        else:
            st.warning(f"{code} 抓不到資料, 已略過")
        bar.progress((i + 1) / len(watch), text=f"掃描 {code} ({i+1}/{len(watch)})")
    bar.empty()

    if rows:
        table = pd.DataFrame(rows)
        if sort_mode == "警示優先": table = table.sort_values(['_prio', '漲跌%'])
        elif sort_mode == "漲跌幅": table = table.sort_values('漲跌%', ascending=False)
        else: table = table.sort_values('距短均%')
        show_cols = [c for c in table.columns if not c.startswith('_')]
        st.subheader("🔭 觀察總覽 (一列一檔)")
        st.dataframe(table[show_cols], use_container_width=True, hide_index=True)
        st.download_button("⬇️ 下載總覽 CSV",
                           table[show_cols].to_csv(index=False).encode('utf-8-sig'),
                           file_name="sniper_watchlist.csv", mime="text/csv")
        st.caption("觀察參考, 非投資建議。籌碼為盤後資料, 日期以籌碼日期/詳情面板為準。")

        st.divider()
        code = st.selectbox("單檔詳情", [r['代號'] for r in rows])
        row = next(r for r in rows if r['代號'] == code); df = frames[code]
        trend = row['戰情']; chip_msg = None; hist = []
        if is_tw:
            with st.spinner('🎯 籌碼探針發射中...'):
                hist, chip_source = chip_history_cached(code, row['_is_otc'],
                        tuple(d.strftime('%Y-%m-%d') for d in df.index[-12:][::-1]), use_fugle)
            chip_msg, trend = chip_judgement(hist, trend)
        st.subheader(f"📊 {row['名稱']} ({row['_symbol']}) — {row['參數來源']}MA")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("收盤", f"{row['收盤']:.2f}", f"{row['漲跌%']:+.2f}%")
        c2.metric(f"距短均({row['短均']})", f"{row['距短均%']:+.1f}%")
        c3.metric(f"距長均({row['長均']})", f"{row['距長均%']:+.1f}%")
        c4.metric("戰情判定", trend, chip_msg)
        st.write(f"警示: {row['警示']}　|　短均回測勝率 {row['短均勝率%']}%　|　5日 {row['5日%']:+.2f}%　20日 {row['20日%']:+.2f}%　|　資料日期 {row['日期']}")
        if is_tw:
            if hist:
                st.markdown(f"### 🔍 籌碼探針 (近{len(hist)}日, 最新 {hist[0]['date']}, 單位: 張)")
                st.caption(chip_source)
                cols = st.columns(len(hist))
                for col, data in zip(cols, hist):
                    f, t, d = data['inst'] if data['inst'] else (0, 0, 0)
                    m_bal, m_chg, s_bal, s_chg = data['margin'] if data['margin'] else (0, 0, 0, 0)
                    sbl_bal, sbl_chg = data['sbl'] if data['sbl'] else (0, 0)
                    with col:
                        st.markdown(f"**{data['date'][5:]}**")
                        st.write(f"外資: {f:+}"); st.write(f"投信: {t:+}"); st.write(f"自營: {d:+}")
                        st.write(f"資增: {m_chg:+}"); st.write(f"資餘: {m_bal}")
                        st.write(f"借券: {sbl_bal} ({sbl_chg:+})")
            else:
                st.warning("⚠️ 籌碼暫時無資料 (交易所維護或盤後尚未公布)。")
        p_df = df.tail(k_days).copy(); p_df.index = p_df.index.strftime('%Y-%m-%d')
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.02, row_width=[0.3, 0.7])
        fig.add_trace(go.Candlestick(x=p_df.index, open=p_df['Open'], high=p_df['High'], low=p_df['Low'], close=p_df['Close'], name='K棒', increasing_line_color='#ef5350', decreasing_line_color='#26a69a'), row=1, col=1)
        fig.add_trace(go.Scatter(x=p_df.index, y=p_df['MS'], name='短', line=dict(color='#ff9800', width=2)), row=1, col=1)
        fig.add_trace(go.Scatter(x=p_df.index, y=p_df['ML'], name='長', line=dict(color='#9c27b0', width=2)), row=1, col=1)
        v_cols = ['#ef5350' if c >= o else '#26a69a' for c, o in zip(p_df['Close'], p_df['Open'])]
        fig.add_trace(go.Bar(x=p_df.index, y=p_df['Volume'], marker_color=v_cols, name='量'), row=2, col=1)
        fig.update_layout(height=450, template="plotly_white", xaxis_rangeslider_visible=False, showlegend=False, margin=dict(l=0, r=10, t=5, b=0), hovermode="x unified", dragmode=False)
        fig.update_xaxes(fixedrange=True, type='category', nticks=6)
        fig.update_yaxes(side="right", fixedrange=True)
        st.plotly_chart(fig, use_container_width=True, config={'displayModeBar': False})
