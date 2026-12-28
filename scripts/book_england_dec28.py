#!/usr/bin/env python3
"""
scripts/book_england_dec28.py — Prenotazione Netwin (XSportDatastore) per le 3 schedine
ortogonali sui campionati inglesi di lunedì 28 dicembre 2026 (tutte kickoff 16:00 CET):
  1. DOPPIA QUOTA 5+ (2 selezioni, target >= 5.00)
  2. TRIPLA QUOTA 10 (3 selezioni, target ~10.00)
  3. MULTIPLA QUOTA 50+ (7 selezioni target >= 50.00, con fallback automatico NL/NLN/NLS
     se la Isthmian Premier non è quotata su Netwin)

Eseguire da IP italiano (PC locale o Raspberry Pi):
    git pull && python3 scripts/book_england_dec28.py
"""
from __future__ import annotations

import json
import re
import ssl
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_PATH = DATA_DIR / "booking_england_20261228.json"

XSPORT_APP_URL = "https://www.netwin.it/xsportapp/xsport_desktop/"
XSPORT_BASE = "https://www.netwin.it/XSportDatastore"
DEFAULT_SYSTEM_CODE = "WINBET"

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


# =====================================================================
# DEFINIZIONE 3 SCHEDINE 100% ORTOGONALI (Regola #86, Regola #76)
# =====================================================================

