#!/usr/bin/env python3
"""
scripts/strict_validator.py — Hard-Gate Automated Validator (Regole #37-#45).

Questo script è l'autorità suprema di controllo pre-schedina di BAgent.
Nessun mercato, pronostico o schedina può essere proposto all'utente senza aver
prima ottenuto lo stato 'PASSED' (CERTIFICATO ED APPROVATO) da questo motore.

Hard Gates Implementati:
- Gate 0: Divieto 1 o 2 fisso a quota compressa (< 1.65) -> Obbligo mercati protetti (1X, 1X+OV1.5, DNB, MultiGol)
- Gate 0.5 (Regola #45): Filtro Volume Offensivo Corner (>= 18-20 tiri totali squadra a partita)
- Gate 0.75 (Regola #48): Anti-Ceiling Trap (Divieto tetto 3 gol su attacchi devastanti Barça/Bayern/City/Real)
- Gate 0.8 (Regola #49): Anti-Allucinazione Nominale & Formazioni (Divieto memoria parametrica 2024, audit entità DB 2026/27)
- Gate 1-3: Controllo anagrafico 2026/27, indisponibili e formazioni ufficiali
- Gate 4 (Regola #43): Sesto Senso Obbligatorio & Rischio Coppe Europee Infrasettimanali
- Gate 5-6: Calcolo Probabilità Reale & Edge. Sotto il 72% o sotto +4% è un avviso, non una bocciatura
- Gate 7: Mercati 1° Tempo (Pienamente ammessi da quota >= 1.20 via Poisson split xG)
- Gate 8: Money Management (Max 3-4 selezioni per ticket, Max 8% bankroll per ticket)

Uso:
    python scripts/strict_validator.py --demo
    python scripts/strict_validator.py --ticket-json '<json>'
    python scripts/strict_validator.py --match "Lecce vs Monza" --market "1X + MultiGol 1-5" --odd 1.35 --p-real 0.82 --sixth-sense "Lecce solido in casa, Monza difensivo"
"""

from __future__ import annotations
import os
import sys
import json
import argparse
from pathlib import Path
from typing import List, Dict, Any, Optional

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

venv_py = ROOT / ".venv" / "bin" / "python"
if __name__ == "__main__" and venv_py.exists() and Path(sys.executable).resolve() != venv_py.resolve():
    os.execv(str(venv_py), [str(venv_py)] + sys.argv)

from services.betting.strict_ticket_pipeline import (
    StrictTicketPipeline,
    MarketCandidate,
    ValidationReport,
    TicketValidationReport
)
from services.football.team_league_resolver import load_production_team_league_map

def print_banner(title: str, char: str = "="):
    line = char * 85
    print(f"\n{line}")
    print(f"  {title}")
    print(f"{line}")

def validate_selection_cli(
    candidate: MarketCandidate,
    min_certification_edge: Optional[float] = None,
    team_league_map: Optional[Dict[str, str]] = None,
    require_verified_date: bool = True,
    strict_certification_mode: bool = True,
) -> ValidationReport:
    resolved_map = load_production_team_league_map() if team_league_map is None else team_league_map
    pipeline = StrictTicketPipeline(
        min_certification_edge=min_certification_edge,
        team_league_map=resolved_map,
        require_verified_date=require_verified_date,
        strict_certification_mode=strict_certification_mode,
    )
    return pipeline.validate_candidate(candidate)

