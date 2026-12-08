#!/usr/bin/env python3
"""
scripts/book_ucl_dec8_dec9.py — Prenotazione ufficiale Netwin per i 2 ticket UCL
ortogonali certificati da strict_validator.py (8 e 9 Dicembre 2026).

Eseguire da IP italiano (Raspberry Pi o PC locale):
    git pull && python3 scripts/book_ucl_dec8_dec9.py
"""
from __future__ import annotations

import json
import ssl
import sys
import urllib.request
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.netwin.it/xsportapp/xsport_desktop/",
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json, text/plain, */*",
}

SYSTEM_CODE = "WINBET"
CID = "-100"
TID = "-158"
TOURN_NAME = "Champions League"
_TORNEO_CACHE: dict[int, dict] = {}


def fetch_torneo_centrale(agg: int) -> dict:
    if agg not in _TORNEO_CACHE:
        url = (
            f"https://www.netwin.it/XSportDatastore/getTorneoCentrale"
            f"?systemCode={SYSTEM_CODE}&lingua=IT&hash=&sportId=1"
            f"&categoryId={CID}&tournamentId={TID}&idAggregata={agg}"
        )
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, context=ctx, timeout=15) as r:
            _TORNEO_CACHE[agg] = json.loads(r.read().decode("utf-8"))
    return _TORNEO_CACHE[agg]


def find_selection(pal: int, avv: int, agg: int, market_kind: str):
    data = fetch_torneo_centrale(agg)
    ev = next((x for x in data.get("avs", []) if x.get("p") == pal and x.get("a") == avv), None)
    if not ev:
        raise RuntimeError(f"Evento pal={pal} avv={avv} non trovato in agg={agg}")

    target_scs, target_eq, desc_bet, desc_draw = None, None, "", ""
    for scs in ev.get("scs", []):
        cs = scs.get("cs")
        h = scs.get("h")
        if market_kind == "OVER_2.5" and cs == 7989 and h == 250:
            target_scs = scs
            target_eq = next((eq for eq in scs.get("eqs", []) if eq.get("ce") == 2), None)
            desc_bet, desc_draw = "U/O 2.5", "OVER"
            break
        elif market_kind == "MULTIGOL_2-5" and h == 327682:
            target_scs = scs
            target_eq = next((eq for eq in scs.get("eqs", []) if eq.get("ce") == 1), None)
            desc_bet, desc_draw = "MULTIGOL", "2-5"
            break
        elif market_kind == "GOL":
            # Gol/NoGol in agg=1 o agg=319 (ce=1 -> GOL, 2 esiti, h=0)
            eqs = scs.get("eqs", [])
            if h == 0 and len(eqs) == 2 and cs not in (3, 18, 7989):
                # Verifica tramite etichetta o codici standard GG/NG (cs=18 o 16 o 20)
                if cs in (18, 16, 20, 7990):
                    target_scs = scs
                    target_eq = next((eq for eq in eqs if eq.get("ce") == 1), None)
                    desc_bet, desc_draw = "GOL/NOGOL", "GOL"
                    break

    if not target_scs or not target_eq:
        raise RuntimeError(f"Mercato {market_kind} non trovato per pal={pal} avv={avv} (agg={agg})")

    cs = target_scs["cs"]
    h = target_scs["h"]
    ce = target_eq["ce"]
    odd_int = int(target_eq.get("q", 0))
    odd_float = round(odd_int / 100.0, 2)
    desc_event = ev.get("dsl", {}).get("IT") or ev.get("dsl", {}).get("ORIGINAL_FROM_DB") or ""
    alias = str(ev.get("al") or "")
    ts = ev.get("ts") or ""
    bid = ev.get("bid") or 0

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
        "descTournament": TOURN_NAME,
        "sportId": 1,
        "tournamentId": int(TID),
        "timestamp": ts,
        "matchData": {
            "urlPath": f"calcio/champions-league/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}_1_{CID}_{TID}_{pal}_{avv}",
            "urlPathSeo": f"calcio/champions-league/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}",
            "urlPathSeoSettings": {"nf": True},
            "isLive": False,
            "sportRef": 1,
            "categoryRef": int(CID),
            "tournamentRef": int(TID),
            "id": bid,
        },
    }
    return sel, odd_float, desc_event, ts


def reserve_ticket(selections: list[dict], stake_eur: float = 5.00) -> tuple[str, float]:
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
    url = f"https://www.netwin.it/XSportDatastore/reserveTicket?systemCode={SYSTEM_CODE}&lingua=IT&phoneNumber=&hash=&token="
    req = urllib.request.Request(url, data=raw_json.encode("utf-8"), headers=HEADERS, method="POST")
    with urllib.request.urlopen(req, context=ctx, timeout=15) as r:
        resp_data = json.loads(r.read().decode("utf-8"))
        if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
            return resp_data["object"]["reservationCode"], total_odd_rounded
        raise RuntimeError(f"reserveTicket fallita: {resp_data}")


def book_group(title: str, specs: list[tuple[int, int, int, str, str]], stake: float):
    sels, details = [], []
    for pal, avv, agg, kind, lbl in specs:
        s, q, name, ts = find_selection(pal, avv, agg, kind)
        sels.append(s)
        details.append({"match": name, "kickoff": ts, "market": lbl, "odd": q})
    code, tot = reserve_ticket(sels, stake)
    print(f"\n✅ {title} — CODICE NETWIN: {code} | QUOTA: @{tot:.2f}")
    for d in details:
        print(f"   • [{d['kickoff']}] {d['match']} -> {d['market']} @ {d['odd']:.2f}")
    return {"title": title, "booking_code": code, "total_odd": tot, "legs": details}


def main():
    ticket1_specs = [
        (36501, 23519, 1, "GOL", "Gol (GG)"),                       # Man Utd vs Lipsia (08/12 21:00)
        (36501, 23572, 335, "MULTIGOL_2-5", "MultiGol 2-5"),        # Barcellona vs Man City (08/12 21:00)
        (36501, 23425, 335, "MULTIGOL_2-5", "MultiGol 2-5"),        # Aston Villa vs PSG (08/12 21:00)
    ]
    ticket2_specs = [
        (36501, 23600, 319, "OVER_2.5", "Over 2.5"),                # Real Betis vs Como (09/12 18:45)
        (36501, 23454, 319, "OVER_2.5", "Over 2.5"),                # Borussia Dortmund vs Inter (09/12 21:00)
        (36501, 23577, 319, "OVER_2.5", "Over 2.5"),                # Stoccarda vs Lille (09/12 21:00)
        (36501, 23533, 335, "MULTIGOL_2-5", "MultiGol 2-5"),        # Arsenal vs Real Madrid (09/12 21:00)
    ]

    results = []
    for title, specs in [
        ("TICKET 1 CORE UCL STASERA (08/12 21:00)", ticket1_specs),
        ("TICKET 3 VALUE UCL MERCOLEDI (09/12)", ticket2_specs),
    ]:
        try:
            results.append(book_group(title, specs, 5.00))
        except Exception as e:
            print(f"❌ {title}: {e}")

    out_path = DATA_DIR / "booking_ucl_20261208.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n📁 Salvato in {out_path}")


if __name__ == "__main__":
    main()
