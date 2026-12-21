import sqlite3
conn = sqlite3.connect('data/fpl.db')
c = conn.cursor()
# Get GW15 fixtures with team names
c.execute('''
    SELECT t.name as team, o.name as opponent,
           CASE WHEN f.home_team_id = f.team_id THEN "H" ELSE "A" END as venue,
           f.gameweek
    FROM fixtures f
    JOIN teams t ON f.team_id = t.team_id
    JOIN teams o ON f.away_team_id = o.team_id
    WHERE f.gameweek = 15
    ORDER BY f.fixture_id
''')
print('GW15 FIXTURES (team, opponent, H/A):')
print('='*70)
for row in c.fetchall():
    team, opp, venue, gw = row
    print(f'{team:20} vs {opp:20} ({venue})')
conn.close()