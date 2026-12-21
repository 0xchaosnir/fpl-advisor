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

# Build cheapest possible bench
# GK option: Steele (3.9m) - Brighton vs Everton (H) - good fixture
# DEF option: Amenda (3.8m) - Coventry vs Aston Villa (H)
# MID option: Hughes (4.2m) - Crystal Palace vs Man Utd (H)
# FWD option: Kusi-Asare (4.2m) - Fulham vs Brentford (H)

# But wait - Fulham plays Brentford, so Kusi-Asare (Fulham) is good!
# Crystal Palace plays Man Utd, so Hughes is good!

bench = [
    ('GK', get_player('Steele'), 'Brighton vs Everton H - 3.9m'),
    ('DEF', get_player('Amenda'), 'Coventry vs Aston Villa H - 3.8m'),
    ('MID', get_player('Hughes'), 'Crystal Palace vs Man Utd H - 4.2m'),
    ('FWD', get_player('Kusi-Asare'), 'Fulham vs Brentford H - 4.2m'),
]

bench_total = sum(p['price'] for _, p, _ in bench if p)
print(f"Cheapest bench total: {bench_total:.1f}m")

# Now build the full squad
squad = []

# Starting XI with Captain
raya = get_player('Raya')  # 6.2m - Arsenal vs Bournemouth H
gabriel = get_player('Gabriel')  # 8.2m - Arsenal vs Bournemouth H
decuyper = get_player('De Cuyper')  # 5.7m - Brighton vs Everton H
jt = get_player('Timber')  # 6.5m - Arsenal vs Bournemouth H

# Use Van Dijk since budget allows, or Hall
vd = get_player('van Dijk')  # 6.5m - Liverpool vs Leeds H

wirtz = get_player('Wirtz')  # 8.0m - Liverpool vs Leeds H
barnes = get_player('Barnes')  # 6.4m - Newcastle vs Man Utd H
bf = get_player('B.Fernandes')  # 11.6m - Man Utd vs Crystal Palace H

haaland = get_player('Haaland')  # 15.8m - Man City vs Chelsea H
isak = get_player('Isak')  # 9.4m - Liverpool vs Leeds H
nj = get_player('N.Jackson')  # 7.1m - Aston Villa vs Everton A

# Starting XI
squad = [
    ('GK', raya, 'C'),
    ('DEF', gabriel, None),
    ('DEF', decuyper, None),
    ('DEF', jt, None),
    ('DEF', vd, None),  # Van Dijk at 75% - good value
    ('MID', wirtz, None),
    ('MID', barnes, None),
    ('MID', bf, None),
    ('FWD', haaland, None),
    ('FWD', isak, None),
    ('FWD', nj, None),
]

# Add cheapest bench
squad.extend([
    ('GK', get_player('Steele'), 'VC'),  # Cheapest GK option
    ('DEF', get_player('Amenda'), None),
    ('MID', get_player('Hughes'), None),
    ('FWD', get_player('Kusi-Asare'), None),
])

total = sum(p['price'] for _, p, _ in squad if p)
print(f"\nTotal squad cost: {total:.1f}m")

# Print
print("\n" + "=" * 80)
print("GW15 FREE HIT SQUAD (Champion Team)")
print("=" * 80)
for i, (role, player, c) in enumerate(squad):
    if player:
        cmark = ''
        if c == 'C':
            cmark = ' (C)'
        elif 'VC' in str(c):
            cmark = ' (VC)'
        print(f"{i+1:2}. {player['name']:35} {role:4} {player['team']:18} {player['price']:5.1f}m{cmark}")

conn.close()