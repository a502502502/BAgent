#!/usr/bin/env python3
"""
scripts/run_today.py — Pipeline Unificata Giornaliera di BAgent (Fase 2 & Fase 3).

Esegue l'intero ciclo operativo della giornata con un unico comando deterministico:
1. Refresh data/bagent.db (scripts/sync_live_telemetry.py)
2. Sincronizzazione Roster & Allenatori (scripts/daily_roster_coach_updater.py) se non aggiornati a oggi
3. Esportazione Snapshot Certificato (scripts/export_certified_snapshot.py -> data/certified_snapshot.json)
4. Download Quote Netwin (scripts/download_netwin_odds.py) o caricamento cache di giornata
5. Candidate Builder deterministico (Regole nel codice: solo orari futuri, xG da team_telemetry_2026,
   quote reali dal JSON della partita, mercati ammessi protetti, divieto 1/2 secco, max 4 leg, deduplicazione)
6. RealityGateGuardian & StrictTicketPipeline: validazione rigida Gate 0 - Gate 8
7. Scrittura di data/ticket_oggi.json SOLO SE passed == True. Altrimenti stampa motivi ed esce con code 1.

Uso:
    python scripts/run_today.py
    python scripts/run_today.py --tournament "Serie A"
    python scripts/run_today.py --tournament "Europa League"
    python scripts/run_today.py --skip-download
    python scripts/run_today.py --bankroll 50.0
"""

from __future__ import annotations

import os
import sys
import json
import re
import argparse
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.betting.strict_ticket_pipeline import (
    StrictTicketPipeline,
    MarketCandidate,
    TicketValidationReport,
    normalize_kickoff,
    _fold_team,
    _KNOWN_TEAM_ALIASES,
)
from services.analysis.statistical_combo import statistical_score
from services.football.reality_gate_guardian import RealityGateGuardian
from services.betting.kelly_staking_engine import KellyStakingEngine
from services.football.context_guards import (
    build_anchored_sixth_sense,
    verify_kickoff_cross_source,
    verify_match_league_integrity,
)
from services.football.team_league_resolver import load_production_team_league_map

DATA_DIR = ROOT / "data"
CERTIFIED_SNAPSHOT = DATA_DIR / "certified_snapshot.json"
NETWIN_ODDS_FILE = DATA_DIR / "netwin_live_odds.json"
REALITY_SNAPSHOT = DATA_DIR / "daily_reality_snapshot.json"
TICKET_OUTPUT = DATA_DIR / "ticket_oggi.json"
SATELLITE_OUTPUT = DATA_DIR / "ticket_satellite_oggi.json"


def print_banner(text: str, char: str = "="):
    line = char * 78
    print(f"\n{line}")
    print(f"  {text}")
    print(f"{line}")


def run_subcommand(cmd: List[str], description: str) -> bool:
    print(f"\n>>> [RUN] {description}...")
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
        if proc.returncode != 0:
            print(f"⚠️ [AVVISO] {description} terminato con codice {proc.returncode}:")
            if proc.stderr:
                print(proc.stderr.strip()[:400])
            elif proc.stdout:
                print(proc.stdout.strip()[:400])
            return False
        else:
            print(f"✅ [OK] {description} completato con successo.")
            return True
    except Exception as e:
        print(f"❌ [ERRORE] Esecuzione fallita per {description}: {e}")
        return False


def step1_refresh_db(skip: bool = False):
    print_banner("STEP 1: Sincronizzazione Telemetria & Refresh Database (bagent.db)")
    if skip:
        print("⏩ Saltato su richiesta (--skip-refresh).")
        return
    py = sys.executable
    run_subcommand([py, "scripts/sync_live_telemetry.py"], "Sincronizzazione telemetria 2026/27")


