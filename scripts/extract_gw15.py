import json
import sqlite3

# Team ID to name mapping from bootstrap static
teams = {
    1: "Arsenal",
    2: "Aston Villa",
    3: "Brighton",
    4: "Burnley",
    5: "Chelsea",
    6: "Crystal Palace",
    7: "Everton",
    8: "Fulham",
    9: "Leeds",
    10: "Leicester",
    11: "Liverpool",
    12: "Man City",
    13: "Man United",
    14: "Newcastle",
    15: "Norwich",
    16: "Southampton",
    17: "Spurs",
    18: "Watford",
    19: "West Ham",
    20: "Wolves"
}

# Get GW15 fixtures from database
conn = sqlite3.connect('data/fpl.db')
c = conn.cursor()

c.execute('''
    SELECT f.fixture_id, f.home_team_id, f.away_team_id, f.kickoff_utc
    FROM fixtures f
    WHERE f.gameweek = 15
    ORDER BY f.fixture_id
''')
fixtures = c.fetchall()

# Build fixture lookup: for each team, who do they play and is it home/away
team_opponents = {}
for f in fixtures:
    fixture_id, home_id, away_id, kickoff = f
    home_name = teams.get(home_id, f"ID:{home_id}")
    away_name = teams.get(away_id, f"ID:{away_id}")
    team_opponents[home_id] = {'opp': away_name, 'venue': 'H', 'kickoff': kickoff}
    team_opponents[away_id] = {'opp': home_name, 'venue': 'A', 'kickoff': kickoff}

print("GW15 FIXTURES (team, opponent, H/A):")
print("=" * 80)

for team_id in sorted(team_opponents.keys()):
    team_name = teams.get(team_id, f"ID:{team_id}")
    opp = team_opponents[team_id]
    venue = opp['venue']
    opp_name = opp['opp']
    print(f"{team_name:20} vs {opp_name:20} ({venue})")

print("\n" + "=" * 80)
print(f"Total fixtures: {len(fixtures)} (GW15 - Double header)")
print(f"GW16 will have the reverse fixtures (BGW)")

# Get current squad from my_picks table (GW14)
print("\n\nCURRENT SQUAD (from GW14 picks):")
print("=" * 80)

c.execute('''
    SELECT mp.slot, mp.player_id, mp.is_captain, mp.is_vice_captain,
           p.first_name, p.second_name, p.team_id, p.now_cost
    FROM my_picks mp
    JOIN players p ON mp.player_id = p.player_id
    JOIN teams t ON p.team_id = t.team_id
    WHERE mp.gameweek = 14
    ORDER BY mp.slot
''')
squad_data = c.fetchall()

# Calculate total value and bank
total_value = sum(row[7] / 10 for row in squad_data)
c.execute("SELECT bank FROM my_gw WHERE gameweek = 14")
bank_row = c.fetchone()
bank = bank_row[0] / 100 if bank_row else 0

print(f"Bank: {bank:.2f}m, Value: {total_value/10:.1f}m")
total_budget = total_value/10 + bank
print(f"Total budget: {total_budget:.1f}m")

captain = None
vice = None
for row in squad_data:
    if row[2]:  # is_captain
        captain = f"{row[4]} {row[5]}"
    if row[3]:  # is_vice_captain
        vice = f"{row[4]} {row[5]}"

print(f"Captain: {captain}, Vice: {vice}")

pos_map = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
print("\nSquad (slot order):")
for row in squad_data:
    slot, player_id, is_captain, is_vice_captain, first_name, second_name, team_id, price = row
    name = f"{first_name} {second_name}"
    cpos = " (C)" if is_captain else ""
    cpos = " (V)" if is_vice_captain and not is_captain else cpos
    # Get position from players table
    c.execute("SELECT element_type FROM players WHERE player_id = ?", (player_id,))
    pos_id = c.fetchone()[0]
    pos = pos_map.get(pos_id, "?")
    team_name = teams.get(team_id, f"ID:{team_id}")
    bench = " [BENCH]" if slot > 15 else ""
    print(f"  Slot {slot:2}: {name:30} {pos:4} {team_name:15} {price/10:.1f}m{cpos}{bench}")

conn.close()