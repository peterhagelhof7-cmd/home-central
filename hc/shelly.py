"""Shellys lesen und schalten ueber den shelly-watcher, dazu Automatiken.

Gegenstelle ist die API des shelly-watcher (ab 1.3.0), Header X-API-Key:
  GET  /api/v1/summary                  -> actions_enabled, counts
  GET  /api/v1/devices                  -> Geraete mit Komponenten ("switch:0")
  POST /api/v1/devices/{mac}/action     -> {"component", "action", "seconds"}

"cycle" = ausschalten und nach N Sekunden wieder ein. Das Wiedereinschalten
macht der Shelly selbst (Timer im Geraet): So kommt der Strom auch dann zurueck,
wenn am Shelly der Router haengt und home-central ihn nicht mehr erreicht.

Automatiken: "Internet (oder ein Geraet im Netz) seit X min nicht erreichbar ->
Shelly schalten". Hoechstens "tries" Versuche je Ausfall mit "pause" Minuten
Abstand. Regeln, Zaehlerstand und noch nicht zugestellte Meldungen liegen in
shelly.json - ein Neustart von home-central (evtl. durch die eigene Automatik)
faengt daher nicht wieder bei null an.
"""
import asyncio
import json
import logging
import math
import os
import re
import secrets
import time
from datetime import datetime

import httpx

from . import config, net, ntfy, poller, telegram
from .tz import TZ

log = logging.getLogger("shelly")

FILE = os.path.join(config.DATA_DIR, "shelly.json")
CHECK_EVERY = 30             # s zwischen zwei Pruefungen
CHECK_TIMEOUT = 5
RETRY_NOT_DONE = 120         # s, wenn sicher nichts geschaltet wurde (zaehlt nicht als Versuch)
CMD_MAX_AGE = 120            # s; aeltere Telegram-Befehle schalten nicht mehr
VERIFY_FOR = 150             # s nach dem Wiedereinschalten auf Bestaetigung warten
MAX_QUEUE = 30
CYCLE_RANGE = (2, 3600)
# Mehrere unabhaengige Ziele, per IP (ohne DNS): offline erst, wenn KEINES antwortet
INTERNET = [("1.1.1.1", 443), ("9.9.9.9", 443), ("8.8.8.8", 443)]

KINDS = ("switch", "light", "rgb", "rgbw", "cct", "rgbcct")   # "on" melden auch reine Eingaenge
ACTIONS = {"cycle": "aus- und wieder einschalten", "off": "ausschalten", "on": "einschalten",
           "reboot": "Shelly neu starten"}
LIMITS = {"minutes": (1, 1440), "pause": (1, 1440), "tries": (1, 20), "seconds": CYCLE_RANGE}

last = {"version": "", "actions": None}      # fuer Seite/Einstellungen
_act_lock = asyncio.Lock()
_tasks: set = set()
_cycling: dict[str, tuple[float, float]] = {}    # Ziel -> (ausgeschaltet um, wieder an um)


class NotDone(RuntimeError):
    """Es wurde sicher nichts geschaltet."""


class Unconfirmed(RuntimeError):
    """Befehl ging raus, aber ohne Bestaetigung (evtl. haengt das Netz am Shelly)."""


# --- Speicher (Regeln, Sperren, Zaehlerstand) ------------------------------------
_data: dict | None = None


def _load() -> dict:
    global _data
    if _data is None:
        try:
            with open(FILE, encoding="utf-8") as f:
                _data = json.load(f)
        except FileNotFoundError:
            _data = {}
        for k, v in (("rules", []), ("locked", []), ("state", {}), ("queue", []), ("events", [])):
            _data.setdefault(k, v)
    return _data


def _save() -> None:
    config._atomic_write(FILE, _load())


def _event(text: str) -> None:
    log.info("%s", text)
    ev = _load()["events"]
    ev.append({"ts": int(time.time()), "text": text})
    del ev[:-20]
    _save()


def events() -> list[dict]:
    return [{"when": datetime.fromtimestamp(e["ts"], TZ).strftime("%d.%m. %H:%M"), "text": e["text"]}
            for e in reversed(_load()["events"])]


