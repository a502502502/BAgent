#!/usr/bin/env python3
"""
scripts/build_verified_ticket.py — Certificatore Rigoroso Schedine BAgent (Regole #40, #41, #42, #43).

Esegue l'audit sequenziale obbligatorio prima di piazzare o proporre qualsiasi ticket:
1. Controllo Roster & Trasferimenti 2026/2027 (DB + API Transfers)
2. Controllo Lista Infortunati / Indisponibili (/injuries)
3. Controllo Formazioni Ufficiali Titolari (/fixtures/lineups)
4. Sesto Senso & Intelligence Tattica (OBBLIGATORIO: rassegna, spogliatoio, trappole)
5. Calcolo Probabilità Reale Coniugata (Poisson & Modelli Tempi)
6. Filtro Edge Matematico Reale (Minimo +4.0%)
7. Mercati 1° Tempo (Pienamente ammessi da quota >= 1.20 via Poisson split xG)
8. Money Management (Kelly Frazionario calcolato sul Bankroll attuale)

Uso CLI:
    python scripts/build_verified_ticket.py --bankroll 100.0 --demo
"""

from __future__ import annotations
import sys
import json
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.betting.strict_ticket_pipeline import StrictTicketPipeline, MarketCandidate
from services.betting.certified_ticket_publisher import audit_and_publish
from services.football.team_league_resolver import TeamLeagueResolver, load_production_team_league_map


def enrich_candidate_guards(
    candidate: MarketCandidate,
    resolver: TeamLeagueResolver | None = None,
) -> MarketCandidate:
    """Popola `team_leagues` da `team_league_2026` e attiva il guard standings se assenti."""
    res = resolver or TeamLeagueResolver()
    if candidate.team_leagues is None:
        h_lg, a_lg = res.resolve_match_leagues(candidate.match_name)
        if h_lg or a_lg:
            candidate.team_leagues = (h_lg, a_lg)
    if candidate.standings is None:
        candidate.require_verified_standings_framing = True
    return candidate


