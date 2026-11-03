#!/usr/bin/env python3
"""
scripts/book_3_tickets_today.py — Prenotazione ufficiale su Netwin XSportDatastore
per le 3 schedine del 30 Ottobre 2026:
  1. Schedina #1: Principale Argon Misto Protetto (data/ticket_oggi.json)
  2. Schedina #2: Specialista Over 2.5 Gol (data/ticket_over25_oggi.json)
  3. Schedina #3: Specialista Cartellini (data/ticket_cartellini_oggi.json)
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

def fetch_torneo_centrale(cid: str, tid: str, agg: int) -> dict:
    url = (
        f"https://www.netwin.it/XSportDatastore/getTorneoCentrale"
        f"?systemCode=EPLAY24&lingua=IT&hash=&sportId=1"
        f"&categoryId={cid}&tournamentId={tid}&idAggregata={agg}"
    )
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))

def build_selection(cid: str, tid: str, tourn_name: str, pal: int, avv: int, agg: int, cs: int, h: int, ce: int, desc_bet_override: str, desc_draw_override: str) -> tuple[dict, float]:
    data = fetch_torneo_centrale(cid, tid, agg)
    ev = None
    for item in data.get("avs", []):
        if item.get("p") == pal and item.get("a") == avv:
            ev = item
            break
    if not ev:
        raise RuntimeError(f"Event pal={pal} avv={avv} not found in cat={cid} tourn={tid} agg={agg}")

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
    ts = ev.get("ts") or "20261030 20:00:00"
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
                "descBet": desc_bet_override or target_scs.get("d") or "",
                "descDraw": desc_draw_override,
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
    return sel, odd_float

def reserve_ticket(selections: list[dict], stake_eur: float) -> tuple[str, float]:
    total_odd = 1.0
    last_ts = "20261030 18:00:00"
    for s in selections:
        q_int = int(s["bets"][0]["odd"])
        total_odd *= (q_int / 100.0)
        if s["timestamp"] > last_ts:
            last_ts = s["timestamp"]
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

def main():
    # 1. SCHEDINA #1: Principale Argon Misto Protetto (ordine esatto di ticket_oggi.json)
    t1_specs = [
        ("48", "170677", "Liga Profesional", 36441, 29511, 461, 13581, 250, 1, "NO GOAL O UNDER 2.5", "SI"),
        ("30", "42", "Bundesliga", 36441, 28674, 460, 7329, 0, 1, "X OR GOL SI/NO", "SI"),
        ("7", "4", "Ligue 1", 36441, 28783, 389, 13652, 327681, 1, "MULTIGOL SQ. CASA", "1-5"),
        ("46", "62", "Super Lig", 36441, 42242, 452, 22298, 450, 1, "DC OUT + U/O 4.5", "X2 + UNDER"),
    ]
    t1_sels = []
    t1_odds = []
    for spec in t1_specs:
        s, q = build_selection(*spec)
        t1_sels.append(s)
        t1_odds.append(q)
    code1, tot1 = reserve_ticket(t1_sels, 2.00)
    print(f"✅ SCHEDINA #1 (Principale Argon): Codice = {code1} | Quota = {tot1:.2f} | Quote = {t1_odds}")

    # 2. SCHEDINA #2: Specialista Over 2.5 Gol
    t2_specs = [
        ("7", "4", "Ligue 1", 36441, 28551, 319, 7989, 250, 2, "U/O 2.5", "OVER"),
        ("7", "4", "Ligue 1", 36441, 28574, 319, 7989, 250, 2, "U/O 2.5", "OVER"),
        ("30", "42", "Bundesliga", 36441, 28674, 319, 7989, 250, 2, "U/O 2.5", "OVER"),
        ("32", "36", "LaLiga", 36441, 29065, 319, 7989, 250, 2, "U/O 2.5", "OVER"),
    ]
    t2_sels = []
    t2_odds = []
    for spec in t2_specs:
        s, q = build_selection(*spec)
        t2_sels.append(s)
        t2_odds.append(q)
    code2, tot2 = reserve_ticket(t2_sels, 1.50)
    print(f"✅ SCHEDINA #2 (Over 2.5 Gol):     Codice = {code2} | Quota = {tot2:.2f} | Quote = {t2_odds}")

    # 3. SCHEDINA #3: Specialista Cartellini
    t3_specs = [
        ("46", "62", "Super Lig", 36441, 42242, 3356, 890, 350, 2, "U/O 3.5 CARTELLINI", "OVER"),
        ("44", "52", "Primeira Liga", 36442, 46862, 3356, 890, 350, 2, "U/O 3.5 CARTELLINI", "OVER"),
        ("48", "170677", "Liga Profesional", 36441, 29511, 3356, 890, 450, 2, "U/O 4.5 CARTELLINI", "OVER"),
        ("48", "170677", "Liga Profesional", 36441, 28515, 3356, 890, 450, 2, "U/O 4.5 CARTELLINI", "OVER"),
    ]
    t3_sels = []
    t3_odds = []
    for spec in t3_specs:
        s, q = build_selection(*spec)
        t3_sels.append(s)
        t3_odds.append(q)
    code3, tot3 = reserve_ticket(t3_sels, 1.50)
    print(f"✅ SCHEDINA #3A (Cartellini con Argentina): Codice = {code3} | Quota = {tot3:.2f} | Quote = {t3_odds}")

    # 3B. SCHEDINA #3B: Specialista Cartellini (Linea Pura Over 3.5 Europea)
    t3b_specs = [
        ("46", "62", "Super Lig", 36441, 42242, 3356, 890, 350, 2, "U/O 3.5 CARTELLINI", "OVER"),
        ("44", "52", "Primeira Liga", 36442, 46862, 3356, 890, 350, 2, "U/O 3.5 CARTELLINI", "OVER"),
        ("32", "36", "LaLiga", 36441, 29065, 3356, 890, 350, 2, "U/O 3.5 CARTELLINI", "OVER"),
        ("7", "4", "Ligue 1", 36441, 28783, 3356, 890, 350, 2, "U/O 3.5 CARTELLINI", "OVER"),
    ]
    t3b_sels = []
    t3b_odds = []
    for spec in t3b_specs:
        s, q = build_selection(*spec)
        t3b_sels.append(s)
        t3b_odds.append(q)
    code3b, tot3b = reserve_ticket(t3b_sels, 1.50)
    print(f"✅ SCHEDINA #3B (Cartellini Linea Pura 3.5): Codice = {code3b} | Quota = {tot3b:.2f} | Quote = {t3b_odds}")

    # Update the 3 JSON files with booking_code and live Netwin odds
    for fname, code, tot_q, odds_list, mkt_overrides in [
        ("ticket_oggi.json", code1, tot1, t1_odds, None),
        ("ticket_over25_oggi.json", code2, tot2, t2_odds, None),
        ("ticket_cartellini_oggi.json", code3, tot3, t3_odds, ["Over 3.5 Cartellini", "Over 3.5 Cartellini", "Over 4.5 Cartellini", "Over 4.5 Cartellini"]),
    ]:
        fpath = DATA_DIR / fname
        if fpath.exists():
            with open(fpath, "r", encoding="utf-8") as f:
                doc = json.load(f)
            doc["booking_code"] = code
            doc["total_odd"] = tot_q
            if "stake" in doc:
                doc["potential_win"] = round(float(doc["stake"]) * tot_q, 2)
            for idx, leg in enumerate(doc.get("legs", [])):
                if idx < len(odds_list):
                    leg["odd"] = odds_list[idx]
                if mkt_overrides and idx < len(mkt_overrides):
                    leg["market"] = mkt_overrides[idx]
            with open(fpath, "w", encoding="utf-8") as f:
                json.dump(doc, f, indent=2, ensure_ascii=False)

if __name__ == "__main__":
    main()