TICKET_1_LEGS: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "Hornchurch vs Boreham Wood",
        "home_tokens": ["hornchurch"],
        "away_tokens": ["boreham"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League South",
        "match": "Braintree Town vs Folkestone Invicta",
        "home_tokens": ["braintree"],
        "away_tokens": ["folkestone"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
]

# Fallback ortogonale per Schedina 1 se una delle due non fosse quotata o la quota scendesse sotto 5.00
TICKET_1_FALLBACKS: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League South",
        "match": "Billericay Town vs Chelmsford City",
        "home_tokens": ["billericay"],
        "away_tokens": ["chelmsford"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "Sutton United vs Southend United",
        "home_tokens": ["sutton"],
        "away_tokens": ["southend"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "Carlisle United vs Hartlepool United",
        "home_tokens": ["carlisle"],
        "away_tokens": ["hartlepool"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
]

TICKET_2_LEGS: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "Woking vs Yeovil Town",
        "home_tokens": ["woking"],
        "away_tokens": ["yeovil"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League North",
        "match": "Buxton vs Radcliffe",
        "home_tokens": ["buxton"],
        "away_tokens": ["radcliffe"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "FC Halifax Town vs Scunthorpe United",
        "home_tokens": ["halifax"],
        "away_tokens": ["scunthorpe"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
]

TICKET_3_PRIMARY_LEGS: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "Isthmian Premier",
        "match": "Ramsgate vs Chatham Town",
        "home_tokens": ["ramsgate"],
        "away_tokens": ["chatham"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "Isthmian Premier",
        "match": "Cray Wanderers vs AFC Whyteleafe",
        "home_tokens": ["cray"],
        "away_tokens": ["whyteleafe"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "Isthmian Premier",
        "match": "Leatherhead vs Carshalton Athletic",
        "home_tokens": ["leatherhead"],
        "away_tokens": ["carshalton"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "Isthmian Premier",
        "match": "Three Bridges vs Burgess Hill Town",
        "home_tokens": ["three bridges"],
        "away_tokens": ["burgess"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League South",
        "match": "Chesham United vs Slough Town",
        "home_tokens": ["chesham"],
        "away_tokens": ["slough"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "Isthmian Premier",
        "match": "Cheshunt vs Enfield Town",
        "home_tokens": ["cheshunt"],
        "away_tokens": ["enfield"],
        "market_kind": "OVER_2.5",
        "label": "Over 2.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "Isthmian Premier",
        "match": "Brentwood Town vs Aveley",
        "home_tokens": ["brentwood"],
        "away_tokens": ["aveley"],
        "market_kind": "GOL",
        "label": "Gol (GG)",
    },
]

# Pool di rincalzo 100% ortogonale per Schedina 3 (solo National League / North / South)
# Usato automaticamente se Isthmian Premier non è in palinsesto Netwin o se serve spinta per >= 50.00
TICKET_3_FALLBACK_POOL: List[Dict[str, Any]] = [
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "AFC Fylde vs Gateshead",
        "home_tokens": ["fylde"],
        "away_tokens": ["gateshead"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "Worthing vs Aldershot Town",
        "home_tokens": ["worthing"],
        "away_tokens": ["aldershot"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League South",
        "match": "Billericay Town vs Chelmsford City",
        "home_tokens": ["billericay"],
        "away_tokens": ["chelmsford"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "Carlisle United vs Hartlepool United",
        "home_tokens": ["carlisle"],
        "away_tokens": ["hartlepool"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League",
        "match": "Sutton United vs Southend United",
        "home_tokens": ["sutton"],
        "away_tokens": ["southend"],
        "market_kind": "OVER_3.5",
        "label": "Over 3.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League North",
        "match": "Hednesford Town vs Chorley",
        "home_tokens": ["hednesford"],
        "away_tokens": ["chorley"],
        "market_kind": "OVER_2.5",
        "label": "Over 2.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League South",
        "match": "Farnham Town vs Dorking Wanderers",
        "home_tokens": ["farnham"],
        "away_tokens": ["dorking"],
        "market_kind": "OVER_2.5",
        "label": "Over 2.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League North",
        "match": "Morecambe vs Marine",
        "home_tokens": ["morecambe"],
        "away_tokens": ["marine"],
        "market_kind": "OVER_2.5",
        "label": "Over 2.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League South",
        "match": "AFC Totton vs Farnborough",
        "home_tokens": ["totton"],
        "away_tokens": ["farnborough"],
        "market_kind": "OVER_2.5",
        "label": "Over 2.5",
    },
    {
        "kickoff_time": "2026-12-28 16:00 CET",
        "league": "National League North",
        "match": "Scarborough Athletic vs Worksop Town",
        "home_tokens": ["scarborough"],
        "away_tokens": ["worksop"],
        "market_kind": "OVER_2.5",
        "label": "Over 2.5",
    },
]


def _make_headers(cookie_hdr: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Referer": XSPORT_APP_URL,
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
    }
    if cookie_hdr:
        h["Cookie"] = cookie_hdr
    return h


def _extract_england_tournaments_from_tree(obj: Any, found: Set[Tuple[str, str, str]], in_england: bool = False, cur_cid: str = "") -> None:
    """Scansiona ricorsivamente il JSON dell'albero sport XSportDatastore per estrarre tutti i tornei inglesi."""
    if isinstance(obj, list):
        for item in obj:
            _extract_england_tournaments_from_tree(item, found, in_england, cur_cid)
        return
    if not isinstance(obj, dict):
        return

    # Estrai eventuale nome categoria/torneo
    label = ""
    for k in ("d", "dsl", "desc", "name", "label", "nome"):
        v = obj.get(k)
        if isinstance(v, dict):
            label = str(v.get("IT") or v.get("EN") or v.get("ORIGINAL_FROM_DB") or "")
            if label:
                break
        elif isinstance(v, str) and v:
            label = v
            break

    nl = _norm(label)
    cid = str(obj.get("categoryId") or obj.get("cid") or obj.get("idCategoria") or obj.get("c") or cur_cid or "")
    tid = str(obj.get("tournamentId") or obj.get("tid") or obj.get("idTorneo") or obj.get("t") or "")
    obj_id = str(obj.get("id") or obj.get("i") or obj.get("codice") or "")

    now_england = in_england or (cid == "2") or ("inghilterra" in nl) or ("england" in nl)
    if now_england and not cid and obj_id and obj_id.lstrip("-").isdigit() and not tid:
        cid = obj_id

    # Se siamo dentro Inghilterra (cid=2 o ramo Inghilterra) e abbiamo un id torneo (escludendo antepost/speciali)
    if now_england and cid:
        cand_tid = tid or (obj_id if obj_id != cid and obj_id.lstrip("-").isdigit() else "")
        is_excluded = any(bad in nl for bad in ("antepost", "vincente", "speciali", "special", "marcatori", "outright"))
        if cand_tid and not is_excluded:
            if not nl or any(
                kw in nl
                for kw in (
                    "national",
                    "conference",
                    "isthmian",
                    "southern",
                    "northern",
                    "non league",
                    "north",
                    "south",
                    "nord",
                    "sud",
                    "premier",
                    "league",
                    "vanarama",
                    "dilettanti",
                )
            ):
                found.add((cid, cand_tid, label or f"Inghilterra {cand_tid}"))

    # Anche fuori dal ramo, se il nome esplicita National League / Isthmian / Southern
    if any(kw in nl for kw in ("national league", "isthmian", "southern league", "vanarama", "enterprise national")):
        if cid and (tid or obj_id):
            found.add((cid, tid or obj_id, label))

    for v in obj.values():
        if isinstance(v, (dict, list)):
            _extract_england_tournaments_from_tree(v, found, now_england, cid)


def discover_england_events() -> Tuple[Dict[Tuple[int, int], Dict[str, Any]], Set[Tuple[str, str, str]], str, str]:
    """
    Apre direttamente https://www.netwin.it/xsportapp/xsport_desktop/ (come NetwinOddsDownloader),
    intercetta l'albero dei tornei + tutti i payload getTorneoCentrale cliccando Inghilterra
    e tutti i campionati inferiori inglesi presenti nella sidebar sinistra.
    """
    from playwright.sync_api import sync_playwright

    events_by_key: Dict[Tuple[int, int], Dict[str, Any]] = {}
    tourn_triples: Set[Tuple[str, str, str]] = set()
    detected_sys_code = [DEFAULT_SYSTEM_CODE]
    xsport_urls_seen: List[str] = []
    cookie_hdr = ""

    def _ingest_avs(data: Dict[str, Any], q_cid: str = "", q_tid: str = "", fallback_tname: str = "Inghilterra"):
        t_name = (
            (data.get("d") or {}).get("IT")
            or (data.get("dsl") or {}).get("IT")
            or fallback_tname
        )
        if q_cid and q_tid:
            tourn_triples.add((str(q_cid), str(q_tid), t_name))
        for ev in data.get("avs") or []:
            pal, avv = ev.get("p"), ev.get("a")
            if pal is None or avv is None:
                continue
            cid = str(ev.get("c") or ev.get("cid") or q_cid or "")
            tid = str(ev.get("t") or ev.get("tid") or q_tid or "")
            if cid and tid:
                tourn_triples.add((cid, tid, t_name))
            key = (int(pal), int(avv))
            existing = events_by_key.get(key)
            if not existing or len(ev.get("scs") or []) > len(existing["ev"].get("scs") or []):
                events_by_key[key] = {
                    "pal": int(pal),
                    "avv": int(avv),
                    "cid": cid,
                    "tid": tid,
                    "tourn_name": t_name,
                    "ev": ev,
                }

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 900})

        def on_resp(resp):
            if "XSportDatastore" not in resp.url or resp.status != 200:
                return
            try:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(resp.url).query)
                sc = qs.get("systemCode", [None])[0]
                if sc:
                    detected_sys_code[0] = sc
                short_ep = urllib.parse.urlparse(resp.url).path.split("/")[-1]
                if short_ep not in xsport_urls_seen:
                    xsport_urls_seen.append(short_ep)

                txt = resp.text()
                if len(txt) < 40:
                    return
                data = json.loads(txt)

                # 1. Estrai eventuali tornei inglesi dall'albero/menu iniziale
                _extract_england_tournaments_from_tree(data, tourn_triples)

                # 2. Estrai eventuali eventi (avs)
                if isinstance(data, dict) and '"avs"' in txt:
                    q_cid = qs.get("categoryId", [""])[0]
                    q_tid = qs.get("tournamentId", [""])[0]
                    _ingest_avs(data, q_cid, q_tid)
            except Exception:
                pass

        page.on("response", on_resp)
        try:
            print(f"🌐 Apertura diretta XSport Desktop ({XSPORT_APP_URL})...")
            page.goto(XSPORT_APP_URL, timeout=35000, wait_until="domcontentloaded")

            # Attesa caricamento menu sidebar sinistra
            for _ in range(40):
                ready = page.evaluate(
                    "() => !!(document.body && document.body.innerText && (document.body.innerText.includes('Inghilterra') || document.body.innerText.includes('Serie A') || document.body.innerText.includes('Calcio')))"
                )
                if ready:
                    break
                page.wait_for_timeout(250)
            page.wait_for_timeout(1000)

            # Espandi "Inghilterra" nella sidebar sinistra (pattern testato di NetwinOddsDownloader)
            expanded = page.evaluate(
                """() => {
                    let clicked = 0;
                    for (const el of document.querySelectorAll("li, div, span, a, button")) {
                        if (el.children.length > 3) continue;
                        const raw = (el.innerText || "").replace(/\\s+/g, " ").trim();
                        if (!raw || raw.length > 35) continue;
                        const clean = raw.replace(/[0-9]+$/g, "").trim().toLowerCase();
                        if (clean === "inghilterra" || clean === "england") {
                            el.scrollIntoView({block: "center"});
                            el.click();
                            clicked++;
                            break;
                        }
                    }
                    return clicked;
                }"""
            )
            print(f"📂 Espansione 'Inghilterra' in sidebar: {'OK' if expanded else 'non trovata direttamente'}")
            page.wait_for_timeout(1500)

            # Clicca tutti i tornei inglesi di categorie inferiori visibili nella sidebar
            target_tourneys = [
                "National League",
                "National League North",
                "National League South",
                "National League Nord",
                "National League Sud",
                "Isthmian",
                "Southern",
                "Northern Premier",
                "Conference",
            ]
            clicked_tourneys: List[str] = []
            for name in target_tourneys:
                loc = page.locator(f":text-matches('{re.escape(name)}', 'i')")
                cnt = loc.count()
                for i in range(min(cnt, 6)):
                    cand = loc.nth(i)
                    try:
                        if not cand.is_visible(timeout=300):
                            continue
                        txt = " ".join(cand.inner_text().split())
                        if len(txt) > 55 or txt in clicked_tourneys:
                            continue
                        cand.scroll_into_view_if_needed(timeout=1500)
                        cand.click(timeout=2000)
                        clicked_tourneys.append(txt)
                        page.wait_for_timeout(1200)
                    except Exception:
                        continue

            if clicked_tourneys:
                print(f"🏆 Tornei cliccati in sidebar ({len(clicked_tourneys)}): {', '.join(clicked_tourneys)}")

            # Backup: se non ha catturato nulla via sidebar, prova la barra di ricerca interna
            if len(events_by_key) < 5:
                search_sel = None
                for cand_sel in ("#match-search-input", "input[placeholder*='Cerca']", "input[placeholder*='cerca']", "input[type='search']"):
                    loc = page.locator(cand_sel).first
                    try:
                        if loc.is_visible(timeout=1000):
                            search_sel = loc
                            break
                    except Exception:
                        continue
                if search_sel is not None:
                    for q in ("Woking", "Buxton", "Chesham", "Ramsgate", "Boreham", "Fylde"):
                        try:
                            search_sel.click(timeout=2000)
                            search_sel.fill("")
                            search_sel.fill(q)
                            page.keyboard.press("Enter")
                            page.wait_for_timeout(1800)
                            # Clicca la prima riga risultato per scatenare getTorneoCentrale
                            rows = page.locator(".contenitoreRiga")
                            for i in range(min(rows.count(), 5)):
                                r = rows.nth(i)
                                if r.is_visible(timeout=300) and q.lower() in r.inner_text().lower():
                                    r.click(timeout=1500)
                                    page.wait_for_timeout(1200)
                                    break
                        except Exception:
                            continue

            cookies = page.context.cookies()
            cookie_hdr = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        finally:
            browser.close()

    print(f"🔌 Endpoint XSportDatastore visti: {', '.join(xsport_urls_seen) or 'nessuno'}")
    print(f"⚙️  systemCode rilevato: {detected_sys_code[0]}")
    return events_by_key, tourn_triples, cookie_hdr, detected_sys_code[0]


def fetch_torneo_centrale(
    cid: str,
    tid: str,
    agg: int,
    cookie_hdr: str,
    sys_code: str,
    cache: Dict[Tuple[str, str, int], Dict[str, Any]],
) -> Dict[str, Any]:
    key = (str(cid), str(tid), int(agg))
    if key not in cache:
        last_err: Optional[Exception] = None
        for sc in dict.fromkeys([sys_code, "EPLAY24", DEFAULT_SYSTEM_CODE]):
            url = (
                f"{XSPORT_BASE}/getTorneoCentrale"
                f"?systemCode={sc}&lingua=IT&hash=&sportId=1"
                f"&categoryId={cid}&tournamentId={tid}&idAggregata={agg}"
            )
            req = urllib.request.Request(url, headers=_make_headers(cookie_hdr))
            try:
                with urllib.request.urlopen(req, context=CTX, timeout=15) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    if isinstance(data, dict) and data.get("avs"):
                        cache[key] = data
                        return data
                    cache[key] = data
            except Exception as exc:
                last_err = exc
        if key not in cache and last_err is not None:
            raise last_err
    return cache.get(key, {})


def match_event_for_leg(leg: Dict[str, Any], events_by_key: Dict[Tuple[int, int], Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    h_toks = [_norm(t) for t in leg["home_tokens"]]
    a_toks = [_norm(t) for t in leg["away_tokens"]]
    for entry in events_by_key.values():
        ev = entry["ev"]
        dsl = ev.get("dsl") or {}
        desc = _norm(dsl.get("IT") or dsl.get("ORIGINAL_FROM_DB") or "")
        if all(t in desc for t in h_toks) and all(t in desc for t in a_toks):
            return entry
    return None


def extract_market_selection(
    entry: Dict[str, Any],
    market_kind: str,
    cookie_hdr: str,
    sys_code: str,
    torneo_cache: Dict[Tuple[str, str, int], Dict[str, Any]],
) -> Tuple[Dict[str, Any], float, str, str]:
    pal, avv = entry["pal"], entry["avv"]
    cid, tid = entry["cid"], entry["tid"]
    tourn_name = entry.get("tourn_name") or "Inghilterra"

    candidate_evs: List[Dict[str, Any]] = []
    for agg in (319, 1):
        if cid and tid:
            try:
                payload = fetch_torneo_centrale(cid, tid, agg, cookie_hdr, sys_code, torneo_cache)
                ev = next((x for x in payload.get("avs", []) if x.get("p") == pal and x.get("a") == avv), None)
                if ev:
                    candidate_evs.append(ev)
                    t_it = (payload.get("d") or {}).get("IT") or (payload.get("dsl") or {}).get("IT")
                    if t_it:
                        tourn_name = t_it
            except Exception:
                pass
    candidate_evs.append(entry["ev"])

    target_scs, target_eq, desc_bet, desc_draw, chosen_ev = None, None, "", "", None
    for ev in candidate_evs:
        for scs in ev.get("scs") or []:
            cs = scs.get("cs")
            h = scs.get("h")
            d_txt = str(scs.get("d") or "").upper()
            eqs = scs.get("eqs") or []

            if market_kind == "OVER_3.5" and h == 350 and (cs == 7989 or "U/O" in d_txt or "UNDER" in d_txt):
                eq = next((e for e in eqs if e.get("ce") == 2 and int(e.get("q", 0)) > 100), None)
                if eq:
                    target_scs, target_eq, desc_bet, desc_draw, chosen_ev = scs, eq, "U/O 3.5", "OVER", ev
                    break
            elif market_kind == "OVER_2.5" and h == 250 and (cs == 7989 or "U/O" in d_txt or "UNDER" in d_txt):
                eq = next((e for e in eqs if e.get("ce") == 2 and int(e.get("q", 0)) > 100), None)
                if eq:
                    target_scs, target_eq, desc_bet, desc_draw, chosen_ev = scs, eq, "U/O 2.5", "OVER", ev
                    break
            elif market_kind == "GOL" and h == 0 and len(eqs) == 2 and (cs in (18, 16, 20, 7990) or "GG" in d_txt or "GOL" in d_txt or "GOAL" in d_txt):
                if cs == 3:
                    continue
                eq = next((e for e in eqs if e.get("ce") == 1 and int(e.get("q", 0)) > 100), None)
                if eq:
                    target_scs, target_eq, desc_bet, desc_draw, chosen_ev = scs, eq, "GG/NG", "GOL", ev
                    break
        if target_scs and target_eq:
            break

    if not target_scs or not target_eq or not chosen_ev:
        raise RuntimeError(f"Mercato {market_kind} non trovato per pal={pal} avv={avv} ({cid}/{tid})")

    cs = target_scs["cs"]
    h = target_scs["h"]
    ce = target_eq["ce"]
    odd_int = int(target_eq.get("q", 0))
    odd_float = round(odd_int / 100.0, 2)
    desc_event = (chosen_ev.get("dsl") or {}).get("IT") or (chosen_ev.get("dsl") or {}).get("ORIGINAL_FROM_DB") or ""
    alias = str(chosen_ev.get("al") or "")
    ts = chosen_ev.get("ts") or "20261228 16:00:00"
    bid = chosen_ev.get("bid") or 0
    slug_t = re.sub(r"[^a-z0-9]+", "-", _norm(tourn_name)).strip("-") or "inghilterra"
    slug_e = re.sub(r"[^a-z0-9]+", "-", _norm(desc_event)).strip("-")

    sel = {
        "pal": pal,
        "avv": avv,
        "banker": False,
        "descEvent": desc_event,
        "isLive": False,
        "bets": [
            {
                "scomSogei": cs,
                "handicap": str(h),
                "draw": ce,
                "odd": str(odd_int),
                "legabile": True,
                "combinationType": 0,
                "amount": 0,
                "printableAmount": "0.00",
                "descBet": desc_bet,
                "descDraw": desc_draw,
                "potentialWinning": 0,
                "stakeTaxedAmount": 0,
                "stakeTaxedPotWin": 0,
                "selectionTaxes": 0,
            }
        ],
        "alias": alias,
        "descSport": "Calcio",
        "descTournament": tourn_name,
        "sportId": 1,
        "tournamentId": int(tid) if str(tid).lstrip("-").isdigit() else 0,
        "timestamp": ts,
        "matchData": {
            "urlPath": f"calcio/{slug_t}/{slug_e}_1_{cid}_{tid}_{pal}_{avv}",
            "urlPathSeo": f"calcio/{slug_t}/{slug_e}",
            "urlPathSeoSettings": {"nf": True},
            "isLive": False,
            "sportRef": 1,
            "categoryRef": int(cid) if str(cid).lstrip("-").isdigit() else 0,
            "tournamentRef": int(tid) if str(tid).lstrip("-").isdigit() else 0,
            "id": bid,
        },
    }
    return sel, odd_float, desc_event, ts


def reserve_ticket(selections: List[Dict[str, Any]], stake_eur: float, cookie_hdr: str, sys_code: str) -> Tuple[str, float]:
    total_odd = 1.0
    for s in selections:
        total_odd *= int(s["bets"][0]["odd"]) / 100.0
    total_odd_rounded = round(total_odd, 2)
    amount_cents = int(round(stake_eur * 100))
    pot_win_cents = int(round(amount_cents * total_odd_rounded))

    payload = {
        "selections": selections,
        "totalDraws": len(selections),
        "userSystemSelections": {},
        "calculatedSystemData": {},
        "selectedContainer": "multibets",
        "potentialWinning": pot_win_cents,
        "amountSystem": 0,
        "originalSystemAmountDigited": 0,
        "amountMulti": amount_cents,
        "amountSingle": 0,
        "totalCombs": 1,
        "betOnAll": 0,
        "betOnAllEnabled": False,
        "multipleBonus": None,
        "multipleTaxedBonus": None,
        "oddVariation": "NEVER",
        "splitAmount": 0,
        "printableSplitAmount": 0,
        "printableAmountMulti": f"{stake_eur:.2f}",
        "printableAmountSingle": "0.00",
        "printableAmountSystem": "0.00",
        "printableBetOnAll": "0.00",
        "minPotentialWinning": 0,
        "maxPotentialWinning": 0,
        "totalOdd": f"{total_odd_rounded:.2f}",
        "totalTaxAmount": 0,
        "bankedSelNumber": 0,
        "stakeTaxedAmountSingle": 0,
        "stakeTaxedAmountMulti": 0,
        "stakeTaxedAmountSystem": 0,
        "stakeTaxedPotentialWinning": 0,
        "stakeTaxedMaxPotentialWinning": 0,
        "stakeTaxedMinPotentialWinning": 0,
        "vipSystemData": None,
        "playabilityIssue": False,
    }

    raw_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    for sc in dict.fromkeys([DEFAULT_SYSTEM_CODE, sys_code, "EPLAY24"]):
        url = f"{XSPORT_BASE}/reserveTicket?systemCode={sc}&lingua=IT&phoneNumber=&hash=&token="
        req = urllib.request.Request(url, data=raw_json.encode("utf-8"), headers=_make_headers(cookie_hdr), method="POST")
        try:
            with urllib.request.urlopen(req, context=CTX, timeout=15) as r:
                resp_data = json.loads(r.read().decode("utf-8"))
                if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
                    code = resp_data["object"]["reservationCode"]
                    verify_url = (
                        f"{XSPORT_BASE}/reloadReservation"
                        f"?systemCode={sc}&lingua=IT&hash=&reservationCode={code}"
                    )
                    vreq = urllib.request.Request(verify_url, headers=_make_headers(cookie_hdr))
                    with urllib.request.urlopen(vreq, context=CTX, timeout=12) as vr:
                        vdata = json.loads(vr.read().decode("utf-8"))
                        if vdata.get("code") == 0 and vdata.get("object"):
                            return code, total_odd_rounded
        except Exception:
            continue
    raise RuntimeError("reserveTicket fallita su tutti i systemCode")


def build_and_book(
    ticket_id: str,
    title: str,
    primary_legs: List[Dict[str, Any]],
    fallback_legs: List[Dict[str, Any]],
    stake: float,
    min_target_odd: float,
    max_legs: Optional[int],
    used_events: Set[Tuple[int, int]],
    events_by_key: Dict[Tuple[int, int], Dict[str, Any]],
    cookie_hdr: str,
    sys_code: str,
    torneo_cache: Dict[Tuple[str, str, int], Dict[str, Any]],
) -> Dict[str, Any]:
    print(f"\n--- {title} ---")
    sels: List[Dict[str, Any]] = []
    details: List[Dict[str, Any]] = []
    local_used: Set[Tuple[int, int]] = set()
    running_odd = 1.0

    def _try_add(leg: Dict[str, Any], is_fallback: bool = False) -> bool:
        nonlocal running_odd
        entry = match_event_for_leg(leg, events_by_key)
        if not entry:
            return False
        ekey = (entry["pal"], entry["avv"])
        if ekey in used_events or ekey in local_used:
            return False
        try:
            sel, odd, name, ts = extract_market_selection(entry, leg["market_kind"], cookie_hdr, sys_code, torneo_cache)
        except Exception:
            return False
        sels.append(sel)
        local_used.add(ekey)
        running_odd *= odd
        details.append(
            {
                "kickoff_time": leg["kickoff_time"],
                "netwin_ts": ts,
                "league": leg["league"],
                "match": name or leg["match"],
                "market": leg["label"],
                "odd": odd,
                "fallback": is_fallback,
            }
        )
        return True

    for leg in primary_legs:
        if not _try_add(leg, is_fallback=False):
            print(f"  ℹ️  Non trovata/non disponibile su Netwin: {leg['match']} ({leg['league']})")

    # Se mancano selezioni o siamo sotto quota minima, pesca dal pool ortogonale di rincalzo
    for fb in fallback_legs:
        need_more_count = (max_legs is not None and len(sels) < max_legs)
        need_more_odd = (running_odd < min_target_odd) and (max_legs is None or len(sels) < max_legs)
        if not need_more_count and not need_more_odd:
            break
        if _try_add(fb, is_fallback=True):
            print(f"  ⚡ Integrata selezione ortogonale: {fb['match']} -> {fb['label']} (quota parz. @{running_odd:.2f})")

    # Se abbiamo già max_legs selezioni ma la quota Netwin è leggermente sotto target (es. doppia < 5.00),
    # prova a sostituire la selezione con quota più bassa con una del pool ortogonale a quota maggiore.
    if max_legs is not None and len(sels) == max_legs and running_odd < min_target_odd:
        for fb in fallback_legs:
            if running_odd >= min_target_odd:
                break
            entry = match_event_for_leg(fb, events_by_key)
            if not entry:
                continue
            ekey = (entry["pal"], entry["avv"])
            if ekey in used_events or ekey in local_used:
                continue
            try:
                sel, odd, name, ts = extract_market_selection(entry, fb["market_kind"], cookie_hdr, sys_code, torneo_cache)
            except Exception:
                continue
            min_idx = min(range(len(details)), key=lambda idx: details[idx]["odd"])
            if odd > details[min_idx]["odd"]:
                old_sel = sels[min_idx]
                old_key = (old_sel["pal"], old_sel["avv"])
                local_used.discard(old_key)
                local_used.add(ekey)
                running_odd = (running_odd / details[min_idx]["odd"]) * odd
                sels[min_idx] = sel
                details[min_idx] = {
                    "kickoff_time": fb["kickoff_time"],
                    "netwin_ts": ts,
                    "league": fb["league"],
                    "match": name or fb["match"],
                    "market": fb["label"],
                    "odd": odd,
                    "fallback": True,
                }
                print(f"  🔄 Sostituita selezione per raggiungere quota >={min_target_odd:.2f}: {name or fb['match']} -> {fb['label']} @ {odd:.2f} (tot @{running_odd:.2f})")

    if not sels:
        print("  ❌ Nessuna selezione trovata per questa schedina.")
        return {"id": ticket_id, "title": title, "booking_code": None, "legs": []}

    # Conferma ortogonalità globale prima di prenotare
    try:
        code, tot_odd = reserve_ticket(sels, stake, cookie_hdr, sys_code)
        used_events.update(local_used)
        print(f"  ✅ CODICE PRENOTAZIONE NETWIN: {code} | QUOTA: @{tot_odd:.2f} | STAKE: {stake:.2f} €")
        for d in details:
            tag = " [rincalzo]" if d.get("fallback") else ""
            print(f"     • [{d['kickoff_time']}] {d['match']} -> {d['market']} @ {d['odd']:.2f}{tag}")
        return {
            "id": ticket_id,
            "title": title,
            "booking_code": code,
            "total_odd": tot_odd,
            "stake_eur": stake,
            "legs": details,
        }
    except Exception as exc:
        print(f"  ❌ Errore reserveTicket: {exc}")
        return {"id": ticket_id, "title": title, "booking_code": None, "error": str(exc), "legs": details}


def main() -> int:
    print("=" * 78)
    print("🎟️  NETWIN BOOKING ENGINE v2 — 3 SCHEDINE ORTOGONALI INGHILTERRA (28/12/2026)")
    print("=" * 78)

    events_by_key, tourn_triples, cookie_hdr, sys_code = discover_england_events()

    torneo_cache: Dict[Tuple[str, str, int], Dict[str, Any]] = {}
    if tourn_triples:
        print(f"🔍 Tornei inglesi scoperti ({len(tourn_triples)}): " + ", ".join(sorted({t[2] for t in tourn_triples})[:12]))
        for cid, tid, t_lbl in sorted(tourn_triples):
            for agg in (319, 1):
                try:
                    payload = fetch_torneo_centrale(cid, tid, agg, cookie_hdr, sys_code, torneo_cache)
                    t_name = (payload.get("d") or {}).get("IT") or (payload.get("dsl") or {}).get("IT") or t_lbl
                    for ev in payload.get("avs") or []:
                        pal, avv = ev.get("p"), ev.get("a")
                        if pal is None or avv is None:
                            continue
                        key = (int(pal), int(avv))
                        existing = events_by_key.get(key)
                        if not existing or len(ev.get("scs") or []) > len(existing["ev"].get("scs") or []):
                            events_by_key[key] = {
                                "pal": int(pal),
                                "avv": int(avv),
                                "cid": cid,
                                "tid": tid,
                                "tourn_name": t_name,
                                "ev": ev,
                            }
                except Exception:
                    pass

    print(f"📦 Totale eventi caricati da Netwin: {len(events_by_key)}")
    if not events_by_key:
        print("❌ Nessun evento scaricato da Netwin. Verifica la connessione o che il sito non richieda azione manuale.")
        return 1

    used_events: Set[Tuple[int, int]] = set()
    results = [
        build_and_book(
            ticket_id="ENG_DEC28_T1_DOPPIA_5X",
            title="SCHEDINA 1 — Doppia Gol Inghilterra (2 partite, Quota >= 5.00)",
            primary_legs=TICKET_1_LEGS,
            fallback_legs=TICKET_1_FALLBACKS,
            stake=5.00,
            min_target_odd=5.00,
            max_legs=2,
            used_events=used_events,
            events_by_key=events_by_key,
            cookie_hdr=cookie_hdr,
            sys_code=sys_code,
            torneo_cache=torneo_cache,
        ),
        build_and_book(
            ticket_id="ENG_DEC28_T2_TRIPLA_10X",
            title="SCHEDINA 2 — Tripla Gol Inghilterra (3 partite, Target ~10.00)",
            primary_legs=TICKET_2_LEGS,
            fallback_legs=TICKET_1_FALLBACKS,
            stake=5.00,
            min_target_odd=9.00,
            max_legs=3,
            used_events=used_events,
            events_by_key=events_by_key,
            cookie_hdr=cookie_hdr,
            sys_code=sys_code,
            torneo_cache=torneo_cache,
        ),
        build_and_book(
            ticket_id="ENG_DEC28_T3_MULTIPLA_50X",
            title="SCHEDINA 3 — Multipla Alta Quota Gol Inghilterra (Quota >= 50.00)",
            primary_legs=TICKET_3_PRIMARY_LEGS,
            fallback_legs=TICKET_3_FALLBACK_POOL,
            stake=2.00,
            min_target_odd=50.00,
            max_legs=None,
            used_events=used_events,
            events_by_key=events_by_key,
            cookie_hdr=cookie_hdr,
            sys_code=sys_code,
            torneo_cache=torneo_cache,
        ),
    ]

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n📁 Ricevute salvate in: {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