def run_ticket_audit(
    candidates: list[MarketCandidate],
    current_bankroll: float,
    *,
    send_telegram: bool = False,
    ticket_name: str = "Master Ticket Certificato",
    require_verified_date: bool = True,
):
    resolver = TeamLeagueResolver()
    enriched = [enrich_candidate_guards(c, resolver=resolver) for c in candidates]
    pipeline = StrictTicketPipeline.for_certification(
        team_league_map=load_production_team_league_map(),
        require_verified_date=require_verified_date,
    )

    print("\n" + "=" * 85)
    print("🛡️  BAGENT PROTOCOLLO DEI COMANDAMENTI PRE-SCHEDINA CON SESTO SENSO (Regola #41 & #43)")
    print(f"💰  Bankroll Attuale di Riferimento: €{current_bankroll:.2f}")
    print("=" * 85)

    ticket_rep = pipeline.validate_ticket(enriched, current_bankroll=current_bankroll)
    approved_candidates = [
        rep.candidate
        for rep in ticket_rep.legs_reports
        if rep.passed and rep.verdict in {"STELLA", "OCCHIO"}
    ]

    for idx, rep in enumerate(ticket_rep.legs_reports, 1):
        c = rep.candidate
        print(f"\n[SELEZIONE #{idx}] {c.match_name} ({c.tournament})")
        print(f"   📅 Data e Ora:        {c.kickoff_time or 'NON SPECIFICATA'} | Fonte 2: {c.secondary_kickoff_time or ('VERIFICATA' if c.date_verified else 'NON CONFERMATA')}")
        print(f"   🏟️  Leghe Reali:       {c.team_leagues or 'NON CENSITE'}")
        print(f"   Mercato Proposto: '{c.market_name}' @ quota {c.bookmaker_odd:.2f}")
        if c.player_name:
            print(
                f"   Target Giocatore: {c.player_name} "
                f"(Squadra: {c.team_name or 'N/D'}) | Fixture ID: {c.fixture_id or 'N/D'}"
            )

        if rep.passed and rep.verdict != "CROCE":
            print(f"   🟢 ESITO: {rep.certification_label} [Verdetto: {rep.verdict}]")
            print(f"   🧠 Sesto Senso:       {c.sixth_sense_analysis}")
            print(
                f"   📊 Probabilità Reale: {rep.real_probability*100:.1f}% | "
                f"Fair Odd: @{rep.fair_odds:.2f}"
            )
            print(f"   ⭐ Edge Matematico:    {rep.mathematical_edge*100:+.1f}%")
            print(f"   🔬 Dettagli:          {rep.details}")
        elif rep.passed and rep.verdict == "CROCE":
            print(f"   🔴 ESITO: {rep.certification_label} [Verdetto: CROCE — ESCLUSA]")
            print(f"   📉 Edge Calcolato:    {rep.mathematical_edge*100:+.1f}% (Fair Odd: @{rep.fair_odds:.2f})")
        else:
            print(f"   🔴 ESITO: BLOCCATO ALLA FONTE (Fase {rep.stage_failed})")
            print(f"   ⚠️  Motivo Blocco:    {rep.rejection_reason}")
            if c.sixth_sense_analysis:
                print(f"   🧠 Sesto Senso:       {c.sixth_sense_analysis}")
            if rep.mathematical_edge != 0.0:
                print(
                    f"   📉 Edge Calcolato:    {rep.mathematical_edge*100:+.1f}% "
                    f"(Fair Odd: @{rep.fair_odds:.2f})"
                )

    print("\n" + "=" * 85)
    print("📋 RIEPILOGO FINALE TICKET")
    print("=" * 85)
    print(f"• Etichetta Globale:             {ticket_rep.certification_label}")
    print(f"• Selezioni Valide / Proposte:   {ticket_rep.valid_selections} / {ticket_rep.num_selections}")

    if not ticket_rep.passed:
        print(
            f"🚨 TICKET BOCCIATO ({len(ticket_rep.excluded_legs)} selezioni scartate/CROCE o violazione protocolli):"
        )
        for reason in ticket_rep.rejection_reasons:
            print(f"   ❌ {reason}")
        print(f"• Quota Residua Solo Valide:     @{ticket_rep.total_odds:.2f}")
    else:
        print(f"• Quota Totale Valida:           @{ticket_rep.total_odds:.2f}")
        print(
            f"• Stake Consigliato:             €{ticket_rep.recommended_stake:.2f} "
            f"({ticket_rep.stake_percentage:.1f}% del bankroll)"
        )
        print(f"• Vincita Potenziale Stimata:     €{ticket_rep.potential_win:.2f}")
        print(f"\n✅ TICKET AMMESSO — ETICHETTA: {ticket_rep.certification_label}")

        if send_telegram:
            pub = audit_and_publish(
                approved_candidates,
                bankroll=current_bankroll,
                ticket_name=ticket_name,
                send_telegram=True,
            )
            if pub.get("telegram_sent"):
                print("📲 Inviato su Telegram con pulsante PRENOTA SU NETWIN (1-Click).")
            else:
                print(f"⚠️  Invio Telegram fallito: {pub.get('error', 'token/chat mancanti?')}")
    print("=" * 85 + "\n")
    return ticket_rep


