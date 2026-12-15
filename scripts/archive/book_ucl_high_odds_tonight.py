#!/usr/bin/env python3
"""
scripts/book_ucl_high_odds_tonight.py — Prenotazione Schedina Quota Alta Champions League Netwin.it
Data: Martedì 3 Novembre 2026.
"""
import json
import ssl
import sys
import urllib.parse
import urllib.request
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.netwin.it/xsportapp/xsport_desktop/",
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json, text/plain, */*",
}

def fetch_torneo_centrale(agg: int) -> dict:
    url = (
        f"https://www.netwin.it/XSportDatastore/getTorneoCentrale"
        f"?systemCode=EPLAY24&lingua=IT&hash=&sportId=1"
        f"&categoryId=-100&tournamentId=-158&idAggregata={agg}"
    )
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))

def build_selection(pal: int, avv: int, agg: int, cs: int, h: int, ce: int, desc_bet: str, desc_draw: str) -> tuple[dict, float]:
    data = fetch_torneo_centrale(agg)
    ev = None
    for item in data.get("avs", []):
        if item.get("p") == pal and item.get("a") == avv:
            ev = item
            break
    if not ev:
        raise RuntimeError(f"Event pal={pal} avv={avv} not found in agg={agg}")

    target_scs = None
    target_eq = None
    for scs in ev.get("scs", []):
        if scs.get("cs") == cs and scs.get("h") == h:
            target_scs = scs
            for eq in scs.get("eqs", []):
                if eq.get("ce") == ce:
                    target_eq = eq
                    break
            break
    if not target_scs or not target_eq:
        raise RuntimeError(f"Market cs={cs} h={h} ce={ce} not found for pal={pal} avv={avv}")

    odd_int = int(target_eq.get("q", 0))
    odd_float = round(odd_int / 100.0, 2)
    desc_event = ev.get("dsl", {}).get("IT") or ev.get("dsl", {}).get("ORIGINAL_FROM_DB") or ""
    alias = str(ev.get("al") or "")
    ts = ev.get("ts") or "20261103 21:00:00"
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
        "descTournament": "Champions League",
        "sportId": 1,
        "tournamentId": -158,
        "timestamp": ts,
        "matchData": {
            "urlPath": f"calcio/champions-league/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}_1_-100_-158_{pal}_{avv}",
            "urlPathSeo": f"calcio/champions-league/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}",
            "urlPathSeoSettings": {"nf": True},
            "isLive": False,
            "sportRef": 1,
            "categoryRef": -100,
            "tournamentRef": -158,
            "id": bid,
        },
    }
    return sel, odd_float

def reserve_ticket(selections: list[dict], stake_eur: float) -> tuple[str, float]:
    total_odd = 1.0
    for s in selections:
        q_int = int(s["bets"][0]["odd"])
        total_odd *= (q_int / 100.0)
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
    encoded_body = urllib.parse.quote(raw_json).encode("utf-8")
    url = "https://www.netwin.it/XSportDatastore/reserveTicket?systemCode=EPLAY24&lingua=IT&phoneNumber=&hash=&token="
    req = urllib.request.Request(url, data=encoded_body, headers=HEADERS, method="POST")
    with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
        resp_data = json.loads(r.read().decode("utf-8"))
        if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
            return resp_data["object"]["reservationCode"], total_odd_rounded
        raise RuntimeError(f"reserveTicket failed: {resp_data}")

if __name__ == "__main__":
    legs = [
        (36451, 25980, 452, 22297, 250, 2, "DOPPIA CHANCE IN + U/O", "1X + Over 2.5"),
        (36451, 25992, 452, 22297, 250, 2, "DOPPIA CHANCE IN + U/O", "1X + Over 2.5"),
        (36451, 26000, 452, 22298, 250, 2, "DOPPIA CHANCE OUT + U/O", "X2 + Over 2.5"),
        (36451, 26125, 452, 22298, 250, 2, "DOPPIA CHANCE OUT + U/O", "X2 + Over 2.5"),
        (36451, 25899, 452, 22297, 250, 2, "DOPPIA CHANCE IN + U/O", "1X + Over 2.5"),
    ]
    sels = []
    odds = []
    for spec in legs:
        s, q = build_selection(*spec)
        sels.append(s)
        odds.append(q)
    code, tot = reserve_ticket(sels, 1.50)
    print(f"✅ Schedina Quota Alta Prenotata: Codice={code} | Quota={tot} | Selezioni={odds}")