def format_report(report: ValidationReport) -> str:
    c = report.candidate
    out = []
    out.append(f"• Evento: {c.match_name} ({c.tournament or 'Lega'})")
    kickoff_display = c.kickoff_time or "⚠️ NON SPECIFICATA (Violazione Regola #76)"
    out.append(f"  📅 Data e Ora:      {kickoff_display}")
    out.append(f"• Mercato Proposto: '{c.market_name}' @ {c.bookmaker_odd:.2f}")
    if c.market_type:
        out.append(f"  Tipologia Mercato: {c.market_type}")
    if c.team_avg_shots is not None:
        out.append(f"  Volume Balistico Registrato: {c.team_avg_shots:.1f} tiri/partita")
    if c.has_upcoming_midweek_cup:
        out.append(f"  ⚠️  Impegno Europeo Infrasettimanale Segnalato (Champions/Europa League)")

    label = report.certification_label or ("CERTIFICATO VALUE (TIER-1)" if report.passed else "BOCCIATO")
    verdict = report.verdict or ("BOCCIATO" if not report.passed else "OCCHIO")

    if report.passed and verdict != "CROCE":
        icon = "🟢" if label == "CERTIFICATO VALUE (TIER-1)" else "🟡"
        out.append(f"  ESITO: {icon} {label} [Verdetto: {verdict}]")
        out.append(f"  Probabilità Reale: {report.real_probability*100:.1f}% | Fair Odd: @{report.fair_odds:.2f}")
        out.append(f"  Edge Matematico:    {report.mathematical_edge*100:+.1f}%")
        if report.edge_warning:
            out.append(f"  ⚠️  AVVISO EDGE (WARNING INFORMATIVO): {report.edge_warning}")
        out.append(f"  Sesto Senso:        {c.sixth_sense_analysis}")
    elif report.passed and verdict == "CROCE":
        out.append(f"  ESITO: 🔴 {label} [Verdetto: CROCE — ESCLUSA DAL TOTALE]")
        out.append(f"  Probabilità Reale: {report.real_probability*100:.1f}% | Fair Odd: @{report.fair_odds:.2f}")
        out.append(f"  Edge Matematico:    {report.mathematical_edge*100:+.1f}%")
        if report.edge_warning:
            out.append(f"  ⚠️  AVVISO EDGE: {report.edge_warning}")
        out.append(f"  Sesto Senso:        {c.sixth_sense_analysis}")
    else:
        out.append(f"  ESITO: 🔴 BOCCIATO TASSATIVAMENTE (Gate {report.stage_failed})")
        out.append(f"  Motivo Blocco:     {report.rejection_reason}")
        if report.mathematical_edge != 0.0:
            out.append(f"  Edge Calcolato:    {report.mathematical_edge*100:+.1f}% (Fair: @{report.fair_odds:.2f})")
    return "\n".join(out)

def load_candidates_from_ticket_payload(payload: Any) -> tuple[List[MarketCandidate], Optional[float], Optional[float]]:
    """
    Converte un payload JSON ticket (array di leg oppure dict completo tipo `data/ticket_oggi.json`)
    in `(candidates, bankroll, proposed_stake)` senza iniettare mappe esterne.
    """
    bankroll_val: Optional[float] = None
    stake_val: Optional[float] = None
    if isinstance(payload, dict):
        items = payload.get("legs") or payload.get("selections") or []
        if payload.get("bankroll") is not None:
            bankroll_val = float(payload["bankroll"])
        if payload.get("recommended_stake") is not None:
            stake_val = float(payload["recommended_stake"])
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError("Formato ticket JSON non supportato: atteso array o oggetto con chiave 'legs'.")

    candidates: List[MarketCandidate] = []
    for item in items:
        raw_team_leagues = item.get("team_leagues")
        team_leagues_tuple = (
            (raw_team_leagues[0], raw_team_leagues[1])
            if isinstance(raw_team_leagues, (list, tuple)) and len(raw_team_leagues) >= 2
            else None
        )
        c = MarketCandidate(
            match_name=item.get("match_name") or item["match"],
            tournament=item.get("tournament", ""),
            market_name=item.get("market_name") or item["market"],
            bookmaker_odd=float(item["bookmaker_odd"] if "bookmaker_odd" in item else item["odd"]),
            market_type=item.get("market_type") or item.get("type", ""),
            team_avg_shots=float(item["team_avg_shots"]) if item.get("team_avg_shots") is not None else None,
            has_upcoming_midweek_cup=bool(item.get("has_upcoming_midweek_cup", False)),
            is_first_half_only=bool(item.get("is_first_half_only", False)),
            is_intermediate_deadline=bool(item.get("is_intermediate_deadline", False)),
            is_compound_time_market=bool(item.get("is_compound_time_market", False)),
            sixth_sense_analysis=item.get("sixth_sense_analysis") or item.get("sixth_sense") or item.get("notes", ""),
            sixth_sense_risk_flags=item.get("sixth_sense_risk_flags", []),
            estimated_p_90=float(item["estimated_p_90"]) if item.get("estimated_p_90") is not None else None,
            xg_home=float(item["xg_home"]) if item.get("xg_home") is not None else None,
            xg_away=float(item["xg_away"]) if item.get("xg_away") is not None else None,
            avg_corners_home=float(item["avg_corners_home"]) if item.get("avg_corners_home") is not None else None,
            avg_corners_away=float(item["avg_corners_away"]) if item.get("avg_corners_away") is not None else None,
            estimated_p_1h=float(item.get("estimated_p_1h", 0.50)),
            estimated_p_2h=float(item.get("estimated_p_2h", 0.60)),
            player_name=item.get("player_name"),
            team_name=item.get("team_name"),
            fixture_id=item.get("fixture_id"),
            flashscore_match_id=item.get("flashscore_match_id"),
            official_starter_verified=bool(item.get("official_starter_verified", False)),
            kickoff_time=item.get("kickoff_time") or item.get("kickoff") or item.get("date_time"),
            verified_sources_checked=bool(item.get("verified_sources_checked", True)),
            verified_source_notes=str(item.get("verified_source_notes", "Fonti verificate (FootyStats/Sofascore)")),
            team_leagues=team_leagues_tuple,
            standings=item.get("standings"),
            require_verified_standings_framing=bool(item.get("require_verified_standings_framing", False)),
            secondary_kickoff_time=item.get("secondary_kickoff_time") or item.get("secondary_kickoff"),
            date_verified=item.get("date_verified") if "date_verified" in item else None,
        )
        candidates.append(c)
    return candidates, bankroll_val, stake_val