def step2_check_rosters(skip: bool = False):
    print_banner("STEP 2: Verifica Roster, Allenatori Ufficiali & Igiene Workspace")
    if skip:
        print("⏩ Saltato.")
        return

    today_str = datetime.now().strftime("%Y-%m-%d")
    needs_update = True
    if REALITY_SNAPSHOT.exists():
        try:
            snap = json.loads(REALITY_SNAPSHOT.read_text(encoding="utf-8"))
            snap_date = snap.get("timestamp", "")[:10]
            if snap_date == today_str:
                needs_update = False
                print(f"✅ Roster e allenatori 2026/27 già aggiornati in data odierna ({today_str}).")
        except Exception:
            needs_update = True

    if needs_update:
        py = sys.executable
        run_subcommand([py, "scripts/daily_roster_coach_updater.py"], "Aggiornamento anagrafico e allenatori")


def step3_export_snapshot():
    print_banner("STEP 3: Esportazione Snapshot Certificato (data/certified_snapshot.json)")
    py = sys.executable
    run_subcommand([py, "scripts/export_certified_snapshot.py"], "Esportazione snapshot certificato")


def step4_download_odds(tournament: Optional[str] = None, skip: bool = False):
    print_banner("STEP 4: Acquisizione Quote Ufficiali Netwin Live")
    if skip and NETWIN_ODDS_FILE.exists():
        print(f"⏩ Uso quote esistenti in {NETWIN_ODDS_FILE.name} (--skip-download).")
        return

    py = sys.executable
    cmd = [py, "scripts/download_netwin_odds.py"]
    if tournament:
        cmd.extend(["--tournament", tournament])
    else:
        cmd.append("--all")

    run_subcommand(cmd, "Download quote live Netwin")


