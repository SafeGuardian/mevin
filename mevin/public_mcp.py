"""Built-in public MCP servers (streamable HTTP, JSON responses): weather via Open-Meteo, crypto market data via Binance and CoinGecko."""
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

router = APIRouter()
UA = {"User-Agent": "MirageAgent/1.0 (+https://agent.sf-family.ru)"}


async def _get(url: str, params: dict | None = None):
    async with httpx.AsyncClient(timeout=20, headers=UA) as c:
        r = await c.get(url, params=params)
        if r.status_code >= 400:
            raise ValueError(f"HTTP {r.status_code}: {r.text[:300]}")
        return r.json()


def _int(v, default, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _obj(props: dict, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


# ---------------- weather ----------------
WMO = {0: "ясно", 1: "преимущественно ясно", 2: "переменная облачность", 3: "пасмурно", 45: "туман", 48: "изморозь, туман",
       51: "лёгкая морось", 53: "морось", 55: "сильная морось", 56: "ледяная морось", 57: "сильная ледяная морось",
       61: "небольшой дождь", 63: "дождь", 65: "сильный дождь", 66: "ледяной дождь", 67: "сильный ледяной дождь",
       71: "небольшой снег", 73: "снег", 75: "сильный снег", 77: "снежные зёрна", 80: "небольшой ливень", 81: "ливень",
       82: "сильный ливень", 85: "снегопад", 86: "сильный снегопад", 95: "гроза", 96: "гроза с градом", 99: "сильная гроза с градом"}
DIRS = ["С", "СВ", "В", "ЮВ", "Ю", "ЮЗ", "З", "СЗ"]
PLACE = {"location": {"type": "string", "description": "Город или место (например «Москва», «Sochi, RU») либо координаты «55.75,37.62»"},
         "latitude": {"type": "number"}, "longitude": {"type": "number"}}


def _dir(deg):
    return DIRS[round((deg or 0) / 45) % 8]


def _mm(hpa):
    return round(hpa * 0.750062) if hpa is not None else "?"


async def _place(args: dict) -> tuple[float, float, str]:
    if args.get("latitude") is not None and args.get("longitude") is not None:
        return float(args["latitude"]), float(args["longitude"]), f"{args['latitude']}, {args['longitude']}"
    q = (args.get("location") or "").strip()
    if not q:
        raise ValueError("Укажите location (город) или latitude/longitude")
    parts = q.replace(";", ",").split(",")
    if len(parts) == 2:
        try:
            return float(parts[0]), float(parts[1]), q
        except ValueError:
            pass
    found = await _geocode(q, 1)
    if not found:
        raise ValueError(f"Место «{q}» не найдено")
    g = found[0]
    return g["latitude"], g["longitude"], _label(g)


async def _geocode(q: str, n: int) -> list:
    name, _, country = q.partition(",")
    d = await _get("https://geocoding-api.open-meteo.com/v1/search", {"name": name.strip(), "count": max(n, 10 if country else n), "language": "ru"})
    res = d.get("results") or []
    c = country.strip().lower()
    if c:
        res = [g for g in res if c in (g.get("country_code", "").lower(), g.get("country", "").lower())] or res
    return res[:n]


def _label(g: dict) -> str:
    return ", ".join(x for x in (g.get("name"), g.get("admin1"), g.get("country")) if x)


async def _forecast(args, **params):
    lat, lon, label = await _place(args)
    d = await _get("https://api.open-meteo.com/v1/forecast", {"latitude": lat, "longitude": lon, "timezone": "auto", "wind_speed_unit": "ms", **params})
    return d, f"{label} ({lat:.2f}, {lon:.2f}), часовой пояс {d.get('timezone')}"


async def weather_current(args):
    d, where = await _forecast(args, forecast_days=1,
                               current="temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,cloud_cover,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m,is_day",
                               daily="temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset,uv_index_max")
    c, dl = d["current"], d["daily"]
    return (f"{where}\nСейчас ({c['time'].replace('T', ' ')}): {c['temperature_2m']:+.0f}°C, ощущается {c['apparent_temperature']:+.0f}°C, {WMO.get(c['weather_code'], c['weather_code'])}\n"
            f"Ветер {c['wind_speed_10m']:.0f} м/с {_dir(c['wind_direction_10m'])}, порывы {c['wind_gusts_10m']:.0f} м/с; влажность {c['relative_humidity_2m']}%; "
            f"облачность {c['cloud_cover']}%; давление {_mm(c['pressure_msl'])} мм рт. ст.; осадки {c['precipitation']} мм\n"
            f"Сегодня: {dl['temperature_2m_min'][0]:+.0f}…{dl['temperature_2m_max'][0]:+.0f}°C, вероятность осадков {dl['precipitation_probability_max'][0]}%, "
            f"УФ {dl['uv_index_max'][0]}, восход {dl['sunrise'][0][11:]}, закат {dl['sunset'][0][11:]}")


async def weather_daily(args):
    days = _int(args.get("days"), 7, 1, 16)
    d, where = await _forecast(args, forecast_days=days,
                               daily="weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,apparent_temperature_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,uv_index_max,sunrise,sunset")
    x = d["daily"]
    lines = [f"{where}\nПрогноз на {days} дн.: дата | погода | t мин…макс (ощущается) | осадки | ветер, порывы | УФ | восход–закат"]
    for i, day in enumerate(x["time"]):
        wd = datetime.fromisoformat(day).strftime("%a")
        lines.append(f"{day} {wd} | {WMO.get(x['weather_code'][i], x['weather_code'][i])} | {x['temperature_2m_min'][i]:+.0f}…{x['temperature_2m_max'][i]:+.0f}°C "
                     f"({x['apparent_temperature_min'][i]:+.0f}…{x['apparent_temperature_max'][i]:+.0f}) | {x['precipitation_sum'][i]} мм, {x['precipitation_probability_max'][i]}% | "
                     f"{x['wind_speed_10m_max'][i]:.0f} м/с {_dir(x['wind_direction_10m_dominant'][i])}, {x['wind_gusts_10m_max'][i]:.0f} м/с | {x['uv_index_max'][i]} | "
                     f"{x['sunrise'][i][11:]}–{x['sunset'][i][11:]}")
    return "\n".join(lines)


async def weather_hourly(args):
    hours = _int(args.get("hours"), 24, 1, 384)
    start = (args.get("start") or "").strip()
    step = _int(args.get("step"), 1, 1, 24)
    days = 16 if start else min(16, math.ceil((hours * step + 24) / 24))
    d, where = await _forecast(args, forecast_days=days, current="temperature_2m",
                               hourly="temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,cloud_cover,relative_humidity_2m,wind_speed_10m,wind_gusts_10m,pressure_msl")
    h = d["hourly"]
    frm = start if start else d["current"]["time"][:13]
    idx = [i for i, t in enumerate(h["time"]) if t[:len(frm)] >= frm][::step][:hours]
    if not idx:
        return f"{where}\nНет данных начиная с {frm} (прогноз доступен на 16 дней вперёд)"
    lines = [f"{where}\nПочасовой прогноз: время | t (ощущается) | погода | осадки, вероятность | ветер, порывы | влажность | облачность | давление"]
    for i in idx:
        lines.append(f"{h['time'][i].replace('T', ' ')} | {h['temperature_2m'][i]:+.0f}°C ({h['apparent_temperature'][i]:+.0f}) | {WMO.get(h['weather_code'][i], h['weather_code'][i])} | "
                     f"{h['precipitation'][i]} мм, {h['precipitation_probability'][i]}% | {h['wind_speed_10m'][i]:.0f}, {h['wind_gusts_10m'][i]:.0f} м/с | "
                     f"{h['relative_humidity_2m'][i]}% | {h['cloud_cover'][i]}% | {_mm(h['pressure_msl'][i])} мм")
    return "\n".join(lines)


async def weather_find_place(args):
    q = (args.get("query") or "").strip()
    if not q:
        raise ValueError("Укажите query")
    res = await _geocode(q, _int(args.get("limit"), 5, 1, 20))
    if not res:
        return f"Ничего не найдено по «{q}»"
    return "\n".join(f"{_label(g)} — {g['latitude']:.4f}, {g['longitude']:.4f}; население {g.get('population', '?')}; пояс {g.get('timezone')}" for g in res)


WEATHER = {
    "weather_current": ("Текущая погода: температура, ощущается как, осадки, ветер, влажность, давление, облачность, плюс итог дня (мин/макс, УФ, восход/закат).",
                        _obj(PLACE), weather_current),
    "weather_daily": ("Прогноз по дням (до 16 дней, по умолчанию неделя): погода, мин/макс температуры, осадки и их вероятность, ветер и порывы, УФ, восход/закат.",
                      _obj({**PLACE, "days": {"type": "integer", "description": "Дней, 1–16, по умолчанию 7"}}), weather_daily),
    "weather_hourly": ("Почасовой прогноз (до 16 дней вперёд): температура, ощущается, погода, осадки, вероятность, ветер, влажность, облачность, давление.",
                       _obj({**PLACE, "hours": {"type": "integer", "description": "Сколько строк вернуть, по умолчанию 24"},
                             "start": {"type": "string", "description": "С какого момента местного времени: «2026-11-30» или «2026-11-30T15». По умолчанию сейчас"},
                             "step": {"type": "integer", "description": "Шаг в часах (например 3), по умолчанию 1"}}), weather_hourly),
    "weather_find_place": ("Найти место по названию: координаты, регион, страна, часовой пояс.",
                           _obj({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]), weather_find_place),
}

# ---------------- crypto ----------------
BINANCE = "https://data-api.binance.vision/api/v3"
QUOTES = ("USDT", "USDC", "FDUSD", "BTC", "ETH", "BNB", "EUR", "TRY", "BRL", "DAI")
INTERVALS = "1s 1m 3m 5m 15m 30m 1h 2h 4h 6h 8h 12h 1d 3d 1w 1M".split()


def _sym(s: str) -> str:
    s = "".join(ch for ch in (s or "").upper() if ch.isalnum())
    if not s:
        raise ValueError("Укажите символ, например BTC или ETHUSDT")
    return s if any(s.endswith(q) and len(s) > len(q) for q in QUOTES) else s + "USDT"


def _num(x) -> str:
    v = float(x)
    if v == 0:
        return "0"
    if abs(v) >= 1000:
        return f"{v:,.2f}".replace(",", " ")
    return f"{v:.{max(2, 3 - int(math.floor(math.log10(abs(v)))))}f}".rstrip("0").rstrip(".")


def _big(x) -> str:
    v = float(x or 0)
    for div, u in ((1e12, " трлн"), (1e9, " млрд"), (1e6, " млн"), (1e3, " тыс")):
        if abs(v) >= div:
            return f"{v / div:.2f}{u}"
    return f"{v:.0f}"


def _tz(args):
    try:
        return ZoneInfo(args.get("timezone") or "Europe/Moscow")
    except Exception:
        return ZoneInfo("Europe/Moscow")


async def crypto_price(args):
    raw = args.get("symbols") or args.get("symbol") or "BTC"
    syms = [_sym(s) for s in (raw if isinstance(raw, list) else str(raw).replace(";", ",").replace(" ", ",").split(",")) if str(s).strip()][:50]
    out = ["Binance spot, 24 ч: пара | цена | изменение | мин–макс | объём (в котируемой)"]
    for s in syms:
        try:
            t = await _get(f"{BINANCE}/ticker/24hr", {"symbol": s})
            out.append(f"{s} | {_num(t['lastPrice'])} | {float(t['priceChangePercent']):+.2f}% | {_num(t['lowPrice'])}–{_num(t['highPrice'])} | {_big(t['quoteVolume'])}")
        except ValueError as e:
            out.append(f"{s} | ошибка: {e}")
    return "\n".join(out)


async def crypto_candles(args):
    s = _sym(args.get("symbol") or "BTC")
    iv = args.get("interval") or "1h"
    if iv not in INTERVALS:
        raise ValueError(f"interval: один из {', '.join(INTERVALS)}")
    rows = await _get(f"{BINANCE}/klines", {"symbol": s, "interval": iv, "limit": _int(args.get("limit"), 24, 1, 500)})
    tz = _tz(args)
    out = [f"{s} свечи {iv} ({tz.key}): время | open | high | low | close | изм. | объём"]
    for r in rows:
        t = datetime.fromtimestamp(r[0] / 1000, timezone.utc).astimezone(tz).strftime("%Y-%m-%d %H:%M")
        ch = (float(r[4]) / float(r[1]) - 1) * 100 if float(r[1]) else 0
        out.append(f"{t} | {_num(r[1])} | {_num(r[2])} | {_num(r[3])} | {_num(r[4])} | {ch:+.2f}% | {_big(r[5])}")
    return "\n".join(out)


async def crypto_orderbook(args):
    s = _sym(args.get("symbol") or "BTC")
    n = _int(args.get("depth"), 10, 1, 100)
    d = await _get(f"{BINANCE}/depth", {"symbol": s, "limit": 100 if n > 20 else 20})
    asks, bids = d["asks"][:n], d["bids"][:n]
    spread = (float(asks[0][0]) - float(bids[0][0])) if asks and bids else 0
    out = [f"{s} стакан, спред {_num(spread)}", "Продажа (ask): цена | объём"]
    out += [f"{_num(p)} | {_num(q)}" for p, q in reversed(asks)]
    out.append("Покупка (bid): цена | объём")
    out += [f"{_num(p)} | {_num(q)}" for p, q in bids]
    return "\n".join(out)


async def crypto_top(args):
    vs = (args.get("vs_currency") or "usd").lower()
    rows = await _get("https://api.coingecko.com/api/v3/coins/markets",
                      {"vs_currency": vs, "order": "market_cap_desc", "per_page": _int(args.get("limit"), 20, 1, 100), "page": 1,
                       "price_change_percentage": "1h,24h,7d"})
    out = [f"Топ по капитализации (CoinGecko, {vs.upper()}): # | монета | цена | 1ч | 24ч | 7д | капитализация | объём 24ч"]
    pct = lambda v: f"{v:+.1f}%" if v is not None else "?"
    for r in rows:
        out.append(f"{r.get('market_cap_rank')} | {r['name']} ({r['symbol'].upper()}) | {_num(r['current_price'] or 0)} | {pct(r.get('price_change_percentage_1h_in_currency'))} | "
                   f"{pct(r.get('price_change_percentage_24h_in_currency'))} | {pct(r.get('price_change_percentage_7d_in_currency'))} | {_big(r.get('market_cap'))} | {_big(r.get('total_volume'))}")
    return "\n".join(out)


async def crypto_search(args):
    q = (args.get("query") or "").strip()
    if not q:
        raise ValueError("Укажите query")
    d = await _get("https://api.coingecko.com/api/v3/search", {"query": q})
    coins = d.get("coins", [])[:10]
    if not coins:
        return f"Ничего не найдено по «{q}»"
    return "\n".join(f"{c['name']} ({c['symbol']}) — id {c['id']}, ранг {c.get('market_cap_rank') or '?'}; на Binance обычно {c['symbol'].upper()}USDT" for c in coins)


async def crypto_coin(args):
    cid = (args.get("id") or "").strip().lower()
    if not cid:
        raise ValueError("Укажите id монеты CoinGecko (см. crypto_search)")
    c = await _get(f"https://api.coingecko.com/api/v3/coins/{cid}",
                   {"localization": "false", "tickers": "false", "community_data": "false", "developer_data": "false"})
    m = c.get("market_data", {})
    g = lambda k: (m.get(k) or {}).get("usd")
    desc = ((c.get("description") or {}).get("ru") or (c.get("description") or {}).get("en") or "").strip().split("\n")[0][:600]
    return (f"{c['name']} ({c['symbol'].upper()}), ранг {c.get('market_cap_rank')}\nЦена ${_num(g('current_price') or 0)}; 24ч {m.get('price_change_percentage_24h') or 0:+.2f}%, "
            f"7д {m.get('price_change_percentage_7d') or 0:+.2f}%, 30д {m.get('price_change_percentage_30d') or 0:+.2f}%, 1г {m.get('price_change_percentage_1y') or 0:+.2f}%\n"
            f"Капитализация ${_big(g('market_cap'))}, объём 24ч ${_big(g('total_volume'))}; в обращении {_big(m.get('circulating_supply'))}, максимум {_big(m.get('max_supply'))}\n"
            f"ATH ${_num(g('ath') or 0)} ({((m.get('ath_date') or {}).get('usd') or '')[:10]}), ATL ${_num(g('atl') or 0)}\n{desc}")


CRYPTO = {
    "crypto_price": ("Текущие цены и статистика за 24 ч с биржи Binance для одного или нескольких символов (BTC, ETH, SOLUSDT, ETHBTC…). Без котируемой валюты подставляется USDT.",
                     _obj({"symbols": {"type": "array", "items": {"type": "string"}, "description": "Символы, например [\"BTC\", \"ETH\"]"}}), crypto_price),
    "crypto_candles": ("Свечи (OHLCV) Binance для анализа графика.",
                       _obj({"symbol": {"type": "string"}, "interval": {"type": "string", "description": "1m 5m 15m 1h 4h 1d 1w…, по умолчанию 1h"},
                             "limit": {"type": "integer", "description": "Свечей, до 500, по умолчанию 24"},
                             "timezone": {"type": "string", "description": "Часовой пояс времени свечей, по умолчанию Europe/Moscow"}}, ["symbol"]), crypto_candles),
    "crypto_orderbook": ("Стакан заявок Binance: лучшие цены покупки/продажи и спред.",
                         _obj({"symbol": {"type": "string"}, "depth": {"type": "integer", "description": "Уровней с каждой стороны, по умолчанию 10"}}, ["symbol"]), crypto_orderbook),
    "crypto_top": ("Топ криптовалют по капитализации (CoinGecko): цена, изменения за 1ч/24ч/7д, капитализация, объём.",
                   _obj({"limit": {"type": "integer"}, "vs_currency": {"type": "string", "description": "usd, rub, eur…, по умолчанию usd"}}), crypto_top),
    "crypto_search": ("Найти монету по названию или тикеру (CoinGecko id для crypto_coin).", _obj({"query": {"type": "string"}}, ["query"]), crypto_search),
    "crypto_coin": ("Подробно о монете (CoinGecko): цена, изменения за 24ч/7д/30д/год, капитализация, эмиссия, ATH/ATL, описание.",
                    _obj({"id": {"type": "string", "description": "CoinGecko id, например bitcoin"}}, ["id"]), crypto_coin),
}


async def _rpc(name: str, tools: dict, m: dict):
    mid, method, params = m.get("id"), m.get("method"), m.get("params") or {}
    if mid is None:
        return None
    ok = lambda r: {"jsonrpc": "2.0", "id": mid, "result": r}
    if method == "initialize":
        return ok({"protocolVersion": params.get("protocolVersion") or "2025-03-26", "capabilities": {"tools": {}},
                   "serverInfo": {"name": name, "version": "1.0"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s, _) in tools.items()]})
    if method == "tools/call":
        t = tools.get(params.get("name"))
        if not t:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool {params.get('name')}"}}
        try:
            return ok({"content": [{"type": "text", "text": await t[2](params.get("arguments") or {})}], "isError": False})
        except Exception as e:
            return ok({"content": [{"type": "text", "text": f"Ошибка: {e or type(e).__name__}"}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _endpoint(name: str, tools: dict):
    async def handler(request: Request):
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
        if isinstance(body, list):
            res = [r for r in [await _rpc(name, tools, b) for b in body] if r]
            return JSONResponse(res) if res else Response(status_code=202)
        r = await _rpc(name, tools, body)
        return JSONResponse(r) if r else Response(status_code=202)
    return handler


router.add_api_route("/mcp/weather", _endpoint("mirage-weather", WEATHER), methods=["POST"])
router.add_api_route("/mcp/crypto", _endpoint("mirage-crypto", CRYPTO), methods=["POST"])