def main():
    parser = argparse.ArgumentParser(
        description="Audit Pre-Schedina con Protocollo Matematico & Sesto Senso"
    )
    parser.add_argument("--bankroll", type=float, default=100.0, help="Bankroll liquido disponibile")
    parser.add_argument("--file", type=str, help="File JSON con candidati")
    parser.add_argument("--demo", action="store_true", help="Esegui demo con match reali Champions League")
    parser.add_argument(
        "--telegram",
        action="store_true",
        help="Dopo certificazione, invia Master Ticket 1-Click su Telegram",
    )
    parser.add_argument("--ticket-name", type=str, default="Master Ticket Certificato")
    args = parser.parse_args()

    resolver = TeamLeagueResolver()

    if args.demo:
        demo_candidates = [
            enrich_candidate_guards(
                MarketCandidate(
                    match_name="PSV Eindhoven vs Shakhtar Donetsk",
                    tournament="Champions League",
                    market_name="1X + Over 1.5",
                    bookmaker_odd=1.31,
                    xg_home=1.9,
                    xg_away=0.8,
                    kickoff_time="2026-12-09 21:00 CET",
                    secondary_kickoff_time="2026-12-09 21:00 CET",
                    date_verified=True,
                    require_verified_standings_framing=True,
                    sixth_sense_analysis=(
                        "PSV con forte spinta interna al Philips Stadion e Shakhtar organizzato in transizione. "
                        "Il mercato 1X+Over 1.5 protegge dal pareggio con gol."
                    ),
                ),
                resolver=resolver,
            ),
            enrich_candidate_guards(
                MarketCandidate(
                    match_name="Fenerbahce vs AS Roma",
                    tournament="Champions League",
                    market_name="MultiGol 1-3 Ospite",
                    bookmaker_odd=1.30,
                    xg_home=1.1,
                    xg_away=1.4,
                    kickoff_time="2026-12-09 18:45 CET",
                    secondary_kickoff_time="2026-12-09 18:45 CET",
                    date_verified=True,
                    require_verified_standings_framing=True,
                    sixth_sense_analysis=(
                        "Roma con assetto propositivo in trasferta europea; volume di tiro regolare senza eccessi."
                    ),
                ),
                resolver=resolver,
            ),
            enrich_candidate_guards(
                MarketCandidate(
                    match_name="Como vs RB Leipzig",
                    tournament="Champions League",
                    market_name="MultiGol 1-3 Casa",
                    bookmaker_odd=1.32,
                    xg_home=1.3,
                    xg_away=1.5,
                    kickoff_time="2026-12-09 21:00 CET",
                    secondary_kickoff_time="2026-12-09 21:00 CET",
                    date_verified=True,
                    require_verified_standings_framing=True,
                    sixth_sense_analysis=(
                        "Ritmo aperto al Sinigaglia su transizioni rapide; Lipsia concede spazi in campo aperto."
                    ),
                ),
                resolver=resolver,
            ),
            enrich_candidate_guards(
                MarketCandidate(
                    match_name="Bayern Monaco vs Bodo Glimt",
                    tournament="Champions League",
                    market_name="Casa Segna in Entrambi i Tempi",
                    bookmaker_odd=1.20,
                    estimated_p_1h=0.75,
                    estimated_p_2h=0.85,
                    is_compound_time_market=True,
                    is_intermediate_deadline=True,
                    kickoff_time="2026-12-09 21:00 CET",
                    secondary_kickoff_time="2026-12-09 21:00 CET",
                    date_verified=True,
                    require_verified_standings_framing=True,
                    sixth_sense_analysis=(
                        "Bayern con tendenza ad avvio diesel contro blocchi bassi scandinavi. "
                        "Rischio 0-0 al 45' altissimo."
                    ),
                    sixth_sense_risk_flags=["SLOW_START"],
                ),
                resolver=resolver,
            ),
        ]
        run_ticket_audit(
            demo_candidates,
            args.bankroll,
            send_telegram=args.telegram,
            ticket_name=args.ticket_name,
        )
    elif args.file:
        from scripts.strict_validator import load_candidates_from_ticket_payload

        p = Path(args.file)
        if not p.exists():
            print(f"File {args.file} non trovato.")
            return
        payload = json.loads(p.read_text(encoding="utf-8"))
        candidates, file_bankroll, _ = load_candidates_from_ticket_payload(payload)
        run_ticket_audit(
            candidates,
            file_bankroll if file_bankroll is not None and "--bankroll" not in sys.argv else args.bankroll,
            send_telegram=args.telegram,
            ticket_name=args.ticket_name,
        )
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
