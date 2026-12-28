"""Bot-Befehl 'tanken': guenstigste offene Tankstellen im Umkreis (Tankerkoenig-API,
Daten der MTS-K, CC BY 4.0).

Abgefragt wird nur auf Anforderung; das Ergebnis gilt CACHE_SEC lang (Vorgabe des
Anbieters: hoechstens alle 5 Minuten). Jede Installation braucht einen eigenen Key.
"""
import asyncio
import re
import time

import httpx

from . import config, net

API = "https://creativecommons.tankerkoenig.de/json/list.php"
DEMO_PREFIX = "00000000-0000-"   # daran sind die Test-Keys des Anbieters erkennbar
CACHE_SEC = 5 * 60
RADIUS = (1, 25)          # km, Grenze der Umkreissuche
KINDS = {"benzin": ("e10", "Benzin (E10)"), "diesel": ("diesel", "Diesel (B7)")}
SHOW, SHOW_BOTH = 5, 3    # Tankstellen je Sorte: eine Sorte gefragt / beide

_lock = asyncio.Lock()
_cache = {"cfg": None, "ts": 0.0, "stations": []}


class TankenError(Exception):
    pass


def _location() -> tuple[float, float]:
    """Eigener Ort oder Standort aus 'Standort & Flugzeuge'."""
    own = [str(config.get(k)).strip() for k in ("tk_lat", "tk_lon")]
    lat, lon = own if any(own) else (str(config.get(k)).strip() for k in ("planes_lat", "planes_lon"))
    try:
        return float(lat.replace(",", ".")), float(lon.replace(",", "."))
    except ValueError:
        raise TankenError("nicht eingerichtet: Standort fehlt oder ist ungültig") from None


async def stations() -> tuple[list[dict], float]:
    """(Tankstellen im Umkreis, Zeitpunkt des Abrufs)."""
    key = str(config.get("tk_key")).strip()
    if not key:
        raise TankenError("nicht eingerichtet: Tankerkönig-Key fehlt (Einstellungen → Tanken)")
    lat, lon = _location()
    radius = max(RADIUS[0], min(RADIUS[1], config.get_int("tk_radius", 5)))
    cfg = (key, lat, lon, radius)
    async with _lock:
        if _cache["cfg"] == cfg and time.time() - _cache["ts"] < CACHE_SEC:
            return _cache["stations"], _cache["ts"]
        # Nicht ueber net.get: dessen Fehlertexte enthalten die Adresse und damit den Key
        try:
            r = await net.client.get(API, params={"lat": lat, "lng": lon, "rad": radius, "sort": "dist",
                                                  "type": "all", "apikey": key}, timeout=15)
        except httpx.HTTPError:
            raise TankenError("Tankerkönig nicht erreichbar") from None
        if r.status_code != 200:
            raise TankenError(f"Tankerkönig antwortet mit HTTP {r.status_code}")
        try:
            j = r.json()
        except ValueError:
            j = None
        if not isinstance(j, dict):
            raise TankenError("Tankerkönig: Antwort nicht lesbar")
        if not j.get("ok"):
            raise TankenError("Tankerkönig: " + str(j.get("message") or "unbekannter Fehler").replace(key, "…")[:200])
        _cache.update(cfg=cfg, ts=time.time(), stations=[s for s in j.get("stations") or [] if isinstance(s, dict)])
        return _cache["stations"], _cache["ts"]


def wanted(text: str) -> list[str]:
    """Gefragte Sorten; ohne Zusatz beide."""
    low = text.lower()
    kinds = [k for k, words in (("benzin", r"benzin|super|e10"), ("diesel", r"diesel|b7"))
             if re.search(rf"\b({words})\b", low)]
    return kinds or list(KINDS)


def _line(i: int, s: dict, field: str) -> str:
    name = str(s.get("brand") or s.get("name") or "Tankstelle").strip()
    street = f"{s.get('street') or ''} {s.get('houseNumber') or ''}".strip()
    addr = ", ".join(x for x in (street, str(s.get("place") or "").strip()) if x)
    dist = f" ({s['dist']:.1f} km)".replace(".", ",") if isinstance(s.get("dist"), (int, float)) else ""
    price = f"{s[field]:.3f}".replace(".", ",")
    return f"{i}. {price} € – {name}{', ' + addr if addr else ''}{dist}"


def build(rows: list[dict], ts: float, kinds: list[str], radius: int, demo: bool = False) -> str:
    out = []
    for k in kinds:
        field, title = KINDS[k]
        offen = sorted((s for s in rows if s.get("isOpen") and isinstance(s.get(field), (int, float)) and s[field] > 0),
                       key=lambda s: (s[field], s.get("dist") or 0))
        out.append(f"⛽ {title}:")
        out += [_line(i, s, field) for i, s in enumerate(offen[:SHOW if len(kinds) == 1 else SHOW_BOTH], 1)] \
            or [f"keine offene Tankstelle mit Preis im Umkreis von {radius} km"]
    if demo:
        out.append("⚠ Demo-Key: Preise nur zum Testen, nicht verlässlich.")
    out.append(f"Stand {time.strftime('%H:%M', time.localtime(ts))} Uhr, Umkreis {radius} km · Quelle: Tankerkönig (CC BY 4.0)")
    return "\n".join(out)


async def text(cmd: str) -> str:
    try:
        rows, ts = await stations()
    except TankenError as e:
        return f"⛽ Tanken: {e}."
    return build(rows, ts, wanted(cmd), _cache["cfg"][3], _cache["cfg"][0].startswith(DEMO_PREFIX))