# --- API ---------------------------------------------------------------------------
def base_url() -> str:
    u = str(config.get("sh_url")).strip().rstrip("/")
    if u and not u.startswith(("http://", "https://")):
        u = "http://" + u
    return u


def enabled() -> bool:
    return config.get("sh_on") == "1" and bool(base_url()) and bool(str(config.get("sh_key")).strip())


def _headers() -> dict:
    return {"X-API-Key": str(config.get("sh_key")).strip()}


async def _get(path: str) -> dict:
    r = await net.client.get(base_url() + path, timeout=10, headers=_headers())
    if r.status_code in (401, 403):
        raise RuntimeError(f"HTTP {r.status_code}: {r.text.strip()[:150] or 'Zugriff verweigert'}")
    r.raise_for_status()
    return r.json()


async def poll():
    if not enabled():
        return None
    s = await _get("/api/v1/summary")
    if s.get("name") != "shelly-watcher":
        raise RuntimeError("Antwort kommt nicht von einem shelly-watcher")
    last.update(version=s.get("version", ""), actions=bool(s.get("actions_enabled")))
    d = await _get("/api/v1/devices")
    return {"counts": s.get("counts") or {}, "devices": d.get("devices") or []}


def devices() -> list[dict]:
    return (poller.data("shelly") or {}).get("devices") or [] if enabled() else []


async def _post_action(mac: str, body: dict) -> None:
    try:
        r = await net.client.post(f"{base_url()}/api/v1/devices/{mac}/action", json=body, headers=_headers(),
                                  timeout=httpx.Timeout(30, connect=6))
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        raise NotDone("shelly-watcher nicht erreichbar") from e
    except httpx.HTTPError as e:
        raise Unconfirmed("keine Antwort vom shelly-watcher") from e
    if r.status_code == 200:
        return
    msg = r.text.strip()[:200] or f"HTTP {r.status_code}"
    if r.status_code >= 500 and "antwortet nicht" not in msg:
        raise Unconfirmed(msg)
    raise NotDone(msg)


# --- Ziele: ein schaltbarer Kanal -----------------------------------------------------
def norm(s: str) -> str:
    """Schreibweise egal: Gross/klein, Leerzeichen, - _ / . fallen weg."""
    return re.sub(r"[\s\-_/.:]+", "", (s or "").casefold())


def targets() -> list[dict]:
    """Alle schaltbaren Kanaele: {id, mac, comp, kind, label, names, on, status, power, locked, cycle}."""
    locked, out = set(_load()["locked"]), []
    for d in devices():
        comps = [c for c in d.get("components") or [] if c.get("kind") in KINDS]
        dev = d.get("name") or d.get("mac", "?")
        for i, c in enumerate(comps, 1):
            ch = c.get("name") or ""
            if len(comps) == 1:
                label, names = dev, [dev, ch, f"{dev} {ch}"]
            else:
                label = f"{dev} / {ch or i}"
                names = [ch, f"{dev} {ch}" if ch else "", f"{dev} {i}"]
            tid = f"{d.get('mac')}/{c.get('id')}"
            power = next((v.get("v") for v in c.get("values") or [] if v.get("unit") == "W"
                          and isinstance(v.get("v"), (int, float))), None)
            out.append({"id": tid, "mac": d.get("mac"), "comp": c.get("id"), "kind": c.get("kind"), "label": label,
                        "names": {norm(n) for n in names if n} - {""}, "dev": norm(dev), "on": c.get("on"),
                        "status": d.get("status"), "power": power, "can": c.get("actions") or [],
                        "locked": tid in locked, "at": d.get("values_at"),
                        "cycle": _cycle_left(tid, c.get("on"), d.get("values_at"), d.get("status"))})
    return out


def _cycle_left(tid: str, on, at, status) -> int | None:
    """Laeuft ein "cycle"? Sekunden bis zum Wiedereinschalten, 0 = Bestaetigung steht aus, None = nein.

    Beendet ist er erst mit einem Messwert von danach: Der shelly-watcher fragt nur in
    Abstaenden ab, bis dahin stuende hier sonst faelschlich "aus".
    """
    if tid not in _cycling:
        return None
    start, back = _cycling[tid]
    now, seen = time.time(), _ts(at)
    if now > back + VERIFY_FOR or seen > back + 2 or (on and seen > start + 1):
        return None
    left = max(0, math.ceil(back - now))
    return left if left or status == "online" else None


