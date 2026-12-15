#!/usr/bin/env python3
"""
scripts/book_tripla_dec3.py — Prenotazione ufficiale Netwin per la Tripla d'Élite
di Giovedì 3 Dicembre 2026 (max 3 partite, selezione sui migliori match Tier-1 del giorno).
"""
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
_TORNEO_CACHE = {}

def fetch_torneo_centrale(cid: str, tid: str, agg: int) -> dict:
    key = (str(cid), str(tid), int(agg))
    if key not in _TORNEO_CACHE:
        url = (
            f"https://www.netwin.it/XSportDatastore/getTorneoCentrale"
            f"?systemCode={SYSTEM_CODE}&lingua=IT&hash=&sportId=1"
            f"&categoryId={cid}&tournamentId={tid}&idAggregata={agg}"
        )
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, context=ctx, timeout=12) as r:
            _TORNEO_CACHE[key] = json.loads(r.read().decode("utf-8"))
    return _TORNEO_CACHE[key]

def build_selection(cid, tid, tourn_name, pal, avv, agg, cs, h, ce, desc_bet, desc_draw):
    data = fetch_torneo_centrale(cid, tid, agg)
    ev = next((x for x in data.get("avs", []) if x.get("p") == pal and x.get("a") == avv), None)
    if not ev:
        raise RuntimeError(f"Event pal={pal} avv={avv} not found")

    target_scs, target_eq = None, None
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
    ts = ev.get("ts") or "20261203 21:00:00"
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
        "descTournament": tourn_name,
        "sportId": 1,
        "tournamentId": int(tid),
        "timestamp": ts,
        "matchData": {
            "urlPath": f"calcio/{tourn_name.lower().replace(' ', '-')}/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}_1_{cid}_{tid}_{pal}_{avv}",
            "urlPathSeo": f"calcio/{tourn_name.lower().replace(' ', '-')}/{desc_event.lower().replace(' - ', '-vs-').replace(' ', '-')}",
            "urlPathSeoSettings": {"nf": True},
            "isLive": False,
            "sportRef": 1,
            "categoryRef": int(cid),
            "tournamentRef": int(tid),
            "id": bid,
        },
    }
    return sel, odd_float, desc_event, ts

def reserve_ticket(selections: list[dict], stake_eur: float = 2.00) -> tuple[str, float]:
    total_odd = 1.0
    for s in selections:
        total_odd *= (int(s["bets"][0]["odd"]) / 100.0)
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
    with urllib.request.urlopen(req, context=ctx, timeout=12) as r:
        resp_data = json.loads(r.read().decode("utf-8"))
        if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
            code = resp_data["object"]["reservationCode"]
            vurl = f"https://www.netwin.it/XSportDatastore/reloadReservation?systemCode={SYSTEM_CODE}&lingua=IT&hash=&reservationCode={code}"
            with urllib.request.urlopen(urllib.request.Request(vurl, headers=HEADERS), context=ctx, timeout=12) as vr:
                vdata = json.loads(vr.read().decode("utf-8"))
                vobj = json.loads(vdata["object"]) if isinstance(vdata.get("object"), str) else (vdata.get("object") or {})
                if vdata.get("code") != 0 or len(vobj.get("selections", [])) != len(selections):
                    raise RuntimeError(f"Verification failed for {code}: {vdata}")
            return code, total_odd_rounded
        raise RuntimeError(f"reserveTicket failed: {resp_data}")

def main():
    legs_spec = [
        ("310", "3708", "Saudi Pro League", 36491, 24267, 444, 15965, 150, 2, "1X2 + U/O 1.5", "1 + OVER 1.5", "1 + Over 1.5"),
        ("1", "1", "Premier League", 36491, 25490, 1477, 19315, 262145, 1, "1X + MULTIGOL 1-4", "1X + 1-4", "1X + MultiGol 1-4"),
        ("31", "35", "Coppa Italia", 36491, 24201, 444, 15965, 150, 2, "1X2 + U/O 1.5", "1 + OVER 1.5", "1 + Over 1.5"),
    ]

    sels, details = [], []
    for *spec, lbl in legs_spec:
        s, q, name, ts = build_selection(*spec)
        sels.append(s)
        details.append({"match": name, "tournament": spec[2], "kickoff": ts, "market": lbl, "odd": q})

    code, tot = reserve_ticket(sels, 3.00)
    print(f"✅ TRIPLA D'ÉLITE 3 DICEMBRE — CODICE NETWIN: {code} | QUOTA: @{tot:.2f}")
    for d in details:
        print(f"   • [{d['kickoff'][9:14]}] {d['match']} ({d['tournament']}) -> {d['market']} @ {d['odd']:.2f}")

    out_path = DATA_DIR / "booking_tripla_20261203.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"booking_code": code, "total_odd": tot, "legs": details}, f, indent=2, ensure_ascii=False)
    print(f"Salvato in {out_path}")

if __name__ == "__main__":
    main()
