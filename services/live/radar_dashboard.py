"""
services/live/radar_dashboard.py — Dashboard Web Live in tempo reale per il BAgent Live Radar.

Avvia un server HTTP leggero (built-in ThreadingHTTPServer, zero dipendenze esterne)
che espone:
  GET  /             — Dashboard interattiva (auto-refresh 8s, responsive table + dark theme)
  GET  /api/state    — Stato JSON in tempo reale (partite live, delta 15', warmup, alert, Hit Rate)
  POST /api/control  — Controlli rapidi (mute/unmute, scope perimetro/tutte, bankroll)
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from services.live.radar_journal import RadarJournal
from services.live.telegram_radar_bot import RadarRuntimeState

DASHBOARD_HTML = """<!doctype html>
<html lang="it">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="dark">
  <title>BAgent Live Radar v2</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #0b1020;
      --surface: #121a30;
      --surface-alt: #182342;
      --border: #25345c;
      --text: #e8eefc;
      --muted: #93a4cc;
      --accent: #38bdf8;
      --green: #22c55e;
      --amber: #f59e0b;
      --red: #ef4444;
      --purple: #a78bfa;
      scrollbar-color: #3a4f82 #0f162b;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      padding: 1rem 1.25rem;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
    }
    .brand { display: flex; align-items: center; gap: 0.65rem; font-weight: 700; font-size: 1.1rem; }
    .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--green); box-shadow: 0 0 10px var(--green); }
    .dot.muted { background: var(--amber); box-shadow: 0 0 8px var(--amber); }
    .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
    button, input[type="number"] {
      background: var(--surface-alt);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.45rem 0.75rem;
      font-size: 0.88rem;
    }
    button { cursor: pointer; font-weight: 600; }
    button:hover { border-color: var(--accent); }
    button.active { background: #1d4ed8; border-color: #60a5fa; }
    button.warn { background: #78350f; border-color: var(--amber); }
    input[type="number"] { width: 92px; }
    main {
      max-inline-size: 1400px;
      margin: 0 auto;
      padding: 1rem 1.25rem 2rem;
      display: grid;
      gap: 1rem;
    }
    .kpis {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 0.75rem;
    }
    .kpi {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.85rem 1rem;
    }
    .kpi-label { font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }
    .kpi-val { font-size: 1.45rem; font-weight: 700; margin-top: 0.25rem; }
    .kpi-sub { font-size: 0.78rem; color: var(--muted); margin-top: 0.15rem; }
    .grid-2 {
      display: grid;
      grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
      gap: 1rem;
    }
    @media (max-width: 980px) { .grid-2 { grid-template-columns: 1fr; } }
    section.panel {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1rem;
    }
    h2 {
      margin: 0 0 0.75rem;
      font-size: 0.98rem;
      letter-spacing: 0.02em;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
    }
    .badge {
      display: inline-block;
      padding: 0.16rem 0.5rem;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
      background: var(--surface-alt);
      border: 1px solid var(--border);
      color: var(--accent);
    }
    .badge.won { color: #86efac; border-color: #166534; background: #052e16; }
    .badge.lost { color: #fca5a5; border-color: #991b1b; background: #450a0a; }
    .badge.pending { color: #fde68a; border-color: #92400e; background: #451a03; }
    .badge.hot { color: #fdba74; border-color: #c2410c; background: #431407; }

    /* Responsive table pattern */
    .table-wrapper {
      overflow: auto;
      max-inline-size: 100%;
      max-block-size: min(520px, 70vh);
      container-type: inline-size;
    }
    table {
      width: 100%;
      border-collapse: separate;
      border-spacing: 0;
      font-size: 0.87rem;
    }
    caption {
      text-align: left;
      font-size: 0.8rem;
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
      padding: 0.55rem 0.65rem;
      border-bottom: 1px solid var(--border);
      text-align: left;
      white-space: nowrap;
    }
    tbody th {
      position: sticky;
      inset-inline-start: 0;
      z-index: 1;
      background: var(--surface);
      font-weight: 600;
    }
    tbody tr:hover td, tbody tr:hover th { background: rgba(56, 189, 248, 0.06); }
    .delta-bar {
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
    }
    .meter {
      display: inline-block;
      width: 48px;
      height: 6px;
      border-radius: 4px;
      background: #1f2b4d;
      overflow: hidden;
    }
    .meter > span { display: block; height: 100%; background: var(--accent); }
    .meter > span.high { background: var(--red); }

    @container (width < 660px) {
      table, thead, tbody, tr, th, td { display: block; }
      thead { display: none; }
      tr {
        margin-block-end: 0.75rem;
        border: 1px solid var(--border);
        border-radius: 10px;
        overflow: hidden;
      }
      tbody th {
        position: sticky;
        inset-block-start: 0;
        background: var(--surface-alt);
        white-space: normal;
      }
      td { white-space: normal; display: flex; justify-content: space-between; gap: 0.5rem; }
      td::before { color: var(--muted); font-weight: 600; }
      td:nth-child(2)::before { content: "Min / Score"; }
      td:nth-child(3)::before { content: "Tiri (SOT)"; }
      td:nth-child(4)::before { content: "Corner"; }
      td:nth-child(5)::before { content: "Delta 15'"; }
      td:nth-child(6)::before { content: "xG Live"; }
      td:nth-child(7)::before { content: "Cartellini"; }
    }

    .cards-stack { display: grid; gap: 0.6rem; }
    .card {
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 0.7rem 0.85rem;
    }
    .card-top { display: flex; justify-content: space-between; gap: 0.5rem; align-items: center; font-weight: 600; font-size: 0.88rem; }
    .card-meta { font-size: 0.8rem; color: var(--muted); margin-top: 0.25rem; }
    .card-mkts { margin-top: 0.4rem; display: flex; flex-wrap: wrap; gap: 0.35rem; }
    .trigger-row {
      display: grid;
      grid-template-columns: 1fr auto;
      gap: 0.35rem 0.75rem;
      padding: 0.45rem 0;
      border-bottom: 1px solid var(--border);
      font-size: 0.84rem;
    }
    .trigger-row:last-child { border-bottom: none; }
    .bar-bg { grid-column: 1 / -1; height: 6px; border-radius: 4px; background: #1f2b4d; overflow: hidden; }
    .bar-fill { height: 100%; background: var(--green); }
    .empty { color: var(--muted); font-size: 0.86rem; padding: 0.6rem 0; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span id="statusDot" class="dot"></span>
      <span>BAgent Live Radar v2</span>
      <span id="lastScan" class="badge">in avvio...</span>
    </div>
    <div class="controls">
      <button id="btnMute" type="button">🔔 Alert Attivi</button>
      <button id="btnScope" type="button">🎯 Perimetro Tier-1</button>
      <label for="bankrollInput" style="font-size:0.82rem;color:var(--muted);">Bankroll €</label>
      <input id="bankrollInput" type="number" min="10" step="10" value="200">
      <button id="btnBankroll" type="button">Applica</button>
    </div>
  </header>

  <main>
    <div class="kpis">
      <div class="kpi">
        <div class="kpi-label">Partite Live in Scope</div>
        <div class="kpi-val" id="kpiLive">0</div>
        <div class="kpi-sub" id="kpiTotal">0 totali Flashscore</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Hit Rate Diario</div>
        <div class="kpi-val" id="kpiHitRate">0.0%</div>
        <div class="kpi-sub" id="kpiRecord">0 vinte · 0 perse · 0 pending</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Stake Live Max (3%)</div>
        <div class="kpi-val" id="kpiStake">6.00 €</div>
        <div class="kpi-sub" id="kpiBand">Banda quote 1.35 – 2.10</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Feed Quote Live Netwin</div>
        <div class="kpi-val" id="kpiNetwin" style="font-size:1.05rem;">—</div>
        <div class="kpi-sub" id="kpiCycles">Ciclo #0</div>
      </div>
    </div>

    <div class="grid-2">
      <section class="panel">
        <h2>
          <span>Partite Live Monitorate &amp; Delta 15'</span>
          <span class="badge" id="liveBadge">0 gare</span>
        </h2>
        <div tabindex="0" role="region" aria-labelledby="live-table-caption" class="table-wrapper">
          <table>
            <caption id="live-table-caption">Aggiornamento automatico ogni 8 secondi da FlashscoreLiveEngine</caption>
            <thead>
              <tr>
                <th scope="col">Partita</th>
                <th scope="col">Min / Score</th>
                <th scope="col">Tiri (SOT)</th>
                <th scope="col">Corner</th>
                <th scope="col">Delta 15'</th>
                <th scope="col">xG Live</th>
                <th scope="col">Cartellini</th>
              </tr>
            </thead>
            <tbody id="liveBody">
              <tr><td colspan="7" class="empty">In attesa del primo ciclo di scansione...</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <h2>
          <span>🔥 Trigger in Avvicinamento (Warmup)</span>
          <span class="badge hot" id="warmupCount">0</span>
        </h2>
        <div id="warmupList" class="cards-stack">
          <div class="empty">Nessuna partita in riscaldamento al momento.</div>
        </div>
      </section>
    </div>

    <div class="grid-2">
      <section class="panel">
        <h2>
          <span>📡 Ultimi Alert Emessi &amp; Diario</span>
          <span class="badge" id="alertsCount">0</span>
        </h2>
        <div id="alertsList" class="cards-stack">
          <div class="empty">Nessun alert registrato nel diario.</div>
        </div>
      </section>

      <section class="panel">
        <h2>
          <span>📊 Hit Rate per Singolo Trigger</span>
          <span class="badge">Storico Reale</span>
        </h2>
        <div id="triggerStats">
          <div class="empty">Ancora nessun esito chiuso a fine partita.</div>
        </div>
      </section>
    </div>
  </main>

  <script>
    function esc(s) {
      return String(s ?? "").replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      })[c]);
    }

    async function sendControl(payload) {
      await fetch("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      await refresh();
    }

    let currentState = null;

    document.getElementById("btnMute").addEventListener("click", () => {
      if (!currentState) return;
      sendControl({ muted: !currentState.muted });
    });
    document.getElementById("btnScope").addEventListener("click", () => {
      if (!currentState) return;
      sendControl({ all_leagues: !currentState.all_leagues });
    });
    document.getElementById("btnBankroll").addEventListener("click", () => {
      const val = parseFloat(document.getElementById("bankrollInput").value);
      if (val > 0) sendControl({ bankroll_eur: val });
    });

    async function refresh() {
      try {
        const res = await fetch("/api/state", { cache: "no-store" });
        const d = await res.json();
        currentState = d;

        const dot = document.getElementById("statusDot");
        dot.className = d.muted ? "dot muted" : "dot";
        document.getElementById("lastScan").textContent = d.last_scan_at ? ("Agg. " + d.last_scan_at) : "Attivo";

        const btnMute = document.getElementById("btnMute");
        btnMute.textContent = d.muted ? "🔇 Silenziato" : "🔔 Alert Attivi";
        btnMute.className = d.muted ? "warn" : "";

        const btnScope = document.getElementById("btnScope");
        btnScope.textContent = d.all_leagues ? "🌍 Tutte le Leghe" : "🎯 Perimetro Tier-1";
        btnScope.className = d.all_leagues ? "active" : "";

        if (document.activeElement !== document.getElementById("bankrollInput")) {
          document.getElementById("bankrollInput").value = Math.round(d.bankroll_eur);
        }

        document.getElementById("kpiLive").textContent = d.live_matches.length;
        document.getElementById("kpiTotal").textContent = d.total_live_flashscore + " totali su Flashscore";
        document.getElementById("kpiHitRate").textContent = d.stats.hit_rate_pct.toFixed(1) + "%";
        document.getElementById("kpiRecord").textContent =
          `✅ ${d.stats.won} vinte · ❌ ${d.stats.lost} perse · ⏳ ${d.stats.pending} pending`;
        document.getElementById("kpiStake").textContent = (d.bankroll_eur * 0.03).toFixed(2) + " €";
        document.getElementById("kpiBand").textContent = `Banda quote ${d.min_odd.toFixed(2)} – ${d.max_odd.toFixed(2)}`;
        document.getElementById("kpiNetwin").textContent = d.netwin_status;
        document.getElementById("kpiCycles").textContent = "Ciclo #" + d.cycle_count;

        // Tabella partite live
        document.getElementById("liveBadge").textContent = d.live_matches.length + " gare";
        const liveBody = document.getElementById("liveBody");
        if (!d.live_matches.length) {
          liveBody.innerHTML = '<tr><td colspan="7" class="empty">Nessuna partita live in scope al momento.</td></tr>';
        } else {
          liveBody.innerHTML = d.live_matches.map(m => {
            const ds = m.delta_shots;
            const dc = m.delta_corners;
            const pct = ds == null ? 0 : Math.min(100, ds * 14);
            const deltaHtml = ds == null
              ? '<span style="color:var(--muted)">raccolta...</span>'
              : `<span class="delta-bar"><strong>+${ds}t</strong>${dc != null ? ` / +${dc}c` : ""}<span class="meter"><span class="${ds >= 5 ? 'high' : ''}" style="width:${pct}%"></span></span></span>`;
            const redBadge = (m.home_reds || m.away_reds) ? ` 🟥${m.home_reds}-${m.away_reds}` : "";
            return `<tr>
              <th scope="row">${esc(m.match_name)}<div style="font-size:0.74rem;color:var(--muted);font-weight:400">${esc(m.league)}</div></th>
              <td><strong>${m.minute}'</strong> · ${esc(m.score)}</td>
              <td>${m.home_shots}-${m.away_shots} (${m.home_sot}-${m.away_sot})</td>
              <td>${m.home_corners}-${m.away_corners}</td>
              <td>${deltaHtml}</td>
              <td>${m.xg_str}</td>
              <td>${m.home_yellows}-${m.away_yellows}${redBadge}</td>
            </tr>`;
          }).join("");
        }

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

        // Alert feed
        document.getElementById("alertsCount").textContent = d.journal_recent.length;
        const aEl = document.getElementById("alertsList");
        if (!d.journal_recent.length) {
          aEl.innerHTML = '<div class="empty">Nessun alert registrato nel diario.</div>';
        } else {
          aEl.innerHTML = d.journal_recent.map(a => {
            const st = (a.status || "PENDING").toLowerCase();
            const stCls = st === "won" ? "won" : (st === "lost" ? "lost" : "pending");
            const fin = a.final_score ? ` → FT ${esc(a.final_score)}` : "";
            const oddTxt = a.live_odd ? ` · @${Number(a.live_odd).toFixed(2)}` : "";
            const codeBadge = a.booking_code ? `<span class="badge hot">🎟️ ${esc(a.booking_code)}</span>` : "";
            return `
              <div class="card">
                <div class="card-top">
                  <span>${esc(a.title || a.trigger_code)} — ${esc(a.match_name)}</span>
                  <span class="badge ${stCls}">${esc(a.status)}${fin}</span>
                </div>
                <div class="card-meta">${a.minute_at_alert}' (${esc(a.score_at_alert)}) · ${esc(a.league)} · Prob. ${Number(a.estimated_probability_pct || 0).toFixed(1)}%${oddTxt}</div>
                <div class="card-mkts">
                  ${codeBadge}
                  ${(a.recommended_markets || []).map(mk => `<span class="badge">${esc(mk)}</span>`).join("")}
                </div>
              </div>
            `;
          }).join("");
        }

        // Hit Rate per trigger
        const tEl = document.getElementById("triggerStats");
        const entries = Object.entries(d.stats.by_trigger || {});
        if (!entries.length) {
          tEl.innerHTML = '<div class="empty">Ancora nessun trigger registrato nello storico.</div>';
        } else {
          tEl.innerHTML = entries.map(([code, b]) => `
            <div class="trigger-row">
              <div><strong>${esc(code)}</strong> <span style="color:var(--muted)">(✅${b.won} · ❌${b.lost} · ⏳${b.pending})</span></div>
              <div><strong>${b.hit_rate_pct.toFixed(1)}%</strong></div>
              <div class="bar-bg"><div class="bar-fill" style="width:${Math.min(100, b.hit_rate_pct)}%"></div></div>
            </div>
          `).join("");
        }
      } catch (err) {
        console.error("Dashboard refresh error:", err);
      }
    }

    refresh();
    setInterval(refresh, 8000);
  </script>
</body>
</html>
"""


def build_dashboard_state_payload(state: RadarRuntimeState, journal: RadarJournal) -> Dict[str, Any]:
    """Serializza stato live, warmup, diario recente e Hit Rate per GET /api/state."""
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
        xg_str = (
            f"{s.xg_home:.2f}-{s.xg_away:.2f}"
            if (s.xg_home is not None and s.xg_away is not None)
            else "—"
        )
        live_matches.append(
            {
                "fixture_id": s.fixture_id,
                "match_name": s.match_name,
                "league": s.league,
                "minute": s.minute,
                "score": f"{s.home_goals}-{s.away_goals}",
                "home_shots": s.home_shots,
                "away_shots": s.away_shots,
                "home_sot": s.home_shots_on_target,
                "away_sot": s.away_shots_on_target,
                "home_corners": s.home_corners,
                "away_corners": s.away_corners,
                "delta_shots": d_s,
                "delta_corners": d_c,
                "xg_str": xg_str,
                "home_yellows": s.home_yellow_cards,
                "away_yellows": s.away_yellow_cards,
                "home_reds": s.home_red_cards,
                "away_reds": s.away_red_cards,
            }
        )

    recent_journal = list(reversed(journal.records[-20:]))
    return {
        "muted": state.muted,
        "all_leagues": state.all_leagues,
        "strict_odds": state.strict_odds,
        "bankroll_eur": state.bankroll_eur,
        "min_odd": state.min_odd,
        "max_odd": state.max_odd,
        "cycle_count": state.cycle_count,
        "last_scan_at": state.last_scan_at,
        "netwin_status": state.netwin_status,
        "total_live_flashscore": state.total_live_flashscore,
        "live_matches": live_matches,
        "warmup_signals": state.warmup_signals,
        "journal_recent": recent_journal,
        "stats": journal.compute_hit_rate_stats(),
    }


def start_dashboard_server(
    state: RadarRuntimeState,
    journal: RadarJournal,
    host: str = "0.0.0.0",
    port: int = 8765,
    auth_user: Optional[str] = None,
    auth_pass: Optional[str] = None,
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
            if not self.path.startswith("/api/control"):
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                if "muted" in body:
                    state.muted = bool(body["muted"])
                if "all_leagues" in body:
                    state.all_leagues = bool(body["all_leagues"])
                if "bankroll_eur" in body:
                    val = float(body["bankroll_eur"])
                    if val > 0:
                        state.bankroll_eur = val
                self._send_json({"ok": True, "muted": state.muted, "all_leagues": state.all_leagues, "bankroll_eur": state.bankroll_eur})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=400)

    server = ThreadingHTTPServer((host, int(port)), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="radar-dashboard")
    thread.start()
    return server