def state_text(t: dict) -> str:
    if t["cycle"] is not None:
        return f"Cycle, wieder an in {t['cycle']} s" if t["cycle"] else "Cycle, warte auf Bestätigung"
    return "nicht erreichbar" if t["status"] != "online" else "an" if t["on"] else "aus"


def target(tid: str) -> dict | None:
    return next((t for t in targets() if t["id"] == tid), None)


def find(name: str) -> dict:
    """Nur exakte Treffer - bei 'aehnlich' koennte das falsche Geraet ausgehen."""
    n = norm(name)
    all_t = targets()
    hit = [t for t in all_t if n and n in t["names"]]
    if len(hit) == 1:
        return hit[0]
    if not hit:
        hit = [t for t in all_t if n and t["dev"] == n]      # Geraet mit mehreren Kanaelen
        if hit:
            raise NotDone(f"„{name}“ hat mehrere Kanäle, bitte genauer: " + ", ".join(t["label"] for t in hit))
        near = [t["label"] for t in all_t if n and (n in norm(t["label"]) or any(x in n for x in t["names"] if len(x) > 3))]
        raise NotDone(f"Kein Shelly „{name}“ gefunden." + (" Meintest du: " + ", ".join(near[:6]) + "?" if near else ""))
    raise NotDone(f"„{name}“ gibt es mehrfach: " + ", ".join(t["label"] for t in hit))


def set_locked(ids: list[str]) -> None:
    known = {t["id"] for t in targets()}
    keep = {i for i in _load()["locked"] if i not in known}    # gerade nicht sichtbare Geraete bleiben gesperrt
    _load()["locked"] = sorted(keep | (set(ids) & known))
    _save()


# --- Schalten ---------------------------------------------------------------------------
def cycle_seconds() -> int:
    return max(CYCLE_RANGE[0], min(CYCLE_RANGE[1], config.get_int("sh_cycle_sec", 10)))


async def act(tid: str, action: str, seconds: int = 0) -> str:
    """Schaltet und liefert den Text dazu. Wirft NotDone oder Unconfirmed."""
    if not enabled():
        raise NotDone("Shelly-Anbindung ist nicht eingerichtet")
    async with _act_lock:
        if not await poller.refresh_now("shelly"):
            raise NotDone("shelly-watcher nicht erreichbar")
        t = target(tid)
        if not t:
            raise NotDone("Shelly ist dem shelly-watcher nicht mehr bekannt")
        if t["locked"]:
            raise NotDone(f"{t['label']} ist in home-central gesperrt")
        if not last["actions"]:
            raise NotDone("Im shelly-watcher sind Aktionen nicht freigegeben (Einstellungen → API)")
        if action == "reboot":
            await _post_action(t["mac"], {"action": "reboot"})
            return f"{t['label']}: Shelly startet neu"
        body = {"component": t["comp"], "action": "off" if action == "cycle" else action}
        if action == "cycle":
            if t["kind"] != "switch":
                raise NotDone(f"{t['label']}: aus/ein geht nur bei Schaltern")
            if t["cycle"]:
                raise NotDone(f"{t['label']}: Cycle läuft schon, wieder an in {t['cycle']} s")
            if t["on"] is not True:      # sonst wuerde "cycle" etwas Ausgeschaltetes einschalten
                raise NotDone(f"{t['label']} ist nicht eingeschaltet, nichts zu tun")
            body["seconds"] = seconds = max(CYCLE_RANGE[0], min(CYCLE_RANGE[1], seconds or cycle_seconds()))
        try:
            await _post_action(t["mac"], body)
            _cycling.pop(tid, None)
            if action == "cycle":
                _cycling[tid] = (time.time(), time.time() + seconds)
        except Unconfirmed:
            if action == "cycle":
                _cycling[tid] = (time.time(), time.time() + seconds)
            raise
        finally:
            poller.refresh("shelly")
        if action == "cycle":
            return f"{t['label']} ist aus und geht in {seconds} s von selbst wieder an"
        return f"{t['label']} ist {'ein' if action == 'on' else 'aus'}geschaltet"


