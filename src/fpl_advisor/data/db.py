"""SQLite database layer for FPL Advisor."""
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from ..paths import get_paths
from ..logging import get_logger

logger = get_logger(__name__)

SCHEMA = """
-- Teams table
CREATE TABLE IF NOT EXISTS teams (
    team_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    short_name TEXT NOT NULL,
    strength_overall_home INTEGER,
    strength_overall_away INTEGER,
    strength_attack_home INTEGER,
    strength_attack_away INTEGER,
    strength_defence_home INTEGER,
    strength_defence_away INTEGER,
    pulse_id INTEGER,
    fetched_at TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Players table
CREATE TABLE IF NOT EXISTS players (
    player_id INTEGER PRIMARY KEY,
    first_name TEXT NOT NULL,
    second_name TEXT NOT NULL,
    web_name TEXT NOT NULL,
    team_id INTEGER NOT NULL,
    element_type INTEGER NOT NULL,  -- 1=GK, 2=DEF, 3=MID, 4=FWD
    now_cost INTEGER NOT NULL,  -- in tenths
    selected_by_percent REAL,
    form REAL,
    points_per_game REAL,
    ep_next REAL,
    ep_this REAL,
    event_points INTEGER,
    status TEXT,
    chance_of_playing_next_round INTEGER,
    chance_of_playing_this_round INTEGER,
    news TEXT,
    news_added TIMESTAMP,
    photo TEXT,
    dreamteam_count INTEGER,
    in_dreamteam BOOLEAN,
    removed BOOLEAN,
    special BOOLEAN,
    total_points INTEGER,
    goals_scored INTEGER,
    assists INTEGER,
    clean_sheets INTEGER,
    goals_conceded INTEGER,
    own_goals INTEGER,
    penalties_saved INTEGER,
    penalties_missed INTEGER,
    yellow_cards INTEGER,
    red_cards INTEGER,
    saves INTEGER,
    bonus INTEGER,
    bps INTEGER,
    influence REAL,
    creativity REAL,
    threat REAL,
    ict_index REAL,
    starts INTEGER,
    expected_goals REAL,
    expected_assists REAL,
    expected_goal_involvements REAL,
    expected_goals_conceded REAL,
    clearances_blocks_interceptions INTEGER,
    recoveries INTEGER,
    tackles INTEGER,
    defensive_contribution INTEGER,
    fetched_at TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (team_id) REFERENCES teams(team_id)
);

-- Fixtures table
CREATE TABLE IF NOT EXISTS fixtures (
    fixture_id INTEGER PRIMARY KEY,
    code INTEGER,
    gameweek INTEGER NOT NULL,
    kickoff_utc TIMESTAMP NOT NULL,
    home_team_id INTEGER NOT NULL,
    away_team_id INTEGER NOT NULL,
    finished BOOLEAN NOT NULL DEFAULT 0,
    home_goals INTEGER,
    away_goals INTEGER,
    minutes INTEGER,
    provisional_start_time BOOLEAN,
    team_h_difficulty INTEGER,
    team_a_difficulty INTEGER,
    fetched_at TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (home_team_id) REFERENCES teams(team_id),
    FOREIGN KEY (away_team_id) REFERENCES teams(team_id)
);

-- Fixture bookmaker odds
CREATE TABLE IF NOT EXISTS fixture_odds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fixture_id INTEGER NOT NULL REFERENCES fixtures(fixture_id),
    gameweek INTEGER NOT NULL,
    home_team_id INTEGER NOT NULL,
    away_team_id INTEGER NOT NULL,
    home_win_odds REAL NOT NULL,
    draw_odds REAL NOT NULL,
    away_win_odds REAL NOT NULL,
    over_2_5_odds REAL,
    under_2_5_odds REAL,
    source TEXT NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    UNIQUE(fixture_id, source)
);

-- Player gameweek stats
CREATE TABLE IF NOT EXISTS player_gw (
    player_id INTEGER NOT NULL,
    gameweek INTEGER NOT NULL,
    fixture_id INTEGER,
    minutes INTEGER,
    started BOOLEAN,
    points INTEGER,
    goals INTEGER,
    assists INTEGER,
    clean_sheets INTEGER,
    saves INTEGER,
    bonus INTEGER,
    bps INTEGER,
    xg REAL,
    xa REAL,
    defensive_contribution INTEGER,
    goals_conceded INTEGER,
    own_goals INTEGER,
    penalties_saved INTEGER,
    penalties_missed INTEGER,
    yellow_cards INTEGER,
    red_cards INTEGER,
    expected_goals REAL,
    expected_assists REAL,
    expected_goal_involvements REAL,
    expected_goals_conceded REAL,
    fetched_at TIMESTAMP,
    PRIMARY KEY (player_id, gameweek),
    FOREIGN KEY (player_id) REFERENCES players(player_id),
    FOREIGN KEY (fixture_id) REFERENCES fixtures(fixture_id)
);

-- My picks per gameweek
CREATE TABLE IF NOT EXISTS my_picks (
    gameweek INTEGER NOT NULL,
    slot INTEGER NOT NULL,  -- 1-15
    player_id INTEGER NOT NULL,
    multiplier INTEGER NOT NULL,
    is_captain BOOLEAN NOT NULL DEFAULT 0,
    is_vice_captain BOOLEAN NOT NULL DEFAULT 0,
    fetched_at TIMESTAMP,
    PRIMARY KEY (gameweek, slot),
    FOREIGN KEY (player_id) REFERENCES players(player_id)
);

-- My gameweek summary
CREATE TABLE IF NOT EXISTS my_gw (
    gameweek INTEGER PRIMARY KEY,
    points INTEGER,
    transfers_cost INTEGER,
    chip TEXT,
    bank INTEGER,
    value INTEGER,
    rank INTEGER,
    overall_rank INTEGER,
    total_points INTEGER,
    event_transfers INTEGER,
    points_on_bench INTEGER,
    fetched_at TIMESTAMP
);

-- My transfers
CREATE TABLE IF NOT EXISTS my_transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gameweek INTEGER NOT NULL,
    out_player_id INTEGER NOT NULL,
    in_player_id INTEGER NOT NULL,
    out_price INTEGER NOT NULL,
    in_price INTEGER NOT NULL,
    time TIMESTAMP NOT NULL,
    fetched_at TIMESTAMP,
    FOREIGN KEY (out_player_id) REFERENCES players(player_id),
    FOREIGN KEY (in_player_id) REFERENCES players(player_id)
);

-- Snapshots (point-in-time data)
CREATE TABLE IF NOT EXISTS snapshots (
    ts TIMESTAMP NOT NULL,
    player_id INTEGER NOT NULL,
    price INTEGER,
    form REAL,
    ep_next REAL,
    chance_next INTEGER,
    selected_by REAL,
    transfers_in INTEGER,
    transfers_out INTEGER,
    PRIMARY KEY (ts, player_id),
    FOREIGN KEY (player_id) REFERENCES players(player_id)
);

-- Engine decision log (backtest-driven model selection)
CREATE TABLE IF NOT EXISTS engine_decision (
    engine_name TEXT PRIMARY KEY,
    mae REAL NOT NULL,
    rmse REAL,
    spearman REAL,
    n_gw_tested INTEGER NOT NULL,
    computed_at TIMESTAMP NOT NULL,
    git_sha TEXT
);

-- Decisions log
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gameweek INTEGER NOT NULL,
    kind TEXT NOT NULL,  -- 'captain', 'transfer', 'chip', etc.
    payload_json TEXT NOT NULL,
    model_version TEXT NOT NULL,
    data_as_of TIMESTAMP NOT NULL,
    outcome_json TEXT,
    outcome_recorded_at TIMESTAMP,
    resolved BOOLEAN DEFAULT 0
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_fixtures_gameweek ON fixtures(gameweek);
CREATE INDEX IF NOT EXISTS idx_fixtures_kickoff ON fixtures(kickoff_utc);
CREATE INDEX IF NOT EXISTS idx_player_gw_gameweek ON player_gw(gameweek);
CREATE INDEX IF NOT EXISTS idx_my_picks_gameweek ON my_picks(gameweek);
CREATE INDEX IF NOT EXISTS idx_my_transfers_gameweek ON my_transfers(gameweek);
CREATE INDEX IF NOT EXISTS idx_snapshots_ts ON snapshots(ts);
CREATE INDEX IF NOT EXISTS idx_decisions_gameweek ON decisions(gameweek);
CREATE INDEX IF NOT EXISTS idx_decisions_resolved ON decisions(resolved);
"""