def validate_full_ticket(
    candidates: List[MarketCandidate],
    bankroll: float,
    proposed_stake: Optional[float] = None,
    min_certification_edge: Optional[float] = None,
    team_league_map: Optional[Dict[str, str]] = None,
    require_verified_date: bool = True,
    strict_certification_mode: bool = True,
) -> TicketValidationReport:
    resolved_map = load_production_team_league_map() if team_league_map is None else team_league_map
    pipeline = StrictTicketPipeline(
        min_certification_edge=min_certification_edge,
        team_league_map=resolved_map,
        require_verified_date=require_verified_date,
        strict_certification_mode=strict_certification_mode,
    )
    return pipeline.validate_ticket(candidates, current_bankroll=bankroll, proposed_stake=proposed_stake)


def validate_ticket_file(
    ticket_path: Path,
    bankroll: Optional[float] = None,
    proposed_stake: Optional[float] = None,
    min_certification_edge: Optional[float] = None,
    require_verified_date: bool = True,
    strict_certification_mode: bool = True,
) -> TicketValidationReport:
    payload = json.loads(Path(ticket_path).read_text(encoding="utf-8"))
    candidates, file_bankroll, file_stake = load_candidates_from_ticket_payload(payload)
    resolved_bankroll = bankroll if bankroll is not None else (file_bankroll if file_bankroll is not None else 100.0)
    resolved_stake = proposed_stake if proposed_stake is not None else file_stake
    return validate_full_ticket(
        candidates,
        bankroll=resolved_bankroll,
        proposed_stake=resolved_stake,
        min_certification_edge=min_certification_edge,
        require_verified_date=require_verified_date,
        strict_certification_mode=strict_certification_mode,
    )

def format_ticket_report(ticket_report: TicketValidationReport) -> str:
    lines = []
    lines.append("=" * 85)
    lines.append("🛡️  BAGENT STRICT VALIDATOR — AUDIT CERTIFICAZIONE TICKET PRE-SCHEDINA")
    lines.append("=" * 85)

    t_label = ticket_report.certification_label or ("CERTIFICATO VALUE (TIER-1)" if ticket_report.passed else "BOCCIATO")
    if ticket_report.passed:
        icon = "🟢" if t_label == "CERTIFICATO VALUE (TIER-1)" else "🟡"
        lines.append(f"STATUS GLOBALE: {icon} {t_label}")
    else:
        lines.append(f"STATUS GLOBALE: 🔴 BOCCIATO TASSATIVAMENTE (VIOLAZIONE PROTOCOLLI)")

    lines.append(
        f"• Selezioni Valide: {ticket_report.valid_selections}/{ticket_report.num_selections} (Limite max: 4)"
    )
    lines.append(f"• Quota Complessiva Valida (solo selezioni approvate): @{ticket_report.total_odds:.2f}")
    lines.append(
        f"• Stake Consigliato: €{ticket_report.recommended_stake:.2f} ({ticket_report.stake_percentage:.1f}% del bankroll) "
        f"| Vincita Potenziale: €{ticket_report.potential_win:.2f}"
    )

    lines.append("\n" + "-" * 85)
    lines.append("DETTAGLIO SELEZIONI:")
    lines.append("-" * 85)
    for idx, rep in enumerate(ticket_report.legs_reports, 1):
        lines.append(f"\n[SELEZIONE #{idx}]")
        lines.append(format_report(rep))

    if not ticket_report.passed:
        lines.append("\n" + "!" * 85)
        lines.append("🛑 MOTIVI BLOCCANTI RILEVATI DAL VALIDATORE:")
        lines.append("!" * 85)
        for r in ticket_report.rejection_reasons:
            lines.append(f"❌ {r}")
        lines.append("\nQUESTO TICKET È BLOCCATO. È VIETATO PROPORLO ALL'UTENTE SENZA CORREZIONI.")
    else:
        lines.append("\n" + "=" * 85)
        lines.append(f"✅ AUDIT COMPLETATO — ETICHETTA: {t_label}")
        lines.append("=" * 85)

    return "\n".join(lines)