async def _verify_on(tid: str, label: str, seconds: int) -> None:
    """Nach 'cycle': meldet, ob der Kanal wirklich wieder an ist."""
    back = time.time() + seconds
    await asyncio.sleep(seconds + 5)
    seen_off = False
    while time.time() < back + VERIFY_FOR:
        if await poller.refresh_now("shelly"):
            t = target(tid)
            if t and t["status"] == "online" and _ts(t["at"]) > back:
                if t["on"]:
                    notify(f"✅ {label} ist wieder an.")
                    return
                seen_off = True
        await asyncio.sleep(10)
    notify(f"⚠ {label} ist nach dem Aus/Ein noch AUS – bitte prüfen!" if seen_off else
           f"⚠ {label}: Wiedereinschalten nicht bestätigt (Shelly meldet sich nicht) – bitte prüfen.")


def _ts(iso) -> float:
    try:
        # Go liefert Nanosekunden, fromisoformat kennt nur Mikrosekunden
        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", str(iso)).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def verify_later(tid: str, seconds: int) -> None:
    t = target(tid)
    task = asyncio.create_task(_verify_on(tid, t["label"] if t else tid, seconds))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# --- Telegram ------------------------------------------------------------------------------
_CMD = re.compile(r"^(stop|aus|start|ein|cycle)\s+(.+)$", re.I | re.S)
_VERB = {"stop": "off", "aus": "off", "start": "on", "ein": "on", "cycle": "cycle"}
_SECS = re.compile(r"\s+(\d{1,4})\s*(?:s|sek|sekunden)$", re.I)


def is_command(text: str) -> bool:
    """text = Nachricht ohne @bot. Nur wenn der Befehl VORNE steht."""
    return bool(_CMD.match(text) or re.match(r"^shellys?\b", text, re.I))


def _icon(t: dict) -> str:
    if t["cycle"] is not None:
        return "\U0001F7E1"
    return "\U0001F534" if t["status"] != "online" else "\U0001F7E2" if t["on"] else "⚪"


def _line(t: dict) -> str:
    return (f"{_icon(t)} {t['label']}: {state_text(t)}"
            + (f", {t['power']:.0f} W" if t["on"] and t["cycle"] is None and t["power"] is not None else "") + (" \U0001F512" if t["locked"] else ""))


def list_text() -> str:
    p = poller.POLLERS.get("shelly")
    if not enabled():
        return "\U0001F50C Shelly: nicht eingerichtet (home-central → Einstellungen → Shelly)."
    if p and p.error:
        return f"\U0001F50C Shelly: shelly-watcher nicht erreichbar ({p.error})."
    ts = targets()
    if not ts:
        return "\U0001F50C Keine schaltbaren Shellys gefunden."
    lines = ["\U0001F50C Shellys"] + [_line(t) for t in ts[:60]]
    rules = [r for r in _load()["rules"] if r["on"]]
    if rules:
        lines.append("Automatik: " + "; ".join(rule_text(r) for r in rules))
    lines.append("Schalten: stop / start / cycle <Name>")
    return "\n".join(lines)


async def command(text: str, sent_ts: float) -> str:
    """Bot-Befehl ausfuehren, liefert die Antwort."""
    m = _CMD.match(text)
    if not m:
        if enabled():
            await poller.refresh_now("shelly")
        return list_text()
    verb, name = _VERB[m[1].lower()], m[2].strip()
    # Nach einem Internetausfall kommen alte Nachrichten auf einmal an
    age = time.time() - sent_ts if sent_ts else 0
    if age > CMD_MAX_AGE:
        return f"⏳ „{text[:60]}“ ist {int(age // 60)} min alt und wurde nicht ausgeführt. Bei Bedarf nochmal senden."
    secs = cycle_seconds()
    if verb == "cycle" and (s := _SECS.search(name)):
        secs, name = max(CYCLE_RANGE[0], min(CYCLE_RANGE[1], int(s[1]))), name[:s.start()]
    try:
        if not enabled():
            raise NotDone("Shelly-Anbindung ist nicht eingerichtet")
        if not devices():
            await poller.refresh_now("shelly")
        t = find(name)
        try:
            msg = await act(t["id"], verb, secs)
        except Unconfirmed:
            if verb == "cycle":
                verify_later(t["id"], secs)
            raise
    except NotDone as e:
        return f"❌ Nichts geschaltet: {e}"
    except Unconfirmed as e:
        _event(f"Telegram: {verb} {name} – nicht bestätigt")
        return f"⚠ Befehl gesendet, aber nicht bestätigt: {e}"
    _event(f"Telegram: {msg}")
    if verb == "cycle":
        verify_later(t["id"], secs)
    return f"\U0001F50C {msg}."