def _resolve_team_telemetry(name: str, telemetry_dict: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not name:
        return None
    folded = _fold_team(name)
    if folded in telemetry_dict:
        return telemetry_dict[folded]
    alias = _KNOWN_TEAM_ALIASES.get(folded, folded)
    if alias in telemetry_dict:
        return telemetry_dict[alias]
    return None


def step5_build_candidates(
    tournament_filter: Optional[str] = None,
    date_filter: Optional[str] = None,
    guardian: Optional[RealityGateGuardian] = None,
    pipeline: Optional[StrictTicketPipeline] = None,
    team_league_map: Optional[Dict[str, str]] = None,
) -> List[MarketCandidate]:
    print_banner("STEP 5: Candidate Builder Deterministico (Regole Vincolanti nel Codice)")

    if not NETWIN_ODDS_FILE.exists():
        print(f"❌ File quote {NETWIN_ODDS_FILE} non trovato!")
        return []

    if not CERTIFIED_SNAPSHOT.exists():
        print(f"❌ File snapshot {CERTIFIED_SNAPSHOT} non trovato!")
        return []

    try:
        raw_odds = json.loads(NETWIN_ODDS_FILE.read_text(encoding="utf-8"))
        matches = raw_odds if isinstance(raw_odds, list) else raw_odds.get("matches", [])
    except Exception as e:
        print(f"❌ Errore lettura quote Netwin: {e}")
        return []

    try:
        snap = json.loads(CERTIFIED_SNAPSHOT.read_text(encoding="utf-8"))
        team_telemetry_list = snap.get("teams", {}).get("team_telemetry_2026", [])
    except Exception as e:
        print(f"❌ Errore lettura snapshot certificato: {e}")
        return []

    # Indicizza telemetria
    telemetry_map: Dict[str, Dict[str, Any]] = {}
    for t in team_telemetry_list:
        name = t.get("team_name", "")
        norm = t.get("normalized_name", name)
        telemetry_map[_fold_team(name)] = t
        telemetry_map[_fold_team(norm)] = t

    print(f"• Partite Netwin caricate: {len(matches)}")
    print(f"• Squadre con telemetria 2026 certificata: {len(team_telemetry_list)}")

    resolved_league_map = load_production_team_league_map() if team_league_map is None else team_league_map
    guardian = guardian or RealityGateGuardian()
    pipeline = pipeline or StrictTicketPipeline.for_certification(team_league_map=resolved_league_map)
    team_league_map = resolved_league_map

    now_utc = datetime.now(timezone.utc)
    candidates_pool: List[Tuple[float, MarketCandidate]] = []

    # Regola 5.1: Mercati consentiti e protetti
    # Niente 1 o 2 fisso secco (vietato da Gate 0 sotto 1.65)
    ALLOWED_CATEGORIES = {"COMBO", "MULTIGOL", "CHANCE_MIX", "PRIMO_TEMPO"}

    for m in matches:
        match_name = m.get("match_name", "")
        if tournament_filter:
            t_name = (m.get("tournament") or "").lower()
            if tournament_filter.lower() not in t_name:
                continue

        # Regola 5.2: Kickoff valido e rigorosamente nel futuro
        raw_kickoff = m.get("kickoff") or m.get("kickoff_time") or ""
        norm_kickoff = normalize_kickoff(raw_kickoff)
        now_local_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        if not norm_kickoff or norm_kickoff <= now_local_str:
            continue
        if date_filter:
            allowed_dates = [d.strip() for d in date_filter.split(",") if d.strip()]
            if not any(norm_kickoff.startswith(d) for d in allowed_dates):
                continue

        # BUG 5: Verifica data cross-source in fase di ingest (DATE_UNVERIFIED)
        secondary_ko = m.get("secondary_kickoff_time") or m.get("secondary_kickoff")
        date_verified_flag = m.get("date_verified") if "date_verified" in m else None
        if date_verified_flag is False:
            print(f"⚠️  [DATE_UNVERIFIED] Scartata '{match_name}': date_verified=False")
            continue
        if secondary_ko:
            date_ok, date_msg = verify_kickoff_cross_source(
                match_name=match_name,
                primary_kickoff=norm_kickoff,
                secondary_kickoff=str(secondary_ko),
                require_independent_confirmation=True,
            )
            if not date_ok:
                print(f"⚠️  [{date_msg}] Match scartato in ingest.")
                continue

        # Regola 5.2b: Divieto Regola #56 (Seconde divisioni, squadre B, U21, U23, giovanili, donne, primavera)
        text_to_check = f"{m.get('tournament') or ''} {match_name}".upper()
        banned_tokens = [
            "SERIE B", "LIGUE 2", "LALIGA 2", "LA LIGA 2", "2. BUNDESLIGA", "2.BUNDESLIGA",
            "CHAMPIONSHIP", "LEAGUE ONE", "LEAGUE TWO", "EERSTE DIVISIE", "PRIMERA NACIONAL",
            "PRIMERA B", "PRIMERA C", "PRIMERA D", "METROPOLITANA", "TORNEO FEDERAL", "SEGUNDA", "MLS NEXT PRO",
            "REGIONALLIGA", "SERIE C", "SERIE D", "NATIONAL LEAGUE", "JONG ", "JONG-", " II", " 2",
            " U21", " U23", " U19", " PRIMAVERA", " RISERVE", " RESERVES", "우먼", "(여)", "WOMEN", "(W)",
            "프리마베라", "여자", "유스", "2군"
        ]
        if any(tok in text_to_check for tok in banned_tokens):
            continue

        # Estrai home e away
        parts = [p.strip() for p in match_name.split(" vs ")]
        if len(parts) != 2:
            continue
        home_str, away_str = parts

        # Regola 5.3: xG SOLO da team_telemetry_2026 (squadra assente = skip immediato)
        home_tele = _resolve_team_telemetry(home_str, telemetry_map)
        away_tele = _resolve_team_telemetry(away_str, telemetry_map)
        if not home_tele or not away_tele:
            continue

        # Verifica Regola #56 anche sulla lega reale certificata in team_telemetry_2026
        tele_league_check = f"{home_tele.get('league') or ''} {away_tele.get('league') or ''}".upper()
        extra_lower_div_tokens = banned_tokens + [
            "LIGA 3", "LIGA 2", "LIGA PORTUGAL 2", "SEGUNDA LIGA", "3. LIGA", "LEGA PRO",
            "U20", " U20", "SUB 20", "SUB-20", "COPA DO BRASIL U20", "CARIOCA U20", "YOUTH"
        ]
        if any(tok in (text_to_check + " " + tele_league_check) for tok in extra_lower_div_tokens):
            continue

        # BUG 1: Controllo integrità competizione in ingest (LEAGUE_MISMATCH)
        from services.football.context_guards import _lookup_team_league

        declared_tournament = m.get("tournament") or home_tele.get("league") or ""
        home_real_league = _lookup_team_league(home_str, team_league_map) or home_tele.get("league")
        away_real_league = _lookup_team_league(away_str, team_league_map) or away_tele.get("league")
        league_ok, league_msg = verify_match_league_integrity(
            match_name=match_name,
            declared_league=declared_tournament,
            home_team_league=home_real_league,
            away_team_league=away_real_league,
            team_league_map=team_league_map,
        )
        if not league_ok:
            print(f"⚠️  [{league_msg}] Match scartato in ingest.")
            continue

        xg_home = float(home_tele.get("xg_home_shrunk") or home_tele.get("avg_goals_total") or 1.20)
        xg_away = float(away_tele.get("xg_away_shrunk") or away_tele.get("avg_goals_total") or 1.00)
        home_matches_count = int(home_tele.get("matches_played", 10))
        away_matches_count = int(away_tele.get("matches_played", 10))

        # Regola 5.4: Quota solo se quel mercato è nel JSON di quella partita
        markets_dict = m.get("markets", {})
        tourn_label = declared_tournament or "Lega Tier 1"

        # Estrai quote 1X2 e Under/Over 2.5 per filtri strutturali Argon (GEMINI.md)
        m_1x2 = markets_dict.get("1X2", {})
        odd_1 = float(m_1x2.get("1") or 99.0)
        odd_2 = float(m_1x2.get("2") or 99.0)
        u25_dict = (markets_dict.get("UNDER_OVER", {}) or {}).get("2.5") or {}
        odd_u25 = float(u25_dict.get("Under") or 99.0)

        is_clear_home_fav = (odd_1 <= 1.85) or ((xg_home - xg_away) >= 0.35)
        is_clear_away_fav = (odd_2 <= 1.85) or ((xg_away - xg_home) >= 0.35)
        is_balanced_match = (odd_1 >= 2.00 and odd_2 >= 2.00) and abs(xg_home - xg_away) <= 0.35
        is_low_scoring_dna = (odd_u25 <= 1.68) or ("LIGA PROFESIONAL" in tourn_label.upper())

        # Calibrazione xG per asimmetria netta (Prima contro Ultima / Top Team vs Underdog) e DNA Under
        if odd_1 <= 1.55 and odd_2 >= 4.50:
            xg_home = round(max(xg_home, 2.05) * 1.08, 3)
            xg_away = round(min(xg_away, 1.05) * 0.68, 3)
        elif odd_2 <= 1.60 and odd_1 >= 4.50:
            xg_away = round(max(xg_away, 1.95) * 1.10, 3)
            xg_home = round(min(xg_home, 1.15) * 0.58, 3)
        elif is_low_scoring_dna:
            if odd_1 + 0.50 < odd_2 and xg_home < xg_away:
                xg_home, xg_away = xg_away, xg_home
            elif odd_2 + 0.50 < odd_1 and xg_away < xg_home:
                xg_home, xg_away = xg_away, xg_home
            scale_h = 0.72 if odd_u25 <= 1.45 else 0.78
            scale_a = 0.58 if (odd_u25 <= 1.45 and odd_1 < odd_2) else (0.72 if odd_1 < odd_2 else 0.78)
            xg_home = round(xg_home * scale_h, 3)
            xg_away = round(xg_away * scale_a, 3)

        # Raccogli mercati idonei
        eligible_markets: List[Tuple[str, float, str]] = []

        # 1. Combo
        for label, odd in markets_dict.get("COMBO", {}).items():
            if odd and odd >= 1.25:
                # Escludi combo rigide non protette
                if label.startswith("1 +") or label.startswith("2 +"):
                    continue
                # Non giocare contro la netta favorita (Regola Prima vs Ultima / Clean sheet favorita)
                if label.startswith("1X") and (is_clear_away_fav or odd_2 < odd_1):
                    continue
                if label.startswith("X2") and (is_clear_home_fav or odd_1 < odd_2):
                    continue
                # Regola Δ punti <= 3 / Match equilibrati: niente Over 2.5 + Gol forzato (1-1 lo brucia)
                if is_balanced_match and "Over 2.5" in label:
                    continue
                # Regola Anti-Ceiling Trap (#48): niente Combo Under su match ad alto potenziale offensivo (Under 2.5 >= 2.30)
                if odd_u25 >= 2.30 and "Under" in label:
                    continue
                # Regola DNA Under (Argentina / Under 2.5 <= 1.68): niente Over forzati
                if is_low_scoring_dna and "Over" in label:
                    continue
                eligible_markets.append((label, float(odd), "COMBO"))

        # 2. MultiGol
        for label, odd in markets_dict.get("MULTIGOL", {}).items():
            if odd and odd >= 1.20:
                if is_low_scoring_dna and (label.startswith("MultiGol 2-") or label.startswith("MultiGol 3-")):
                    continue
                eligible_markets.append((label, float(odd), "MULTIGOL"))

        # 3. Chance Mix
        for label, odd in markets_dict.get("CHANCE_MIX", {}).items():
            if odd and odd >= 1.25:
                # Escludi trappole 1/2 e DC/Gol contraria alla netta favorita (es. Le Havre vs PSG 1X o Gol)
                if " 1 o " in label or " 2 o " in label or "o Over 2.5" in label:
                    continue
                if ("X2 o " in label or "X o Gol" in label) and is_clear_home_fav:
                    continue
                if ("1X o " in label or "X o Gol" in label) and is_clear_away_fav:
                    continue
                if is_low_scoring_dna and ("Over" in label or "Gol" in label) and "NoGol" not in label:
                    continue
                eligible_markets.append((label, float(odd), "CHANCE_MIX"))

        # 4. MultiGol Squadra
        for label, odd in markets_dict.get("MULTIGOL_SQUADRA", {}).items():
            if odd and odd >= 1.25:
                if ("1-2" in label or "1-3" in label) and "Casa" in label and xg_home >= 2.10:
                    continue
                if ("1-2" in label or "1-3" in label) and "Ospite" in label and xg_away >= 2.10:
                    continue
                # Non puntare sul gol della sfavorita contro la netta favorita o in match Under-heavy
                if "Ospite" in label and (is_clear_home_fav or (is_low_scoring_dna and odd_2 >= 2.40)):
                    continue
                if "Casa" in label and (is_clear_away_fav or (is_low_scoring_dna and odd_1 >= 2.40)):
                    continue
                if "0-1" in label or "0-2" in label or "1-6" in label:
                    continue
                eligible_markets.append((label, float(odd), "MULTIGOL"))

        # 5. Primo Tempo (MultiGol o Under o 1X)
        for label, odd in markets_dict.get("PRIMO_TEMPO", {}).items():
            if odd and odd >= 1.25:
                if any(w in label.lower() for w in ["multigol", "under", "1x"]):
                    if "0-1" in label:
                        continue
                    if "1x" in label.lower() and is_clear_away_fav:
                        continue
                    if is_low_scoring_dna and "multigol 1-" in label.lower():
                        continue
                    eligible_markets.append((label, float(odd), "FIRST_HALF"))

        for m_label, odd_val, m_type in eligible_markets:
            # Calcolo probabilità reale dal Poisson Dixon-Coles
            prob = pipeline.engine.goal_market_probability(xg_home, xg_away, m_label)
            if not prob or prob <= 0.0:
                continue

            edge = (prob * odd_val) - 1.0

            # Edge è esclusivamente informativo: non filtra e non entra nei calcoli di ranking
            if prob < 0.68:
                continue

            factual_note = (
                f"Telemetria stagionale {home_str} (xG {xg_home:.2f}) vs {away_str} (xG {xg_away:.2f}); "
                f"mercato protetto '{m_label}' con probabilità stimata {prob*100:.1f}% e fair odd @{1.0/prob:.2f}."
            )
            sixth_sense_txt = build_anchored_sixth_sense(
                home_str,
                away_str,
                standings=m.get("standings"),
                factual_note=factual_note,
            )

            cand = MarketCandidate(
                match_name=match_name,
                tournament=tourn_label,
                market_name=m_label,
                bookmaker_odd=odd_val,
                market_type=m_type,
                kickoff_time=norm_kickoff,
                xg_home=xg_home,
                xg_away=xg_away,
                home_matches_played=home_matches_count,
                away_matches_played=away_matches_count,
                sixth_sense_analysis=sixth_sense_txt,
                team_leagues=(home_real_league, away_real_league),
                standings=m.get("standings"),
                require_verified_standings_framing=True,
                secondary_kickoff_time=str(secondary_ko) if secondary_ko else None,
                date_verified=date_verified_flag,
            )

            # Regola 5.5: Motivazione passata a RealityGateGuardian prima del validatore
            audit_ok, audit_err = guardian.audit_candidate(cand)
            if not audit_ok:
                continue

            # Pre-validazione singola selezione con StrictTicketPipeline (esclude anche verdetto CROCE)
            val_rep = pipeline.validate_candidate(cand)
            if not val_rep.passed or val_rep.verdict == "CROCE":
                continue

            # Priorità esclusivamente statistica su probabilità reale e quota (zero impatto dell'edge)
            score = statistical_score(prob, odd_val)
            candidates_pool.append((score, cand))

    # Regola 5.6: Max 4 selezioni, stessa partita una sola volta, deduplicazione e diversificazione (max 2 per tipo di mercato)
    candidates_pool.sort(key=lambda x: x[0], reverse=True)

    selected: List[MarketCandidate] = []
    used_matches = set()
    market_type_counts: Dict[str, int] = {}

    for _, cand in candidates_pool:
        if cand.match_name in used_matches:
            continue
        c_type = cand.market_type
        if market_type_counts.get(c_type, 0) >= 2:
            continue
        selected.append(cand)
        used_matches.add(cand.match_name)
        market_type_counts[c_type] = market_type_counts.get(c_type, 0) + 1
        if len(selected) >= 4:
            break

    print(f"• Candidati selezionati dal builder: {len(selected)} (su un pool di {len(candidates_pool)})")
    return selected


def step6_and_7_validate_and_save(
    candidates: List[MarketCandidate],
    bankroll: float,
    proposed_stake: Optional[float] = None,
    output_path: Path = TICKET_OUTPUT,
    require_verified_date: bool = True,
) -> bool:
    print_banner("STEP 6 & 7: Validazione Rigorosa Gate 0-8 & Emissione Certificato (Fail-Closed)")

    pipeline = StrictTicketPipeline.for_certification(
        team_league_map=load_production_team_league_map(),
        require_verified_date=require_verified_date,
    )

    if not candidates:
        print("❌ Nessuna selezione idonea trovata per la giornata odierna.")
        print("   Motivo: Nessun match soddisfa congiuntamente xG certificati 2026 e orario futuro.")
        if output_path.exists():
            output_path.unlink()
        return False

    ticket_report: TicketValidationReport = pipeline.validate_ticket(
        candidates,
        current_bankroll=bankroll,
        proposed_stake=proposed_stake,
        ticket_title="Ticket Giornaliero BAgent",
    )

    # Stampa report completo
    from scripts.strict_validator import format_ticket_report
    print(format_ticket_report(ticket_report))

    if ticket_report.passed:
        # Salva data/ticket_oggi.json con label dinamica (BUG 4), quota solo su selezioni valide (BUG 3) e campi guard
        approved_cands = [
            rep.candidate
            for rep in ticket_report.legs_reports
            if rep.passed and rep.verdict in {"STELLA", "OCCHIO"}
        ]
        joint_p = pipeline.ticket_joint_probability(approved_cands) or 0.0
        ev = (joint_p * ticket_report.total_odds) - 1.0

        ticket_json_data = {
            "id": f"TICKET_OGGI_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": ticket_report.certification_label,
            "num_selections": ticket_report.valid_selections,
            "total_odds": round(ticket_report.total_odds, 2),
            "recommended_stake": round(ticket_report.recommended_stake, 2),
            "potential_win": round(ticket_report.potential_win, 2),
            "stake_percentage": round(ticket_report.stake_percentage, 1),
            "bankroll": bankroll,
            "joint_probability": round(joint_p * 100, 1),
            "expected_value_pct": round(ev * 100, 1),
            "legs": [
                {
                    "match": rep.candidate.match_name,
                    "tournament": rep.candidate.tournament,
                    "kickoff": rep.candidate.kickoff_time,
                    "secondary_kickoff_time": rep.candidate.secondary_kickoff_time,
                    "date_verified": rep.candidate.date_verified,
                    "team_leagues": list(rep.candidate.team_leagues) if rep.candidate.team_leagues else None,
                    "standings": rep.candidate.standings if isinstance(rep.candidate.standings, dict) else None,
                    "require_verified_standings_framing": rep.candidate.require_verified_standings_framing,
                    "market": rep.candidate.market_name,
                    "odd": rep.candidate.bookmaker_odd,
                    "type": rep.candidate.market_type,
                    "xg_home": rep.candidate.xg_home,
                    "xg_away": rep.candidate.xg_away,
                    "p_real_pct": round(rep.real_probability * 100, 1) if rep.real_probability else None,
                    "edge_pct": round(rep.mathematical_edge * 100, 1) if rep.mathematical_edge is not None else None,
                    "fair_odd": round(rep.fair_odds, 2) if rep.fair_odds else None,
                    "verdict": rep.verdict,
                    "certification_label": rep.certification_label,
                    "notes": rep.candidate.sixth_sense_analysis,
                    "warnings": rep.edge_warning,
                }
                for rep in ticket_report.legs_reports
                if rep.passed and rep.verdict in {"STELLA", "OCCHIO"}
            ],
        }

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(ticket_json_data, indent=2, ensure_ascii=False), encoding="utf-8")

        print("\n" + "=" * 78)
        print(f"🎉 TICKET EMESSO CON ETICHETTA: {ticket_report.certification_label}")
        print(f"📁 Salvato in: {output_path}")
        print(f"• Quota: @{ticket_report.total_odds:.2f} | Stake consigliato: €{ticket_report.recommended_stake:.2f} | Vincita potenziale: €{ticket_report.potential_win:.2f}")
        print(f"• Probabilità congiunta: {joint_p*100:.1f}% | EV: {ev*100:+.1f}%")
        print("=" * 78)
        return True
    else:
        print("\n" + "!" * 78)
        print("🛑 TICKET BOCCIATO DAL VALIDATORE RIGIDO:")
        for r in ticket_report.rejection_reasons:
            print(f"  ❌ {r}")
        print("!" * 78)
        print(f"⚠️ Il file {output_path.name} NON è stato pubblicato.")
        if output_path.exists():
            output_path.unlink()
        return False


