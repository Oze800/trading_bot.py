import time
import json
import hmac
import hashlib
import requests
from urllib.parse import urlencode
from datetime import datetime
import math
import os
import signal

# ==================== AYARLAR ====================
API_KEY = "QK0CoHxoLXfbE56Xb3AbptYEav4Haa94dnUCi0QJY8Gu1V8R7Diswf4vNRCF1yvY"
API_SECRET = "HfB5WA5Cd9cKSfBoJxHM18Xjni3fXq59fTH2bSn7b42izDRr7mLx2E9U92NHjeRQ"
MARJIN = 1.71
MIN_BALANCE = 0.5
BASE_URL = "https://fapi.binance.com"

TELEGRAM_AKTIF = True
TELEGRAM_BOT_TOKEN = "8848035945:AAHgRGMRIkNSRQYIz_us9uoM4mhgS2mkEg4"
TELEGRAM_CHAT_ID = "7706140523"

KONTROL_SIKLIGI = 10
COIN_TARAMA_SIKLIGI = 30

MAX_COINS = 20
MIN_VOLUME_24H = 1000000
COIN_BLACKLIST = ['USDCUSDT', 'BUSDUSDT', 'USDPUSDT', 'TUSDUSDT', 'DAIUSDT']
PREFERRED_COINS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'DOGEUSDT', 'AVAXUSDT', 'LINKUSDT']

KALDIRAC_MIN = 10
KALDIRAC_MAX = 100
KALDIRAC_DEFAULT = 100
aktif_kaldirac = KALDIRAC_DEFAULT
aktif_sembol = None
sembol_listesi = []
coin_scores = {}

TAKE_PROFIT_ROI = 250
STOP_LOSS_ROI = -50
TRAILING_STOP_ACTIVE = True
TRAILING_STOP_PERCENT = 15
MAX_POSITION_HOURS = 24
MIN_PROFIT_MINUTES = 10
MIN_PROFIT_ROI = 5

RSI_PERIOD = 14
RSI_OVERBOUGHT = 75
RSI_OVERSOLD = 25
EMA_FAST = 9
EMA_SLOW = 21
EMA_TREND = 50
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
ADX_PERIOD = 14
ADX_TREND_THRESHOLD = 20
FIB_LOOKBACK = 50
FIB_TOLERANCE = 0.5

MAX_DAILY_LOSS = -75
MAX_CONSECUTIVE_LOSSES = 5
MIN_VOLUME_RATIO = 1.2
MAX_SPREAD_PERCENT = 0.15
MAX_FUNDING_RATE = 0.015

CONNECTION_TIMEOUT = 300
RETRY_DELAY = 5

daily_pnl = 0.0
consecutive_losses = 0
last_trade_date = datetime.now().date()
total_trades = 0
highest_roi = 0
bot_start_time = datetime.now()
connection_lost_time = None
emergency_closed = False
loop_count = 0
position_open_time = None

# ==================== TELEGRAM ====================
def telegram_send(message):
    if not TELEGRAM_AKTIF:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        data = {'chat_id': TELEGRAM_CHAT_ID, 'text': message, 'parse_mode': 'HTML'}
        requests.post(url, data=data, timeout=10)
    except:
        pass

# ==================== LOG ====================
def log(msg):
    t = datetime.now().strftime('%H:%M:%S')
    line = f"[{t}] {msg}"
    print(line)
    try:
        with open("bot_log.txt", "a") as f:
            f.write(line + "\n")
    except:
        pass

# ==================== API ====================
def api(method, endpoint, params=None, signed=False):
    url = BASE_URL + endpoint
    if signed:
        if params is None:
            params = {}
        params['timestamp'] = int(time.time() * 1000)
        params['recvWindow'] = 60000
        qs = urlencode(params)
        signature = hmac.new(API_SECRET.encode(), qs.encode(), hashlib.sha256).hexdigest()
        params['signature'] = signature
    for _ in range(3):
        try:
            headers = {'X-MBX-APIKEY': API_KEY}
            r = requests.request(method, url, params=params, headers=headers, timeout=10)
            if r.status_code == 200:
                return r.json()
            time.sleep(1)
        except:
            time.sleep(1)
    return None