# --- Meldungen (warten, bis das Internet wieder da ist) ---------------------------------------
def notify(text: str) -> None:
    q = _load()["queue"]
    q.append({"ts": int(time.time()), "text": text})
    del q[:-MAX_QUEUE]
    _save()


async def flush() -> None:
    q = _load()["queue"]
    if q and not telegram.configured() and not ntfy.enabled():
        q.clear()                            # kein Kanal: steht unter "Zuletzt geschaltet"
        _save()
    while q:
        m = q[0]
        late = time.time() - m["ts"] > 90
        text = (datetime.fromtimestamp(m["ts"], TZ).strftime("[%d.%m. %H:%M] ") if late else "") + m["text"]
        if telegram.configured():
            if not await telegram.send(text, fwd=False):
                return                       # spaeter nochmal, Reihenfolge bleibt
            await ntfy.warning(text)
        elif not await ntfy.warning(text) and config.get("ntfy_warn") == "1":
            return
        q.pop(0)
        _save()


# --- Automatiken ----------------------------------------------------------------------------------
def rules() -> list[dict]:
    out = []
    for r in _load()["rules"]:
        t, st = target(r["target"]), _load()["state"].get(r["id"], {})
        out.append({**r, "text": rule_text(r), "missing": enabled() and not t, "locked": bool(t and t["locked"]),
                    "down": int((time.time() - st["down"]) // 60) if st.get("down") else None, "runs": st.get("runs", 0)})
    return out


def rule_text(r: dict) -> str:
    t = target(r["target"])
    label = t["label"] if t else r.get("label") or r["target"]
    what = "Internet" if not r["host"] else r["host"]
    return (f"{what} {r['minutes']} min nicht erreichbar → {label} {ACTIONS[r['action']]}"
            + (f" ({r['seconds']} s)" if r["action"] == "cycle" else ""))


def split_host(s: str) -> tuple[str, int]:
    """'192.168.1.5' -> Port 80, '192.168.1.5:22' -> Port 22. ValueError bei Unsinn."""
    m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9.\-]{0,200})(?::(\d{1,5}))?", s.strip())
    if not m or not 1 <= int(m[2] or 80) <= 65535:
        raise ValueError("Adresse als IP oder Name, optional mit :Port")
    return m[1], int(m[2] or 80)


def save_rule(form: dict) -> None:
    """Anlegen oder (mit id) aendern. ValueError mit Text fuer die Seite."""
    if form.get("action") not in ACTIONS:
        raise ValueError("Aktion wählen")
    host = str(form.get("host", "")).strip() if form.get("trigger") == "host" else ""
    if form.get("trigger") == "host":
        split_host(host)
    r = {"id": form.get("id") or secrets.token_hex(4), "on": True, "host": host, "action": form["action"],
         "target": str(form.get("target", ""))}
    for k, (lo, hi) in LIMITS.items():
        try:
            v = int(str(form.get(k, "")).strip())
        except ValueError:
            raise ValueError(f"{k}: ganze Zahl erwartet") from None
        if not lo <= v <= hi:
            raise ValueError(f"{k}: {lo} bis {hi} erlaubt")
        r[k] = v
    if r["action"] in ("on", "off"):
        r["tries"] = 1               # nochmal ausschalten bringt nichts
    old = next((x for x in _load()["rules"] if x["id"] == r["id"]), None)
    t = target(r["target"])
    if t:
        if r["action"] == "cycle" and t["kind"] != "switch":
            raise ValueError("aus/ein geht nur bei Schaltern")
        r["label"] = t["label"]
    elif old and old["target"] == r["target"]:
        r["label"] = old.get("label", "")
    else:
        raise ValueError("Shelly wählen")
    if old:
        r["on"] = old["on"]
        old.clear()
        old.update(r)
    elif form.get("id"):
        raise ValueError("Automatik gibt es nicht mehr")
    else:
        _load()["rules"].append(r)
    _load()["state"].pop(r["id"], None)
    _save()


def change_rule(rid: str, what: str) -> bool:
    d = _load()
    r = next((x for x in d["rules"] if x["id"] == rid), None)
    if not r or what not in ("toggle", "del"):
        return False
    if what == "del":
        d["rules"].remove(r)
    else:
        r["on"] = not r["on"]
    d["state"].pop(rid, None)
    _save()
    return True


async def _reach(host: str, port: int) -> bool:
    try:
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), CHECK_TIMEOUT)
        w.close()
        return True
    except ConnectionRefusedError:
        return True                  # Geraet antwortet, nur der Port ist zu
    except (OSError, asyncio.TimeoutError):
        return False