def build_orthogonal_satellite_ticket(
    core_candidates: List[MarketCandidate],
    tournament_filter: Optional[str] = None,
    date_filter: Optional[str] = None,
    output_path: Path = SATELLITE_OUTPUT,
) -> Optional[Dict[str, Any]]:
    """
    Genera il ticket Satellite multi-mercato (Regola #92) tramite SlateTicketSynthesizer
    escludendo rigorosamente le partite già presenti nel ticket Core (Regola #86 Ortogonalità).
    """
    print_banner("STEP 8: Sintesi Ticket Satellite Ortogonale (SlateTicketSynthesizer - Regola #86 & #92)")
    if not NETWIN_ODDS_FILE.exists():
        print(f"❌ File quote {NETWIN_ODDS_FILE} non trovato!")
        return None

    try:
        from services.analysis.slate_ticket_synthesizer import SlateTicketSynthesizer
        raw_odds = json.loads(NETWIN_ODDS_FILE.read_text(encoding="utf-8"))
        matches = raw_odds if isinstance(raw_odds, list) else raw_odds.get("matches", [])
    except Exception as e:
        print(f"❌ Errore inizializzazione SlateTicketSynthesizer: {e}")
        return None

    core_matches = {c.match_name for c in core_candidates}
    catalog: List[Dict[str, Any]] = []
    now_local_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    for m in matches:
        match_name = m.get("match_name", "")
        if match_name in core_matches:
            continue
        if tournament_filter:
            t_name = (m.get("tournament") or "").lower()
            if tournament_filter.lower() not in t_name:
                continue
        parts = [p.strip() for p in match_name.split(" vs ")]
        if len(parts) != 2:
            continue
        norm_ko = normalize_kickoff(m.get("kickoff") or m.get("kickoff_time") or "")
        if not norm_ko or norm_ko <= now_local_str:
            continue
        if date_filter:
            allowed_dates = [d.strip() for d in date_filter.split(",") if d.strip()]
            if not any(norm_ko.startswith(d) for d in allowed_dates):
                continue
        catalog.append(
            {
                "home_team": parts[0],
                "away_team": parts[1],
                "tournament": m.get("tournament") or "Lega Tier 1",
                "kickoff": norm_ko,
                "markets": m.get("markets", {}),
            }
        )

    synth = SlateTicketSynthesizer()
    sat_ticket = synth.build_tipster_style_ticket(catalog)
    if sat_ticket:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(sat_ticket, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"✅ Ticket Satellite Ortogonale salvato in: {output_path} (Quota @{sat_ticket.get('total_odds')})")
    else:
        print("ℹ️ Nessun Ticket Satellite generato (partite ortogonali insufficienti nel palinsesto corrente).")
    return sat_ticket


