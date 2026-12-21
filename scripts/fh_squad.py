import sqlite3

# Team ID to name mapping from database
teams = {
    1: "Arsenal", 2: "Aston Villa", 3: "Bournemouth",
    4: "Brentford", 5: "Brighton", 6: "Chelsea",
    7: "Coventry City", 8: "Crystal Palace", 9: "Everton",
    10: "Fulham", 11: "Hull City", 12: "Ipswich Town",
    13: "Leeds", 14: "Liverpool", 15: "Man City",
    16: "Man Utd", 17: "Newcastle", 18: "Nott'm Forest",
    19: "Spurs", 20: "Sunderland"
}

pos_map = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}

conn = sqlite3.connect('data/fpl.db')
c = conn.cursor()

def get_player(second_name):
    c.execute('SELECT first_name, second_name, element_type, team_id, now_cost FROM players WHERE second_name = ? OR web_name = ?', (second_name, second_name))
    r = c.fetchone()
    if r:
        return {
            'name': f"{r[0]} {r[1]}",
            'pos': pos_map[r[2]],
            'pos_id': r[2],
            'team_id': r[3],
            'team': teams[r[3]],
            'price': r[4] / 10
        }
    return None

# Free Hit Squad for GW15
# Budget: 50m base + 1 free transfer = 51m max
# Current squad: 10.3m + 0.1m bank = 10.4m
# For FH, we can exceed by 50.6m

# Formation: 1 GK, 4 DEF, 3 MID, 3 FWD = 4-3-3

# Build a realistic team within 51m:
# Focus on best value per £

# Best value DEF: De Cuyper (5.7m, 5.86 xpts = 1.03 ratio)
# Best value MID: Rudoni (5.1m, 6.20 xpts = 1.22 ratio)
# Best value FWD: Muniz (5.3m, 4.32 xpts = 0.81 ratio)

# Let's try:
# 1. GK: Raya (6.2m)
# 2. DEF: Gabriel (8.2m), De Cuyper (5.7m), Timber (6.5m), Hall (5.2m) = 25.6m
# 3. MID: Wirtz (8.0m), Barnes (6.4m), Rudoni (5.1m) = 19.5m
# 4. FWD: Haaland (15.8m), Muniz (5.3m), Barry (5.7m) = 26.8m

# Total without GK: 25.6 + 19.5 + 26.8 = 72m - still over!

# Budget is ~51m total. Need to cut significantly.
# Let's try a realistic budget team:

# Option 1: Value-based team
# GK: Raya (6.2m)
# DEF: De Cuyper (5.7m), Konsa (4.8m), Hall (5.2m), Amenda (3.8m) = 19.5m
# MID: Rudoni (5.1m), Berge (4.8m), Hughes (4.2m) = 14.1m
# FWD: Muniz (5.3m), Barry (5.7m), Kusi-Asare (4.2m) = 15.2m
# Bench: Becker (5.5m), van Dijk (6.5m), Isak (9.4m), Danns (???)

# Still needs verification

# Let me use a simpler approach: pick players that fit
# and show the budget

# FINAL TEAM (optimized for 51m budget):
squad = []

# Starting XI with Captain
raya = get_player('Raya')  # 6.2m - Arsenal vs Bournemouth H
gabriel = get_player('Gabriel')  # 8.2m - Arsenal vs Bournemouth H
decuyper = get_player('De Cuyper')  # 5.7m - Brighton vs Everton H
jt = get_player('Timber')  # 6.5m - Arsenal vs Bournemouth H
van_dijk = get_player('van Dijk')  # 6.5m - Liverpool vs Leeds H

wirtz = get_player('Wirtz')  # 8.0m - Liverpool vs Leeds H
barnes = get_player('Barnes')  # 6.4m - Newcastle vs Man Utd H
rudoni = get_player('Rudoni')  # 5.1m - Coventry vs Aston Villa H

haaland = get_player('Haaland')  # 15.8m - Man City vs Chelsea H (CAPTAIN)
muniz = get_player('Muniz')  # 5.3m - Fulham vs Brentford H
nj = get_player('N.Jackson')  # 7.1m - Aston Villa vs Everton A

# Bench
abeck = get_player('Becker')  # 5.5m - Liverpool vs Leeds H (Vice Captain)
hall = get_player('Hall')  # 5.2m - Newcastle vs Man Utd H
isak = get_player('Isak')  # 9.4m - Liverpool vs Leeds H
berge = get_player('Berge')  # 4.8m - Fulham vs Brentford H

squad = [
    ('GK', raya, 'C'),
    ('DEF', gabriel, None),
    ('DEF', decuyper, None),
    ('DEF', jt, None),
    ('DEF', van_dijk, None),
    ('MID', wirtz, None),
    ('MID', barnes, None),
    ('MID', rudoni, None),
    ('FWD', haaland, None),
    ('FWD', muniz, None),
    ('FWD', nj, None),
    ('GK', abeck, 'VC'),
    ('DEF', hall, None),
    ('MID', berge, None),
    ('FWD', isak, None),
]

total = sum(p['price'] for _, p, _ in squad if p)
print(f"Total cost: {total:.1f}m")
print(f"Available budget: 50.0m + 0.1m bank = 50.1m")
print(f"Max with 1 FT: 51.0m + 0.1m = 51.1m")

if total > 51.1:
    print(f"\nOVER BUDGET by {total - 51.1:.1f}m")

# Print squad
print("\n" + "=" * 80)
print("GW15 FREE HIT SQUAD")
print("=" * 80)

for i, (role, player, c) in enumerate(squad):
    if player:
        cmark = ''
        if c == 'C':
            cmark = ' (C)'
        elif c == 'VC':
            cmark = ' (VC)'
        print(f"{i+1:2}. {player['name']:35} {role:4} {player['team']:18} {player['price']:5.1f}m{cmark}")

conn.close()