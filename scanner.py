import os, re, time, requests
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd, yfinance as yf

TOKEN   = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
MODE    = os.environ.get("MODE", "live").strip().lower()   # "live" or "test"

# ================= SETTINGS =================
MIN_CANDLES = 3
MAX_CANDLES = 25
USE_CLOSE_RULE = True            # BUY: close > previous candle HIGH | SELL: close < previous candle LOW
USE_HL_RULE = False              # old rule: BUY each high > previous high | SELL each low < previous low
NOTIFY_STREAK_UPDATES = True     # True = also message when a streak gets longer (4th, 5th candle...)
SCAN_START = dtime(9, 21)        # first scan (after first candle closes)
SCAN_END   = dtime(11, 30)       # stop scanning
EXTRA = ["BANKINDIA", "DATAPATTNS"]
# ============================================

IST = ZoneInfo("Asia/Kolkata")
INDEX_NAMES = {"NIFTY","BANKNIFTY","FINNIFTY","MIDCPNIFTY","NIFTYNXT50","SENSEX","BANKEX","SYMBOL"}

BACKUP = """RELIANCE TCS HDFCBANK ICICIBANK INFY SBIN BHARTIARTL ITC KOTAKBANK LT
AXISBANK HINDUNILVR BAJFINANCE MARUTI SUNPHARMA TMPV TATASTEEL NTPC POWERGRID
ONGC ADANIENT ADANIPORTS COALINDIA JSWSTEEL HCLTECH WIPRO TECHM ULTRACEMCO
ASIANPAINT TITAN NESTLEIND M&M BAJAJFINSV INDUSINDBK HINDALCO GRASIM DRREDDY
CIPLA EICHERMOT HEROMOTOCO BPCL IOC DIVISLAB APOLLOHOSP TATACONSUM BRITANNIA
SBILIFE HDFCLIFE VEDL BANKBARODA PNB CANBK FEDERALBNK IDFCFIRSTB DLF
GAIL SAIL JINDALSTEL TATAPOWER ETERNAL HAL BEL TRENT PFC RECLTD
LUPIN AUROPHARMA BIOCON MUTHOOTFIN CHOLAFIN BAJAJ-AUTO SHRIRAMFIN LICHSGFIN
IRCTC INDIGO NMDC BHEL PIDILITIND GODREJCP DABUR HAVELLS VOLTAS
BANKINDIA DATAPATTNS UNIONBANK IDEA YESBANK RVNL IRFC NHPC SUZLON
ABCAPITAL ABB AUBANK BANDHANBNK BSE CDSL CGPOWER DIXON HDFCAMC HUDCO
JIOFIN KALYANKJIL KEI LODHA MAXHEALTH MAZDOCK MCX MFSL NYKAA OFSS
PAYTM PERSISTENT PETRONET POLYCAB POWERINDIA PRESTIGE SIEMENS SOLARINDS
SUPREMEIND TATAELXSI TATATECH TIINDIA TORNTPHARM TORNTPOWER UNOMINDA
UPL VBL WAAREEENER INOXWIND PPLPHARMA""".split()


def send(text):
    for i in range(0, len(text), 3800):
        try:
            r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                              data={"chat_id": CHAT_ID, "text": text[i:i+3800]}, timeout=20)
            if r.status_code != 200:
                print("Telegram error:", r.text)
        except Exception as e:
            print("Telegram send failed:", e)


