"""
services/live/radar_dashboard.py — Dashboard Web Live in tempo reale per il BAgent Live Radar.

Avvia un server HTTP leggero (built-in ThreadingHTTPServer, zero dipendenze esterne)
che espone:
  GET  /                  — Dashboard interattiva (auto-refresh 8s, controlli live, quote 1-click, P&L)
  GET  /api/state         — Stato JSON in tempo reale (partite live, quote Netwin, delta 15', warmup, diario, P&L)
  POST /api/control       — Controlli live al volo (mute, scope, bankroll, min/max quota, min prob, auto-book, doppia)
  POST /api/reset-journal — Archivia lo storico corrente in data/archive/ e azzera la giornata
  POST /api/book          — Crea codice prenotazione Netwin 1-click (Singola / Doppia / Multipla live)
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

from services.live.netwin_live_odds import (
    NetwinLiveMatchOdds,
    NetwinLiveSelectionMeta,
    _norm as _norm_team,
    find_match_live_odds,
    reserve_live_multi_selection,
)
from services.live.radar_journal import RadarJournal
from services.live.telegram_radar_bot import RadarRuntimeState

# Priorità mercati asimmetrici / di flusso da mostrare in tabella live (Regola #82: niente 1X2 secco)
_MARKET_PRIORITY_PREFIXES: Tuple[str, ...] = (
    "gol (gg)",
    "1x live",
    "x2 live",
    "over ",
    "under ",
    "no gol",
)
_BLOCKED_DIRECT_1X2 = {"1", "x", "2", "1 live", "x live", "2 live"}


def _market_sort_rank(market_key: str, odd: float) -> Tuple[int, float, str]:
    low = (market_key or "").strip().lower()
    pref_idx = len(_MARKET_PRIORITY_PREFIXES)
    for idx, pref in enumerate(_MARKET_PRIORITY_PREFIXES):
        if low.startswith(pref):
            pref_idx = idx
            break
    # Favorisce quote nella banda giocabile 1.45 - 2.35
    dist_sweet = 0.0 if 1.45 <= odd <= 2.35 else abs(odd - 1.75) + 1.0
    return (pref_idx, dist_sweet, market_key)


def _lookup_live_match_with_key(
    home_team: str,
    away_team: str,
    live_book: Dict[str, Any],
) -> Tuple[str, Optional[NetwinLiveMatchOdds]]:
    """Trova la voce NetwinLiveMatchOdds e la sua chiave esatta nel book live."""
    if not live_book:
        return "", None
    direct_key = _norm_team(f"{home_team} vs {away_team}")
    if direct_key in live_book:
        return direct_key, live_book[direct_key]
    entry = find_match_live_odds(home_team, away_team, live_book)
    if entry is None:
        return "", None
    for k, v in live_book.items():
        if v is entry:
            return k, entry
    return _norm_team(entry.match_name), entry


def _extract_netwin_markets_for_ui(
    entry: Optional[NetwinLiveMatchOdds],
    limit: int = 6,
) -> List[Dict[str, Any]]:
    """Estrae fino a `limit` mercati Netwin live asimmetrici/di flusso ordinati per rilevanza."""
    if entry is None or not entry.markets:
        return []
    candidates: List[Tuple[Tuple[int, float, str], Dict[str, Any]]] = []
    for mk, q in entry.markets.items():
        low = (mk or "").strip().lower()
        if not low or low in _BLOCKED_DIRECT_1X2:
            continue
        try:
            q_val = round(float(q), 2)
        except (TypeError, ValueError):
            continue
        if q_val <= 1.05:
            continue
        bookable = (not entry.suspended) and (mk in (entry.selections or {}))
        item = {
            "key": mk,
            "odd": q_val,
            "bookable": bookable,
        }
        candidates.append((_market_sort_rank(mk, q_val), item))
    candidates.sort(key=lambda x: (0 if x[1]["bookable"] else 1, x[0]))
    return [c[1] for c in candidates[:limit]]


DASHBOARD_HTML = """<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="dark">
  <title>BAgent Live Radar v2</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #0b1020;
      --surface: #121a30;
      --surface-alt: #182342;
      --surface-hi: #1f2e57;
      --border: #25345c;
      --text: #e8eefc;
      --muted: #93a4cc;
      --accent: #38bdf8;
      --green: #22c55e;
      --amber: #f59e0b;
      --red: #ef4444;
      --purple: #a78bfa;
      --target-size: 28px;
      scrollbar-color: #3a4f82 #0f162b;
    }
    @media (pointer: coarse) {
      :root { --target-size: 44px; }
    }
    * { box-sizing: border-box; }
    html {
      scroll-padding-bottom: 130px;
    }
    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
      overflow-wrap: break-word;
    }
    h1, h2, h3 { text-wrap: balance; }
    code, a { overflow-wrap: anywhere; }
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      padding: 0.85rem 1.15rem;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
    }
    .brand { display: flex; flex-wrap: wrap; align-items: center; gap: 0.6rem; font-weight: 700; font-size: 1.08rem; }
    .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--green); box-shadow: 0 0 10px var(--green); flex-shrink: 0; }
    .dot.muted { background: var(--amber); box-shadow: 0 0 8px var(--amber); }
    .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 0.45rem; }

    button, input[type="number"] {
      background: var(--surface-alt);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.4rem 0.7rem;
      min-block-size: var(--target-size);
      font-size: 0.85rem;
    }
    button { cursor: pointer; font-weight: 600; display: inline-flex; align-items: center; justify-content: center; gap: 0.3rem; }
    button:hover { border-color: var(--accent); }
    button:focus-visible, input:focus-visible, summary:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    button.active { background: #1d4ed8; border-color: #60a5fa; color: #fff; }
    button.good { background: #14532d; border-color: #22c55e; color: #dcfce7; }
    button.warn { background: #78350f; border-color: var(--amber); color: #fef3c7; }
    button.danger { background: #7f1d1d; border-color: var(--red); color: #fee2e2; }
    button.ghost { background: transparent; border-color: var(--border); color: var(--muted); }
    button.ghost:hover { color: var(--text); border-color: var(--accent); }
    button:disabled { opacity: 0.55; cursor: not-allowed; }
    input[type="number"] { width: 82px; }

    main {
      max-inline-size: 1460px;
      margin: 0 auto;
      padding: 0.9rem 1.1rem 6rem;
      display: grid;
      gap: 0.95rem;
    }

    /* Pannello Controlli Live collassabile */
    details.settings-bar {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.65rem 0.95rem;
    }
    details.settings-bar > summary {
      cursor: pointer;
      list-style: none;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
      font-weight: 600;
      font-size: 0.9rem;
      min-block-size: var(--target-size);
    }
    details.settings-bar > summary::-webkit-details-marker { display: none; }
    .settings-summary-pills { display: flex; flex-wrap: wrap; gap: 0.35rem; font-weight: 500; }
    .settings-form {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      gap: 0.75rem 1rem;
      margin-top: 0.8rem;
      padding-top: 0.75rem;
      border-top: 1px solid var(--border);
    }
    .field {
      display: flex;
      flex-direction: column;
      gap: 0.25rem;
      font-size: 0.76rem;
      color: var(--muted);
    }
    .toggle-group {
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
      align-items: center;
    }
    .status-toast {
      font-size: 0.82rem;
      color: #86efac;
      min-height: 1.2em;
    }

    /* KPI Grid */
    .kpis {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
      gap: 0.75rem;
    }
    .kpi {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.8rem 0.95rem;
    }
    .kpi-label { font-size: 0.73rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }
    .kpi-val { font-size: 1.4rem; font-weight: 700; margin-top: 0.2rem; }
    .kpi-val.pos { color: #86efac; }
    .kpi-val.neg { color: #fca5a5; }
    .kpi-sub { font-size: 0.77rem; color: var(--muted); margin-top: 0.15rem; }

    .grid-2 {
      display: grid;
      grid-template-columns: minmax(0, 1.65fr) minmax(0, 1fr);
      gap: 0.95rem;
    }
    @media (max-width: 1020px) { .grid-2 { grid-template-columns: 1fr; } }

    section.panel {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.95rem;
    }
    .panel-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
      margin-bottom: 0.7rem;
    }
    h2 {
      margin: 0;
      font-size: 0.98rem;
      letter-spacing: 0.02em;
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
    }
    .badge {
      display: inline-flex;
      align-items: center;
      gap: 0.25rem;
      padding: 0.16rem 0.52rem;
      border-radius: 999px;
      font-size: 0.73rem;
      font-weight: 600;
      background: var(--surface-alt);
      border: 1px solid var(--border);
      color: var(--accent);
    }
    .badge.won { color: #86efac; border-color: #166534; background: #052e16; }
    .badge.lost { color: #fca5a5; border-color: #991b1b; background: #450a0a; }
    .badge.pending { color: #fde68a; border-color: #92400e; background: #451a03; }
    .badge.info { color: #ddd6fe; border-color: #5b21b6; background: #2e1065; }
    .badge.hot { color: #fdba74; border-color: #c2410c; background: #431407; }

    /* Sortable Responsive Table (Modern Web Guidance pattern) */
    .table-wrapper {
      overflow: auto;
      max-inline-size: 100%;
      max-block-size: min(560px, 72vh);
      container-type: inline-size;
    }
    table {
      width: 100%;
      border-collapse: separate;
      border-spacing: 0;
      font-size: 0.85rem;
    }
    caption {
      text-align: left;
      font-size: 0.78rem;
      color: var(--muted);
      padding-bottom: 0.45rem;
    }
    thead {
      position: sticky;
      inset-block-start: 0;
      z-index: 2;
      background: var(--surface-alt);
    }
    th, td {
      padding: 0.5rem 0.55rem;
      border-bottom: 1px solid var(--border);
      text-align: left;
      white-space: nowrap;
      vertical-align: middle;
    }
    th button[command="--sort"] {
      background: transparent;
      border: 0;
      padding: 0.15rem 0.2rem;
      min-block-size: 24px;
      color: var(--text);
      font-size: 0.82rem;
      font-weight: 700;
    }
    th[aria-sort] button[command="--sort"] { color: var(--accent); }
    th[aria-sort="ascending"] .sort-ind::after { content: " ▲"; }
    th[aria-sort="descending"] .sort-ind::after { content: " ▼"; }
    th:not([aria-sort]) .sort-ind::after { content: " ⇅"; opacity: 0.45; }

    tbody th {
      position: sticky;
      inset-inline-start: 0;
      z-index: 1;
      background: var(--surface);
      font-weight: 600;
      max-width: 210px;
      white-space: normal;
    }
    tbody tr:hover td, tbody tr:hover th { background: rgba(56, 189, 248, 0.06); }

    .delta-bar { display: inline-flex; align-items: center; gap: 0.35rem; }
    .meter {
      display: inline-block;
      width: 44px;
      height: 6px;
      border-radius: 4px;
      background: #1f2b4d;
      overflow: hidden;
    }
    .meter > span { display: block; height: 100%; background: var(--accent); }
    .meter > span.high { background: var(--red); }

    /* Quote Netwin cliccabili */
    .odds-cell { white-space: normal; min-width: 190px; }
    .odds-chips { display: flex; flex-wrap: wrap; gap: 0.3rem; }
    .odd-chip {
      padding: 0.22rem 0.48rem;
      min-block-size: var(--target-size);
      border-radius: 7px;
      font-size: 0.75rem;
      font-weight: 600;
      background: var(--surface-alt);
      border: 1px solid #334a80;
      color: var(--text);
      white-space: nowrap;
    }
    .odd-chip .q { color: #7dd3fc; margin-left: 0.2rem; }
    .odd-chip.in-band { border-color: #2563eb; }
    .odd-chip.selected {
      background: #14532d;
      border-color: #22c55e;
      color: #dcfce7;
    }
    .odd-chip.selected .q { color: #86efac; }

    @container (width < 760px) {
      table, thead, tbody, tr, th, td { display: block; }
      thead { display: none; }
      tr {
        margin-block-end: 0.75rem;
        border: 1px solid var(--border);
        border-radius: 10px;
        overflow: hidden;
      }
      tbody th {
        position: static;
        max-width: none;
        background: var(--surface-alt);
        white-space: normal;
      }
      td {
        white-space: normal;
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 0.5rem;
      }
      td.odds-cell { display: block; }
      td::before { color: var(--muted); font-weight: 600; font-size: 0.78rem; }
      td.odds-cell::before { display: block; margin-bottom: 0.35rem; }
      td:nth-child(2)::before { content: "Min / Score"; }
      td:nth-child(3)::before { content: "Tiri (SOT)"; }
      td:nth-child(4)::before { content: "Corner"; }
      td:nth-child(5)::before { content: "Delta 15'"; }
      td:nth-child(6)::before { content: "xG Live"; }
      td:nth-child(7)::before { content: "Cartellini"; }
      td:nth-child(8)::before { content: "Quote Netwin (1-Click)"; }
    }

    /* Filter Pills & Journal Cards */
    .filter-bar { display: flex; flex-wrap: wrap; gap: 0.35rem; margin-bottom: 0.7rem; }
    .filter-pill {
      padding: 0.25rem 0.65rem;
      border-radius: 999px;
      font-size: 0.78rem;
      min-block-size: var(--target-size);
    }
    .cards-stack { display: grid; gap: 0.6rem; }
    .card {
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.7rem 0.85rem;
    }
    .card-top { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0.4rem; align-items: center; font-weight: 600; font-size: 0.87rem; }
    .card-meta { font-size: 0.79rem; color: var(--muted); margin-top: 0.22rem; }
    .card-mkts { margin-top: 0.45rem; display: flex; flex-wrap: wrap; align-items: center; gap: 0.35rem; }
    .btn-copy {
      padding: 0.2rem 0.55rem;
      min-block-size: 26px;
      font-size: 0.74rem;
      border-radius: 999px;
      background: #431407;
      border: 1px solid #ea580c;
      color: #ffedd5;
    }
    .btn-copy:hover { background: #7c2d12; }
    .netwin-link {
      font-size: 0.74rem;
      color: var(--accent);
      text-decoration: none;
      padding: 0.2rem 0.45rem;
      border-radius: 6px;
      border: 1px solid var(--border);
    }
    .netwin-link:hover { border-color: var(--accent); }

    .trigger-row {
      display: grid;
      grid-template-columns: 1fr auto;
      gap: 0.3rem 0.7rem;
      padding: 0.45rem 0;
      border-bottom: 1px solid var(--border);
      font-size: 0.83rem;
    }
    .trigger-row:last-child { border-bottom: none; }
    .bar-bg { grid-column: 1 / -1; height: 6px; border-radius: 4px; background: #1f2b4d; overflow: hidden; }
    .bar-fill { height: 100%; background: var(--green); }
    .empty { color: var(--muted); font-size: 0.85rem; padding: 0.5rem 0; }

    /* Sticky Live Betslip Bar (safe-area aware) */
    .betslip-bar {
      position: fixed;
      inset-inline: 0;
      inset-block-end: 0;
      z-index: 40;
      background: rgba(18, 26, 48, 0.97);
      border-top: 2px solid var(--accent);
      backdrop-filter: blur(8px);
      padding: 0.7rem 1rem calc(0.7rem + env(safe-area-inset-bottom));
      box-shadow: 0 -10px 30px rgba(0, 0, 0, 0.45);
    }
    .betslip-bar[hidden] { display: none; }
    .betslip-inner {
      max-inline-size: 1460px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.65rem 1rem;
    }
    .slip-picks { display: flex; flex-wrap: wrap; gap: 0.4rem; align-items: center; }
    .slip-pill {
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
      background: var(--surface-alt);
      border: 1px solid #38bdf8;
      border-radius: 999px;
      padding: 0.25rem 0.55rem;
      font-size: 0.78rem;
    }
    .slip-pill button {
      min-block-size: 22px;
      padding: 0 0.35rem;
      border-radius: 999px;
      font-size: 0.75rem;
      border: 0;
      background: rgba(239, 68, 68, 0.22);
      color: #fecaca;
    }
    .slip-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
    .slip-result {
      width: 100%;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
      padding-top: 0.45rem;
      border-top: 1px solid var(--border);
      font-size: 0.84rem;
    }
    .slip-result[hidden] { display: none; }
    .code-box {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 1rem;
      font-weight: 700;
      letter-spacing: 0.06em;
      padding: 0.2rem 0.6rem;
      border-radius: 8px;
      background: #052e16;
      border: 1px solid #22c55e;
      color: #86efac;
    }

    /* Native Modal Dialog (Modern Web Guidance pattern) */
    dialog {
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 1.2rem 1.3rem;
      max-inline-size: min(440px, 92vw);
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.6);
    }
    dialog:modal {
      overscroll-behavior: contain;
    }
    dialog::backdrop {
      background: rgba(5, 9, 20, 0.75);
      backdrop-filter: blur(3px);
      overflow: hidden;
      overscroll-behavior: contain;
    }
    .dialog-actions {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: 0.5rem;
      margin-top: 1rem;
    }

    /* Partite in Coda (Oggi & Domani) */
    .queue-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(265px, 1fr));
      gap: 0.55rem;
      max-block-size: 360px;
      overflow-y: auto;
      padding-right: 0.2rem;
    }
    .queue-item {
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.6rem 0.78rem;
      display: flex;
      flex-direction: column;
      gap: 0.25rem;
    }
    .queue-item.tier1 { border-left: 3px solid var(--accent); }
    .queue-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.4rem;
      font-size: 0.76rem;
    }
    .queue-match { font-weight: 600; font-size: 0.87rem; }
    .queue-league { font-size: 0.76rem; color: var(--muted); }
    .queue-countdown { color: #fde68a; font-weight: 600; }

    /* Box espandibile Giocatori Live (df_sui_1_) */
    details.players-box {
      margin-top: 0.3rem;
      font-size: 0.73rem;
      font-weight: 400;
      color: var(--text);
    }
    details.players-box > summary {
      cursor: pointer;
      color: var(--accent);
      font-weight: 600;
      list-style: none;
    }
    details.players-box > summary::-webkit-details-marker { display: none; }
    .players-detail {
      margin-top: 0.25rem;
      padding: 0.35rem 0.5rem;
      border-radius: 7px;
      background: var(--surface-alt);
      border: 1px solid var(--border);
      display: grid;
      gap: 0.18rem;
      line-height: 1.35;
    }
  </style>
</head>
<body>
  <div id="srStatus" class="sr-only" role="status"></div>

  <header>
    <div class="brand">
      <span id="statusDot" class="dot"></span>
      <span>BAgent Live Radar v2</span>
      <span id="lastScan" class="badge">in avvio...</span>
    </div>
    <div class="controls">
      <button id="btnMute" type="button">🔔 Alert Attivi</button>
      <button id="btnScope" type="button">🎯 Perimetro Tier-1</button>
      <button id="btnSound" type="button" title="Avviso sonoro quando arriva un nuovo alert">🔇 Suono OFF</button>
    </div>
  </header>

  <main>
    <details id="settingsDrawer" class="settings-bar">
      <summary>
        <span>⚙️ Controlli Live (modifica al volo senza SSH)</span>
        <span class="settings-summary-pills" id="settingsSummary">
          <span class="badge">Quota 1.50–2.30</span>
          <span class="badge">Prob ≥ 70%</span>
          <span class="badge">Auto-Book ON</span>
          <span class="badge">Doppia ON</span>
        </span>
      </summary>
      <form id="settingsForm" class="settings-form">
        <label class="field">
          <span>Bankroll €</span>
          <input id="bankrollInput" type="number" min="10" max="100000" step="10" value="200">
        </label>
        <label class="field">
          <span>Quota Min</span>
          <input id="minOddInput" type="number" min="1.05" max="5.00" step="0.05" value="1.50">
        </label>
        <label class="field">
          <span>Quota Max</span>
          <input id="maxOddInput" type="number" min="1.20" max="10.00" step="0.05" value="2.30">
        </label>
        <label class="field">
          <span>Prob Min %</span>
          <input id="minProbInput" type="number" min="40" max="95" step="1" value="70">
        </label>
        <div class="toggle-group">
          <button id="btnAutoBook" type="button" class="good">🎟️ Auto-Book ON</button>
          <button id="btnDoubleToggle" type="button" class="good">⚡ Doppia 5m ON</button>
          <button id="btnSaveSettings" type="submit" class="active">💾 Applica</button>
        </div>
        <span id="settingsFeedback" class="status-toast" aria-live="polite"></span>
      </form>
    </details>

    <div class="kpis">
      <div class="kpi">
        <div class="kpi-label">Partite Live in Scope</div>
        <div class="kpi-val" id="kpiLive">0</div>
        <div class="kpi-sub" id="kpiTotal">0 totali Flashscore</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Hit Rate Diario</div>
        <div class="kpi-val" id="kpiHitRate">0.0%</div>
        <div class="kpi-sub" id="kpiRecord">✅ 0 vinte · ❌ 0 perse · ⏳ 0 pending</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">P&amp;L Reale &amp; ROI</div>
        <div class="kpi-val" id="kpiPnl">+0.00 €</div>
        <div class="kpi-sub" id="kpiRoi">ROI 0.0% · Puntato 0.00 €</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Stake Max (3%) &amp; Filtri</div>
        <div class="kpi-val" id="kpiStake">6.00 €</div>
        <div class="kpi-sub" id="kpiBand">Quota 1.50–2.30 · Prob ≥ 70%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Feed Quote Live Netwin</div>
        <div class="kpi-val" id="kpiNetwin" style="font-size:0.98rem;">—</div>
        <div class="kpi-sub" id="kpiCycles">Ciclo #0</div>
      </div>
    </div>

    <div class="grid-2">
      <section class="panel">
        <div class="panel-head">
          <h2>
            <span>Partite Live Monitorate &amp; Quote Netwin</span>
            <span class="badge" id="liveBadge">0 gare</span>
          </h2>
          <span style="font-size:0.76rem;color:var(--muted);">Clicca una quota per aggiungerla al Carrello Live 1-Click</span>
        </div>
        <div tabindex="0" role="region" aria-labelledby="live-table-caption" class="table-wrapper">
          <table id="liveTable">
            <caption id="live-table-caption">Aggiornamento ogni 8s · Clicca le intestazioni per ordinare per Delta 15', xG, Minuto o Corner</caption>
            <thead>
              <tr>
                <th scope="col">Partita</th>
                <th scope="col" data-type="number" data-col="minute">
                  <button type="button" commandfor="liveTable" command="--sort" aria-description="Ordinabile">
                    Min / Score <span class="sort-ind" aria-hidden="true"></span>
                  </button>
                </th>
                <th scope="col">Tiri (SOT)</th>
                <th scope="col" data-type="number" data-col="corners">
                  <button type="button" commandfor="liveTable" command="--sort" aria-description="Ordinabile">
                    Corner <span class="sort-ind" aria-hidden="true"></span>
                  </button>
                </th>
                <th scope="col" data-type="number" data-col="delta" aria-sort="descending">
                  <button type="button" commandfor="liveTable" command="--sort" aria-description="Ordinabile">
                    Delta 15' <span class="sort-ind" aria-hidden="true"></span>
                  </button>
                </th>
                <th scope="col" data-type="number" data-col="xg">
                  <button type="button" commandfor="liveTable" command="--sort" aria-description="Ordinabile">
                    xG Live <span class="sort-ind" aria-hidden="true"></span>
                  </button>
                </th>
                <th scope="col">Cartellini</th>
                <th scope="col">Quote Netwin (1-Click)</th>
              </tr>
            </thead>
            <tbody id="liveBody">
              <tr><td colspan="8" class="empty">In attesa del primo ciclo di scansione...</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2>
            <span>🔥 Trigger in Avvicinamento (Warmup)</span>
            <span class="badge hot" id="warmupCount">0</span>
          </h2>
        </div>
        <div id="warmupList" class="cards-stack">
          <div class="empty">Nessuna partita in riscaldamento al momento.</div>
        </div>
      </section>
    </div>

    <section class="panel" id="upcomingSection">
      <div class="panel-head">
        <h2>
          <span>🕒 Partite in Coda (Oggi, Domani &amp; Dopodomani)</span>
          <span class="badge" id="upcomingCount">0 in scope</span>
        </h2>
        <div class="filter-bar" role="group" aria-label="Filtri partite in coda" style="margin-bottom:0;">
          <button type="button" class="filter-pill queue-pill active" data-qfilter="ALL">Tutte</button>
          <button type="button" class="filter-pill queue-pill" data-qfilter="OGGI">Oggi</button>
          <button type="button" class="filter-pill queue-pill" data-qfilter="DOMANI">Domani</button>
          <button type="button" class="filter-pill queue-pill" data-qfilter="DOPODOMANI">Dopodomani</button>
        </div>
      </div>
      <div id="upcomingList" class="queue-grid">
        <div class="empty">Caricamento prossime partite in programma...</div>
      </div>
    </section>

    <div class="grid-2">
      <section class="panel">
        <div class="panel-head">
          <h2>
            <span>📡 Diario Alert &amp; Prenotazioni</span>
            <span class="badge" id="alertsCount">0</span>
          </h2>
          <button id="btnOpenReset" type="button" class="ghost">🗄️ Archivia &amp; Azzera</button>
        </div>
        <div class="filter-bar" role="group" aria-label="Filtri diario alert">
          <button type="button" class="filter-pill active" data-filter="ALL">Tutti</button>
          <button type="button" class="filter-pill" data-filter="WON">✅ Vinti</button>
          <button type="button" class="filter-pill" data-filter="LOST">❌ Persi</button>
          <button type="button" class="filter-pill" data-filter="PENDING">⏳ Pending</button>
          <button type="button" class="filter-pill" data-filter="DOUBLES">🎟️ Doppie</button>
        </div>
        <div id="alertsList" class="cards-stack">
          <div class="empty">Nessun alert registrato nel diario.</div>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <h2>
            <span>📊 Hit Rate &amp; P&amp;L per Singolo Trigger</span>
            <span class="badge">Storico Reale</span>
          </h2>
        </div>
        <div id="triggerStats">
          <div class="empty">Ancora nessun esito chiuso a fine partita.</div>
        </div>
      </section>
    </div>
  </main>

  <!-- Carrello Schedina Rapida Live (Singola / Doppia / Multipla 1-Click) -->
  <aside id="betslipBar" class="betslip-bar" hidden aria-label="Schedina rapida live Netwin">
    <div class="betslip-inner">
      <div class="slip-picks" id="slipPicks"></div>
      <div class="slip-actions">
        <span class="badge" id="slipTotalOdd">Quota: 1.00</span>
        <label style="font-size:0.78rem;color:var(--muted);display:inline-flex;align-items:center;gap:0.35rem;">
          Stake €
          <input id="slipStakeInput" type="number" min="2" step="1" value="4" style="width:70px;">
        </label>
        <button id="btnBookSlip" type="button" class="good">🎟️ Genera Codice Netwin</button>
        <button id="btnClearSlip" type="button" class="ghost">Svuota</button>
      </div>
      <div id="slipResult" class="slip-result" hidden></div>
    </div>
  </aside>

  <!-- Dialog Nativo di Conferma Archiviazione & Reset Giornata -->
  <dialog id="resetDialog" aria-labelledby="reset-title">
    <h3 id="reset-title" style="margin:0 0 0.5rem;">Archivia e azzera la giornata?</h3>
    <p style="margin:0;font-size:0.88rem;color:var(--muted);">
      Tutti gli alert correnti del diario verranno salvati in un file di backup dentro
      <code>data/archive/</code> e i contatori giornalieri ripartiranno da zero.
    </p>
    <form method="dialog" class="dialog-actions">
      <button type="submit" value="cancel" autofocus>Annulla</button>
      <button type="submit" value="confirm" class="danger">🗄️ Conferma Archivia &amp; Azzera</button>
    </form>
  </dialog>

  <script>
    function esc(s) {
      return String(s ?? "").replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      })[c]);
    }

    function announce(msg) {
      const el = document.getElementById("srStatus");
      if (el) el.textContent = msg;
    }

    async function copyText(text, btn) {
      const val = String(text || "").trim();
      if (!val) return;
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(val);
        } else {
          const ta = document.createElement("textarea");
          ta.value = val;
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          ta.remove();
        }
        announce("Codice " + val + " copiato negli appunti");
        if (btn) {
          const orig = btn.textContent;
          btn.textContent = "✅ Copiato!";
          setTimeout(() => { btn.textContent = orig; }, 1600);
        }
      } catch (e) {
        console.error("Copy error:", e);
      }
    }

    // Web Audio beep leggero per nuovi alert (zero file esterni)
    let soundEnabled = localStorage.getItem("bagent_radar_sound") === "1";
    let audioCtx = null;
    function playAlertBeep() {
      if (!soundEnabled) return;
      try {
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return;
        if (!audioCtx) audioCtx = new Ctx();
        if (audioCtx.state === "suspended") audioCtx.resume();
        const now = audioCtx.currentTime;
        [880, 1175].forEach((freq, i) => {
          const osc = audioCtx.createOscillator();
          const gain = audioCtx.createGain();
          osc.type = "sine";
          osc.frequency.setValueAtTime(freq, now + i * 0.14);
          gain.gain.setValueAtTime(0.08, now + i * 0.14);
          gain.gain.exponentialRampToValueAtTime(0.001, now + i * 0.14 + 0.13);
          osc.connect(gain);
          gain.connect(audioCtx.destination);
          osc.start(now + i * 0.14);
          osc.stop(now + i * 0.14 + 0.14);
        });
      } catch (e) {}
    }

    function updateSoundButton() {
      const btn = document.getElementById("btnSound");
      btn.textContent = soundEnabled ? "🔊 Suono ON" : "🔇 Suono OFF";
      btn.className = soundEnabled ? "good" : "";
    }
    updateSoundButton();

    document.getElementById("btnSound").addEventListener("click", () => {
      soundEnabled = !soundEnabled;
      localStorage.setItem("bagent_radar_sound", soundEnabled ? "1" : "0");
      updateSoundButton();
      if (soundEnabled) playAlertBeep();
    });

    let currentState = null;
    let activeFilter = "ALL";
    let sortCol = "delta";
    let sortDir = "descending";
    let knownAlertIds = null;
    // Carrello manuale: Map<match_key, {match_key, match_name, market_key, odd}>
    const betslip = new Map();

    async function sendControl(payload, feedbackText) {
      const res = await fetch("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      const fb = document.getElementById("settingsFeedback");
      if (data.ok && feedbackText) {
        fb.style.color = "#86efac";
        fb.textContent = feedbackText;
        announce(feedbackText);
        setTimeout(() => { if (fb.textContent === feedbackText) fb.textContent = ""; }, 3000);
      } else if (!data.ok) {
        fb.style.color = "#fca5a5";
        fb.textContent = "Errore: " + (data.error || "valore non valido");
      }
      await refresh();
    }

    document.getElementById("btnMute").addEventListener("click", () => {
      if (!currentState) return;
      sendControl({ muted: !currentState.muted });
    });
    document.getElementById("btnScope").addEventListener("click", () => {
      if (!currentState) return;
      sendControl({ all_leagues: !currentState.all_leagues });
    });
    document.getElementById("btnAutoBook").addEventListener("click", () => {
      if (!currentState) return;
      sendControl({ auto_book: !currentState.auto_book }, "Auto-Book aggiornato");
    });
    document.getElementById("btnDoubleToggle").addEventListener("click", () => {
      if (!currentState) return;
      sendControl({ live_double_enabled: !currentState.live_double_enabled }, "Doppia Live aggiornata");
    });
    document.getElementById("settingsForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const bankroll = parseFloat(document.getElementById("bankrollInput").value);
      const minOdd = parseFloat(document.getElementById("minOddInput").value);
      const maxOdd = parseFloat(document.getElementById("maxOddInput").value);
      const minProb = parseFloat(document.getElementById("minProbInput").value);
      const payload = {};
      if (bankroll >= 10) payload.bankroll_eur = bankroll;
      if (minOdd >= 1.05) payload.min_odd = minOdd;
      if (maxOdd >= 1.20) payload.max_odd = maxOdd;
      if (minProb >= 40 && minProb <= 95) payload.min_prob_pct = minProb;
      sendControl(payload, "✅ Controlli salvati (attivi dal prossimo ciclo)");
    });

    // Ordinamento Tabella Live (Invoker command API + fallback listener)
    const liveTable = document.getElementById("liveTable");
    function handleTableSort(triggerBtn) {
      const th = triggerBtn.closest("th");
      if (!th || !th.dataset.col) return;
      const col = th.dataset.col;
      if (sortCol === col) {
        sortDir = (sortDir === "descending") ? "ascending" : "descending";
      } else {
        sortCol = col;
        sortDir = "descending";
      }
      liveTable.querySelectorAll("thead th[aria-sort]").forEach(h => h.removeAttribute("aria-sort"));
      th.setAttribute("aria-sort", sortDir);
      announce(`Tabella ordinata per ${th.textContent.trim()} (${sortDir === "descending" ? "decrescente" : "crescente"})`);
      if (currentState) renderLiveTable(currentState);
    }

    liveTable.addEventListener("command", (e) => {
      if (e.command === "--sort" && e.source) {
        handleTableSort(e.source);
      }
    });
    if (!("commandForElement" in HTMLButtonElement.prototype)) {
      liveTable.querySelectorAll('button[command="--sort"]').forEach(btn => {
        btn.addEventListener("click", () => handleTableSort(btn));
      });
    }

    // Filtri Diario
    document.querySelectorAll(".filter-pill[data-filter]").forEach(btn => {
      btn.addEventListener("click", () => {
        activeFilter = btn.dataset.filter || "ALL";
        document.querySelectorAll(".filter-pill[data-filter]").forEach(b => b.classList.toggle("active", b === btn));
        if (currentState) renderAlerts(currentState);
      });
    });

    // Filtri Partite in Coda (Tutte / Oggi / Domani)
    let queueFilter = "ALL";
    document.querySelectorAll(".queue-pill[data-qfilter]").forEach(btn => {
      btn.addEventListener("click", () => {
        queueFilter = btn.dataset.qfilter || "ALL";
        document.querySelectorAll(".queue-pill[data-qfilter]").forEach(b => b.classList.toggle("active", b === btn));
        if (currentState) renderUpcomingQueue(currentState);
      });
    });

    // Dialog Nativo Reset & Archivia Giornata
    const resetDialog = document.getElementById("resetDialog");
    document.getElementById("btnOpenReset").addEventListener("click", () => {
      resetDialog.returnValue = "";
      resetDialog.showModal();
    });
    resetDialog.addEventListener("close", async () => {
      const choice = resetDialog.returnValue;
      resetDialog.returnValue = "";
      if (choice === "confirm") {
        try {
          const res = await fetch("/api/reset-journal", { method: "POST" });
          const data = await res.json();
          if (data.ok) {
            announce("Diario archiviato e azzerato");
            knownAlertIds = new Set();
            await refresh();
          }
        } catch (err) {
          console.error("Reset journal error:", err);
        }
      }
    });

    // Carrello Live 1-Click
    function togglePick(matchKey, matchName, marketKey, odd) {
      if (!matchKey || !marketKey) return;
      const existing = betslip.get(matchKey);
      if (existing && existing.market_key === marketKey) {
        betslip.delete(matchKey);
      } else {
        if (!existing && betslip.size >= 4) {
          const resEl = document.getElementById("slipResult");
          resEl.hidden = false;
          resEl.innerHTML = '<span style="color:#fca5a5;">⚠️ Max 4 selezioni per schedina live.</span>';
          return;
        }
        betslip.set(matchKey, { match_key: matchKey, match_name: matchName, market_key: marketKey, odd: Number(odd) });
      }
      document.getElementById("slipResult").hidden = true;
      renderBetslip();
      if (currentState) renderLiveTable(currentState);
    }

    function renderBetslip() {
      const bar = document.getElementById("betslipBar");
      const picksEl = document.getElementById("slipPicks");
      if (betslip.size === 0) {
        bar.hidden = true;
        return;
      }
      bar.hidden = false;
      let mult = 1.0;
      const pills = [];
      for (const [mk, p] of betslip.entries()) {
        mult *= p.odd;
        pills.push(`
          <span class="slip-pill">
            <span><strong>${esc(p.match_name)}</strong> · ${esc(p.market_key)} @${p.odd.toFixed(2)}</span>
            <button type="button" data-remove-key="${esc(mk)}" aria-label="Rimuovi ${esc(p.match_name)}">×</button>
          </span>
        `);
      }
      picksEl.innerHTML = pills.join("");
      picksEl.querySelectorAll("button[data-remove-key]").forEach(btn => {
        btn.addEventListener("click", () => {
          betslip.delete(btn.dataset.removeKey);
          renderBetslip();
          if (currentState) renderLiveTable(currentState);
        });
      });
      const labelType = betslip.size === 1 ? "Singola" : (betslip.size === 2 ? "Doppia" : `Multipla (${betslip.size})`);
      document.getElementById("slipTotalOdd").textContent = `${labelType} · @${mult.toFixed(2)}`;
    }

    document.getElementById("btnClearSlip").addEventListener("click", () => {
      betslip.clear();
      document.getElementById("slipResult").hidden = true;
      renderBetslip();
      if (currentState) renderLiveTable(currentState);
    });

    document.getElementById("btnBookSlip").addEventListener("click", async () => {
      if (betslip.size === 0) return;
      const btn = document.getElementById("btnBookSlip");
      const resEl = document.getElementById("slipResult");
      const stake = parseFloat(document.getElementById("slipStakeInput").value) || 4;
      btn.disabled = true;
      btn.textContent = "⏳ Prenotazione...";
      resEl.hidden = true;
      try {
        const items = Array.from(betslip.values()).map(p => ({
          match_key: p.match_key,
          market_key: p.market_key
        }));
        const resp = await fetch("/api/book", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ items, stake_eur: stake })
        });
        const data = await resp.json();
        resEl.hidden = false;
        if (data.ok && data.code) {
          resEl.innerHTML = `
            <span>✅ Codice Netwin pronto:</span>
            <span class="code-box">${esc(data.code)}</span>
            <span class="badge">@${Number(data.total_odd || 0).toFixed(2)} · ${Number(data.stake_eur || stake).toFixed(2)} €</span>
            <button type="button" class="btn-copy" id="btnCopyManualCode">📋 Copia Codice</button>
            <a class="netwin-link" href="https://www.netwin.it/scommesse-live" target="_blank" rel="noopener">Apri Netwin Live ↗</a>
          `;
          document.getElementById("btnCopyManualCode").addEventListener("click", (e) => copyText(data.code, e.currentTarget));
          announce("Codice Netwin generato: " + data.code);
        } else {
          resEl.innerHTML = `<span style="color:#fca5a5;">❌ Prenotazione non riuscita: ${esc(data.error || "mercato sospeso o quota cambiata")}</span>`;
        }
      } catch (err) {
        resEl.hidden = false;
        resEl.innerHTML = `<span style="color:#fca5a5;">❌ Errore rete: ${esc(err)}</span>`;
      } finally {
        btn.disabled = false;
        btn.textContent = "🎟️ Genera Codice Netwin";
      }
    });

    function getSortMetric(m, col) {
      if (col === "minute") return Number(m.minute || 0);
      if (col === "corners") return Number(m.corners_total_num ?? ((m.home_corners || 0) + (m.away_corners || 0)));
      if (col === "xg") return Number(m.xg_total_num ?? -1);
      // default delta
      return (m.delta_shots == null) ? -1 : Number(m.delta_shots);
    }

    const openPlayerBoxes = new Set();

    function renderLiveTable(d) {
      document.getElementById("liveBadge").textContent = d.live_matches.length + " gare";
      const liveBody = document.getElementById("liveBody");
      if (!d.live_matches.length) {
        liveBody.innerHTML = '<tr><td colspan="8" class="empty">Nessuna partita live in scope al momento.</td></tr>';
        return;
      }
      const sorted = [...d.live_matches].sort((a, b) => {
        const va = getSortMetric(a, sortCol);
        const vb = getSortMetric(b, sortCol);
        if (va === vb) return (b.minute || 0) - (a.minute || 0);
        return sortDir === "ascending" ? (va - vb) : (vb - va);
      });

      liveBody.innerHTML = sorted.map(m => {
        const ds = m.delta_shots;
        const dc = m.delta_corners;
        const pct = ds == null ? 0 : Math.min(100, ds * 14);
        const deltaHtml = ds == null
          ? '<span style="color:var(--muted)">raccolta...</span>'
          : `<span class="delta-bar"><strong>+${ds}t</strong>${dc != null ? ` / +${dc}c` : ""}<span class="meter"><span class="${ds >= 5 ? 'high' : ''}" style="width:${pct}%"></span></span></span>`;
        const redBadge = (m.home_reds || m.away_reds) ? ` 🟥${m.home_reds}-${m.away_reds}` : "";

        const inc = m.incidents || {};
        const scorers = inc.scorers || [];
        const booked = inc.booked_on_pitch || [];
        const reds = inc.red_cards || [];
        const injuries = inc.injuries || [];
        const refTxt = inc.referee ? ` · 🧑‍⚖️ ${esc(inc.referee)}` : "";
        let playersHtml = "";
        if (scorers.length || booked.length || reds.length || injuries.length) {
          const isOpen = openPlayerBoxes.has(m.fixture_id) ? " open" : "";
          const summaryBits = [];
          if (scorers.length) summaryBits.push(`⚽ ${scorers.length}`);
          if (booked.length) summaryBits.push(`🟨 ${booked.length} in campo`);
          if (reds.length) summaryBits.push(`🟥 ${reds.length}`);
          if (injuries.length) summaryBits.push(`🚑 ${injuries.length}`);
          const detailLines = [];
          if (scorers.length) {
            const sTxt = scorers.map(s => `${esc(s.minute)} ${esc(s.player)}${s.assist ? ` (${esc(s.assist)})` : ""}`).join(", ");
            detailLines.push(`<div><strong>⚽ Gol:</strong> ${sTxt}</div>`);
          }
          if (booked.length) {
            const bTxt = booked.map(b => `${esc(b.minute)} ${esc(b.player)}`).join(", ");
            detailLines.push(`<div style="color:#fde68a;"><strong>🟨 Ammoniti in campo:</strong> ${bTxt}</div>`);
          }
          if (reds.length) {
            const rTxt = reds.map(r => `${esc(r.minute)} ${esc(r.player)}`).join(", ");
            detailLines.push(`<div style="color:#fca5a5;"><strong>🟥 Espulsi:</strong> ${rTxt}</div>`);
          }
          if (injuries.length) {
            const iTxt = injuries.map(i => `${esc(i.minute)} ${esc(i.out)} → ${esc(i.in)}`).join(", ");
            detailLines.push(`<div style="color:#fdba74;"><strong>🚑 Infortuni:</strong> ${iTxt}</div>`);
          }
          playersHtml = `<details class="players-box" data-fid="${esc(m.fixture_id)}"${isOpen}><summary>👤 Giocatori (${summaryBits.join(" · ")})</summary><div class="players-detail">${detailLines.join("")}</div></details>`;
        }

        let oddsHtml = '<span style="color:var(--muted);font-size:0.78rem;">—</span>';
        if (m.netwin_suspended) {
          oddsHtml = '<span class="badge warn" style="color:#fde68a;">⏸ Sospesa</span>';
        } else if (m.netwin_markets && m.netwin_markets.length) {
          const picked = betslip.get(m.netwin_match_key);
          oddsHtml = '<div class="odds-chips">' + m.netwin_markets.map(o => {
            const isSel = picked && picked.market_key === o.key;
            const inBand = o.odd >= d.min_odd && o.odd <= d.max_odd;
            const cls = `odd-chip${inBand ? ' in-band' : ''}${isSel ? ' selected' : ''}`;
            const disabledAttr = o.bookable ? '' : ' disabled title="Quota solo informativa"';
            return `<button type="button" class="${cls}" data-mk="${esc(m.netwin_match_key)}" data-mn="${esc(m.match_name)}" data-mkt="${esc(o.key)}" data-odd="${o.odd}"${disabledAttr}>${esc(o.key)}<span class="q">@${o.odd.toFixed(2)}</span></button>`;
          }).join("") + '</div>';
        }

        return `<tr>
          <th scope="row">${esc(m.match_name)}<div style="font-size:0.73rem;color:var(--muted);font-weight:400">${esc(m.league)}${refTxt}</div>${playersHtml}</th>
          <td data-value="${m.minute}"><strong>${m.minute}'</strong> · ${esc(m.score)}</td>
          <td>${m.home_shots}-${m.away_shots} (${m.home_sot}-${m.away_sot})</td>
          <td data-value="${m.corners_total_num}">${m.home_corners}-${m.away_corners}</td>
          <td data-value="${ds == null ? -1 : ds}">${deltaHtml}</td>
          <td data-value="${m.xg_total_num}">${m.xg_str}</td>
          <td>${m.home_yellows}-${m.away_yellows}${redBadge}</td>
          <td class="odds-cell">${oddsHtml}</td>
        </tr>`;
      }).join("");

      liveBody.querySelectorAll("details.players-box").forEach(det => {
        det.addEventListener("toggle", () => {
          const fid = det.dataset.fid;
          if (!fid) return;
          if (det.open) openPlayerBoxes.add(fid);
          else openPlayerBoxes.delete(fid);
        });
      });

      liveBody.querySelectorAll("button.odd-chip:not(:disabled)").forEach(btn => {
        btn.addEventListener("click", () => {
          togglePick(btn.dataset.mk, btn.dataset.mn, btn.dataset.mkt, parseFloat(btn.dataset.odd));
        });
      });
    }

    function renderAlerts(d) {
      const all = d.journal_recent || [];
      const filtered = all.filter(a => {
        if (activeFilter === "ALL") return true;
        if (activeFilter === "DOUBLES") return a.trigger_code === "LIVE_DOUBLE_PAIR";
        return String(a.status || "PENDING").toUpperCase() === activeFilter;
      });
      document.getElementById("alertsCount").textContent = `${filtered.length}/${all.length}`;
      const aEl = document.getElementById("alertsList");
      if (!filtered.length) {
        aEl.innerHTML = '<div class="empty">Nessun alert per questo filtro.</div>';
        return;
      }
      aEl.innerHTML = filtered.map(a => {
        const st = String(a.status || "PENDING").toLowerCase();
        const stCls = st === "won" ? "won" : (st === "lost" ? "lost" : (st === "info" ? "info" : "pending"));
        const fin = a.final_score ? ` → FT ${esc(a.final_score)}` : "";
        const oddTxt = a.live_odd ? ` · @${Number(a.live_odd).toFixed(2)}` : "";
        const codeHtml = a.booking_code
          ? `<button type="button" class="btn-copy" data-copy-code="${esc(a.booking_code)}">🎟️ ${esc(a.booking_code)} · 📋 Copia</button>
             <a class="netwin-link" href="https://www.netwin.it/scommesse-live" target="_blank" rel="noopener">Netwin ↗</a>`
          : "";
        return `
          <div class="card">
            <div class="card-top">
              <span>${esc(a.title || a.trigger_code)} — ${esc(a.match_name)}</span>
              <span class="badge ${stCls}">${esc(a.status)}${fin}</span>
            </div>
            <div class="card-meta">${a.minute_at_alert}' (${esc(a.score_at_alert)}) · ${esc(a.league)} · Prob. ${Number(a.estimated_probability_pct || 0).toFixed(1)}%${oddTxt}</div>
            <div class="card-mkts">
              ${codeHtml}
              ${(a.recommended_markets || []).map(mk => `<span class="badge">${esc(mk)}</span>`).join("")}
            </div>
          </div>
        `;
      }).join("");

      aEl.querySelectorAll("button[data-copy-code]").forEach(btn => {
        btn.addEventListener("click", () => copyText(btn.dataset.copyCode, btn));
      });
    }

    async function refresh() {
      try {
        const res = await fetch("/api/state", { cache: "no-store" });
        const d = await res.json();
        currentState = d;

        // Rilevazione nuovi alert per avviso sonoro
        const currentIds = new Set((d.journal_recent || []).map(a => a.alert_id || (a.fixture_id + a.trigger_code + a.minute_at_alert)));
        if (knownAlertIds !== null) {
          let hasNew = false;
          for (const id of currentIds) {
            if (!knownAlertIds.has(id)) { hasNew = true; break; }
          }
          if (hasNew) playAlertBeep();
        }
        knownAlertIds = currentIds;

        const dot = document.getElementById("statusDot");
        dot.className = d.muted ? "dot muted" : "dot";
        document.getElementById("lastScan").textContent = d.last_scan_at ? ("Agg. " + d.last_scan_at) : "Attivo";

        const btnMute = document.getElementById("btnMute");
        btnMute.textContent = d.muted ? "🔇 Silenziato" : "🔔 Alert Attivi";
        btnMute.className = d.muted ? "warn" : "";

        const btnScope = document.getElementById("btnScope");
        btnScope.textContent = d.all_leagues ? "🌍 Tutte le Leghe" : "🎯 Perimetro Tier-1";
        btnScope.className = d.all_leagues ? "active" : "";

        const btnAuto = document.getElementById("btnAutoBook");
        btnAuto.textContent = d.auto_book ? "🎟️ Auto-Book ON" : "🎟️ Auto-Book OFF";
        btnAuto.className = d.auto_book ? "good" : "";

        const btnDbl = document.getElementById("btnDoubleToggle");
        btnDbl.textContent = d.live_double_enabled ? "⚡ Doppia 5m ON" : "⚡ Doppia 5m OFF";
        btnDbl.className = d.live_double_enabled ? "good" : "";

        document.getElementById("settingsSummary").innerHTML = `
          <span class="badge">Quota ${d.min_odd.toFixed(2)}–${d.max_odd.toFixed(2)}</span>
          <span class="badge">Prob ≥ ${Math.round(d.min_prob_pct)}%</span>
          <span class="badge">${d.auto_book ? "Auto-Book ON" : "Auto-Book OFF"}</span>
          <span class="badge">${d.live_double_enabled ? "Doppia ON" : "Doppia OFF"}</span>
        `;

        const activeEl = document.activeElement;
        if (activeEl !== document.getElementById("bankrollInput")) {
          document.getElementById("bankrollInput").value = Math.round(d.bankroll_eur);
        }
        if (activeEl !== document.getElementById("minOddInput")) {
          document.getElementById("minOddInput").value = d.min_odd.toFixed(2);
        }
        if (activeEl !== document.getElementById("maxOddInput")) {
          document.getElementById("maxOddInput").value = d.max_odd.toFixed(2);
        }
        if (activeEl !== document.getElementById("minProbInput")) {
          document.getElementById("minProbInput").value = Math.round(d.min_prob_pct);
        }
        if (activeEl !== document.getElementById("slipStakeInput") && betslip.size === 0) {
          document.getElementById("slipStakeInput").value = Math.max(2, Math.round(d.bankroll_eur * 0.02));
        }

        // KPI
        document.getElementById("kpiLive").textContent = d.live_matches.length;
        const totUp = Number(d.total_upcoming_flashscore || 0);
        document.getElementById("kpiTotal").textContent =
          `${d.total_live_flashscore} live · ${totUp} in coda su Flashscore`;
        document.getElementById("kpiHitRate").textContent = d.stats.hit_rate_pct.toFixed(1) + "%";
        document.getElementById("kpiRecord").textContent =
          `✅ ${d.stats.won} · ❌ ${d.stats.lost} · ⏳ ${d.stats.pending} · ⚡ ${d.stats.doubles || 0} doppie`;

        const pnl = Number(d.stats.pnl_eur || 0);
        const roi = Number(d.stats.roi_pct || 0);
        const staked = Number(d.stats.total_staked_eur || 0);
        const pnlEl = document.getElementById("kpiPnl");
        pnlEl.textContent = `${pnl >= 0 ? "+" : ""}${pnl.toFixed(2)} €`;
        pnlEl.className = "kpi-val " + (pnl > 0 ? "pos" : (pnl < 0 ? "neg" : ""));
        document.getElementById("kpiRoi").textContent =
          `ROI ${roi >= 0 ? "+" : ""}${roi.toFixed(1)}% · Puntato ${staked.toFixed(2)} €`;

        document.getElementById("kpiStake").textContent = (d.bankroll_eur * 0.03).toFixed(2) + " €";
        document.getElementById("kpiBand").textContent =
          `Quota ${d.min_odd.toFixed(2)}–${d.max_odd.toFixed(2)} · Prob ≥ ${Math.round(d.min_prob_pct)}%`;
        document.getElementById("kpiNetwin").textContent = d.netwin_status;
        document.getElementById("kpiCycles").textContent = "Ciclo #" + d.cycle_count;

        // Aggiorna quote nel carrello se presenti nel feed live aggiornato
        for (const m of d.live_matches) {
          if (m.netwin_match_key && betslip.has(m.netwin_match_key)) {
            const p = betslip.get(m.netwin_match_key);
            const found = (m.netwin_markets || []).find(o => o.key === p.market_key);
            if (found) p.odd = Number(found.odd);
          }
        }
        renderBetslip();

        renderLiveTable(d);

        // Warmup
        document.getElementById("warmupCount").textContent = d.warmup_signals.length;
        const wEl = document.getElementById("warmupList");
        if (!d.warmup_signals.length) {
          wEl.innerHTML = '<div class="empty">Nessuna partita vicina alla soglia trigger.</div>';
        } else {
          wEl.innerHTML = d.warmup_signals.map(w => `
            <div class="card">
              <div class="card-top">
                <span>${esc(w.match_name)} (${w.minute}' · ${esc(w.score)})</span>
                <span class="badge hot">Heat ${w.heat}%</span>
              </div>
              <div class="card-meta">${esc(w.league)} · ${esc(w.reason)}</div>
            </div>
          `).join("");
        }

        renderUpcomingQueue(d);
        renderAlerts(d);

        // Hit Rate & P&L per trigger
        const tEl = document.getElementById("triggerStats");
        const entries = Object.entries(d.stats.by_trigger || {});
        if (!entries.length) {
          tEl.innerHTML = '<div class="empty">Ancora nessun trigger registrato nello storico.</div>';
        } else {
          tEl.innerHTML = entries.map(([code, b]) => {
            const bpnl = Number(b.pnl_eur || 0);
            const pnlColor = bpnl > 0 ? "#86efac" : (bpnl < 0 ? "#fca5a5" : "var(--muted)");
            return `
              <div class="trigger-row">
                <div><strong>${esc(code)}</strong> <span style="color:var(--muted)">(✅${b.won} · ❌${b.lost} · ⏳${b.pending})</span></div>
                <div><strong>${b.hit_rate_pct.toFixed(1)}%</strong> · <span style="color:${pnlColor}">${bpnl >= 0 ? "+" : ""}${bpnl.toFixed(2)} €</span></div>
                <div class="bar-bg"><div class="bar-fill" style="width:${Math.min(100, b.hit_rate_pct)}%"></div></div>
              </div>
            `;
          }).join("");
        }
      } catch (err) {
        console.error("Dashboard refresh error:", err);
      }
    }

    function formatCountdown(mins) {
      const m = Math.max(0, Number(mins || 0));
      if (m <= 1) return "al via!";
      if (m < 60) return `tra ${m}m`;
      const h = Math.floor(m / 60);
      const rem = m % 60;
      return rem > 0 ? `tra ${h}h ${rem}m` : `tra ${h}h`;
    }

    function renderUpcomingQueue(d) {
      const list = d.upcoming_matches || [];
      const totAll = Number(d.total_upcoming_flashscore || 0);
      const filtered = list.filter(u => {
        if (queueFilter === "ALL") return true;
        return String(u.day_bucket || "").toUpperCase() === queueFilter;
      });
      document.getElementById("upcomingCount").textContent =
        `${filtered.length} in scope / ${totAll} totali`;
      const qEl = document.getElementById("upcomingList");
      if (!filtered.length) {
        const showAllBtn = (!d.all_leagues && totAll > 0)
          ? ` <button type="button" id="btnShowAllFromQueue" class="active" style="margin-left:0.4rem;">🌍 Mostra tutte le ${totAll} gare in coda</button>`
          : "";
        qEl.innerHTML = `<div class="empty" style="grid-column:1/-1;">Nessuna partita in coda per questo filtro (${d.all_leagues ? "Tutte le Leghe" : "Perimetro Tier-1"}).${showAllBtn}</div>`;
        const b = document.getElementById("btnShowAllFromQueue");
        if (b) b.addEventListener("click", () => sendControl({ all_leagues: true }));
        return;
      }
      qEl.innerHTML = filtered.map(u => {
        const tierBadge = u.in_perimeter
          ? '<span class="badge" style="color:#86efac;border-color:#166534;">Tier-1</span>'
          : '<span class="badge" style="color:var(--muted);">Extra</span>';
        const dayTxt = u.day_label || u.day_bucket || "";
        const dayBadge = u.day_bucket === "OGGI"
          ? '<span class="badge pending">OGGI</span>'
          : `<span class="badge">${esc(dayTxt)}</span>`;
        return `
          <div class="queue-item${u.in_perimeter ? ' tier1' : ''}">
            <div class="queue-top">
              <span>${dayBadge} <strong>${esc(u.kickoff_time)}</strong></span>
              <span class="queue-countdown">${formatCountdown(u.minutes_to_kickoff)}</span>
            </div>
            <div class="queue-match">${esc(u.match_name)}</div>
            <div class="queue-top">
              <span class="queue-league">${esc(u.league)}</span>
              ${tierBadge}
            </div>
          </div>
        `;
      }).join("");
    }

    refresh();
    setInterval(refresh, 8000);
  </script>
</body>
</html>
"""


def build_dashboard_state_payload(state: RadarRuntimeState, journal: RadarJournal) -> Dict[str, Any]:
    """Serializza stato live, quote Netwin per match, coda 3 giorni, warmup, diario recente, Hit Rate e P&L per GET /api/state."""
    live_book = state.live_odds_book or {}
    live_matches = []
    for s in state.live_in_scope:
        d_s = (
            (s.recent_shots_home or 0) + (s.recent_shots_away or 0)
            if (s.recent_shots_home is not None or s.recent_shots_away is not None)
            else None
        )
        d_c = (
            (s.recent_corners_home or 0) + (s.recent_corners_away or 0)
            if (s.recent_corners_home is not None or s.recent_corners_away is not None)
            else None
        )
        xg_total = (
            round(float(s.xg_home) + float(s.xg_away), 2)
            if (s.xg_home is not None and s.xg_away is not None)
            else -1.0
        )
        xg_str = (
            f"{s.xg_home:.2f}-{s.xg_away:.2f}"
            if (s.xg_home is not None and s.xg_away is not None)
            else "—"
        )
        nw_key, nw_entry = _lookup_live_match_with_key(s.home_team, s.away_team, live_book)
        nw_markets = _extract_netwin_markets_for_ui(nw_entry, limit=6)

        live_matches.append(
            {
                "fixture_id": s.fixture_id,
                "match_name": s.match_name,
                "home_team": s.home_team,
                "away_team": s.away_team,
                "league": s.league,
                "minute": s.minute,
                "score": f"{s.home_goals}-{s.away_goals}",
                "home_shots": s.home_shots,
                "away_shots": s.away_shots,
                "home_sot": s.home_shots_on_target,
                "away_sot": s.away_shots_on_target,
                "home_corners": s.home_corners,
                "away_corners": s.away_corners,
                "corners_total_num": s.home_corners + s.away_corners,
                "delta_shots": d_s,
                "delta_corners": d_c,
                "xg_str": xg_str,
                "xg_total_num": xg_total,
                "home_yellows": s.home_yellow_cards,
                "away_yellows": s.away_yellow_cards,
                "home_reds": s.home_red_cards,
                "away_reds": s.away_red_cards,
                "netwin_match_key": nw_key,
                "netwin_suspended": bool(nw_entry.suspended) if nw_entry is not None else False,
                "netwin_markets": nw_markets,
                "incidents": s.incidents or {},
            }
        )

    now_ts = int(time.time())
    upcoming_raw = state.upcoming_queue or []
    upcoming_perimeter_count = sum(1 for u in upcoming_raw if u.get("in_perimeter"))
    upcoming_matches: List[Dict[str, Any]] = []
    for u in upcoming_raw:
        if not state.all_leagues and not u.get("in_perimeter", False):
            continue
        ko_ts = int(u.get("kickoff_ts") or 0)
        if ko_ts > 0 and ko_ts < (now_ts - 300):
            continue
        item = dict(u)
        if ko_ts > 0:
            item["minutes_to_kickoff"] = max(0, (ko_ts - now_ts) // 60)
        upcoming_matches.append(item)
        if len(upcoming_matches) >= 80:
            break

    recent_journal = list(reversed(journal.records[-50:]))
    return {
        "muted": state.muted,
        "all_leagues": state.all_leagues,
        "strict_odds": state.strict_odds,
        "bankroll_eur": state.bankroll_eur,
        "min_odd": state.min_odd,
        "max_odd": state.max_odd,
        "min_prob_pct": state.min_prob_pct,
        "auto_book": state.auto_book,
        "live_double_enabled": state.live_double_enabled,
        "cycle_count": state.cycle_count,
        "last_scan_at": state.last_scan_at,
        "netwin_status": state.netwin_status,
        "total_live_flashscore": state.total_live_flashscore,
        "live_matches": live_matches,
        "upcoming_matches": upcoming_matches,
        "upcoming_perimeter_count": upcoming_perimeter_count,
        "total_upcoming_flashscore": state.total_upcoming_flashscore or len(upcoming_raw),
        "warmup_signals": state.warmup_signals,
        "journal_recent": recent_journal,
        "stats": journal.compute_hit_rate_stats(state.bankroll_eur),
    }


def start_dashboard_server(
    state: RadarRuntimeState,
    journal: RadarJournal,
    host: str = "0.0.0.0",
    port: int = 8765,
    auth_user: Optional[str] = None,
    auth_pass: Optional[str] = None,
    book_fn: Optional[Callable[..., Tuple[Optional[str], float, str]]] = None,
) -> ThreadingHTTPServer:
    """Avvia il server web della dashboard live in un thread daemon in background.

    Se `auth_pass` (o la variabile d'ambiente `RADAR_DASHBOARD_PASS`) è valorizzata,
    protegge automaticamente tutte le route con HTTP Basic Auth (ideale su VPS pubblico).
    """
    eff_pass = (auth_pass if auth_pass is not None else os.getenv("RADAR_DASHBOARD_PASS", "")).strip()
    eff_user = (auth_user if auth_user is not None else os.getenv("RADAR_DASHBOARD_USER", "bagent")).strip() or "bagent"
    expected_token = (
        base64.b64encode(f"{eff_user}:{eff_pass}".encode("utf-8")).decode("ascii")
        if eff_pass
        else ""
    )
    eff_book_fn = book_fn or reserve_live_multi_selection

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Silenzia log HTTP per non sporcare la console del radar

        def _check_auth(self) -> bool:
            if not expected_token:
                return True
            header = self.headers.get("Authorization", "")
            if header.startswith("Basic "):
                provided = header[6:].strip()
                if hmac.compare_digest(provided, expected_token):
                    return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="BAgent Live Radar"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "12")
            self.end_headers()
            self.wfile.write(b"Unauthorized")
            return False

        def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

        def do_GET(self) -> None:
            if not self._check_auth():
                return
            if self.path.startswith("/api/state"):
                self._send_json(build_dashboard_state_payload(state, journal))
                return
            if self.path in ("/", "/index.html"):
                body = DASHBOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def do_POST(self) -> None:
            if not self._check_auth():
                return
            if self.path.startswith("/api/control"):
                self._handle_control()
                return
            if self.path.startswith("/api/reset-journal"):
                self._handle_reset_journal()
                return
            if self.path.startswith("/api/book"):
                self._handle_manual_book()
                return
            self.send_error(404)

        def _handle_control(self) -> None:
            try:
                body = self._read_json_body()
                if "muted" in body:
                    state.muted = bool(body["muted"])
                if "all_leagues" in body:
                    state.all_leagues = bool(body["all_leagues"])
                if "auto_book" in body:
                    state.auto_book = bool(body["auto_book"])
                if "live_double_enabled" in body:
                    state.live_double_enabled = bool(body["live_double_enabled"])
                if "bankroll_eur" in body:
                    val = float(body["bankroll_eur"])
                    if 10.0 <= val <= 100000.0:
                        state.bankroll_eur = round(val, 2)
                    else:
                        raise ValueError("bankroll_eur fuori range (10..100000)")
                if "min_odd" in body:
                    val = float(body["min_odd"])
                    if 1.05 <= val <= 5.0:
                        state.min_odd = round(val, 2)
                    else:
                        raise ValueError("min_odd fuori range (1.05..5.00)")
                if "max_odd" in body:
                    val = float(body["max_odd"])
                    if 1.20 <= val <= 10.0:
                        state.max_odd = round(val, 2)
                    else:
                        raise ValueError("max_odd fuori range (1.20..10.00)")
                if state.max_odd < state.min_odd:
                    state.max_odd = round(state.min_odd + 0.10, 2)
                if "min_prob_pct" in body:
                    val = float(body["min_prob_pct"])
                    if 40.0 <= val <= 95.0:
                        state.min_prob_pct = round(val, 1)
                    else:
                        raise ValueError("min_prob_pct fuori range (40..95)")

                self._send_json(
                    {
                        "ok": True,
                        "muted": state.muted,
                        "all_leagues": state.all_leagues,
                        "bankroll_eur": state.bankroll_eur,
                        "min_odd": state.min_odd,
                        "max_odd": state.max_odd,
                        "min_prob_pct": state.min_prob_pct,
                        "auto_book": state.auto_book,
                        "live_double_enabled": state.live_double_enabled,
                    }
                )
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)

        def _handle_reset_journal(self) -> None:
            try:
                res = journal.archive_and_reset()
                self._send_json({"ok": True, **res})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=500)

        def _handle_manual_book(self) -> None:
            try:
                body = self._read_json_body()
                items = body.get("items") or []
                if not isinstance(items, list) or not (1 <= len(items) <= 4):
                    self._send_json(
                        {"ok": False, "error": "Seleziona tra 1 e 4 partite distinte."},
                        status=400,
                    )
                    return

                live_book = state.live_odds_book or {}
                metas: List[NetwinLiveSelectionMeta] = []
                seen_matches: set[str] = set()
                chosen_summary: List[Dict[str, Any]] = []

                for item in items:
                    if not isinstance(item, dict):
                        continue
                    mkey = str(item.get("match_key") or "").strip()
                    mkt = str(item.get("market_key") or "").strip()
                    if not mkey or not mkt:
                        self._send_json(
                            {"ok": False, "error": "match_key e market_key obbligatori."},
                            status=400,
                        )
                        return
                    if mkey in seen_matches:
                        self._send_json(
                            {"ok": False, "error": "Impossibile combinare due selezioni della stessa partita."},
                            status=400,
                        )
                        return
                    entry = live_book.get(mkey)
                    if entry is None:
                        self._send_json(
                            {"ok": False, "error": f"Partita non più presente nel feed Netwin live ({mkey})."},
                            status=400,
                        )
                        return
                    if entry.suspended:
                        self._send_json(
                            {"ok": False, "error": f"Mercati momentaneamente sospesi per {entry.match_name}."},
                            status=400,
                        )
                        return
                    meta = (entry.selections or {}).get(mkt)
                    if meta is None:
                        self._send_json(
                            {"ok": False, "error": f"Mercato '{mkt}' non prenotabile per {entry.match_name}."},
                            status=400,
                        )
                        return
                    seen_matches.add(mkey)
                    metas.append(meta)
                    chosen_summary.append(
                        {
                            "match_name": entry.match_name,
                            "market_key": mkt,
                            "odd": meta.odd_float,
                        }
                    )

                default_stake = max(2.0, round(state.bankroll_eur * 0.02, 2))
                raw_stake = body.get("stake_eur", default_stake)
                stake = max(2.0, round(float(raw_stake), 2))
                code, total_odd, detail = eff_book_fn(metas, stake_eur=stake)
                if not code:
                    self._send_json(
                        {
                            "ok": False,
                            "error": detail or "prenotazione rifiutata da Netwin",
                            "total_odd": total_odd,
                        },
                        status=502,
                    )
                    return

                self._send_json(
                    {
                        "ok": True,
                        "code": code,
                        "total_odd": total_odd,
                        "stake_eur": stake,
                        "detail": detail,
                        "selections": chosen_summary,
                    }
                )
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)

    server = ThreadingHTTPServer((host, int(port)), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="radar-dashboard")
    thread.start()
    return server
