"""
tests/test_integrity_guards_activation.py — Verifica l'attivazione fail-closed in produzione
dei guard di integrità (team_league_2026, LEAGUE_MISMATCH/perimetro, UNVERIFIED_*, DATE_UNVERIFIED)
su `data/ticket_oggi.json` COSÌ COM'È e sui builder reali.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.book_tickets_1dic import (
    CORE_SPECS,
    build_candidates_from_specs,
    validate_specs_before_booking,
)
from scripts.build_verified_ticket import enrich_candidate_guards, run_ticket_audit
from scripts.genera_schedina_completa_netwin import (
    build_guard_enriched_candidates,
    validate_before_booking,
)
from scripts.strict_validator import validate_ticket_file
from services.betting.strict_ticket_pipeline import MarketCandidate, StrictTicketPipeline
from services.football.team_league_resolver import (
    DB_PATH,
    TeamLeagueResolver,
    load_production_team_league_map,
)

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# ACCEPTANCE: data/ticket_oggi.json COSÌ COM'È (ZERO mappe iniettate nel test)
# ---------------------------------------------------------------------------

def test_acceptance_ticket_oggi_as_is_rejected_on_coventry_ipswich_league_mismatch():
    """
    Acceptance test: valida `data/ticket_oggi.json` COSÌ COM'È senza iniettare
    alcuna mappa team->lega, standings o date nel test.
    Deve risultare BOCCIATO e bloccare Coventry-Ipswich per LEAGUE_MISMATCH/perimetro.
    """
    ticket_path = ROOT / "data" / "ticket_oggi.json"
    assert ticket_path.exists()

    report = validate_ticket_file(ticket_path)

    assert report.passed is False
    assert report.certification_label == "BOCCIATO"
    assert report.total_odds != pytest.approx(2.65, abs=0.01)

    coventry_rep = next(
        rep for rep in report.legs_reports if "Coventry" in rep.candidate.match_name
    )
    assert coventry_rep.passed is False
    assert coventry_rep.stage_failed == 0
    assert "LEAGUE_MISMATCH" in (coventry_rep.rejection_reason or "")
    assert "Championship" in (coventry_rep.rejection_reason or "")
    assert "perimetro" in (coventry_rep.rejection_reason or "").lower()

    # Anche con --allow-unverified-date, Coventry-Ipswich resta BOCCIATO per LEAGUE_MISMATCH/perimetro
    report_no_date_gate = validate_ticket_file(ticket_path, require_verified_date=False)
    assert report_no_date_gate.passed is False
    coventry_no_date = next(
        rep for rep in report_no_date_gate.legs_reports if "Coventry" in rep.candidate.match_name
    )
    assert coventry_no_date.passed is False
    assert "LEAGUE_MISMATCH" in (coventry_no_date.rejection_reason or "")


def test_acceptance_cli_strict_validator_rejects_raw_ticket_oggi():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "strict_validator.py"), "--ticket-file", str(ROOT / "data" / "ticket_oggi.json")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1
    assert "BOCCIATO" in proc.stdout
    assert "LEAGUE_MISMATCH" in proc.stdout
    assert "Championship" in proc.stdout


# ---------------------------------------------------------------------------
# 1. Fonte squadra -> lega in produzione (team_league_2026 in data/bagent.db)
# ---------------------------------------------------------------------------

def test_team_league_2026_table_populated_and_resolves_known_aliases():
    resolver = TeamLeagueResolver(db_path=DB_PATH)
    mapping = load_production_team_league_map(db_path=DB_PATH)

    assert len(mapping) >= 50
    assert resolver.resolve_team_league("Coventry City") == "Championship"
    assert resolver.resolve_team_league("Coventry") == "Championship"
    assert resolver.resolve_team_league("Ipswich Town") == "Championship"
    assert resolver.resolve_team_league("Ipswich") == "Championship"
    assert resolver.resolve_team_league("Losanna") == "Super League Svizzera"
    assert resolver.resolve_team_league("Grasshoppers") == "Super League Svizzera"
    assert resolver.resolve_team_league("Stoccarda") == "Bundesliga"
    assert resolver.resolve_team_league("Colonia") == "Bundesliga"

    # Verifica tabella fisica in SQLite
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT league, tier FROM team_league_2026 WHERE canonical_name = 'coventry'"
        ).fetchone()
    assert row is not None
    assert row[0] == "Championship"
    assert row[1] == 2


# ---------------------------------------------------------------------------
# 3. Modalità Fail-CLOSED (UNVERIFIED_LEAGUE, UNVERIFIED_STANDINGS, DATE_UNVERIFIED)
# ---------------------------------------------------------------------------

def test_fail_closed_strict_mode_blocks_unverified_league_standings_and_date():
    pipeline = StrictTicketPipeline.for_certification()

    # 3a. Squadra non censita in team_league_2026 -> BOCCIATO UNVERIFIED_LEAGUE (mai skip->pass)
    unknown_team_cand = MarketCandidate(
        match_name="Squadra Inventata Alpha vs Squadra Inventata Beta",
        tournament="Serie A",
        market_name="Over 1.5",
        bookmaker_odd=1.35,
        xg_home=1.8,
        xg_away=1.5,
        home_matches_played=10,
        away_matches_played=10,
        kickoff_time="2026-12-05 20:45 CET",
        secondary_kickoff_time="2026-12-05 20:45 CET",
        date_verified=True,
        require_verified_standings_framing=True,
        sixth_sense_analysis="Analisi neutra/fattuale basata su telemetria stagionale 2026.",
    )
    rep_league = pipeline.validate_candidate(unknown_team_cand)
    assert rep_league.passed is False
    assert "UNVERIFIED_LEAGUE" in (rep_league.rejection_reason or "")

    # 3b. Data senza conferma indipendente -> BOCCIATO DATE_UNVERIFIED (default ON in strict mode)
    unverified_date_cand = MarketCandidate(
        match_name="Inter vs Genoa",
        tournament="Serie A",
        market_name="Over 1.5",
        bookmaker_odd=1.35,
        xg_home=1.9,
        xg_away=1.2,
        home_matches_played=10,
        away_matches_played=10,
        kickoff_time="2026-12-05 20:45 CET",
        require_verified_standings_framing=True,
        sixth_sense_analysis="Analisi neutra/fattuale basata su telemetria stagionale 2026.",
    )
    rep_date = pipeline.validate_candidate(unverified_date_cand)
    assert rep_date.passed is False
    assert "DATE_UNVERIFIED" in (rep_date.rejection_reason or "")

    # 3c. Standings mancanti senza require_verified_standings_framing -> BOCCIATO UNVERIFIED_STANDINGS
    unverified_standings_cand = MarketCandidate(
        match_name="Inter vs Genoa",
        tournament="Serie A",
        market_name="Over 1.5",
        bookmaker_odd=1.35,
        xg_home=1.9,
        xg_away=1.2,
        home_matches_played=10,
        away_matches_played=10,
        kickoff_time="2026-12-05 20:45 CET",
        secondary_kickoff_time="2026-12-05 20:45 CET",
        date_verified=True,
        standings=None,
        require_verified_standings_framing=False,
        sixth_sense_analysis="Scontro salvezza teso tra due difese in difficoltà.",
    )
    rep_standings = pipeline.validate_candidate(unverified_standings_cand)
    assert rep_standings.passed is False
    assert rep_standings.stage_failed == 4
    assert "UNVERIFIED_STANDINGS" in (rep_standings.rejection_reason or "")
    assert "STANDINGS_FRAMING_MISMATCH" in (rep_standings.rejection_reason or "")

    # 3d. Controllo positivo: tutti gli input verificati + edge >= 4% -> CERTIFICATO VALUE (TIER-1)
    valid_cand = MarketCandidate(
        match_name="Inter vs Genoa",
        tournament="Serie A",
        market_name="Over 1.5",
        bookmaker_odd=1.35,
        xg_home=1.9,
        xg_away=1.3,
        home_matches_played=10,
        away_matches_played=10,
        kickoff_time="2026-12-05 20:45 CET",
        secondary_kickoff_time="2026-12-05 20:45 CET",
        date_verified=True,
        require_verified_standings_framing=True,
        sixth_sense_analysis="Analisi neutra/fattuale basata su telemetria stagionale 2026 e volume di tiri.",
    )
    rep_valid = pipeline.validate_candidate(valid_cand)
    assert rep_valid.passed is True
    assert rep_valid.certification_label == "CERTIFICATO VALUE (TIER-1)"


# ---------------------------------------------------------------------------
# 4. Guardia anti-contraddizione perimetro (anche su StrictTicketPipeline() standard)
# ---------------------------------------------------------------------------

def test_perimeter_anti_contradiction_blocks_championship_disguised_as_premier_league():
    # Anche senza passare team_league_map esplicitamente, la pipeline carica team_league_2026
    pipeline = StrictTicketPipeline()
    disguised = MarketCandidate(
        match_name="Coventry City vs Ipswich Town",
        tournament="Premier League",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        market_type="FIRST_HALF",
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale.",
    )
    rep = pipeline.validate_candidate(disguised)
    assert rep.passed is False
    assert rep.stage_failed == 0
    assert "LEAGUE_MISMATCH" in (rep.rejection_reason or "")
    assert "Championship" in (rep.rejection_reason or "")


# ---------------------------------------------------------------------------
# 2. Builder reali popolano i campi guard e applicano gate fail-closed
# ---------------------------------------------------------------------------

def test_real_builders_populate_guards_and_fail_closed():
    # a) book_tickets_1dic.py
    core_cands = build_candidates_from_specs(CORE_SPECS)
    assert len(core_cands) == 3
    cov_cand = core_cands[1]
    assert cov_cand.team_leagues == ("Championship", "Championship")
    assert cov_cand.secondary_kickoff_time == "2026-12-02 20:45 CET"
    assert cov_cand.date_verified is False
    assert cov_cand.require_verified_standings_framing is True

    core_report = validate_specs_before_booking(CORE_SPECS, stake=2.0)
    assert core_report.passed is False
    joined_core = "\n".join(core_report.rejection_reasons)
    assert "LEAGUE_MISMATCH" in joined_core
    assert "DATE_UNVERIFIED" in joined_core
    assert any("Coventry" in r.candidate.match_name for r in core_report.excluded_legs)

    # b) genera_schedina_completa_netwin.py
    netwin_cands = build_guard_enriched_candidates()
    assert all(c.kickoff_time is not None for c in netwin_cands)
    assert all(c.require_verified_standings_framing is True for c in netwin_cands)
    assert netwin_cands[1].team_leagues is not None and netwin_cands[1].team_leagues[0] == "Super League 2 Grecia"
    netwin_report = validate_before_booking()
    assert netwin_report.passed is False

    # c) build_verified_ticket.py
    c_raw = MarketCandidate(
        match_name="Coventry City vs Ipswich Town",
        tournament="Premier League",
        market_name="MultiGol 1-4 1° Tempo",
        bookmaker_odd=1.31,
        xg_home=2.01,
        xg_away=1.63,
        home_matches_played=12,
        away_matches_played=12,
        kickoff_time="2026-12-01 21:00 CET",
        secondary_kickoff_time="2026-12-01 21:00 CET",
        date_verified=True,
        sixth_sense_analysis="Analisi neutra basata su telemetria stagionale.",
    )
    enriched = enrich_candidate_guards(c_raw)
    assert enriched.team_leagues == ("Championship", "Championship")
    assert enriched.require_verified_standings_framing is True

    audit_rep = run_ticket_audit([enriched], current_bankroll=50.0)
    assert audit_rep.passed is False
    assert any("LEAGUE_MISMATCH" in r for r in audit_rep.rejection_reasons)