def get_klines(symbol, interval='5m', limit=100):
    return api('GET', "/fapi/v1/klines", {'symbol': symbol, 'interval': interval, 'limit': limit})

def get_positions(symbol):
    positions = api('GET', "/fapi/v2/positionRisk", {'symbol': symbol}, True)
    if not positions:
        return 0, 0, 0
    for p in positions:
        if p['symbol'] == symbol:
            return float(p['positionAmt']), float(p['entryPrice']), float(p['unRealizedProfit'])
    return 0, 0, 0

def get_balance():
    balances = api('GET', "/fapi/v2/balance", {}, True)
    if not balances:
        return 0, 0
    for b in balances:
        if b['asset'] == 'USDT':
            return float(b['balance']), float(b['availableBalance'])
    return 0, 0

def set_leverage(symbol, lev):
    return api('POST', "/fapi/v1/leverage", {'symbol': symbol, 'leverage': lev}, True)

def place_order(symbol, side, qty, sl=None, tp=None):
    order = api('POST', "/fapi/v1/order", {'symbol': symbol, 'side': side, 'type': 'MARKET', 'quantity': qty}, True)
    if order and sl and tp:
        s = 'SELL' if side == 'BUY' else 'BUY'
        time.sleep(0.5)
        api('POST', "/fapi/v1/order", {'symbol': symbol, 'side': s, 'type': 'STOP_MARKET', 'stopPrice': sl, 'closePosition': 'true'}, True)
        time.sleep(0.3)
        api('POST', "/fapi/v1/order", {'symbol': symbol, 'side': s, 'type': 'TAKE_PROFIT_MARKET', 'stopPrice': tp, 'closePosition': 'true'}, True)
    return order

def close_position(symbol):
    amt, _, _ = get_positions(symbol)
    if amt != 0:
        side = 'SELL' if amt > 0 else 'BUY'
        return api('POST', "/fapi/v1/order", {'symbol': symbol, 'side': side, 'type': 'MARKET', 'quantity': abs(amt), 'reduceOnly': 'true'}, True)
    return None

def internet_connected():
    try:
        requests.get("https://api.binance.com/api/v3/ping", timeout=3)
        return True
    except:
        return False

def wait_for_internet():
    global connection_lost_time, emergency_closed
    if connection_lost_time is None:
        connection_lost_time = time.time()
    while not internet_connected():
        offline = time.time() - connection_lost_time
        print(f"📡 Internet yok! {offline:.0f}s")
        if offline > CONNECTION_TIMEOUT and not emergency_closed:
            telegram_send("🚨 5dk internetsiz!")
            emergency_closed = True
        time.sleep(RETRY_DELAY)
    connection_lost_time = None
    print("✅ Internet geldi!")

# ==================== TEKNIK GOSTERGELER ====================
def sma(data, period):
    if len(data) < period:
        return [0] * len(data)
    result = [0] * len(data)
    for i in range(period - 1, len(data)):
        result[i] = sum(data[i - period + 1:i + 1]) / period
    return result

def ema(data, period):
    if len(data) < period:
        return [0] * len(data)
    result = [0] * len(data)
    result[period - 1] = sum(data[:period]) / period
    k = 2 / (period + 1)
    for i in range(period, len(data)):
        result[i] = data[i] * k + result[i - 1] * (1 - k)
    return result

def rsi(closes, period=14):
    n = len(closes)
    if n < period + 1:
        return [50] * n
    result = [50] * n
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, n)]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, n)]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    result[period] = 100 if avg_loss == 0 else 100 - (100 / (1 + avg_gain / avg_loss))
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        result[i + 1] = 100 if avg_loss == 0 else 100 - (100 / (1 + avg_gain / avg_loss))
    return result

def macd(closes):
    fast = ema(closes, MACD_FAST)
    slow = ema(closes, MACD_SLOW)
    macd_line = [fast[i] - slow[i] for i in range(len(closes))]
    signal = ema(macd_line, MACD_SIGNAL)
    return macd_line, signal