def run_demo():
    print_banner("ESECUZIONE AUDIT DI PROVA SUI CASI LIMITE DI OGGI E DOMENICA", "=")
    
    # Test 1: Athletic Bilbao 1 Fisso @ 1.38 (Quello saltato oggi!)
    c1 = MarketCandidate(
        match_name="Athletic Bilbao vs Elche",
        tournament="La Liga",
        market_name="1 Fisso",
        bookmaker_odd=1.38,
        market_type="1X2",
        sixth_sense_analysis="Athletic favoritissimo al San Mames contro neopromossa.",
        estimated_p_90=0.74,
        kickoff_time="2026-10-04 14:00 CEST",
    )

    # Test 2: Liverpool Corner (Quello saltato oggi!)
    c2 = MarketCandidate(
        match_name="Liverpool vs Fulham",
        tournament="Premier League",
        market_name="1 Corner",
        bookmaker_odd=1.40,
        market_type="CORNER",
        team_avg_shots=11.2, # Sotto 18!
        sixth_sense_analysis="Liverpool attacca ad Anfield ma Fulham si difende ordinato.",
        estimated_p_90=0.75,
        kickoff_time="2026-10-04 16:00 CEST",
    )

    # Test 3: Arsenal MultiGol 1° Tempo prima della Champions (Quello saltato stasera!)
    c3 = MarketCandidate(
        match_name="Sunderland vs Arsenal",
        tournament="Premier League",
        market_name="MultiGol 1-3 1°Tempo",
        bookmaker_odd=1.43,
        market_type="FIRST_HALF",
        has_upcoming_midweek_cup=True,
        is_first_half_only=True,
        is_intermediate_deadline=True,
        sixth_sense_analysis="Arsenal gioca col Sunderland prima della Champions League.",
        sixth_sense_risk_flags=["MIDWEEK_CUP", "SLOW_START"],
        estimated_p_1h=0.68,
        kickoff_time="2026-10-04 18:30 CEST",
    )

    # Test 4: Selezione Protetta Valida per Domenica (Lecce vs Monza 1X + MultiGol 1-5)
    c4 = MarketCandidate(
        match_name="Lecce vs Monza",
        tournament="Serie A",
        market_name="1X + MultiGol 1-5",
        bookmaker_odd=1.35,
        market_type="COMBO",
        team_avg_shots=14.0,
        has_upcoming_midweek_cup=False,
        sixth_sense_analysis="Lecce al Via del Mare concede pochissimo a squadre di pari livello; la gara resta aperta nei novanta minuti.",
        xg_home=1.55,
        xg_away=0.95,
        kickoff_time="2026-10-04 20:45 CEST",
    )

    candidates = [c1, c2, c3, c4]
    ticket_rep = validate_full_ticket(candidates, bankroll=100.0, proposed_stake=10.0)
    print(format_ticket_report(ticket_rep))