def get_symbols():
    try:
        r = requests.get("https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        r.raise_for_status()
        syms = []
        for line in r.text.splitlines():
            p = line.split(",")
            if len(p) < 2:
                continue
            s = p[1].strip().upper()
            if s and s not in INDEX_NAMES and re.fullmatch(r"[A-Z0-9&\-]+", s):
                syms.append(s)
        syms = list(dict.fromkeys(syms))
        if len(syms) >= 100:
            print("F&O list from NSE:", len(syms))
            return syms
    except Exception as e:
        print("NSE list failed:", e)
    print("Using backup list")
    return list(BACKUP)


def download(tickers):
    """Returns {symbol: DataFrame (IST index)}"""
    out = {}
    for i in range(0, len(tickers), 80):
        batch = tickers[i:i+80]
        try:
            df = yf.download(batch, period="5d", interval="5m", group_by="ticker",
                             progress=False, auto_adjust=False, threads=True)
        except Exception as e:
            print("Download error:", e)
            continue
        if df is None or df.empty:
            continue
        for tk in batch:
            try:
                if isinstance(df.columns, pd.MultiIndex):
                    if tk not in df.columns.get_level_values(0):
                        continue
                    x = df[tk].copy()
                else:
                    x = df.copy()
                x = x.dropna(subset=["Open", "High", "Low", "Close"])
                if x.empty:
                    continue
                x.index = x.index.tz_convert(IST) if x.index.tz else x.index.tz_localize("UTC").tz_convert(IST)
                out[tk.replace(".NS", "")] = x
            except Exception:
                continue
    return out


def evaluate(sym, d):
    d = d.between_time("09:15", "15:25")
    if len(d) < MIN_CANDLES or d.index[0].strftime("%H:%M") != "09:15":
        return None
    o, c, h, l = d["Open"].values, d["Close"].values, d["High"].values, d["Low"].values
    if c[0] > o[0]:
        side = "BUY"
    elif c[0] < o[0]:
        side = "SELL"
    else:
        return None
    n = 1
    while n < min(MAX_CANDLES, len(d)):
        ok = (c[n] > o[n]) if side == "BUY" else (c[n] < o[n])
        if not ok:
            break
        if USE_CLOSE_RULE:
            if side == "BUY" and not (c[n] > h[n-1]):
                break
            if side == "SELL" and not (c[n] < l[n-1]):
                break
        if USE_HL_RULE:
            if side == "BUY" and not (h[n] > h[n-1]):
                break
            if side == "SELL" and not (l[n] < l[n-1]):
                break
        n += 1
    if n < MIN_CANDLES:
        return None
    confirm = (d.index[n - 1] + pd.Timedelta(minutes=5)).strftime("%H:%M")   # time the last candle of the streak closed
    return dict(sym=sym, side=side, n=n, confirm=confirm,
                move=(c[n-1] - o[0]) / o[0] * 100, price=c[n-1])


def day_candles(df, day, now):
    d = df[df.index.date == day]
    # drop the candle that is still forming
    return d[d.index + pd.Timedelta(minutes=5) <= now]


def fmt(s, tag=""):
    icon = "🟢 BUY " if s["side"] == "BUY" else "🔴 SELL"
    return f"{icon} {s['sym']} | {s['n']} candles | confirmed {s['confirm']} | {s['move']:+.2f}% | ₹{s['price']:.2f}{tag}"


def run_test(symbols):
    now = datetime.now(IST)
    data = download([s + ".NS" for s in symbols])
    if not data:
        send("⚠️ Test: no data received from Yahoo."); return
    day = max(df.index[-1].date() for df in data.values())
    res = []
    for sym, df in data.items():
        d = day_candles(df, day, now)
        r = evaluate(sym, d)
        if r:
            res.append(r)
    res.sort(key=lambda r: -r["n"])
    buys = [r for r in res if r["side"] == "BUY"][:15]
    sells = [r for r in res if r["side"] == "SELL"][:15]
    msg = f"✅ TEST RUN | date used: {day} | stocks scanned: {len(data)}\n"
    msg += f"Signals: {len(res)} (BUY {sum(r['side']=='BUY' for r in res)}, SELL {sum(r['side']=='SELL' for r in res)})\n\n"
    msg += "\n".join(fmt(r) for r in buys + sells) if res else "No signals found for that day."
    send(msg)


def run_live(symbols):
    tickers = [s + ".NS" for s in symbols]
    if datetime.now(IST).time() > SCAN_END:
        print("Past scan window, exiting."); return
    while datetime.now(IST).time() < SCAN_START:
        time.sleep(15)
    send(f"🤖 F&O candle signal bot started ({len(tickers)} stocks). Scanning every minute till {SCAN_END.strftime('%H:%M')}.")
    notified = {}
    first_scan = True
    while True:
        t0 = time.time()
        now = datetime.now(IST)
        if now.time() > SCAN_END:
            break
        try:
            data = download(tickers)
            today = now.date()
            has_today = any((df.index.date == today).any() for df in data.values())
            if first_scan:
                first_scan = False
                if not has_today:
                    send("ℹ️ No market data for today (holiday or data not available). Bot stopping.")
                    return
            new_lines = []
            for sym, df in data.items():
                r = evaluate(sym, day_candles(df, today, now))
                if not r:
                    continue
                prev = notified.get(sym)
                if prev is None:
                    new_lines.append(fmt(r))
                    notified[sym] = r["n"]
                elif NOTIFY_STREAK_UPDATES and r["n"] > prev:
                    new_lines.append(fmt(r, f" ⬆️ was {prev} candles"))
                    notified[sym] = r["n"]
            if new_lines:
                new_lines.sort(key=lambda x: ("⬆️" not in x, x))   # streak updates first
                send(f"📊 Signals ({now.strftime('%H:%M')} IST)\n" + "\n".join(new_lines))
            print(now.strftime("%H:%M:%S"), "scan done, messages:", len(new_lines))
        except Exception as e:
            print("Scan error:", e)
        time.sleep(max(1, 60 - (time.time() - t0)))
    send(f"🏁 Scan window over. Total stocks with signals today: {len(notified)}")


if __name__ == "__main__":
    syms = get_symbols()
    for e in EXTRA:
        if e not in syms:
            syms.append(e)
    if MODE == "test":
        run_test(syms)
    else:
        run_live(syms)
