#!/usr/bin/env python3
"""
scripts/book_england_dec28.py — Prenotazione Netwin (XSportDatastore) per le 3 schedine
ortogonali sui campionati inglesi di lunedì 28 dicembre 2026 (tutte kickoff 16:00 CET):
  1. DOPPIA QUOTA 5+ (2 selezioni, target >= 5.00)
  2. TRIPLA QUOTA 10 (3 selezioni, target ~10.00)
  3. MULTIPLA QUOTA 50+ (7 selezioni + fallback 8ª se sotto 50.00)

NOTA OPERATIVA:
Netwin.it applica geo-blocco/Cloudflare fuori dall'Italia.
Eseguire da IP italiano (PC locale o Raspberry Pi):
    git pull && python3 scripts/book_england_dec28.py
"""
from __future__ import annotations

import json
import re
import ssl
import sys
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
TICKETS_JSON_PATH = DATA_DIR / "tickets_england_20261228.json"

SYSTEM_CODE = "WINBET"
XSPORT_BASE = "https://www.netwin.it/XSportDatastore"
REFERER_URL = "https://www.netwin.it/xsportapp/xsport_desktop/"

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return s


# Definizione delle 3 schedine 100% ortogonali (Regola #86, Regola #76)
TICKET_SPECS: List[Dict[str, Any]] = [
    {
        "id": "ENG_DEC28_T1_DOPPIA_5X",
        "title": "SCHEDINA 1 — Doppia Gol Inghilterra (Target 5+)",
        "stake": 5.00,
        "min_target_odd": 5.00,
        "legs": [
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "National League",
                "match": "Hornchurch vs Boreham Wood",
                "search": "Boreham Wood",
                "home_tokens": ["hornchurch"],
                "away_tokens": ["boreham"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "National League South",
                "match": "Braintree Town vs Folkestone Invicta",
                "search": "Braintree",
                "home_tokens": ["braintree"],
                "away_tokens": ["folkestone"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
        ],
    },
    {
        "id": "ENG_DEC28_T2_TRIPLA_10X",
        "title": "SCHEDINA 2 — Tripla Gol Inghilterra (Target ~10x)",
        "stake": 5.00,
        "min_target_odd": 9.00,
        "legs": [
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "National League",
                "match": "Woking vs Yeovil Town",
                "search": "Woking",
                "home_tokens": ["woking"],
                "away_tokens": ["yeovil"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "National League North",
                "match": "Buxton vs Radcliffe",
                "search": "Buxton",
                "home_tokens": ["buxton"],
                "away_tokens": ["radcliffe"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "National League",
                "match": "FC Halifax Town vs Scunthorpe United",
                "search": "Halifax",
                "home_tokens": ["halifax"],
                "away_tokens": ["scunthorpe"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
        ],
    },
    {
        "id": "ENG_DEC28_T3_MULTIPLA_50X",
        "title": "SCHEDINA 3 — Multipla Alta Quota Gol Inghilterra (Target 50+)",
        "stake": 2.00,
        "min_target_odd": 50.00,
        "legs": [
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "Isthmian Premier",
                "match": "Ramsgate vs Chatham Town",
                "search": "Ramsgate",
                "home_tokens": ["ramsgate"],
                "away_tokens": ["chatham"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "Isthmian Premier",
                "match": "Cray Wanderers vs AFC Whyteleafe",
                "search": "Cray Wanderers",
                "home_tokens": ["cray"],
                "away_tokens": ["whyteleafe"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "Isthmian Premier",
                "match": "Leatherhead vs Carshalton Athletic",
                "search": "Leatherhead",
                "home_tokens": ["leatherhead"],
                "away_tokens": ["carshalton"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "Isthmian Premier",
                "match": "Three Bridges vs Burgess Hill Town",
                "search": "Three Bridges",
                "home_tokens": ["three bridges"],
                "away_tokens": ["burgess"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "National League South",
                "match": "Chesham United vs Slough Town",
                "search": "Chesham",
                "home_tokens": ["chesham"],
                "away_tokens": ["slough"],
                "market_kind": "OVER_3.5",
                "label": "Over 3.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "Isthmian Premier",
                "match": "Cheshunt vs Enfield Town",
                "search": "Enfield Town",
                "home_tokens": ["cheshunt"],
                "away_tokens": ["enfield"],
                "market_kind": "OVER_2.5",
                "label": "Over 2.5",
            },
            {
                "kickoff_time": "2026-12-28 16:00 CET",
                "league": "Isthmian Premier",
                "match": "Brentwood Town vs Aveley",
                "search": "Brentwood",
                "home_tokens": ["brentwood"],
                "away_tokens": ["aveley"],
                "market_kind": "GOL",
                "label": "Gol (GG)",
            },
        ],
        "booster_leg": {
            "kickoff_time": "2026-12-28 16:00 CET",
            "league": "National League",
            "match": "AFC Fylde vs Gateshead",
            "search": "Fylde",
            "home_tokens": ["fylde"],
            "away_tokens": ["gateshead"],
            "market_kind": "OVER_2.5",
            "label": "Over 2.5",
        },
    },
]


def _make_headers(cookie_hdr: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Referer": REFERER_URL,
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
    }
    if cookie_hdr:
        h["Cookie"] = cookie_hdr
    return h


def discover_events_via_playwright(queries: List[str]) -> Tuple[Dict[Tuple[int, int], Dict[str, Any]], Set[Tuple[str, str]], str]:
    """
    Apre Netwin via Playwright headless da IP italiano, cerca ciascun evento
    e intercetta i payload XSportDatastore (pal, avv, cid, tid) + cookie di sessione.
    """
    from playwright.sync_api import sync_playwright

    events_by_key: Dict[Tuple[int, int], Dict[str, Any]] = {}
    tourn_pairs: Set[Tuple[str, str]] = set()
    cookie_hdr = ""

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
                txt = resp.text()
                if len(txt) < 80 or '"avs"' not in txt:
                    return
                data = json.loads(txt)
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(resp.url).query)
                q_cid = qs.get("categoryId", [None])[0]
                q_tid = qs.get("tournamentId", [None])[0]
                t_name = (
                    (data.get("d") or {}).get("IT")
                    or (data.get("dsl") or {}).get("IT")
                    or "Inghilterra"
                )
                if q_cid and q_tid:
                    tourn_pairs.add((str(q_cid), str(q_tid)))
                for ev in data.get("avs") or []:
                    pal, avv = ev.get("p"), ev.get("a")
                    if pal is None or avv is None:
                        continue
                    cid = str(ev.get("c") or ev.get("cid") or q_cid or "")
                    tid = str(ev.get("t") or ev.get("tid") or q_tid or "")
                    if cid and tid:
                        tourn_pairs.add((cid, tid))
                    key = (int(pal), int(avv))
                    existing = events_by_key.get(key)
                    if not existing:
                        events_by_key[key] = {
                            "pal": int(pal),
                            "avv": int(avv),
                            "cid": cid,
                            "tid": tid,
                            "tourn_name": t_name,
                            "ev": ev,
                        }
                    elif len(ev.get("scs") or []) > len(existing["ev"].get("scs") or []):
                        existing["ev"] = ev
                        if cid:
                            existing["cid"] = cid
                        if tid:
                            existing["tid"] = tid
            except Exception:
                pass

        page.on("response", on_resp)
        try:
            print("🌐 Connessione a Netwin.it...")
            page.goto("https://www.netwin.it/scommesse", timeout=35000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)

            try:
                page.evaluate(
                    """() => {
                    document.querySelectorAll('#CybotCookiebotDialog, #CybotCookiebotDialogBodyUnderlay, #cg-comunicazioni-landing-modal, .modal.show, .modal-backdrop').forEach(m => m.remove());
                    document.body.classList.remove('modal-open');
                }"""
                )
            except Exception:
                pass

            search_input = page.locator("#match-search-input").first
            search_input.wait_for(state="visible", timeout=15000)

            for q in queries:
                try:
                    search_input.click(timeout=3000)
                    search_input.fill("")
                    search_input.fill(q)
                    page.keyboard.press("Enter")
                    page.wait_for_timeout(2000)
                except Exception as e:
                    print(f"  ⚠️ Ricerca '{q}' saltata: {e}")

            cookies = page.context.cookies()
            cookie_hdr = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        finally:
            browser.close()

    return events_by_key, tourn_pairs, cookie_hdr


def fetch_torneo_centrale(cid: str, tid: str, agg: int, cookie_hdr: str, cache: Dict[Tuple[str, str, int], Dict[str, Any]]) -> Dict[str, Any]:
    key = (str(cid), str(tid), int(agg))
    if key not in cache:
        url = (
            f"{XSPORT_BASE}/getTorneoCentrale"
            f"?systemCode={SYSTEM_CODE}&lingua=IT&hash=&sportId=1"
            f"&categoryId={cid}&tournamentId={tid}&idAggregata={agg}"
        )
        req = urllib.request.Request(url, headers=_make_headers(cookie_hdr))
        with urllib.request.urlopen(req, context=CTX, timeout=15) as r:
            cache[key] = json.loads(r.read().decode("utf-8"))
    return cache[key]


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
    torneo_cache: Dict[Tuple[str, str, int], Dict[str, Any]],
) -> Tuple[Dict[str, Any], float, str, str]:
    pal, avv = entry["pal"], entry["avv"]
    cid, tid = entry["cid"], entry["tid"]
    tourn_name = entry.get("tourn_name") or "Inghilterra"

    candidate_evs: List[Dict[str, Any]] = []
    # Scarica agg=319 (tutti gli U/O + GG/NG) e agg=1 (principali)
    for agg in (319, 1):
        if cid and tid:
            try:
                payload = fetch_torneo_centrale(cid, tid, agg, cookie_hdr, torneo_cache)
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
        raise RuntimeError(f"Mercato {market_kind} non trovato su Netwin per pal={pal} avv={avv} ({cid}/{tid})")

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


def reserve_ticket(selections: List[Dict[str, Any]], stake_eur: float, cookie_hdr: str) -> Tuple[str, float]:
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
    url = f"{XSPORT_BASE}/reserveTicket?systemCode={SYSTEM_CODE}&lingua=IT&phoneNumber=&hash=&token="
    req = urllib.request.Request(url, data=raw_json.encode("utf-8"), headers=_make_headers(cookie_hdr), method="POST")
    with urllib.request.urlopen(req, context=CTX, timeout=15) as r:
        resp_data = json.loads(r.read().decode("utf-8"))
        if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
            code = resp_data["object"]["reservationCode"]
            verify_url = (
                f"{XSPORT_BASE}/reloadReservation"
                f"?systemCode={SYSTEM_CODE}&lingua=IT&hash=&reservationCode={code}"
            )
            vreq = urllib.request.Request(verify_url, headers=_make_headers(cookie_hdr))
            with urllib.request.urlopen(vreq, context=CTX, timeout=12) as vr:
                vdata = json.loads(vr.read().decode("utf-8"))
                if vdata.get("code") != 0 or not vdata.get("object"):
                    raise RuntimeError(f"Verifica reloadReservation fallita per {code}: {vdata}")
            return code, total_odd_rounded
        raise RuntimeError(f"reserveTicket fallita: {resp_data}")


def main() -> int:
    all_queries: List[str] = []
    for t in TICKET_SPECS:
        for leg in t["legs"]:
            all_queries.append(leg["search"])
        if t.get("booster_leg"):
            all_queries.append(t["booster_leg"]["search"])

    print("=" * 78)
    print("🎟️  NETWIN BOOKING ENGINE — 3 SCHEDINE ORTOGONALI INGHILTERRA (28/12/2026)")
    print("=" * 78)

    events_by_key, tourn_pairs, cookie_hdr = discover_events_via_playwright(all_queries)
    print(f"📦 Eventi catturati da Netwin: {len(events_by_key)} | Tornei: {len(tourn_pairs)}")

    torneo_cache: Dict[Tuple[str, str, int], Dict[str, Any]] = {}
    # Pre-popola eventuali eventi mancanti dagli stessi tornei catturati
    for cid, tid in tourn_pairs:
        try:
            payload = fetch_torneo_centrale(cid, tid, 319, cookie_hdr, torneo_cache)
            t_name = (payload.get("d") or {}).get("IT") or (payload.get("dsl") or {}).get("IT") or "Inghilterra"
            for ev in payload.get("avs") or []:
                pal, avv = ev.get("p"), ev.get("a")
                if pal is not None and avv is not None:
                    events_by_key[(int(pal), int(avv))] = {
                        "pal": int(pal),
                        "avv": int(avv),
                        "cid": cid,
                        "tid": tid,
                        "tourn_name": t_name,
                        "ev": ev,
                    }
        except Exception:
            pass

    results: List[Dict[str, Any]] = []
    for t in TICKET_SPECS:
        print(f"\n--- {t['title']} ---")
        sels: List[Dict[str, Any]] = []
        details: List[Dict[str, Any]] = []
        missing: List[str] = []
        running_odd = 1.0

        for leg in t["legs"]:
            entry = match_event_for_leg(leg, events_by_key)
            if not entry:
                missing.append(f"{leg['match']} ({leg['league']})")
                continue
            try:
                sel, odd, name, ts = extract_market_selection(entry, leg["market_kind"], cookie_hdr, torneo_cache)
                sels.append(sel)
                running_odd *= odd
                details.append(
                    {
                        "kickoff_time": leg["kickoff_time"],
                        "netwin_ts": ts,
                        "league": leg["league"],
                        "match": name or leg["match"],
                        "market": leg["label"],
                        "odd": odd,
                    }
                )
            except Exception as exc:
                missing.append(f"{leg['match']} [{leg['label']}]: {exc}")

        # Booster automatico sulla Schedina 3 se quota < 50.00
        if not missing and t.get("booster_leg") and running_odd < float(t.get("min_target_odd", 0)):
            b = t["booster_leg"]
            entry = match_event_for_leg(b, events_by_key)
            if entry:
                try:
                    sel, odd, name, ts = extract_market_selection(entry, b["market_kind"], cookie_hdr, torneo_cache)
                    sels.append(sel)
                    running_odd *= odd
                    details.append(
                        {
                            "kickoff_time": b["kickoff_time"],
                            "netwin_ts": ts,
                            "league": b["league"],
                            "match": name or b["match"],
                            "market": b["label"],
                            "odd": odd,
                            "booster": True,
                        }
                    )
                    print(f"  ⚡ Aggiunto booster per superare quota {t['min_target_odd']}: {b['match']} ({b['label']} @{odd:.2f})")
                except Exception as exc:
                    print(f"  ⚠️ Booster non disponibile: {exc}")

        if missing:
            print("  ❌ Impossibile prenotare — selezioni non trovate nel palinsesto Netwin:")
            for m in missing:
                print(f"     • {m}")
            results.append({"id": t["id"], "title": t["title"], "booking_code": None, "missing": missing, "legs": details})
            continue

        try:
            code, tot_odd = reserve_ticket(sels, float(t["stake"]), cookie_hdr)
            print(f"  ✅ CODICE PRENOTAZIONE NETWIN: {code} | QUOTA: @{tot_odd:.2f} | STAKE: {t['stake']:.2f} €")
            for d in details:
                print(f"     • [{d['kickoff_time']}] {d['match']} -> {d['market']} @ {d['odd']:.2f}")
            results.append(
                {
                    "id": t["id"],
                    "title": t["title"],
                    "booking_code": code,
                    "total_odd": tot_odd,
                    "stake_eur": t["stake"],
                    "legs": details,
                }
            )
        except Exception as exc:
            print(f"  ❌ Errore reserveTicket: {exc}")
            results.append({"id": t["id"], "title": t["title"], "booking_code": None, "error": str(exc), "legs": details})

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n📁 Ricevute salvate in: {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
