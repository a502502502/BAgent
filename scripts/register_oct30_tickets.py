import sqlite3
import json
import os
import sys
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

root = r"C:\Users\demarj\.gemini\antigravity\scratch\BAgent"
db_paths = [
    os.path.join(root, "data", "bagent.db"),
    os.path.join(root, "storage", "database", "bagent.db")
]
active_tickets_file = os.path.join(root, "data", "active_user_tickets.json")

# Load existing active tickets
active_tickets = []
if os.path.exists(active_tickets_file):
    with open(active_tickets_file, "r", encoding="utf-8") as f:
        active_tickets = json.load(f)

# Define 3 tickets
tickets_to_register = [
    {
        "ticket_id": "TICKET_30OTT_MISTA_PROTETTA_ARGON",
        "date_created": "2026-10-30T10:30:00+01:00",
        "description": "Schedina #1 Mista Protetta Argon (Huracan, Elversberg, Lille, Galatasaray)",
        "booking_code": "635137",
        "num_legs": 4,
        "total_odds": 3.35,
        "stake_eur": 2.0,
        "payout_eur": 6.70,
        "profit_loss_eur": 0.0,
        "status": "PLACED",
        "strategy_type": "MISTA_PROTETTA_ARGON",
        "notes": "Netwin Booking Code: 635137",
        "legs": [
            ("TICKET_30OTT_MISTA_PROTETTA_ARGON", "Huracan vs Tigre", "Argentina", "CHANCE_MIX", "NoGol o Under 2.5", 1.25, 0.852, 6.5, "PENDING", 0.0),
            ("TICKET_30OTT_MISTA_PROTETTA_ARGON", "Elversberg vs Mainz", "Bundesliga", "CHANCE_MIX", "Chance Mix: X o Gol", 1.40, 0.814, 9.0, "PENDING", 0.0),
            ("TICKET_30OTT_MISTA_PROTETTA_ARGON", "Lilla vs Lens", "Ligue 1", "MULTIGOL", "MultiGol 1-5 Casa", 1.32, 0.814, 7.5, "PENDING", 0.0),
            ("TICKET_30OTT_MISTA_PROTETTA_ARGON", "Konyaspor Club vs Galatasaray", "Super Lig", "COMBO", "X2 + Under 4.5", 1.45, 0.763, 9.9, "PENDING", 0.0)
        ]
    },
    {
        "ticket_id": "TICKET_30OTT_SPECIALISTA_OVER25",
        "date_created": "2026-10-30T11:50:00+01:00",
        "description": "Schedina #2 Specialista Over 2.5 (PSG, Rennes, Mainz, Villarreal)",
        "booking_code": "537118",
        "num_legs": 4,
        "total_odds": 4.84,
        "stake_eur": 1.5,
        "payout_eur": 7.26,
        "profit_loss_eur": 0.0,
        "status": "PLACED",
        "strategy_type": "SPECIALISTA_OVER25_GOAL",
        "notes": "Netwin Booking Code: 537118",
        "legs": [
            ("TICKET_30OTT_SPECIALISTA_OVER25", "Le Havre vs Psg", "Ligue 1", "GOALS", "Over 2.5", 1.41, 0.732, 3.2, "PENDING", 0.0),
            ("TICKET_30OTT_SPECIALISTA_OVER25", "Nizza vs Rennes", "Ligue 1", "GOALS", "Over 2.5", 1.57, 0.649, 2.0, "PENDING", 0.0),
            ("TICKET_30OTT_SPECIALISTA_OVER25", "Elversberg vs Mainz", "Bundesliga", "GOALS", "Over 2.5", 1.54, 0.821, 26.0, "PENDING", 0.0),
            ("TICKET_30OTT_SPECIALISTA_OVER25", "Villarreal vs Espanyol", "LaLiga", "GOALS", "Over 2.5", 1.42, 0.609, 0.0, "PENDING", 0.0)
        ]
    },
    {
        "ticket_id": "TICKET_30OTT_SPECIALISTA_CARTELLINI",
        "date_created": "2026-10-30T11:55:00+01:00",
        "description": "Schedina #3 Specialista Cartellini (Galatasaray, Sporting, Huracan, Estudiantes)",
        "booking_code": "653370",
        "num_legs": 4,
        "total_odds": 5.62,
        "stake_eur": 1.5,
        "payout_eur": 8.43,
        "profit_loss_eur": 0.0,
        "status": "PLACED",
        "strategy_type": "SPECIALISTA_CARTELLINI",
        "notes": "Netwin Booking Code: 653370",
        "legs": [
            ("TICKET_30OTT_SPECIALISTA_CARTELLINI", "Konyaspor Club vs Galatasaray", "Super Lig", "CARDS", "Over 3.5 Cartellini", 1.39, 0.78, 8.4, "PENDING", 0.0),
            ("TICKET_30OTT_SPECIALISTA_CARTELLINI", "Casa Pia vs Sporting", "Primeira Liga", "CARDS", "Over 3.5 Cartellini", 1.55, 0.72, 11.6, "PENDING", 0.0),
            ("TICKET_30OTT_SPECIALISTA_CARTELLINI", "Huracan vs Tigre", "Liga Profesional", "CARDS", "Over 4.5 Cartellini", 1.50, 0.75, 12.5, "PENDING", 0.0),
            ("TICKET_30OTT_SPECIALISTA_CARTELLINI", "Estudiantes Rio Cuarto vs Gimnasia La Plata", "Liga Profesional", "CARDS", "Over 4.5 Cartellini", 1.74, 0.65, 13.1, "PENDING", 0.0)
        ]
    }
]