def adx(highs, lows, closes, period=14):
    n = len(closes)
    if n < period + 1:
        return [0] * n, [0] * n, [0] * n
    tr = [0] * n; p_dm = [0] * n; m_dm = [0] * n
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        up = highs[i] - highs[i - 1]; down = lows[i - 1] - lows[i]
        p_dm[i] = up if up > down and up > 0 else 0
        m_dm[i] = down if down > up and down > 0 else 0
    atr_val = [0] * n; atr_val[period] = sum(tr[1:period + 1]) / period
    for i in range(period + 1, n): atr_val[i] = (atr_val[i - 1] * (period - 1) + tr[i]) / period
    sp = [0] * n; sm = [0] * n
    sp[period] = sum(p_dm[1:period + 1]) / period
    sm[period] = sum(m_dm[1:period + 1]) / period
    for i in range(period + 1, n):
        sp[i] = (sp[i - 1] * (period - 1) + p_dm[i]) / period
        sm[i] = (sm[i - 1] * (period - 1) + m_dm[i]) / period
    di_p = [0] * n; di_m = [0] * n; adx_raw = [0] * n
    for i in range(period, n):
        if atr_val[i] != 0:
            di_p[i] = (sp[i] / atr_val[i]) * 100
            di_m[i] = (sm[i] / atr_val[i]) * 100
            total = di_p[i] + di_m[i]
            if total != 0: adx_raw[i] = abs(di_p[i] - di_m[i]) / total * 100
    return sma(adx_raw, period), di_p, di_m

def atr(highs, lows, closes, period=14):
    n = len(closes)
    if n < period + 1: return [0] * n
    tr = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])) for i in range(1, n)]
    result = [0] * n; result[period] = sum(tr[:period]) / period
    for i in range(period + 1, n): result[i] = (result[i - 1] * (period - 1) + tr[i - 1]) / period
    return result

def bollinger(closes, period=20, std=2):
    n = len(closes)
    if n < period: return [0] * n, [0] * n, [0] * n
    mid = sma(closes, period); upper = [0] * n; lower = [0] * n
    for i in range(period - 1, n):
        window = closes[i - period + 1:i + 1]
        m = sum(window) / period
        s = math.sqrt(sum((x - m) ** 2 for x in window) / period)
        upper[i] = m + std * s; lower[i] = m - std * s
    return upper, mid, lower

# ==================== FIBONACCI ====================
def calc_fib(highs, lows):
    if len(highs) < FIB_LOOKBACK: return None
    h = max(highs[-FIB_LOOKBACK:]); l = min(lows[-FIB_LOOKBACK:])
    diff = h - l
    if diff == 0: return None
    levels = {}
    for level in [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0]:
        levels[level] = l + (diff * level)
    return {'high': h, 'low': l, 'levels': levels}

def fib_signal(fib, price, trend_dir):
    if fib is None: return 'NEUTRAL', 0
    closest = None; closest_dist = 999
    for level, p in fib['levels'].items():
        dist = abs(price - p) / price * 100
        if dist < closest_dist: closest_dist = dist; closest = level
    if closest_dist > FIB_TOLERANCE: return 'NEUTRAL', 0
    if trend_dir == 'UP' and closest < 0.5: return 'BUY', 1
    elif trend_dir == 'DOWN' and closest > 0.5: return 'SELL', 1
    return 'NEUTRAL', 0

# ==================== COIN SECIMI ====================
def get_all_symbols():
    try:
        data = api('GET', "/fapi/v1/exchangeInfo")
        if not data or 'symbols' not in data: return PREFERRED_COINS
        symbols = []
        for s in data['symbols']:
            if (s['quoteAsset'] == 'USDT' and s['contractType'] == 'PERPETUAL' and 
                s['status'] == 'TRADING' and s['symbol'] not in COIN_BLACKLIST):
                symbols.append(s['symbol'])
        return symbols
    except: return PREFERRED_COINS

def get_top_coins():
    global sembol_listesi
    all_sym = get_all_symbols()
    if not all_sym: return PREFERRED_COINS[:10]
    coin_data = []
    for symbol in all_sym[:50]:
        try:
            data = api('GET', "/fapi/v1/ticker/24hr", {'symbol': symbol})
            if data and 'quoteVolume' in data:
                vol = float(data['quoteVolume'])
                if vol > MIN_VOLUME_24H: coin_data.append({'symbol': symbol, 'volume': vol})
        except: pass
    coin_data.sort(key=lambda x: x['volume'], reverse=True)
    top = []
    for pref in PREFERRED_COINS:
        for c in coin_data:
            if c['symbol'] == pref and c['symbol'] not in top:
                top.append(c['symbol']); break
    for c in coin_data:
        if c['symbol'] not in top and len(top) < MAX_COINS: top.append(c['symbol'])
    return top