class Database:
    """SQLite database wrapper."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or get_paths().db_file
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        """Initialize database schema."""
        with self._conn() as conn:
            conn.executescript(SCHEMA)
            conn.commit()
        logger.info("Database initialized", path=str(self.db_path))

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection, None, None]:
        """Get database connection."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """Execute a single statement."""
        with self._conn() as conn:
            cursor = conn.execute(sql, params)
            conn.commit()
            return cursor

    def executemany(self, sql: str, params_list: List[tuple]) -> None:
        """Execute many statements."""
        with self._conn() as conn:
            conn.executemany(sql, params_list)
            conn.commit()

    def fetchone(self, sql: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
        """Fetch one row as dict."""
        with self._conn() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def fetchall(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        """Fetch all rows as list of dicts."""
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in rows]

    def get_team(self, team_id: int) -> Optional[Dict[str, Any]]:
        """Get team by ID."""
        return self.fetchone("SELECT * FROM teams WHERE team_id = ?", (team_id,))

    # Teams
    def upsert_team(self, team: Dict[str, Any]) -> None:
        """Insert or update team."""
        import datetime
        sql = """
        INSERT INTO teams (team_id, name, short_name, strength_overall_home,
                           strength_overall_away, strength_attack_home,
                           strength_attack_away, strength_defence_home,
                           strength_defence_away, pulse_id, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(team_id) DO UPDATE SET
            name=excluded.name,
            short_name=excluded.short_name,
            strength_overall_home=excluded.strength_overall_home,
            strength_overall_away=excluded.strength_overall_away,
            strength_attack_home=excluded.strength_attack_home,
            strength_attack_away=excluded.strength_attack_away,
            strength_defence_home=excluded.strength_defence_home,
            strength_defence_away=excluded.strength_defence_away,
            pulse_id=excluded.pulse_id,
            fetched_at=excluded.fetched_at,
            updated_at=CURRENT_TIMESTAMP
        """
        fetched_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.execute(sql, (
            team["id"], team["name"], team["short_name"],
            team.get("strength_overall_home"), team.get("strength_overall_away"),
            team.get("strength_attack_home"), team.get("strength_attack_away"),
            team.get("strength_defence_home"), team.get("strength_defence_away"),
            team.get("pulse_id"),
            fetched_at,
        ))

    # Players
    def upsert_player(self, player: Dict[str, Any]) -> None:
        """Insert or update player."""
        import datetime

        # Map status to string
        status_map = {"a": "available", "i": "injured", "s": "suspended", "u": "unavailable", "n": "not_in_squad", "d": "doubtful"}
        status = status_map.get(player.get("status", "u"), player.get("status", "u"))

        fetched_at = datetime.datetime.now(datetime.timezone.utc).isoformat()

        # Build complete player record with defaults
        p = {
            "id": player["id"],
            "first_name": player.get("first_name", ""),
            "second_name": player.get("second_name", ""),
            "web_name": player.get("web_name", ""),
            "team": player.get("team", 1),
            "element_type": player.get("element_type", 3),
            "now_cost": player.get("now_cost", 0),
            "selected_by_percent": float(player.get("selected_by_percent", 0)),
            "form": float(player.get("form", 0)),
            "points_per_game": float(player.get("points_per_game", 0)),
            "ep_next": float(player.get("ep_next", 0)),
            "ep_this": float(player.get("ep_this", 0)),
            "event_points": player.get("event_points", 0),
            "status": status,
            "chance_of_playing_next_round": player.get("chance_of_playing_next_round"),
            "chance_of_playing_this_round": player.get("chance_of_playing_this_round"),
            "news": player.get("news", ""),
            "news_added": player.get("news_added"),
            "photo": player.get("photo", ""),
            "dreamteam_count": player.get("dreamteam_count", 0),
            "in_dreamteam": player.get("in_dreamteam", False),
            "removed": player.get("removed", False),
            "special": player.get("special", False),
            "total_points": player.get("total_points", 0),
            "goals_scored": player.get("goals_scored", 0),
            "assists": player.get("assists", 0),
            "clean_sheets": player.get("clean_sheets", 0),
            "goals_conceded": player.get("goals_conceded", 0),
            "own_goals": player.get("own_goals", 0),
            "penalties_saved": player.get("penalties_saved", 0),
            "penalties_missed": player.get("penalties_missed", 0),
            "yellow_cards": player.get("yellow_cards", 0),
            "red_cards": player.get("red_cards", 0),
            "saves": player.get("saves", 0),
            "bonus": player.get("bonus", 0),
            "bps": player.get("bps", 0),
            "influence": float(player.get("influence", 0)),
            "creativity": float(player.get("creativity", 0)),
            "threat": float(player.get("threat", 0)),
            "ict_index": float(player.get("ict_index", 0)),
            "starts": player.get("starts", 0),
            "expected_goals": float(player.get("expected_goals", 0)),
            "expected_assists": float(player.get("expected_assists", 0)),
            "expected_goal_involvements": float(player.get("expected_goal_involvements", 0)),
            "expected_goals_conceded": float(player.get("expected_goals_conceded", 0)),
            "clearances_blocks_interceptions": player.get("clearances_blocks_interceptions", 0),
            "recoveries": player.get("recoveries", 0),
            "tackles": player.get("tackles", 0),
            "defensive_contribution": player.get("defensive_contribution", 0),
        }

        sql = """
        INSERT INTO players (player_id, first_name, second_name, web_name, team_id,
                             element_type, now_cost, selected_by_percent, form,
                             points_per_game, ep_next, ep_this, event_points,
                             status, chance_of_playing_next_round,
                             chance_of_playing_this_round, news, news_added,
                             photo, dreamteam_count, in_dreamteam, removed,
                             special, total_points, goals_scored, assists,
                             clean_sheets, goals_conceded, own_goals,
                             penalties_saved, penalties_missed, yellow_cards,
                             red_cards, saves, bonus, bps, influence,
                             creativity, threat, ict_index, starts,
                             expected_goals, expected_assists,
                             expected_goal_involvements, expected_goals_conceded,
                             clearances_blocks_interceptions, recoveries,
                             tackles, defensive_contribution, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(player_id) DO UPDATE SET
            first_name=excluded.first_name,
            second_name=excluded.second_name,
            web_name=excluded.web_name,
            team_id=excluded.team_id,
            element_type=excluded.element_type,
            now_cost=excluded.now_cost,
            selected_by_percent=excluded.selected_by_percent,
            form=excluded.form,
            points_per_game=excluded.points_per_game,
            ep_next=excluded.ep_next,
            ep_this=excluded.ep_this,
            event_points=excluded.event_points,
            status=excluded.status,
            chance_of_playing_next_round=excluded.chance_of_playing_next_round,
            chance_of_playing_this_round=excluded.chance_of_playing_this_round,
            news=excluded.news,
            news_added=excluded.news_added,
            photo=excluded.photo,
            dreamteam_count=excluded.dreamteam_count,
            in_dreamteam=excluded.in_dreamteam,
            removed=excluded.removed,
            special=excluded.special,
            total_points=excluded.total_points,
            goals_scored=excluded.goals_scored,
            assists=excluded.assists,
            clean_sheets=excluded.clean_sheets,
            goals_conceded=excluded.goals_conceded,
            own_goals=excluded.own_goals,
            penalties_saved=excluded.penalties_saved,
            penalties_missed=excluded.penalties_missed,
            yellow_cards=excluded.yellow_cards,
            red_cards=excluded.red_cards,
            saves=excluded.saves,
            bonus=excluded.bonus,
            bps=excluded.bps,
            influence=excluded.influence,
            creativity=excluded.creativity,
            threat=excluded.threat,
            ict_index=excluded.ict_index,
            starts=excluded.starts,
            expected_goals=excluded.expected_goals,
            expected_assists=excluded.expected_assists,
            expected_goal_involvements=excluded.expected_goal_involvements,
            expected_goals_conceded=excluded.expected_goals_conceded,
            clearances_blocks_interceptions=excluded.clearances_blocks_interceptions,
            recoveries=excluded.recoveries,
            tackles=excluded.tackles,
            defensive_contribution=excluded.defensive_contribution,
            fetched_at=excluded.fetched_at,
            updated_at=CURRENT_TIMESTAMP
        """

        fetched_at = datetime.datetime.now(datetime.timezone.utc).isoformat()

        self.execute(sql, (
            player["id"], p["first_name"], p["second_name"],
            p["web_name"], p["team"], p["element_type"],
            p["now_cost"], p["selected_by_percent"], p["form"], p["points_per_game"],
            p["ep_next"], p["ep_this"], p["event_points"], status,
            p.get("chance_of_playing_next_round"),
            p.get("chance_of_playing_this_round"),
            p["news"], p.get("news_added"),
            p["photo"], p["dreamteam_count"],
            p["in_dreamteam"], p["removed"],
            p["special"], p["total_points"],
            p["goals_scored"], p["assists"], p["clean_sheets"], p["goals_conceded"],
            p["own_goals"], p["penalties_saved"], p["penalties_missed"],
            p["yellow_cards"], p["red_cards"], p["saves"], p["bonus"], p["bps"],
            p["influence"], p["creativity"], p["threat"], p["ict_index"],
            p["starts"],
            p["expected_goals"], p["expected_assists"],
            p["expected_goal_involvements"], p["expected_goals_conceded"],
            p["clearances_blocks_interceptions"], p["recoveries"],
            p["tackles"], p["defensive_contribution"],
            fetched_at,
        ))

    # Fixtures
    def upsert_fixture(self, fixture: Dict[str, Any]) -> None:
        """Insert or update fixture."""
        import datetime
        sql = """
        INSERT INTO fixtures (fixture_id, code, gameweek, kickoff_utc,
                              home_team_id, away_team_id, finished,
                              home_goals, away_goals, minutes,
                              provisional_start_time, team_h_difficulty, team_a_difficulty,
                              fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(fixture_id) DO UPDATE SET
            code=excluded.code,
            gameweek=excluded.gameweek,
            kickoff_utc=excluded.kickoff_utc,
            home_team_id=excluded.home_team_id,
            away_team_id=excluded.away_team_id,
            finished=excluded.finished,
            home_goals=excluded.home_goals,
            away_goals=excluded.away_goals,
            minutes=excluded.minutes,
            provisional_start_time=excluded.provisional_start_time,
            team_h_difficulty=excluded.team_h_difficulty,
            team_a_difficulty=excluded.team_a_difficulty,
            fetched_at=excluded.fetched_at,
            updated_at=CURRENT_TIMESTAMP
        """
        import datetime
        fixture_data = fixture.copy()
        fixture_data["fetched_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.execute(sql, (
            fixture_data["id"], fixture_data.get("code", 0), fixture_data["event"],
            fixture_data["kickoff_time"], fixture_data["team_h"], fixture_data["team_a"],
            fixture_data.get("finished", False), fixture_data.get("team_h_score"),
            fixture_data.get("team_a_score"), fixture_data.get("minutes", 0),
            fixture_data.get("provisional_start_time", False),
            fixture_data.get("team_h_difficulty", 0), fixture_data.get("team_a_difficulty", 0),
            fixture_data["fetched_at"],
        ))

    # Player GW stats
    def upsert_player_gw(self, stats: Dict[str, Any]) -> None:
        """Insert or update player gameweek stats."""
        import datetime
        sql = """
        INSERT INTO player_gw (player_id, gameweek, fixture_id, minutes, started,
                               points, goals, assists, clean_sheets, saves,
                               bonus, bps, xg, xa, defensive_contribution,
                               goals_conceded, own_goals, penalties_saved,
                               penalties_missed, yellow_cards, red_cards,
                               expected_goals, expected_assists,
                               expected_goal_involvements, expected_goals_conceded,
                               fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(player_id, gameweek) DO UPDATE SET
            fixture_id=excluded.fixture_id,
            minutes=excluded.minutes,
            started=excluded.started,
            points=excluded.points,
            goals=excluded.goals,
            assists=excluded.assists,
            clean_sheets=excluded.clean_sheets,
            saves=excluded.saves,
            bonus=excluded.bonus,
            bps=excluded.bps,
            xg=excluded.xg,
            xa=excluded.xa,
            defensive_contribution=excluded.defensive_contribution,
            goals_conceded=excluded.goals_conceded,
            own_goals=excluded.own_goals,
            penalties_saved=excluded.penalties_saved,
            penalties_missed=excluded.penalties_missed,
            yellow_cards=excluded.yellow_cards,
            red_cards=excluded.red_cards,
            expected_goals=excluded.expected_goals,
            expected_assists=excluded.expected_assists,
            expected_goal_involvements=excluded.expected_goal_involvements,
            expected_goals_conceded=excluded.expected_goals_conceded,
            fetched_at=excluded.fetched_at
        """
        import datetime
        stats_data = stats.copy()
        stats_data["fetched_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.execute(sql, (
            stats_data["player_id"], stats_data["gameweek"], stats_data.get("fixture_id"),
            stats_data["minutes"], stats_data["started"], stats_data["points"],
            stats_data["goals"], stats_data["assists"], stats_data["clean_sheets"],
            stats_data["saves"], stats_data["bonus"], stats_data["bps"],
            stats_data.get("xg"), stats_data.get("xa"), stats_data.get("defensive_contribution", 0),
            stats_data.get("goals_conceded", 0), stats_data.get("own_goals", 0),
            stats_data.get("penalties_saved", 0), stats_data.get("penalties_missed", 0),
            stats_data.get("yellow_cards", 0), stats_data.get("red_cards", 0),
            stats_data.get("expected_goals"), stats_data.get("expected_assists"),
            stats_data.get("expected_goal_involvements"), stats_data.get("expected_goals_conceded"),
            stats_data["fetched_at"],
        ))

    # My picks
    def upsert_my_pick(self, pick: Dict[str, Any]) -> None:
        """Insert or update my pick."""
        import datetime
        sql = """
        INSERT INTO my_picks (gameweek, slot, player_id, multiplier,
                              is_captain, is_vice_captain, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(gameweek, slot) DO UPDATE SET
            player_id=excluded.player_id,
            multiplier=excluded.multiplier,
            is_captain=excluded.is_captain,
            is_vice_captain=excluded.is_vice_captain,
            fetched_at=excluded.fetched_at
        """
        fetched_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.execute(sql, (
            pick["gameweek"], pick["slot"], pick["player_id"],
            pick["multiplier"], pick["is_captain"], pick["is_vice_captain"],
            fetched_at,
        ))

    # My GW
    def upsert_my_gw(self, gw: Dict[str, Any]) -> None:
        """Insert or update my gameweek summary."""
        import datetime
        sql = """
        INSERT INTO my_gw (gameweek, points, transfers_cost, chip, bank,
                           value, rank, overall_rank, total_points,
                           event_transfers, points_on_bench, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(gameweek) DO UPDATE SET
            points=excluded.points,
            transfers_cost=excluded.transfers_cost,
            chip=excluded.chip,
            bank=excluded.bank,
            value=excluded.value,
            rank=excluded.rank,
            overall_rank=excluded.overall_rank,
            total_points=excluded.total_points,
            event_transfers=excluded.event_transfers,
            points_on_bench=excluded.points_on_bench,
            fetched_at=excluded.fetched_at
        """
        import datetime
        gw_data = gw.copy()
        gw_data["fetched_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.execute(sql, (
            gw_data["gameweek"], gw_data["points"], gw_data["transfers_cost"], gw_data.get("chip"),
            gw_data["bank"], gw_data["value"], gw_data["rank"], gw_data.get("overall_rank"),
            gw_data["total_points"], gw_data["event_transfers"], gw_data["points_on_bench"],
            gw_data["fetched_at"],
        ))

    # My transfers
    def insert_my_transfer(self, transfer: Dict[str, Any]) -> None:
        """Insert my transfer."""
        import datetime
        sql = """
        INSERT INTO my_transfers (gameweek, out_player_id, in_player_id,
                                  out_price, in_price, time, fetched_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        fetched_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.execute(sql, (
            transfer["gameweek"], transfer["out_player_id"],
            transfer["in_player_id"], transfer["out_price"],
            transfer["in_price"], transfer["time"],
            fetched_at,
        ))

    # Snapshots
    def upsert_snapshot(self, snapshot: Dict[str, Any]) -> None:
        """Insert or update snapshot."""
        sql = """
        INSERT INTO snapshots (ts, player_id, price, form, ep_next,
                               chance_next, selected_by, transfers_in, transfers_out)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ts, player_id) DO UPDATE SET
            price=excluded.price,
            form=excluded.form,
            ep_next=excluded.ep_next,
            chance_next=excluded.chance_next,
            selected_by=excluded.selected_by,
            transfers_in=excluded.transfers_in,
            transfers_out=excluded.transfers_out
        """
        self.execute(sql, (
            snapshot["ts"], snapshot["player_id"], snapshot.get("price"),
            snapshot.get("form"), snapshot.get("ep_next"),
            snapshot.get("chance_next"), snapshot.get("selected_by"),
            snapshot.get("transfers_in"), snapshot.get("transfers_out"),
        ))

    # Decisions
    def insert_decision(self, decision: Dict[str, Any]) -> int:
        """Insert decision and return ID."""
        sql = """
        INSERT INTO decisions (gameweek, kind, payload_json, model_version,
                               data_as_of, outcome_json, outcome_recorded_at, resolved)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """
        with self._conn() as conn:
            cursor = conn.execute(sql, (
                decision["gameweek"], decision["kind"], decision["payload_json"],
                decision["model_version"], decision["data_as_of"],
                decision.get("outcome_json"), decision.get("outcome_recorded_at"),
                decision.get("resolved", False),
            ))
            conn.commit()
            return cursor.lastrowid

    def update_decision_outcome(self, decision_id: int, outcome: Dict[str, Any]) -> None:
        """Update decision with outcome."""
        import json
        sql = """
        UPDATE decisions SET
            outcome_json = ?,
            outcome_recorded_at = ?,
            resolved = 1
        WHERE id = ?
        """
        self.execute(sql, (
            json.dumps(outcome), outcome.get("recorded_at"), decision_id
        ))

    # Queries
    def get_finished_gameweeks(self) -> List[int]:
        """Get list of finished gameweeks."""
        sql = "SELECT DISTINCT gameweek FROM my_gw WHERE points IS NOT NULL ORDER BY gameweek"
        return [row["gameweek"] for row in self.fetchall(sql)]

    def get_player(self, player_id: int) -> Optional[Dict[str, Any]]:
        """Get player by ID."""
        return self.fetchone("SELECT * FROM players WHERE player_id = ?", (player_id,))

    def get_fixtures_for_gameweek(self, gw: int) -> List[Dict[str, Any]]:
        """Get all fixtures for a gameweek."""
        return self.fetchall(
            "SELECT * FROM fixtures WHERE gameweek = ? ORDER BY kickoff_utc", (gw,)
        )

    def get_my_picks(self, gw: int) -> List[Dict[str, Any]]:
        """Get my picks for a gameweek."""
        return self.fetchall(
            "SELECT * FROM my_picks WHERE gameweek = ? ORDER BY slot", (gw,)
        )

    def get_my_gw(self, gw: int) -> Optional[Dict[str, Any]]:
        """Get my gameweek summary."""
        return self.fetchone("SELECT * FROM my_gw WHERE gameweek = ?", (gw,))

    def get_player_gw(self, player_id: int, gw: int) -> Optional[Dict[str, Any]]:
        """Get player gameweek stats."""
        return self.fetchone(
            "SELECT * FROM player_gw WHERE player_id = ? AND gameweek = ?",
            (player_id, gw),
        )

    def get_latest_snapshot(self) -> Optional[Dict[str, Any]]:
        """Get latest snapshot timestamp."""
        return self.fetchone(
            "SELECT MAX(ts) as ts FROM snapshots"
        )

    def current_budget(self, entry_id: int, as_of_gw: int) -> "Budget":
        """Budget from the latest ``my_gw`` row at or before ``as_of_gw``.

        FPL ``entry_history.value`` is squad sell value **plus** bank, in
        tenths. So ``total = value / 10`` directly -- do NOT add bank on top,
        that double-counts. ``squad_value`` is derived as ``value - bank``.
        """
        row = self.fetchone(
            "SELECT gameweek, bank, value FROM my_gw "
            "WHERE gameweek <= ? AND bank IS NOT NULL AND value IS NOT NULL "
            "ORDER BY gameweek DESC LIMIT 1",
            (as_of_gw,),
        )
        if row is None:
            raise ValueError(f"no my_gw row at or before GW{as_of_gw} for entry {entry_id}")
        bank_tenths = int(row["bank"])
        value_tenths = int(row["value"])
        return Budget(
            bank=bank_tenths / 10.0,
            squad_value=(value_tenths - bank_tenths) / 10.0,
            total=value_tenths / 10.0,
            source_gw=int(row["gameweek"]),
        )


@dataclass(frozen=True)
class Budget:
    """Squad budget in £m, derived from one ``my_gw`` row.

    ``total`` already includes ``bank`` (FPL ``value`` semantics). Money in
    the DB is integer tenths (£4.5m = 45), so divide by 10 exactly once here.
    """

    bank: float
    squad_value: float
    total: float
    source_gw: int


@dataclass(frozen=True)
class EngineDecision:
    """Result of engine backtest decision."""
    engine_name: str
    mae: float
    rmse: float
    spearman: float
    n_gw_tested: int
    computed_at: str
    git_sha: Optional[str]


class EngineDecisionRepo:
    """Repository for engine decision data."""

    def __init__(self, db: Database):
        self.db = db

    def get_best_engine(self) -> Optional[EngineDecision]:
        """Get the engine with lowest MAE."""
        row = self.db.fetchone(
            "SELECT * FROM engine_decision ORDER BY mae ASC LIMIT 1"
        )
        if row is None:
            return None
        return EngineDecision(
            engine_name=row["engine_name"],
            mae=row["mae"],
            rmse=row["rmse"],
            spearman=row["spearman"],
            n_gw_tested=row["n_gw_tested"],
            computed_at=row["computed_at"],
            git_sha=row["git_sha"],
        )

    def upsert_engine(self, engine_name: str, mae: float, rmse: float,
                      spearman: float, n_gw_tested: int, git_sha: Optional[str] = None) -> None:
        """Insert or update engine decision."""
        self.db.execute(
            """INSERT INTO engine_decision
               (engine_name, mae, rmse, spearman, n_gw_tested, computed_at, git_sha)
               VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?)
               ON CONFLICT(engine_name) DO UPDATE SET
                   mae=excluded.mae,
                   rmse=excluded.rmse,
                   spearman=excluded.spearman,
                   n_gw_tested=excluded.n_gw_tested,
                   computed_at=CURRENT_TIMESTAMP,
                   git_sha=excluded.git_sha""",
            (engine_name, mae, rmse, spearman, n_gw_tested, git_sha)
        )

    def clear_all(self) -> None:
        """Remove all engine decisions (for idempotent refresh)."""
        self.db.execute("DELETE FROM engine_decision")