# 1. Update SQLite DBs
for dbp in db_paths:
    if not os.path.exists(dbp):
        continue
    conn = sqlite3.connect(dbp)
    cur = conn.cursor()
    for t in tickets_to_register:
        cur.execute("""
            INSERT OR REPLACE INTO ticket_ledger 
            (ticket_id, date_created, description, num_legs, total_odds, stake_eur, payout_eur, profit_loss_eur, status, strategy_type, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            t["ticket_id"], t["date_created"], t["description"], t["num_legs"],
            t["total_odds"], t["stake_eur"], t["payout_eur"], t["profit_loss_eur"],
            t["status"], t["strategy_type"], t["notes"]
        ))
        
        # Clear previous legs for this ticket_id if any
        cur.execute("DELETE FROM bet_leg_ledger WHERE ticket_id = ?", (t["ticket_id"],))
        
        for leg in t["legs"]:
            cur.execute("""
                INSERT INTO bet_leg_ledger 
                (ticket_id, match_name, tournament, market_category, selection, odds, estimated_prob, edge_pct, result_status, clv_pct)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, leg)
            
    conn.commit()
    conn.close()
    print(f"DB aggiornato con successo: {dbp}")

# 2. Update active_user_tickets.json
for t in tickets_to_register:
    # check if already in active_tickets
    existing = [x for x in active_tickets if x.get("ticket_id") == t["ticket_id"]]
    json_entry = {
        "ticket_id": t["ticket_id"],
        "date_created": t["date_created"],
        "stake_eur": t["stake_eur"],
        "total_odds": t["total_odds"],
        "potential_payout_eur": t["payout_eur"],
        "status": "PLACED",
        "booking_code": t["booking_code"],
        "strategy": t["strategy_type"],
        "legs": [
            {
                "match": leg[1],
                "tournament": leg[2],
                "market": leg[4],
                "odds": leg[5],
                "status": "PENDING"
            }
            for leg in t["legs"]
        ]
    }
    if existing:
        active_tickets = [x if x.get("ticket_id") != t["ticket_id"] else json_entry for x in active_tickets]
    else:
        active_tickets.append(json_entry)

with open(active_tickets_file, "w", encoding="utf-8") as f:
    json.dump(active_tickets, f, indent=2, ensure_ascii=False)

print("active_user_tickets.json aggiornato con successo!")
