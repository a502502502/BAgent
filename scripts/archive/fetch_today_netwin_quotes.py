#!/usr/bin/env python3
"""
scripts/fetch_today_netwin_quotes.py — Scarico Mirato Quote Netwin per le Partite di Oggi.

Usa la barra di ricerca #match-search-input di Netwin (senza dipendere dai dropdown paese nella sidebar)
per catturare i payload XSportDatastore delle partite di oggi (Coppe Nazionali + Premier League + Tier-1),
arricchirli con tutti gli aggregati secondari (MultiGol, MultiGol 1°T, Chance Mix, Combo)
e salvarli in data/netwin_live_odds.json e data/netwin_odds_cache.json.

Uso:
    python scripts/fetch_today_netwin_quotes.py
    python scripts/fetch_today_netwin_quotes.py --queries "Inter,Coventry,Lausanne,Stuttgart"
"""

from __future__ import annotations

import argparse
import json
import logging
import ssl
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright
from services.betting.netwin_odds_downloader import (
    NetwinOddsDownloader,
    SECONDARY_AGGREGATES,
    XSPORT_APP_URL,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("fetch_today_netwin")

DEFAULT_QUERIES = [
    "Inter",
    "Coventry",
    "Lausanne",
    "Stuttgart",
    "Bayern",
    "Girona",
    "Monchengladbach",
]


def _extract_matches_from_payload(
    dl: NetwinOddsDownloader, payload: Dict[str, Any], label: str
) -> List[Dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("avs"), list):
        return dl.parse_torneo_centrale_payload(payload, tournament_label=label)
    # Alcuni endpoint di ricerca incapsulano i risultati in "object" o liste di tornei
    out: List[Dict[str, Any]] = []
    obj = payload.get("object") if isinstance(payload, dict) else None
    if isinstance(obj, dict) and isinstance(obj.get("avs"), list):
        out.extend(dl.parse_torneo_centrale_payload(obj, tournament_label=label))
    elif isinstance(obj, list):
        for entry in obj:
            if isinstance(entry, dict) and isinstance(entry.get("avs"), list):
                t_lbl = entry.get("d", {}).get("IT") if isinstance(entry.get("d"), dict) else label
                out.extend(dl.parse_torneo_centrale_payload(entry, tournament_label=t_lbl or label))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Scarica quote Netwin delle partite di oggi tramite ricerca diretta.")
    parser.add_argument(
        "--queries",
        type=str,
        default=",".join(DEFAULT_QUERIES),
        help="Squadre da cercare separate da virgola",
    )
    parser.add_argument("--date", type=str, default=time.strftime("%Y%m%d"), help="Data YYYYMMDD (default: oggi)")
    args = parser.parse_args()

    queries = [q.strip() for q in args.queries.split(",") if q.strip()]
    target_date = args.date.replace("-", "")

    print("=" * 78)
    print(f"📥 NETWIN TODAY QUOTES FETCHER — Data: {target_date} | Ricerche: {queries}")
    print("=" * 78)

    dl = NetwinOddsDownloader(headless=True)
    captured_payloads: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    tourn_pairs: Set[Tuple[str, str, str]] = set()
    active_query = ["Oggi"]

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
                if len(txt) < 100 or '"avs"' not in txt:
                    return
                data = json.loads(txt)
                captured_payloads[resp.url] = (active_query[0], data)
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(resp.url).query)
                cid = qs.get("categoryId", [None])[0]
                tid = qs.get("tournamentId", [None])[0]
                if cid and tid:
                    tourn_pairs.add((cid, tid, active_query[0]))
                # Controlla anche eventuale categoryId/tournamentId dentro gli eventi
                evs = data.get("avs") if isinstance(data, dict) else None
                if isinstance(evs, list):
                    for ev in evs:
                        ec = ev.get("c") or ev.get("cid")
                        et = ev.get("t") or ev.get("tid")
                        if ec and et:
                            tourn_pairs.add((str(ec), str(et), active_query[0]))
            except Exception:
                pass

        page.on("response", on_resp)
        try:
            page.goto("https://www.netwin.it/scommesse", timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)

            # Chiudi cookie/modal se presenti
            try:
                page.evaluate("""() => {
                    document.querySelectorAll('#cg-comunicazioni-landing-modal, .modal.show, .modal-backdrop').forEach(m => m.remove());
                    document.body.classList.remove('modal-open');
                }""")
            except Exception:
                pass

            search_input = page.locator("#match-search-input").first
            search_input.wait_for(state="visible", timeout=15000)

            for q in queries:
                active_query[0] = q
                try:
                    search_input.click(timeout=3000)
                    search_input.fill("")
                    search_input.fill(q)
                    page.keyboard.press("Enter")
                    page.wait_for_timeout(2400)

                    # Clicca la prima riga visibile non promo per caricare i mercati del match (triggera getTorneoCentrale/getAvvenimento)
                    rows = page.locator(".contenitoreRiga")
                    for i in range(min(rows.count(), 8)):
                        row = rows.nth(i)
                        try:
                            if not row.is_visible(timeout=300):
                                continue
                            txt = " ".join(row.inner_text().split())
                            if txt.count(" / ") >= 2:
                                continue
                            if q.lower() in txt.lower():
                                row.click(timeout=2000)
                                page.wait_for_timeout(1400)
                                break
                        except Exception:
                            continue
                except Exception as exc:
                    logger.warning(f"Ricerca '{q}' fallita: {exc}")

            cookies = page.context.cookies()
            cookie_hdr = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        finally:
            browser.close()

    # Decodifica tutti i match catturati (filtrando per data di oggi o futuri vicini)
    by_name: Dict[str, Dict[str, Any]] = {}
    for url, (lbl, payload) in captured_payloads.items():
        for m in _extract_matches_from_payload(dl, payload, lbl):
            ko = str(m.get("kickoff") or "").replace("-", "")
            if target_date in ko:
                key = m["match_name"].lower()
                if key not in by_name:
                    by_name[key] = m
                else:
                    # Merge markets
                    for cat, val in (m.get("markets") or {}).items():
                        by_name[key].setdefault("markets", {}).setdefault(cat, {}).update(val)

    matches_today = list(by_name.values())

    # Scarica in parallelo gli aggregati secondari (MultiGol, MultiGol 1°T, Chance Mix, Combo) per i tornei scoperti
    if matches_today and tourn_pairs:
        agg_reqs = []
        for cid, tid, _ in tourn_pairs:
            for agg_id in SECONDARY_AGGREGATES:
                agg_reqs.append((
                    agg_id,
                    f"https://www.netwin.it/XSportDatastore/getTorneoCentrale"
                    f"?systemCode=EPLAY24&lingua=IT&hash=&sportId=1"
                    f"&categoryId={cid}&tournamentId={tid}&idAggregata={agg_id}",
                ))

        def _fetch_agg(item: Tuple[int, str]):
            agg_id, url = item
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            hdrs = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": XSPORT_APP_URL,
                "Cookie": cookie_hdr,
            }
            try:
                req = urllib.request.Request(url, headers=hdrs)
                with urllib.request.urlopen(req, context=ctx, timeout=6) as r:
                    raw = r.read().decode("utf-8", errors="ignore")
                    if len(raw) > 40:
                        return agg_id, json.loads(raw)
            except Exception:
                pass
            return None

        logger.info(f"Scarico parallelo di {len(agg_reqs)} aggregati secondari per {len(tourn_pairs)} tornei...")
        with ThreadPoolExecutor(max_workers=16) as pool:
            for res in pool.map(_fetch_agg, agg_reqs):
                if res:
                    agg_id, data = res
                    dl._merge_aggregate_markets(matches_today, data, agg_id)

    if matches_today:
        dl._save_live_odds(matches_today)
        dl._sync_with_checker_cache(matches_today)
        print(f"\n✅ Trovate e salvate {len(matches_today)} partite di OGGI ({target_date}) con quote ufficiali Netwin:")
        for m in sorted(matches_today, key=lambda x: str(x.get("kickoff") or "")):
            mkts = m.get("markets", {})
            uo = mkts.get("UNDER_OVER", {})
            pt = mkts.get("PRIMO_TEMPO", {})
            mg = mkts.get("MULTIGOL_SQUADRA", {})
            print(f"  • {m['kickoff']} | {m['match_name']:32s} | 1X2={mkts.get('1X2')} | O1.5={uo.get('1.5',{}).get('Over')} | MG1-4 1T={pt.get('MultiGol 1-4 1° Tempo')} | MG1-4 Casa={mg.get('MultiGol 1-4 Casa')}")
    else:
        print(f"\n⚠️  Nessuna partita trovata per la data {target_date} (payload catturati: {len(captured_payloads)}).")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
