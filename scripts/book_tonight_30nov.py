#!/usr/bin/env python3
"""
scripts/book_tonight_30nov.py — Prenotazione 1-Click su Netwin XSportDatastore
per la Sestupla Unica Satellite di stasera, Lunedì 30 Novembre 2026:
  1. 2026-11-30 18:30 CET | Serie A       | Lecce vs Atalanta        -> MultiGol 1-5 Casa
  2. 2026-11-30 19:00 CET | Super Lig     | Besiktas vs Galatasaray  -> MultiGol 2-5 (fallback Over 1.5)
  3. 2026-11-30 19:00 CET | Eliteserien   | Lillestrom vs HamKam     -> MultiGol 2-5 (fallback Over 1.5)
  4. 2026-11-30 20:45 CET | Serie A       | Cagliari vs Milan        -> Over 1.5
  5. 2026-11-30 21:00 CET | LaLiga        | Espanyol vs Getafe       -> MultiGol 1-4 Casa
  6. 2026-11-30 21:15 CET | Liga Portugal | Benfica vs Famalicao     -> MultiGol 2-5 (fallback MultiGol 1-3 Casa)

Uso:
    python scripts/book_tonight_30nov.py
    python scripts/book_tonight_30nov.py --stake 2.00
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_JSON = DATA_DIR / "ticket_satellite_oggi.json"

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.netwin.it/xsportapp/xsport_desktop/",
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json, text/plain, */*",
}

XSPORT_APP_URL = "https://www.netwin.it/xsportapp/xsport_desktop/"

# Coppie (categoryId, tournamentId) note + candidati comuni su Netwin EPLAY24
KNOWN_TOURNAMENT_CANDIDATES: Dict[str, List[Tuple[str, str]]] = {
    "Serie A": [("31", "33"), ("1", "33"), ("21", "33")],
    "LaLiga": [("32", "36"), ("3", "36")],
    "Super Lig": [("46", "62"), ("52", "62")],
    "Liga Portugal": [("44", "52"), ("44", "238")],
    "Eliteserien": [("18", "22"), ("29", "38"), ("39", "45"), ("40", "46"), ("19", "23")],
}

# Specifica delle 6 selezioni di stasera (Lunedì 30 Novembre 2026)
# Ogni selezione ha una lista ordinata di mercati preferiti: (agg_id, cs, h, ce, match_desc_substr, desc_bet, desc_draw)
TICKET_LEGS = [
    {
        "kickoff": "2026-11-30 18:30 CET",
        "tournament": "Serie A",
        "home_kw": "lecce",
        "away_kw": "atalanta",
        "label": "Lecce vs Atalanta",
        "market_label": "MultiGol 1-5 Casa",
        "market_candidates": [
            (389, 13652, 327681, 1, "CASA", "MULTIGOL SQ. CASA", "1-5"),
            (319, 7989, 150, 2, "", "U/O 1.5", "OVER"),
        ],
    },
    {
        "kickoff": "2026-11-30 19:00 CET",
        "tournament": "Super Lig",
        "home_kw": "besiktas",
        "away_kw": "galatasaray",
        "label": "Besiktas vs Galatasaray",
        "market_label": "MultiGol 1-3 Casa",
        "market_candidates": [
            (389, 13652, 196609, 1, "CASA", "MULTIGOL SQ. CASA", "1-3"),
            (319, 7989, 250, 2, "", "U/O 2.5", "OVER"),
            (319, 7989, 150, 2, "", "U/O 1.5", "OVER"),
        ],
    },
    {
        "kickoff": "2026-11-30 20:45 CET",
        "tournament": "Serie A",
        "home_kw": "cagliari",
        "away_kw": "milan",
        "label": "Cagliari vs Milan",
        "market_label": "Over 1.5",
        "market_candidates": [
            (319, 7989, 150, 2, "", "U/O 1.5", "OVER"),
        ],
    },
    {
        "kickoff": "2026-11-30 21:00 CET",
        "tournament": "LaLiga",
        "home_kw": "espanyol",
        "away_kw": "getafe",
        "label": "Espanyol vs Getafe",
        "market_label": "MultiGol 1-4 Casa",
        "market_candidates": [
            (389, 13652, 262145, 1, "CASA", "MULTIGOL SQ. CASA", "1-4"),
            (389, 13652, 327681, 1, "CASA", "MULTIGOL SQ. CASA", "1-5"),
        ],
    },
    {
        "kickoff": "2026-11-30 21:15 CET",
        "tournament": "Liga Portugal",
        "home_kw": "benfica",
        "away_kw": "famalic",
        "label": "Benfica vs Famalicao",
        "market_label": "MultiGol 1-3 Casa",
        "market_candidates": [
            (389, 13652, 196609, 1, "CASA", "MULTIGOL SQ. CASA", "1-3"),
            (319, 7989, 150, 2, "", "U/O 1.5", "OVER"),
        ],
    },
    {
        "kickoff": "2026-11-30 21:15 CET",
        "tournament": "Liga Portugal",
        "home_kw": "casa pia",
        "away_kw": "braga",
        "label": "Casa Pia vs Braga",
        "market_label": "Over 1.5",
        "market_candidates": [
            (319, 7989, 150, 2, "", "U/O 1.5", "OVER"),
            (389, 13653, 196609, 1, "OSPITE", "MULTIGOL SQ. OSPITE", "1-3"),
        ],
    },
]


def fetch_torneo_centrale(cid: str, tid: str, agg: int) -> Optional[Dict[str, Any]]:
    url = (
        f"https://www.netwin.it/XSportDatastore/getTorneoCentrale"
        f"?systemCode=EPLAY24&lingua=IT&hash=&sportId=1"
        f"&categoryId={cid}&tournamentId={tid}&idAggregata={agg}"
    )
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
            raw = r.read().decode("utf-8", errors="ignore")
            if len(raw) > 50:
                return json.loads(raw)
    except Exception:
        return None
    return None


def _event_matches(ev: Dict[str, Any], home_kw: str, away_kw: str) -> bool:
    desc = (ev.get("dsl", {}).get("IT") or ev.get("dsl", {}).get("ORIGINAL_FROM_DB") or "").lower()
    return home_kw in desc and away_kw in desc


def discover_tournament_ids_via_playwright(missing_tournaments: List[str]) -> Dict[str, Tuple[str, str]]:
    """Fallback Playwright leggero: apre la sidebar Netwin e cattura (categoryId, tournamentId) reali."""
    discovered: Dict[str, Tuple[str, str]] = {}
    if not missing_tournaments:
        return discovered

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return discovered

    aliases = {
        "Serie A": ["Serie A"],
        "LaLiga": ["LaLiga", "Liga"],
        "Super Lig": ["Super Lig", "Super League"],
        "Liga Portugal": ["Liga Portugal", "Primeira Liga"],
        "Eliteserien": ["Eliteserien", "Tippeligaen"],
    }
    countries = ["Italia", "Spagna", "Turchia", "Portogallo", "Norvegia"]

    print(f"🔎 Ricerca automatica ID Netwin via Playwright per: {missing_tournaments}...")
    captured: Dict[str, Tuple[str, str, Dict[str, Any]]] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 900})

        def on_resp(resp):
            if "getTorneoCentrale" in resp.url and resp.status == 200:
                try:
                    txt = resp.text()
                    if '"avs"' in txt:
                        qs = urllib.parse.parse_qs(urllib.parse.urlparse(resp.url).query)
                        cid = qs.get("categoryId", [None])[0]
                        tid = qs.get("tournamentId", [None])[0]
                        if cid and tid:
                            captured[resp.url] = (cid, tid, json.loads(txt))
                except Exception:
                    pass

        page.on("response", on_resp)
        try:
            page.goto(XSPORT_APP_URL, timeout=25000, wait_until="domcontentloaded")
            for _ in range(25):
                if page.evaluate("() => (document.body?.innerText || '').includes('Serie A')"):
                    break
                page.wait_for_timeout(150)

            page.evaluate(
                """(countries) => {
                    const lc = countries.map(c => c.toLowerCase());
                    const done = new Set();
                    for (const el of document.querySelectorAll("li, div, span, a")) {
                        if (el.children.length > 2) continue;
                        const raw = (el.innerText || "").replace(/\\s+/g, " ").trim();
                        if (!raw || raw.length > 30) continue;
                        const clean = raw.replace(/[0-9]+$/g, "").trim().toLowerCase();
                        if (lc.includes(clean) && !done.has(clean)) {
                            done.add(clean);
                            el.click();
                        }
                    }
                }""",
                countries,
            )
            page.wait_for_timeout(900)

            for tourn in missing_tournaments:
                for cand_name in aliases.get(tourn, [tourn]):
                    btn = page.locator(f":text-matches('^{re.escape(cand_name)}(\\\\s*[0-9]+)?$', 'i')")
                    if btn.count() == 0:
                        btn = page.locator(f":text-matches('{re.escape(cand_name)}', 'i')")
                    clicked = False
                    for i in range(min(btn.count(), 5)):
                        el = btn.nth(i)
                        try:
                            if el.is_visible(timeout=400):
                                prev = set(captured.keys())
                                el.scroll_into_view_if_needed(timeout=1200)
                                el.click(timeout=2000)
                                clicked = True
                                t0 = time.time()
                                while time.time() - t0 < 2.8:
                                    page.wait_for_timeout(150)
                                    new_u = set(captured.keys()) - prev
                                    if new_u:
                                        u = next(iter(new_u))
                                        cid, tid, _ = captured[u]
                                        discovered[tourn] = (cid, tid)
                                        break
                                break
                        except Exception:
                            continue
                    if tourn in discovered or clicked:
                        break
        finally:
            browser.close()

    return discovered


def resolve_selection(
    cid: str,
    tid: str,
    leg: Dict[str, Any],
) -> Optional[Tuple[Dict[str, Any], float, str]]:
    for agg_id, target_cs, target_h, target_ce, desc_substr, desc_bet, desc_draw in leg["market_candidates"]:
        data = fetch_torneo_centrale(cid, tid, agg_id)
        if not data or not data.get("avs"):
            continue
        ev = None
        for item in data["avs"]:
            if _event_matches(item, leg["home_kw"], leg["away_kw"]):
                ev = item
                break
        if not ev:
            continue

        target_scs = None
        target_eq = None
        for scs in ev.get("scs", []):
            if scs.get("cs") != target_cs or scs.get("h") != target_h:
                continue
            scs_desc = str(scs.get("d") or "").upper()
            if desc_substr and desc_substr.upper() not in scs_desc:
                continue
            for eq in scs.get("eqs", []):
                if eq.get("ce") == target_ce and int(eq.get("q", 0)) > 100:
                    target_scs = scs
                    target_eq = eq
                    break
            if target_eq:
                break

        if not target_scs or not target_eq:
            continue

        pal = int(ev["p"])
        avv = int(ev["a"])
        cs = int(target_scs["cs"])
        h = int(target_scs["h"])
        ce = int(target_eq["ce"])
        odd_int = int(target_eq["q"])
        odd_float = round(odd_int / 100.0, 2)
        desc_event = ev.get("dsl", {}).get("IT") or ev.get("dsl", {}).get("ORIGINAL_FROM_DB") or leg["label"]
        alias = str(ev.get("al") or "")
        ts = ev.get("ts") or "20261130 20:00:00"
        bid = ev.get("bid") or 0
        tourn_name = leg["tournament"]
        real_cid = int(cid)
        real_tid = int(tid)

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
                    "descBet": desc_bet or target_scs.get("d") or "",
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
            "tournamentId": real_tid,
            "timestamp": ts,
            "matchData": {
                "urlPath": f"calcio/{tourn_name.lower().replace(' ', '-')}/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}_1_{real_cid}_{real_tid}_{pal}_{avv}",
                "urlPathSeo": f"calcio/{tourn_name.lower().replace(' ', '-')}/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}",
                "urlPathSeoSettings": {"nf": True},
                "isLive": False,
                "sportRef": 1,
                "categoryRef": real_cid,
                "tournamentRef": real_tid,
                "id": bid,
            },
        }
        chosen_mkt = f"{desc_bet} {desc_draw}".strip()
        return sel, odd_float, chosen_mkt
    return None


def build_reserve_payload(selections: List[Dict[str, Any]], stake_eur: float) -> Tuple[Dict[str, Any], float]:
    total_odd = 1.0
    for s in selections:
        q_int = int(s["bets"][0]["odd"])
        total_odd *= q_int / 100.0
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
    return payload, total_odd_rounded


def reserve_ticket(selections: List[Dict[str, Any]], stake_eur: float) -> Tuple[str, float]:
    payload, total_odd_rounded = build_reserve_payload(selections, stake_eur)
    raw_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    url = "https://www.netwin.it/XSportDatastore/reserveTicket?systemCode=EPLAY24&lingua=IT&phoneNumber=&hash=&token="

    # Tentativo 1: urllib con URL-encoding (identico a book_3_tickets_today.py)
    last_err = None
    for body_bytes in (
        urllib.parse.quote(raw_json).encode("utf-8"),
        raw_json.encode("utf-8"),
    ):
        try:
            req = urllib.request.Request(url, data=body_bytes, headers=HEADERS, method="POST")
            with urllib.request.urlopen(req, context=ctx, timeout=12) as r:
                resp_data = json.loads(r.read().decode("utf-8"))
                if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
                    return str(resp_data["object"]["reservationCode"]), total_odd_rounded
                last_err = f"API code={resp_data.get('code')}: {resp_data}"
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")
            last_err = f"HTTP {e.code}: {body[:300]}"
        except Exception as e:
            last_err = str(e)

    # Tentativo 2: fallback Playwright in-session (usa sessione/cookie reali del browser su netwin.it)
    try:
        from playwright.sync_api import sync_playwright

        print(f"⚙️  HTTP diretto rifiutato ({last_err}) -> provo invio in-session via Playwright...")
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            page = browser.new_page()
            page.goto(XSPORT_APP_URL, timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            res = page.evaluate(
                """async ({url, raw}) => {
                    const r = await fetch(url, {
                        method: "POST",
                        headers: {"Content-Type": "application/json;charset=UTF-8", "Accept": "application/json, text/plain, */*"},
                        body: encodeURIComponent(raw),
                    });
                    return {status: r.status, text: await r.text()};
                }""",
                {"url": url, "raw": raw_json},
            )
            browser.close()
            if res.get("status") == 200:
                resp_data = json.loads(res["text"])
                if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
                    return str(resp_data["object"]["reservationCode"]), total_odd_rounded
                last_err = f"Playwright API: {resp_data}"
            else:
                last_err = f"Playwright HTTP {res.get('status')}: {res.get('text', '')[:300]}"
    except Exception as e:
        last_err = f"{last_err} | Playwright fallback error: {e}"

    # Diagnostica automatica: testa singolarmente ogni selezione per scoprire quale leg causa 500
    print("\n🔍 Diagnostica per singola selezione:")
    for s in selections:
        p1, _ = build_reserve_payload([s], 2.00)
        b1 = urllib.parse.quote(json.dumps(p1, separators=(",", ":"), ensure_ascii=False)).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=b1, headers=HEADERS, method="POST")
            with urllib.request.urlopen(req, context=ctx, timeout=8) as r:
                d1 = json.loads(r.read().decode("utf-8"))
                st = f"OK (code={d1.get('code')})"
        except urllib.error.HTTPError as e:
            st = f"FAIL HTTP {e.code}"
        except Exception as e:
            st = f"ERR {e}"
        b0 = s["bets"][0]
        print(f"   • {s['descEvent']:28s} | cid={s['matchData']['categoryRef']} tid={s['tournamentId']} pal={s['pal']} avv={s['avv']} cs={b0['scomSogei']} h={b0['handicap']} ce={b0['draw']} q={b0['odd']} -> {st}")

    raise RuntimeError(f"reserveTicket fallito: {last_err}")


def main():
    parser = argparse.ArgumentParser(description="Prenota la Sestupla Unica di stasera (30 Nov 2026) su Netwin.")
    parser.add_argument("--stake", type=float, default=2.00, help="Stake in EUR (default: 2.00)")
    args = parser.parse_args()

    print("=" * 78)
    print("🎟️  BAGENT — PRENOTAZIONE NETWIN SESTUPLA UNICA (30 NOVEMBRE 2026)")
    print("=" * 78)

    # Verifica prima il categoryId/tournamentId reale di Serie A via Playwright se necessario
    # (LaLiga 32/36, Super Lig 46/62, Liga Portugal 44/52 sono già certificati da prenotazioni precedenti)
    resolved_tournaments: Dict[str, Tuple[str, str]] = {
        "LaLiga": ("32", "36"),
        "Super Lig": ("46", "62"),
        "Liga Portugal": ("44", "52"),
    }
    discovered_sa = discover_tournament_ids_via_playwright(["Serie A"])
    if "Serie A" in discovered_sa:
        resolved_tournaments["Serie A"] = discovered_sa["Serie A"]
        print(f"  ℹ️  Serie A ID reale Netwin: cid={discovered_sa['Serie A'][0]} tid={discovered_sa['Serie A'][1]}")

    selections: List[Dict[str, Any]] = []
    summary_legs: List[Dict[str, Any]] = []

    for leg in TICKET_LEGS:
        tourn = leg["tournament"]
        found = None
        cands = [resolved_tournaments[tourn]] if tourn in resolved_tournaments else KNOWN_TOURNAMENT_CANDIDATES.get(tourn, [])
        for cid, tid in cands:
            res = resolve_selection(cid, tid, leg)
            if res:
                resolved_tournaments[tourn] = (cid, tid)
                found = res
                break
        if found:
            sel, odd, mkt = found
            selections.append(sel)
            summary_legs.append({**leg, "resolved_market": mkt, "odd": odd})
            print(f"  ✅ {leg['kickoff']} | {leg['label']:26s} | {mkt:24s} @ {odd:.2f}")
        else:
            print(f"  ❌ NON TROVATA su Netwin: {leg['label']} ({tourn})")

    if len(selections) < len(TICKET_LEGS):
        print(f"\n⚠️  Trovate {len(selections)}/{len(TICKET_LEGS)} selezioni. Prenotazione interrotta per sicurezza.")
        sys.exit(1)

    code, total_odd = reserve_ticket(selections, args.stake)
    pot_win = round(args.stake * total_odd, 2)

    print("\n" + "=" * 78)
    print(f"🎉 PRENOTAZIONE NETWIN CONFERMATA!")
    print(f"   • CODICE PRENOTAZIONE : {code}")
    print(f"   • NUMERO SELEZIONI    : {len(selections)}")
    print(f"   • QUOTA TOTALE        : @{total_odd:.2f}")
    print(f"   • STAKE               : €{args.stake:.2f} -> Vincita potenziale: €{pot_win:.2f}")
    print("=" * 78)

    ticket_doc = {
        "ticket_id": "TICKET_30NOV_SESTUPLA_UNICA_BIG",
        "title": "Sestupla Unica Big 30 Novembre 2026 (Satellite 6 Selezioni)",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "booking_code": code,
        "num_selections": len(summary_legs),
        "total_odds": total_odd,
        "stake": args.stake,
        "potential_win": pot_win,
        "status": "BOOKED",
        "selections": [
            {
                "kickoff_time": l["kickoff"],
                "tournament": l["tournament"],
                "match_name": l["label"],
                "market": l["resolved_market"],
                "odd": l["odd"],
            }
            for l in summary_legs
        ],
    }
    OUTPUT_JSON.write_text(json.dumps(ticket_doc, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"📁 Salvato in: {OUTPUT_JSON}")


if __name__ == "__main__":
    main()
