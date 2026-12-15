#!/usr/bin/env python3
"""
scripts/book_4_tickets_dec1.py — Prenotazione ufficiale su Netwin XSportDatastore
per le 4 schedine di Martedì 1 Dicembre 2026:
  1. TRIS OVER 2.5 (Il Vero Gladiatore)
  2. LA MULTIPLA DEL GIORNO (Il Re Mida)
  3. STUDIO DEL GIORNO - MARTEDÌ 1 DICEMBRE (Il Vero Gladiatore)
  4. LA DOPPIA (Il Re Mida)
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

def build_selection(
    cid: str,
    tid: str,
    tourn_name: str,
    pal: int,
    avv: int,
    agg: int,
    cs: int,
    h: int,
    ce: int,
    desc_bet_override: str,
    desc_draw_override: str,
) -> tuple[dict, float, str, str]:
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
    ts = ev.get("ts") or "20261201 20:00:00"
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
    return sel, odd_float, desc_event, ts

def reserve_ticket(selections: list[dict], stake_eur: float = 2.00) -> tuple[str, float]:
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
    body_bytes = raw_json.encode("utf-8")
    url = f"https://www.netwin.it/XSportDatastore/reserveTicket?systemCode={SYSTEM_CODE}&lingua=IT&phoneNumber=&hash=&token="
    req = urllib.request.Request(url, data=body_bytes, headers=HEADERS, method="POST")
    with urllib.request.urlopen(req, context=ctx, timeout=12) as r:
        resp_data = json.loads(r.read().decode("utf-8"))
        if resp_data.get("code") == 0 and resp_data.get("object", {}).get("reservationCode"):
            code = resp_data["object"]["reservationCode"]
            # Verifica immediata tramite reloadReservation
            verify_url = f"https://www.netwin.it/XSportDatastore/reloadReservation?systemCode={SYSTEM_CODE}&lingua=IT&hash=&reservationCode={code}"
            vreq = urllib.request.Request(verify_url, headers=HEADERS)
            with urllib.request.urlopen(vreq, context=ctx, timeout=12) as vr:
                vdata = json.loads(vr.read().decode("utf-8"))
                if vdata.get("code") != 0 or not vdata.get("object"):
                    raise RuntimeError(f"Verification failed for {code}: {vdata}")
                vobj = json.loads(vdata["object"]) if isinstance(vdata["object"], str) else vdata["object"]
                loaded_sels = len(vobj.get("selections", []))
                if loaded_sels != len(selections):
                    raise RuntimeError(f"Mismatch selections for {code}: expected {len(selections)}, got {loaded_sels}")
            return code, total_odd_rounded
        raise RuntimeError(f"reserveTicket failed: {resp_data}")

def main():
    tickets_spec = [
        {
            "name": "1. TRIS OVER 2.5 (Il Vero Gladiatore)",
            "stake": 2.00,
            "legs": [
                ("35", "121", "KNVB Coppa", 36491, 53399, 319, 7989, 250, 2, "U/O 2.5", "OVER"),
                ("131", "-740", "Championship", 36492, 42599, 319, 7989, 250, 2, "U/O 2.5", "OVER"),
                ("1", "-748", "Isthmian League", 36491, 53582, 319, 7989, 250, 2, "U/O 2.5", "OVER"),
            ],
            "labels": ["Over 2.5", "Over 2.5", "Over 2.5"],
        },
        {
            "name": "2. LA MULTIPLA DEL GIORNO (Il Re Mida)",
            "stake": 2.00,
            "legs": [
                ("77", "-988", "Coppa di Romania", 36491, 53224, 319, 3, 0, 1, "1X2", "1"),
                ("102", "-1223", "1 Divisione", 36491, 53420, 319, 18, 0, 1, "GG/NG", "GOL"),
                ("77", "-988", "Coppa di Romania", 36491, 53409, 444, 15965, 150, 2, "1X2 + U/O 1.5", "1 + OVER 1.5"),
                ("35", "121", "KNVB Coppa", 36491, 53500, 444, 15965, 150, 2, "1X2 + U/O 1.5", "1 + OVER 1.5"),
                ("30", "43", "DFB Pokal", 36491, 9295, 319, 3, 0, 1, "1X2", "1"),
                ("1", "1", "Premier League", 36491, 25387, 319, 18, 0, 1, "GG/NG", "GOL"),
            ],
            "labels": ["1", "Gol", "1 + Over 1.5", "1 + Over 1.5", "1", "Gol"],
        },
        {
            "name": "3. STUDIO DEL GIORNO - 1 DICEMBRE (Il Vero Gladiatore)",
            "stake": 2.00,
            "legs": [
                ("31", "35", "Coppa Italia", 36491, 24960, 389, 13652, 327682, 1, "MULTIGOL SQ. CASA", "2-5"),
                ("30", "43", "DFB Pokal", 36491, 9326, 319, 3, 0, 1, "1X2", "1"),
                ("30", "43", "DFB Pokal", 36491, 9316, 461, 13580, 250, 1, "GOAL O OVER 2.5", "SI"),
                ("30", "43", "DFB Pokal", 36491, 9278, 452, 22297, 250, 2, "1X + U/O 2.5", "1X + OVER 2.5"),
                ("30", "43", "DFB Pokal", 36491, 9295, 1690, 890, 250, 2, "U/O 2.5 CARTELLINI", "OVER"),
                ("1", "1", "Premier League", 36491, 25387, 461, 13580, 250, 1, "GOAL O OVER 2.5", "SI"),
                ("32", "150", "Copa del Rey", 36491, 53514, 319, 3, 0, 3, "1X2", "2"),
                ("32", "150", "Copa del Rey", 36491, 53523, 319, 3, 0, 3, "1X2", "2"),
            ],
            "labels": [
                "MultiGol 2-5 Casa",
                "1",
                "Gol o Over 2.5",
                "1X + Over 2.5",
                "Over 2.5 Cartellini",
                "Gol o Over 2.5",
                "2",
                "2",
            ],
        },
        {
            "name": "4. LA DOPPIA (Il Re Mida)",
            "stake": 2.00,
            "legs": [
                ("30", "43", "DFB Pokal", 36491, 9326, 444, 15965, 150, 2, "1X2 + U/O 1.5", "1 + OVER 1.5"),
                ("30", "43", "DFB Pokal", 36491, 9278, 444, 15965, 150, 2, "1X2 + U/O 1.5", "1 + OVER 1.5"),
            ],
            "labels": ["1 + Over 1.5", "1 + Over 1.5"],
        },
    ]

    summary = []
    for t in tickets_spec:
        sels = []
        leg_details = []
        for spec, lbl in zip(t["legs"], t["labels"]):
            s, q, ev_name, ts = build_selection(*spec)
            sels.append(s)
            leg_details.append({
                "match": ev_name,
                "tournament": spec[2],
                "kickoff": ts,
                "market": lbl,
                "odd": q,
            })
        code, tot = reserve_ticket(sels, t["stake"])
        print(f"\n✅ {t['name']}")
        print(f"   CODICE PRENOTAZIONE NETWIN: {code} | QUOTA TOTALE: @{tot:.2f}")
        for ld in leg_details:
            print(f"   • [{ld['kickoff'][9:14]}] {ld['match']} ({ld['tournament']}) -> {ld['market']} @ {ld['odd']:.2f}")
        summary.append({
            "name": t["name"],
            "booking_code": code,
            "total_odd": tot,
            "legs": leg_details,
        })

    out_path = DATA_DIR / "bookings_20261201.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\nSalvato riepilogo in {out_path}")

if __name__ == "__main__":
    main()