def get_spread(symbol):
    try:
        d = api('GET', "/fapi/v1/depth", {'symbol': symbol, 'limit': 5})
        if d and d.get('bids') and d.get('asks'):
            return ((float(d['asks'][0][0]) - float(d['bids'][0][0])) / float(d['bids'][0][0])) * 100
    except: pass
    return 999

def scan_best_coin(symbols):
    best_score = -999; best_symbol = None; best_signal = 'NEUTRAL'; best_price = 0
    for symbol in symbols[:15]:
        try:
            klines = get_klines(symbol, '5m', 100)
            if not klines or len(klines) < 50: continue
            closes = [float(k[4]) for k in klines]; highs = [float(k[2]) for k in klines]
            lows = [float(k[3]) for k in klines]; volumes = [float(k[5]) for k in klines]
            price = closes[-1]
            e_t = ema(closes, EMA_TREND); e_f = ema(closes, EMA_FAST); e_s = ema(closes, EMA_SLOW)
            m_l, _ = macd(closes); _, dp, dm = adx(highs, lows, closes, ADX_PERIOD)
            score = 0
            if closes[-1] > e_t[-1]: score += 1
            else: score -= 1
            if e_f[-1] > e_s[-1]: score += 1
            else: score -= 1
            if m_l[-1] > 0: score += 1
            else: score -= 1
            if dp[-1] > dm[-1]: score += 1
            else: score -= 1
            trend_dir = 'UP' if score > 0 else 'DOWN' if score < 0 else 'NEUTRAL'
            r = rsi(closes)
            if r[-1] < RSI_OVERSOLD and trend_dir == 'UP': score += 2
            elif r[-1] > RSI_OVERBOUGHT and trend_dir == 'DOWN': score -= 2
            bu, _, bl = bollinger(closes)
            if closes[-1] <= bl[-1] and trend_dir == 'UP': score += 1
            elif closes[-1] >= bu[-1] and trend_dir == 'DOWN': score -= 1
            fib = calc_fib(highs, lows); fs, _ = fib_signal(fib, price, trend_dir)
            if fs == 'BUY': score += 2
            elif fs == 'SELL': score -= 2
            vm = sma(volumes, 20)
            if vm[-1] != 0 and volumes[-1] > vm[-1] * MIN_VOLUME_RATIO: score += 1
            a = atr(highs, lows, closes); vol = (a[-1] / price) * 100 if a[-1] != 0 else 0
            if 1.0 <= vol <= 5.0: score += 1
            spread = get_spread(symbol)
            if spread < MAX_SPREAD_PERCENT: score += 1
            coin_scores[symbol] = score
            if abs(score) > abs(best_score):
                best_score = score; best_symbol = symbol; best_price = price
                if score >= 4: best_signal = 'STRONG_BUY'
                elif score >= 2: best_signal = 'BUY'
                elif score <= -4: best_signal = 'STRONG_SELL'
                elif score <= -2: best_signal = 'SELL'
                else: best_signal = 'NEUTRAL'
        except: continue
    return best_symbol, best_signal, best_price, best_score

# ==================== KALDIRAC ====================
def hesapla_kaldirac(bakiye, volatilite, trend_gucu, adx_degeri):
    if bakiye > 5: k1 = 100
    elif bakiye > 2: k1 = 50
    else: k1 = 25
    if volatilite < 1.0: k2 = 100
    elif volatilite < 3.0: k2 = 50
    else: k2 = 20
    if trend_gucu == 'STRONG' and adx_degeri > 30: k3 = 100
    else: k3 = 40
    if daily_pnl < -30: k4 = 15
    elif daily_pnl < -15: k4 = 25
    elif daily_pnl > 50: k4 = 100
    else: k4 = 100
    return max(KALDIRAC_MIN, min(k1, k2, k3, k4))

