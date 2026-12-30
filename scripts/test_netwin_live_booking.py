#!/usr/bin/env python3
"""
scripts/test_netwin_live_booking.py — Test veloce (~1s) di prenotazione 1-click LIVE
su Netwin XSportDatastore (reserveTicket) direttamente dal VPS italiano.

Non piazza soldi reali: genera solo un codice prenotazione Netwin per 1 mercato live
con quota >= 1.50 e misura la latenza in millisecondi.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.live.netwin_live_odds import (
    NetwinLiveOddsProvider,
    reserve_live_selection,
)


def main() -> int:
    print("=" * 74)
    print("🎟️  TEST PRENOTAZIONE LIVE 1-CLICK NETWIN (VPS Italiano)")
    print("=" * 74)
    provider = NetwinLiveOddsProvider()
    t0 = time.perf_counter()
    book = provider.fetch_live_book()
    t_fetch_ms = (time.perf_counter() - t0) * 1000.0
    print(f"📡 Feed live Netwin: {provider.last_status} ({t_fetch_ms:.0f} ms)")
    if not book:
        print("⚠️  Nessuna partita live disponibile su Netwin in questo momento.")
        return 1

    picked = None
    for entry in book.values():
        if entry.suspended:
            continue
        for mkt_name, meta in entry.selections.items():
            if 1.50 <= meta.odd_float <= 2.50:
                picked = (entry.match_name, mkt_name, meta)
                break
        if picked:
            break

    if not picked:
        # Fallback: prendi la prima selezione attiva qualsiasi
        for entry in book.values():
            if entry.selections:
                mkt_name, meta = next(iter(entry.selections.items()))
                picked = (entry.match_name, mkt_name, meta)
                break

    if not picked:
        print("⚠️  Nessuna selezione con metadati pal/avv trovata nel feed live.")
        return 1

    match_name, mkt_name, meta = picked
    print(f"⚽ Selezione di test : {match_name} -> {mkt_name} @ {meta.odd_float:.2f}")
    print(f"   IDs Netwin        : pal={meta.pal} avv={meta.avv} cs={meta.cs} h={meta.h} ce={meta.ce} isLive={meta.is_live}")

    t1 = time.perf_counter()
    code, detail = reserve_live_selection(meta, stake_eur=2.0)
    t_book_ms = (time.perf_counter() - t1) * 1000.0

    if code:
        print(f"\n✅ PRENOTAZIONE LIVE RIUSCITA in {t_book_ms:.0f} ms!")
        print(f"🎟️  CODICE NETWIN : {code}")
        print(f"   Dettaglio     : {detail}")
        return 0

    print(f"\n❌ Prenotazione live non riuscita ({t_book_ms:.0f} ms): {detail}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
