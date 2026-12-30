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
    reserve_live_multi_selection,
    reserve_live_selection,
)


def main() -> int:
    print("=" * 74)
    print("🧪 TEST TECNICO API NETWIN — ⚠️ NON GIOCARE QUESTE SELEZIONI! ⚠️")
    print("   (Pesca quote a caso solo per verificare la connessione a Netwin.)")
    print("=" * 74)
    provider = NetwinLiveOddsProvider()
    t0 = time.perf_counter()
    book = provider.fetch_live_book()
    t_fetch_ms = (time.perf_counter() - t0) * 1000.0
    print(f"📡 Feed live Netwin: {provider.last_status} ({t_fetch_ms:.0f} ms)")
    if not book:
        print("⚠️  Nessuna partita live disponibile su Netwin in questo momento.")
        return 1

    picked_list = []
    for entry in book.values():
        if entry.suspended:
            continue
        for mkt_name, meta in entry.selections.items():
            if 1.50 <= meta.odd_float <= 2.50:
                picked_list.append((entry.match_name, mkt_name, meta))
                break
        if len(picked_list) >= 2:
            break

    if not picked_list:
        for entry in book.values():
            if entry.selections:
                mkt_name, meta = next(iter(entry.selections.items()))
                picked_list.append((entry.match_name, mkt_name, meta))
                if len(picked_list) >= 2:
                    break

    if not picked_list:
        print("⚠️  Nessuna selezione con metadati pal/avv trovata nel feed live.")
        return 1

    match_name, mkt_name, meta = picked_list[0]
    print(f"⚽ [1] Singola test  : {match_name} -> {mkt_name} @ {meta.odd_float:.2f}")
    print(f"       IDs Netwin    : pal={meta.pal} avv={meta.avv} cs={meta.cs} h={meta.h} ce={meta.ce} isLive={meta.is_live}")

    t1 = time.perf_counter()
    code, detail = reserve_live_selection(meta, stake_eur=2.0)
    t_book_ms = (time.perf_counter() - t1) * 1000.0

    if code:
        print(f"   ✅ SINGOLA OK in {t_book_ms:.0f} ms -> 🎟️ CODICE NETWIN: {code} ({detail})")
    else:
        print(f"   ❌ Singola non riuscita ({t_book_ms:.0f} ms): {detail}")
        return 1

    if len(picked_list) >= 2:
        m2_name, mkt2_name, meta2 = picked_list[1]
        print(f"\n⚽ [2] Doppia test   : {match_name} ({mkt_name} @{meta.odd_float:.2f}) + {m2_name} ({mkt2_name} @{meta2.odd_float:.2f})")
        t2 = time.perf_counter()
        dcode, dodd, ddetail = reserve_live_multi_selection([meta, meta2], stake_eur=2.0)
        t_dbl_ms = (time.perf_counter() - t2) * 1000.0
        if dcode:
            print(f"   ✅ DOPPIA LIVE OK in {t_dbl_ms:.0f} ms -> 🎟️ CODICE DOPPIA: {dcode} (@{dodd:.2f}, {ddetail})")
        else:
            print(f"   ⚠️ Doppia non riuscita ({t_dbl_ms:.0f} ms): {ddetail}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