def calc_sl_tp(price, side):
    tp_p = TAKE_PROFIT_ROI / 100 / aktif_kaldirac
    sl_p = abs(STOP_LOSS_ROI) / 100 / aktif_kaldirac
    if side == 'BUY':
        return round(price * (1 - sl_p), 4), round(price * (1 + tp_p), 4)
    return round(price * (1 + sl_p), 4), round(price * (1 - tp_p), 4)

def reset_daily():
    global daily_pnl, consecutive_losses, last_trade_date, emergency_closed
    today = datetime.now().date()
    if today != last_trade_date:
        daily_pnl = 0.0; consecutive_losses = 0
        last_trade_date = today; emergency_closed = False

def check_risk():
    reset_daily()
    if emergency_closed: return False, "Acil!"
    if daily_pnl <= MAX_DAILY_LOSS: return False, f"Zarar: %{daily_pnl:.1f}"
    if consecutive_losses >= MAX_CONSECUTIVE_LOSSES: return False, f"Kayip: {consecutive_losses}"
    return True, f"Islem: {total_trades} | PnL: %{daily_pnl:.1f}"

def check_time_limits(roi):
    global position_open_time
    if position_open_time is None: return False, ""
    elapsed = (time.time() - position_open_time) / 60
    if elapsed >= MAX_POSITION_HOURS * 60: return True, "24s doldu"
    if elapsed >= MIN_PROFIT_MINUTES and roi < MIN_PROFIT_ROI: return True, "10dk kar yok"
    return False, ""