def main():
    parser = argparse.ArgumentParser(description="Strict Validator di BAgent — Filtro Rigoroso Pre-Schedina")
    parser.add_argument("--demo", action="store_true", help="Esegui audit di prova sui casi storici ed evoluti")
    parser.add_argument("--bankroll", type=float, default=100.0, help="Bankroll liquido attuale in euro")
    parser.add_argument("--stake", type=float, default=None, help="Stake proposto in euro")
    parser.add_argument("--match", type=str, help="Nome della partita")
    parser.add_argument("--tournament", "--league", dest="tournament", type=str, default="", help="Campionato o torneo")
    parser.add_argument("--market", type=str, help="Nome del mercato proposto")
    parser.add_argument("--odd", type=float, help="Quota bookmaker")
    parser.add_argument("--type", type=str, default="", help="Tipologia mercato (1X2, CORNER, FIRST_HALF, COMBO, GOALS)")
    parser.add_argument("--shots", type=float, default=None, help="Media tiri registrata della squadra (per corner)")
    parser.add_argument("--midweek-cup", action="store_true", help="Squadra impegnata in coppe europee a breve")
    parser.add_argument("--p-real", type=float, default=None, help="Ignorato: la probabilità la calcola il motore Dixon-Coles")
    parser.add_argument("--xg-home", type=float, default=None, help="xG casa per il motore Dixon-Coles")
    parser.add_argument("--xg-away", type=float, default=None, help="xG ospite per il motore Dixon-Coles")
    parser.add_argument("--corners-home", type=float, default=None, help="Media corner casa")
    parser.add_argument("--corners-away", type=float, default=None, help="Media corner ospite")
    parser.add_argument("--first-half", action="store_true", help="Mercato limitato al 1° tempo")
    parser.add_argument("--kickoff", type=str, default=None, help="Data e ora di inizio (es. '2026-10-09 00:30')")
    parser.add_argument("--secondary-kickoff", type=str, default=None, help="Data e ora da fonte indipendente (hard gate BUG 5)")
    parser.add_argument("--require-verified-date", action="store_true", default=True, help="Richiedi conferma data cross-source (default ON)")
    parser.add_argument("--allow-unverified-date", action="store_true", help="Disattiva solo su richiesta esplicita la verifica data cross-source")
    parser.add_argument("--min-edge", type=float, default=None, help="Soglia minima edge per label CERTIFICATO VALUE (default da config/settings.py)")
    parser.add_argument("--sixth-sense", type=str, default="", help="Analisi Sesto Senso obbligatoria")
    parser.add_argument("--flashscore-id", type=str, default=None, help="ID match Flashscore per verifica formazione ufficiale Regola #88 (df_li_1_)")
    parser.add_argument("--starter-verified", action="store_true", help="Titolare ufficiale verificato nella formazione ufficiale")
    parser.add_argument("--ticket-json", type=str, help="JSON array o oggetto ticket completo (es. contenuto di data/ticket_oggi.json)")
    parser.add_argument("--ticket-file", type=str, help="Percorso file JSON del ticket da validare (es. data/ticket_oggi.json)")

    args = parser.parse_args()
    enforce_verified_date = not bool(args.allow_unverified_date)

    if args.demo:
        run_demo()
        return

    if args.ticket_file:
        try:
            res = validate_ticket_file(
                Path(args.ticket_file),
                bankroll=args.bankroll if "--bankroll" in sys.argv else None,
                proposed_stake=args.stake,
                min_certification_edge=args.min_edge,
                require_verified_date=enforce_verified_date,
                strict_certification_mode=True,
            )
            print(format_ticket_report(res))
            sys.exit(0 if res.passed else 1)
        except Exception as e:
            print(f"Errore validazione ticket file '{args.ticket_file}': {e}", file=sys.stderr)
            sys.exit(2)

    if args.ticket_json:
        try:
            payload = json.loads(args.ticket_json)
            candidates, file_bankroll, file_stake = load_candidates_from_ticket_payload(payload)
            bankroll_val = args.bankroll if "--bankroll" in sys.argv else (file_bankroll if file_bankroll is not None else args.bankroll)
            stake_val = args.stake if args.stake is not None else file_stake
            res = validate_full_ticket(
                candidates,
                bankroll=bankroll_val,
                proposed_stake=stake_val,
                min_certification_edge=args.min_edge,
                require_verified_date=enforce_verified_date,
                strict_certification_mode=True,
            )
            print(format_ticket_report(res))
            sys.exit(0 if res.passed else 1)
        except Exception as e:
            print(f"Errore parsing ticket JSON: {e}", file=sys.stderr)
            sys.exit(2)

    if args.match and args.market and args.odd:
        c = MarketCandidate(
            match_name=args.match,
            tournament=args.tournament,
            market_name=args.market,
            bookmaker_odd=args.odd,
            market_type=args.type,
            team_avg_shots=args.shots,
            has_upcoming_midweek_cup=args.midweek_cup,
            is_first_half_only=args.first_half,
            is_intermediate_deadline=args.first_half,
            sixth_sense_analysis=args.sixth_sense,
            xg_home=args.xg_home,
            xg_away=args.xg_away,
            avg_corners_home=args.corners_home,
            avg_corners_away=args.corners_away,
            kickoff_time=args.kickoff,
            secondary_kickoff_time=args.secondary_kickoff,
            flashscore_match_id=args.flashscore_id,
            official_starter_verified=args.starter_verified,
        )
        rep = validate_selection_cli(
            c,
            min_certification_edge=args.min_edge,
            require_verified_date=enforce_verified_date,
            strict_certification_mode=True,
        )
        print(format_report(rep))
        sys.exit(0 if rep.passed else 1)

    parser.print_help()

if __name__ == "__main__":
    main()
