def download_data(force=False):
    now = time.time()
    if not force and _cache["df"] is not None and now - _cache["time"] < CACHE_SECONDS:
        return _cache["df"].copy()
    try:
        import json
        import urllib.request

        url = "https://api.binance.com/api/v3/klines?symbol=PAXGUSDT&interval=1h&limit=1000"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read().decode())

        if not data:
            log.warning("Binance se data khali mila")
            return _cache["df"].copy() if _cache["df"] is not None else None

        rows = []
        times = []
        for candle in data:
            times.append(pd.to_datetime(candle[0], unit="ms", utc=True))
            rows.append({
                "Open": float(candle[1]),
                "High": float(candle[2]),
                "Low": float(candle[3]),
                "Close": float(candle[4]),
            })

        df = pd.DataFrame(rows, index=pd.DatetimeIndex(times))
        df = df.dropna()
        df = df[~df.index.duplicated(keep="last")].sort_index()

        if len(df) < 80:
            log.warning("Kam candles mili hain: %s", len(df))
            return _cache["df"].copy() if _cache["df"] is not None else None

        _cache.update(time=now, df=df.copy())
        log.info("Data mil gaya, candles: %s, price: %s", len(df), df["Close"].iloc[-1])
        return df

    except Exception:
        log.exception("Market data download failed")
        return _cache["df"].copy() if _cache["df"] is not None else None