# ==================== MAIN ====================
def main():
    global daily_pnl, consecutive_losses, total_trades, highest_roi
    global emergency_closed, aktif_kaldirac, aktif_sembol, sembol_listesi, loop_count
    global position_open_time
    
    print("=" * 55)
    print("🚀 100x | TP:%250 | 10dk/24s | 10s")
    print("=" * 55)
    print(f"💰 {MARJIN} USDT | ⚡ {KALDIRAC_MIN}x-{KALDIRAC_MAX}x")
    print(f"🎯 TP: %{TAKE_PROFIT_ROI} | 🛑 SL: %{STOP_LOSS_ROI}")
    print(f"⏱️ {KONTROL_SIKLIGI}s | 📱 TG: AKTIF")
    print("=" * 55)
    
    telegram_send("🚀 Bot basladi! 10s kontrol")
    
    sembol_listesi = get_top_coins()
    last_heartbeat = time.time()
    last_coin_scan = 0
    
    while True:
        try:
            loop_count += 1
            
            if not internet_connected():
                log("Internet kesildi!"); wait_for_internet()
            
            if loop_count - last_coin_scan >= COIN_TARAMA_SIKLIGI:
                sembol_listesi = get_top_coins(); last_coin_scan = loop_count
            
            reset_daily()
            total_balance, available_balance = get_balance()
            
            if total_balance < MIN_BALANCE:
                if loop_count % 30 == 0: print(f"⚠️ Bakiye: {total_balance:.4f}")
                time.sleep(KONTROL_SIKLIGI); continue
            
            pos_amt = 0; entry = 0; upnl = 0
            if aktif_sembol:
                pos_amt, entry, upnl = get_positions(aktif_sembol)
                if pos_amt == 0:
                    aktif_sembol = None; highest_roi = 0; position_open_time = None
            
            # Pozisyon
            if aktif_sembol and pos_amt != 0:
                klines = get_klines(aktif_sembol, '5m', 100)
                if klines and len(klines) >= 50:
                    closes = [float(k[4]) for k in klines]; price = closes[-1]
                    
                    if pos_amt > 0: roi = ((price - entry) / entry) * aktif_kaldirac * 100
                    else: roi = ((entry - price) / entry) * aktif_kaldirac * 100
                    
                    if roi > highest_roi: highest_roi = roi
                    time_close, time_reason = check_time_limits(roi)
                    
                    if loop_count % 6 == 0:
                        elapsed = (time.time() - position_open_time) / 60 if position_open_time else 0
                        print(f"📌 {aktif_sembol} | {'L' if pos_amt > 0 else 'S'} | {aktif_kaldirac}x | %{roi:.1f} | {elapsed:.0f}dk")
                    
                    closed = False; reason = ""
                    if roi >= TAKE_PROFIT_ROI: reason = "TP"; closed = True
                    elif roi <= STOP_LOSS_ROI: reason = "SL"; closed = True
                    elif TRAILING_STOP_ACTIVE and highest_roi > 50 and roi < highest_roi - TRAILING_STOP_PERCENT: reason = "TS"; closed = True
                    elif time_close: reason = time_reason; closed = True
                    
                    if closed:
                        emoji = "🎉" if roi > 0 else "💀"
                        print(f"  {emoji} {reason}! ROI: %{roi:.2f}")
                        close_position(aktif_sembol)
                        daily_pnl += roi; total_trades += 1
                        if roi > 0: consecutive_losses = 0
                        else: consecutive_losses += 1
                        log(f"KAPATMA: {aktif_sembol} {reason} | {aktif_kaldirac}x | %{roi:.2f}")
                        telegram_send(f"{emoji} {reason}!\n{aktif_sembol}\nROI: %{roi:.2f}")
                        aktif_sembol = None; highest_roi = 0; position_open_time = None
                        if consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
                            print(f"⛔ {consecutive_losses} kayip!"); return
                        time.sleep(KONTROL_SIKLIGI); continue
            
            # Yeni islem
            if aktif_sembol is None:
                risk_ok, risk_msg = check_risk()
                if risk_ok:
                    if loop_count % 10 == 0: print(f"🔍 Taranıyor...")
                    best_symbol, best_signal, best_price, best_score = scan_best_coin(sembol_listesi)
                    
                    if best_symbol and best_signal in ['STRONG_BUY', 'BUY', 'STRONG_SELL', 'SELL']:
                        print(f"⭐ {best_symbol} | {best_signal} | Skor: {best_score}")
                        klines = get_klines(best_symbol, '5m', 100)
                        if klines and len(klines) >= 50:
                            closes = [float(k[4]) for k in klines]; highs = [float(k[2]) for k in klines]
                            lows = [float(k[3]) for k in klines]; price = closes[-1]
                            a = atr(highs, lows, closes); ax, _, _ = adx(highs, lows, closes)
                            vol = (a[-1] / price) * 100 if a[-1] != 0 else 1.0
                            adx_val = ax[-1] if ax[-1] != 0 else 15
                            aktif_kaldirac = hesapla_kaldirac(total_balance, vol, 'WEAK', adx_val)
                            try: set_leverage(best_symbol, aktif_kaldirac)
                            except: pass
                            
                            if best_signal in ['STRONG_BUY', 'BUY']: side = 'BUY'; side_text = 'LONG'
                            else: side = 'SELL'; side_text = 'SHORT'
                            
                            use_balance = min(available_balance, MARJIN)
                            qty = round((use_balance * aktif_kaldirac) / price, 3)
                            sl, tp = calc_sl_tp(price, side)
                            
                            print(f"🔔 {best_symbol} {side_text} | {aktif_kaldirac}x | TP:{tp:.4f} SL:{sl:.4f}")
                            order = place_order(best_symbol, side, qty, sl, tp)
                            if order:
                                print(f"✅ {best_symbol} {side_text} AÇILDI!")
                                aktif_sembol = best_symbol; highest_roi = 0
                                position_open_time = time.time()
                                log(f"ACILIS: {best_symbol} {side_text} | {aktif_kaldirac}x")
                                telegram_send(f"🔔 {best_symbol} {side_text}\n{aktif_kaldirac}x | {price:.4f}")
                            else:
                                print("❌ Emir basarisiz!")
                else:
                    if loop_count % 30 == 0: print(f"⛔ {risk_msg}")
            
            if time.time() - last_heartbeat > 300:
                telegram_send(f"💓 Bakiye: {total_balance:.4f} | Islem: {total_trades}")
                last_heartbeat = time.time()
            
            time.sleep(KONTROL_SIKLIGI)
            
        except KeyboardInterrupt:
            print("\n👋 Bot durdu!"); telegram_send("👋 Bot durdu!")
            break
        except Exception as e:
            print(f"❌ HATA: {e}"); log(f"HATA: {e}")
            time.sleep(KONTROL_SIKLIGI)

if __name__ == "__main__":
    main()
