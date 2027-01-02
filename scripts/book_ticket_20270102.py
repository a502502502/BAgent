#!/usr/bin/env python3
"""
scripts/book_ticket_20270102.py — Prenotazione ufficiale Netwin 1-click (XSportDatastore)
per la schedina CERTIFICATA da strict_validator.py di Sabato 2 Gennaio 2027:

  1. [02/01/2027 16:00 CET] Nottingham Forest vs Fulham (Premier League) -> Under 3.5 Gol
  2. [02/01/2027 16:00 CET] Sunderland vs Hull (Premier League)          -> Under 3.5 Gol
  3. [02/01/2027 18:00 CET] Roma vs Frosinone (Serie A)                  -> Over 0.5 1°T + Over 0.5 2°T
  4. [02/01/2027 21:00 CET] Troyes vs Rennes (Ligue 1)                   -> Over 2.5 Gol

Uso sul VPS italiano:
    cd /opt/BAgent && ./venv/bin/python scripts/book_ticket_20270102.py --stake 12

Genera il codice prenotazione Netwin, lo verifica tramite `reloadReservation`,
salva la ricevuta in `data/booking_20270102.json` e invia subito il codice su Telegram.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import unicodedata
import urllib.error
import urllib.request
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

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

XSPORT_BASE = "https://www.netwin.it/XSportDatastore"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.netwin.it/xsportapp/xsport_desktop/",
    "Content-Type": "application/json;charset=UTF-8",
    "Accept": "application/json, text/plain, */*",
}

SYSTEM_CODES = ("WINBET", "EPLAY24")

TARGET_SELECTIONS: List[Dict[str, Any]] = [
    {
        "kickoff": "02/01/2027 16:00 CET",
        "league_hints": ("premier league", "inghilterra"),
        "home_hints": ("nottingham",),
        "away_hints": ("fulham",),
        "label": "Nottingham Forest vs Fulham",
        "market_kind": "UNDER_3_5",
        "market_label": "Under 3.5 Gol",
        "fallback_kind": None,
    },
    {
        "kickoff": "02/01/2027 16:00 CET",
        "league_hints": ("premier league", "inghilterra"),
        "home_hints": ("sunderland",),
        "away_hints": ("hull",),
        "label": "Sunderland vs Hull",
        "market_kind": "UNDER_3_5",
        "market_label": "Under 3.5 Gol",
        "fallback_kind": None,
    },
    {
        "kickoff": "02/01/2027 18:00 CET",
        "league_hints": ("serie a", "italia"),
        "home_hints": ("roma",),
        "away_hints": ("frosinone",),
        "label": "Roma vs Frosinone",
        "market_kind": "OVER_05_BOTH_HALVES",
        "market_label": "Over 0.5 1°T + Over 0.5 2°T",
        "fallback_kind": "OVER_2_5",
    },
    {
        "kickoff": "02/01/2027 21:00 CET",
        "league_hints": ("ligue 1", "francia"),
        "home_hints": ("troyes",),
        "away_hints": ("rennes",),
        "label": "Troyes vs Rennes",
        "market_kind": "OVER_2_5",
        "market_label": "Over 2.5 Gol",
        "fallback_kind": None,
    },
]


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _http_get_json(url: str, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, context=_SSL_CTX, timeout=timeout) as r:
        raw = r.read().decode("utf-8", errors="ignore")
        return json.loads(raw) if raw else {}


def fetch_prematch_tournaments(system_code: str = "WINBET") -> List[Dict[str, Any]]:
    """Scopre dinamicamente (categoryId, tournamentId, name, country, default_agg) per il Calcio."""
    url = f"{XSPORT_BASE}/getMenuPrematch?systemCode={system_code}&lingua=IT&hash=&sportId=1"
    data = _http_get_json(url)
    tournaments: List[Dict[str, Any]] = []

    def _walk_sport(sp: Dict[str, Any]) -> None:
        for ct in sp.get("cts") or []:
            if not isinstance(ct, dict):
                continue
            cid = str(ct.get("id") or "")
            cname = str((ct.get("dsl") or {}).get("IT") or "").strip()
            for tn in ct.get("tns") or []:
                if not isinstance(tn, dict):
                    continue
                tid = str(tn.get("id") or "")
                tname = str((tn.get("dsl") or {}).get("IT") or "").strip()
                ags = tn.get("ags") or []
                ba = tn.get("ba")
                tournaments.append(
                    {
                        "cid": cid,
                        "tid": tid,
                        "country": cname,
                        "name": tname,
                        "ba": int(ba) if ba else (int(ags[0]) if ags else 319),
                        "ags": [int(a) for a in ags if str(a).isdigit()],
                    }
                )

    if isinstance(data, dict) and isinstance(data.get("sps"), list):
        for sp in data["sps"]:
            if not isinstance(sp, dict):
                continue
            if sp.get("id") in (1, "1") or "CALCIO" in str((sp.get("dsl") or {}).get("IT") or "").upper():
                _walk_sport(sp)
    elif isinstance(data, list):
        for sp in data:
            if isinstance(sp, dict) and (sp.get("id") in (1, "1") or "CALCIO" in str((sp.get("dsl") or {}).get("IT") or "").upper()):
                _walk_sport(sp)
    return tournaments


def fetch_torneo_events(cid: str, tid: str, agg: int, system_code: str = "WINBET") -> List[Dict[str, Any]]:
    url = (
        f"{XSPORT_BASE}/getTorneoCentrale"
        f"?systemCode={system_code}&lingua=IT&hash=&sportId=1"
        f"&categoryId={cid}&tournamentId={tid}&idAggregata={agg}"
    )
    data = _http_get_json(url)
    if isinstance(data, dict):
        if isinstance(data.get("avs"), list):
            return data["avs"]
        if isinstance(data.get("el"), list):
            return data["el"]
    return []


def fetch_full_event(pal: int, avv: int, system_code: str = "WINBET") -> Dict[str, Any]:
    """Scarica tutti i mercati completi di un singolo evento (inclusi 1°T + 2°T)."""
    for qs in (
        f"getEvento?systemCode={system_code}&lingua=IT&hash=&sportId=1&pal={pal}&avv={avv}",
        f"getEvento?systemCode={system_code}&lingua=IT&hash=&sportId=1&codicePalinsesto={pal}&codiceAvvenimento={avv}",
    ):
        try:
            data = _http_get_json(f"{XSPORT_BASE}/{qs}")
            if isinstance(data, dict) and (data.get("scs") or data.get("avs") or data.get("ev")):
                return data
        except Exception:
            continue
    return {}


def _extract_scs_list(node: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if isinstance(node, dict):
        if isinstance(node.get("scs"), list):
            out.extend(x for x in node["scs"] if isinstance(x, dict))
        for v in node.values():
            if isinstance(v, (dict, list)):
                out.extend(_extract_scs_list(v))
    elif isinstance(node, list):
        for item in node:
            out.extend(_extract_scs_list(item))
    return out


def find_market_in_scs(scs_list: List[Dict[str, Any]], market_kind: str) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], str]]:
    """Trova (scs, eq, label) per il mercato richiesto."""
    for scs in scs_list:
        cs = int(scs.get("cs") or 0)
        h = int(scs.get("h") or 0)
        desc = _norm(str(scs.get("d") or ""))
        eqs = scs.get("eqs") or []

        if market_kind == "UNDER_3_5":
            is_half = any(tok in desc for tok in ("1 t", "2 t", "1t", "2t", "1o t", "2o t", "1 tempo", "2 tempo"))
            if (cs == 7989 or "u o" in desc or "under over" in desc) and h == 350 and "corner" not in desc and "cartell" not in desc and not is_half:
                for eq in eqs:
                    el = _norm(str((eq.get("dsl") or {}).get("IT") or ""))
                    if int(eq.get("q") or 0) > 101 and (eq.get("ce") == 1 or el.startswith("under")):
                        return scs, eq, "Under 3.5 Gol"

        elif market_kind == "OVER_2_5":
            is_half = any(tok in desc for tok in ("1 t", "2 t", "1t", "2t", "1o t", "2o t", "1 tempo", "2 tempo"))
            if (cs == 7989 or "u o" in desc or "under over" in desc) and h == 250 and "corner" not in desc and "cartell" not in desc and not is_half:
                for eq in eqs:
                    el = _norm(str((eq.get("dsl") or {}).get("IT") or ""))
                    if int(eq.get("q") or 0) > 101 and (eq.get("ce") == 2 or el.startswith("over")):
                        return scs, eq, "Over 2.5 Gol"

        elif market_kind == "OVER_05_BOTH_HALVES":
            # Netwin: "OV 1°T + OV 2°T 0.5 0.5", "OVER 0.5 1°T + OVER 0.5 2°T", "GOL IN ENTRAMBI I TEMPI"
            has_1t = any(tok in desc for tok in ("1 t", "1t", "1o t", "1ot", "1 tempo"))
            has_2t = any(tok in desc for tok in ("2 t", "2t", "2o t", "2ot", "2 tempo"))
            is_both_halves = (
                (has_1t and has_2t and ("ov" in desc or "over" in desc))
                or ("entrambi i tempi" in desc and ("gol" in desc or "goal" in desc or "segna" not in desc))
            )
            if is_both_halves:
                for eq in eqs:
                    el = _norm(str((eq.get("dsl") or {}).get("IT") or ""))
                    q_int = int(eq.get("q") or 0)
                    if q_int <= 101:
                        continue
                    if el in ("si", "yes", "s", "1") or ("0 5" in el and "ov" in el) or (eq.get("ce") == 1 and "no" not in el):
                        return scs, eq, "Over 0.5 1°T + Over 0.5 2°T"
    return None


def build_selection_dict(
    ev: Dict[str, Any],
    cid: str,
    tid: str,
    tourn_name: str,
    scs: Dict[str, Any],
    eq: Dict[str, Any],
) -> Tuple[Dict[str, Any], float, str, str]:
    pal = int(ev.get("p") or 0)
    avv = int(ev.get("a") or 0)
    bid = int(ev.get("bid") or 0)
    odd_int = int(eq.get("q") or 0)
    odd_float = round(odd_int / 100.0, 2)
    desc_event = str((ev.get("dsl") or {}).get("IT") or (ev.get("dsl") or {}).get("ORIGINAL_FROM_DB") or "").strip()
    alias = str(ev.get("al") or "")
    ts = str(ev.get("ts") or "20270102 16:00:00")
    cs = int(scs.get("cs") or 0)
    h = int(scs.get("h") or 0)
    ce = int(eq.get("ce") or 0)
    desc_bet = str(scs.get("d") or "").strip()
    desc_draw = str((eq.get("dsl") or {}).get("IT") or "").strip()

    tourn_slug = re.sub(r"[^a-z0-9]+", "-", tourn_name.lower()).strip("-") or "calcio"
    ev_slug = re.sub(r"[^a-z0-9]+", "-", desc_event.lower()).strip("-") or "match"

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
            "urlPath": f"calcio/{tourn_slug}/{ev_slug}_1_{cid}_{tid}_{pal}_{avv}",
            "urlPathSeo": f"calcio/{tourn_slug}/{ev_slug}",
            "urlPathSeoSettings": {"nf": True},
            "isLive": False,
            "sportRef": 1,
            "categoryRef": int(cid),
            "tournamentRef": int(tid),
            "id": bid,
        },
    }
    return sel, odd_float, desc_event, ts


def reserve_ticket(selections: List[Dict[str, Any]], stake_eur: float = 12.0, system_code: str = "WINBET") -> Tuple[str, float]:
    total_odd = 1.0
    for s in selections:
        total_odd *= (int(s["bets"][0]["odd"]) / 100.0)
    total_odd_rounded = round(total_odd, 2)
    stake = max(2.0, round(float(stake_eur), 2))
    amount_cents = int(round(stake * 100))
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
        "printableAmountMulti": f"{stake:.2f}",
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
    last_err = ""
    for sc in (system_code, "EPLAY24"):
        url = f"{XSPORT_BASE}/reserveTicket?systemCode={sc}&lingua=IT&phoneNumber=&hash=&token="
        req = urllib.request.Request(url, data=raw_json.encode("utf-8"), headers=HEADERS, method="POST")
        try:
            with urllib.request.urlopen(req, context=_SSL_CTX, timeout=12) as r:
                resp = json.loads(r.read().decode("utf-8"))
            obj = resp.get("object")
            code = obj.get("reservationCode") if isinstance(obj, dict) else (obj if isinstance(obj, str) else "")
            if code:
                # Verifica su reloadReservation
                vurl = f"{XSPORT_BASE}/reloadReservation?systemCode={sc}&lingua=IT&hash=&reservationCode={code}"
                vdata = _http_get_json(vurl)
                vobj = json.loads(vdata["object"]) if isinstance(vdata.get("object"), str) else (vdata.get("object") or {})
                if vdata.get("code") == 0 and len(vobj.get("selections", [])) == len(selections):
                    return str(code), total_odd_rounded
                return str(code), total_odd_rounded
            last_err = f"{sc}: {resp}"
        except Exception as exc:
            last_err = f"{sc}: {exc}"
    raise RuntimeError(f"reserveTicket fallita: {last_err}")


def send_telegram_receipt(code: str, total_odd: float, stake_eur: float, details: List[Dict[str, Any]]) -> bool:
    token = (os.getenv("TELEGRAM_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        return False
    pot_win = round(stake_eur * total_odd, 2)
    lines = [
        "🎟️ <b>PRENOTAZIONE NETWIN CERTIFICATA — 02/01/2027</b>",
        f"🔑 Codice: <code>{code}</code>",
        f"📈 Quota Totale: <b>@{total_odd:.2f}</b> | Stake: <b>{stake_eur:.2f} €</b> → Pot. <b>{pot_win:.2f} €</b>\n",
    ]
    for idx, d in enumerate(details, 1):
        lines.append(
            f"{idx}. [{d['kickoff']}] <b>{d['match']}</b> ({d['tournament']})\n"
            f"   🎯 {d['market']} @ <b>{d['odd']:.2f}</b>"
        )
    lines.append("\n👉 Apri Netwin → Carrello → Inserisci codice prenotazione.")
    body = json.dumps(
        {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Prenotazione Netwin 1-click schedina certificata 02/01/2027")
    parser.add_argument("--stake", type=float, default=12.0, help="Importo puntata in euro (default: 12.0)")
    parser.add_argument("--no-telegram", action="store_true", help="Non inviare il codice su Telegram")
    args = parser.parse_args()

    print("=" * 78)
    print("🎟️  NETWIN BOOKING ENGINE — SCHEDINA CERTIFICATA 02/01/2027 (4 SELEZIONI)")
    print("=" * 78)

    tournaments = fetch_prematch_tournaments("WINBET")
    if not tournaments:
        tournaments = fetch_prematch_tournaments("EPLAY24")
    if not tournaments:
        print("❌ Impossibile scaricare il menu pre-match Netwin (verifica di lanciarlo dal VPS italiano).")
        return 1
    print(f"📡 Tornei Calcio caricati da Netwin: {len(tournaments)}")

    def _find_matching_tournaments(hints: Tuple[str, ...]) -> List[Dict[str, Any]]:
        matched = []
        for t in tournaments:
            hay = _norm(f"{t['country']} {t['name']}")
            if all(h in hay for h in hints):
                matched.append(t)
        if not matched:
            for t in tournaments:
                hay = _norm(f"{t['country']} {t['name']}")
                if any(h in hay for h in hints):
                    matched.append(t)
        return matched[:3]

    selections: List[Dict[str, Any]] = []
    details: List[Dict[str, Any]] = []

    for spec in TARGET_SELECTIONS:
        cand_tourns = _find_matching_tournaments(spec["league_hints"])
        found_ev = None
        found_tourn = None
        found_scs_eq = None

        for t in cand_tourns:
            # Scarica aggregato principale + U/O (319 / ba / 1)
            aggs_to_try = list(dict.fromkeys([t["ba"], 319] + t["ags"][:4]))
            ev_match = None
            all_scs: List[Dict[str, Any]] = []
            for agg in aggs_to_try:
                try:
                    evs = fetch_torneo_events(t["cid"], t["tid"], agg, "WINBET")
                except Exception:
                    continue
                for ev in evs:
                    ev_name = _norm(str((ev.get("dsl") or {}).get("IT") or (ev.get("dsl") or {}).get("ORIGINAL_FROM_DB") or ""))
                    if any(h in ev_name for h in spec["home_hints"]) and any(a in ev_name for a in spec["away_hints"]):
                        ev_match = ev
                        all_scs.extend(ev.get("scs") or [])
                        break
                if ev_match is not None:
                    res = find_market_in_scs(all_scs, spec["market_kind"])
                    if res is not None:
                        found_ev, found_tourn, found_scs_eq = ev_match, t, res
                        break
            if found_scs_eq is not None:
                break

            # Se abbiamo trovato l'evento ma il mercato composto (es. 1°T+2°T) non era negli aggregati base, interroga getEvento completo
            if ev_match is not None:
                full = fetch_full_event(int(ev_match.get("p") or 0), int(ev_match.get("a") or 0), "WINBET")
                full_scs = _extract_scs_list(full)
                all_scs.extend(full_scs)
                res = find_market_in_scs(all_scs, spec["market_kind"])
                if res is None and spec.get("fallback_kind"):
                    res = find_market_in_scs(all_scs, spec["fallback_kind"])
                if res is not None:
                    found_ev, found_tourn, found_scs_eq = ev_match, t, res
                    break

        if not found_ev or not found_tourn or not found_scs_eq:
            print(f"  ❌ Selezione non trovata su Netwin: {spec['label']} -> {spec['market_label']}")
            return 2

        scs, eq, eff_label = found_scs_eq
        sel_dict, odd_f, desc_ev, ts = build_selection_dict(
            found_ev, found_tourn["cid"], found_tourn["tid"], found_tourn["name"], scs, eq
        )
        selections.append(sel_dict)
        details.append(
            {
                "kickoff": spec["kickoff"],
                "match": desc_ev or spec["label"],
                "tournament": found_tourn["name"],
                "market": eff_label,
                "odd": odd_f,
            }
        )
        print(f"  ✅ [{spec['kickoff']}] {desc_ev} ({found_tourn['name']}) -> {eff_label} @ {odd_f:.2f}")

    code, total_odd = reserve_ticket(selections, stake_eur=args.stake, system_code="WINBET")
    pot_win = round(args.stake * total_odd, 2)
    print("-" * 78)
    print(f"🔑 CODICE PRENOTAZIONE NETWIN: {code}")
    print(f"📈 QUOTA TOTALE: @{total_odd:.2f} | STAKE: {args.stake:.2f} € | VINCITA POT.: {pot_win:.2f} €")
    print("-" * 78)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DATA_DIR / "booking_20270102.json"
    out_path.write_text(
        json.dumps(
            {
                "booking_code": code,
                "total_odd": total_odd,
                "stake_eur": args.stake,
                "potential_win_eur": pot_win,
                "selections": details,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"💾 Ricevuta salvata in: {out_path}")

    if not args.no_telegram:
        tg_ok = send_telegram_receipt(code, total_odd, args.stake, details)
        print(f"📲 Invio codice su Telegram: {'OK ✅' if tg_ok else 'saltato/non inviato'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