def main():
    parser = argparse.ArgumentParser(description="BAgent — Pipeline Giornaliera Unificata (Fase 2 & 3)")
    parser.add_argument("--tournament", type=str, help="Filtra per torneo o campionato")
    parser.add_argument("--date", type=str, help="Filtra per data YYYY-MM-DD (anche separata da virgola)")
    parser.add_argument("--bankroll", type=float, default=37.32, help="Bankroll liquido (default: 37.32 EUR)")
    parser.add_argument("--stake", type=float, default=None, help="Stake proposto in euro (opzionale)")
    parser.add_argument("--skip-refresh", action="store_true", help="Salta refresh SQLite bagent.db")
    parser.add_argument("--skip-download", action="store_true", help="Salta download quote Netwin (usa cache)")
    parser.add_argument("--output", type=str, default=str(TICKET_OUTPUT), help="Path output JSON ticket")
    parser.add_argument(
        "--mode",
        choices=["core", "satellite", "both"],
        default="core",
        help="Modalità generazione: 'core' (3-4 selezioni Dixon-Coles), 'satellite' (5-7 selezioni Rolling10), 'both' (entrambi ortogonali)",
    )

    args = parser.parse_args()

    print_banner("BAGENT RUN TODAY — PIPELINE UNIFICATA DETERMINISTICA 2026/27", "#")

    # Step 1: Refresh DB
    step1_refresh_db(skip=args.skip_refresh)

    # Step 2: Check rosters & coaches
    step2_check_rosters(skip=args.skip_refresh)

    # Step 3: Export certified snapshot
    step3_export_snapshot()

    # Step 4: Download quote Netwin
    step4_download_odds(tournament=args.tournament, skip=args.skip_download)

    passed = True
    candidates: List[MarketCandidate] = []
    if args.mode in ("core", "both"):
        # Step 5: Builder candidati interno
        candidates = step5_build_candidates(
            tournament_filter=args.tournament,
            date_filter=args.date,
        )

        # Step 6 & 7: Validazione e scrittura
        passed = step6_and_7_validate_and_save(
            candidates,
            bankroll=args.bankroll,
            proposed_stake=args.stake,
            output_path=Path(args.output),
        )

    if args.mode in ("satellite", "both"):
        sat_ticket = build_orthogonal_satellite_ticket(
            core_candidates=candidates,
            tournament_filter=args.tournament,
            date_filter=args.date,
        )
        if args.mode == "satellite":
            passed = sat_ticket is not None

    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