async def reachable(host: str) -> bool:
    if host:
        return await _reach(*split_host(host))
    return any(await asyncio.gather(*(_reach(h, p) for h, p in INTERNET)))


async def _run_rule(r: dict, st: dict, now_ts: float) -> None:
    """Schwelle erreicht: einmal schalten. st wird VOR dem Schalten gespeichert."""
    what = "Internet" if not r["host"] else r["host"]
    mins = int((now_ts - st["down"]) // 60)
    st.update(next=now_ts + r["pause"] * 60, runs=st.get("runs", 0) + 1)
    _save()
    head = f"\U0001F916 Automatik: {what} seit {mins} min nicht erreichbar (Versuch {st['runs']} von {r['tries']})"
    try:
        msg = await act(r["target"], r["action"], r["seconds"])
    except NotDone as e:
        st.update(next=now_ts + RETRY_NOT_DONE, runs=st["runs"] - 1)
        if st.get("err") != str(e):          # denselben Grund je Ausfall nur einmal melden
            st["err"] = str(e)
            _event(f"Automatik ({what}): nichts geschaltet – {e}")
            notify(f"\U0001F916 Automatik: {what} seit {mins} min nicht erreichbar, aber nichts geschaltet: {e}")
        _save()
        return
    except Unconfirmed as e:
        msg = f"Befehl gesendet, nicht bestätigt ({e})"
    _event(f"Automatik ({what}): {msg}")
    notify(f"{head}: {msg}.")
    if r["action"] == "cycle":
        verify_later(r["target"], r["seconds"])


async def check_rules(now_ts: float | None = None) -> None:
    now_ts = now_ts or time.time()
    active = [r for r in _load()["rules"] if r["on"]] if enabled() else []
    hosts = list({r["host"] for r in active})
    up = dict(zip(hosts, await asyncio.gather(*(reachable(h) for h in hosts))))
    for r in active:
        st = _load()["state"].setdefault(r["id"], {})
        if up[r["host"]]:
            if st.get("runs"):
                what = "Internet" if not r["host"] else r["host"]
                notify(f"✅ {what} ist wieder erreichbar (Ausfall ca. {int((now_ts - st['down']) // 60)} min, "
                       f"{st['runs']}× geschaltet).")
            if st:
                _load()["state"].pop(r["id"], None)
                _save()
            continue
        # seen = letzte Pruefung; nach einer Luecke (home-central war aus) zaehlt die Zeit neu,
        # die Zahl der Versuche bleibt
        if not st.get("down") or now_ts - st.get("seen", 0) > 10 * CHECK_EVERY or st["down"] > now_ts:
            st["down"] = now_ts
            st["next"] = min(st.get("next", 0), now_ts + r["pause"] * 60)
        st["seen"] = now_ts
        _save()
        if now_ts - st["down"] < r["minutes"] * 60 or now_ts < st.get("next", 0):
            continue
        if st.get("runs", 0) >= r["tries"]:
            if not st.get("gaveup"):
                st["gaveup"] = True
                notify(f"\U0001F916 Automatik: {rule_text(r)} – nach {r['tries']} Versuchen aufgehört, "
                       "bis die Verbindung wieder da war.")
            continue
        await _run_rule(r, st, now_ts)


async def loop() -> None:
    await asyncio.sleep(25)
    while True:
        try:
            await check_rules()
            await flush()
        except Exception:
            log.exception("Shelly-Automatik")
        await asyncio.sleep(CHECK_EVERY)
