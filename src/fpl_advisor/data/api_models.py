"""Pydantic models for FPL API responses."""
from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict


# Bootstrap models
class ChipOverride(BaseModel):
    rules: Dict[str, Any] = {}
    scoring: Dict[str, Any] = {}
    element_types: List[int] = []
    pick_multiplier: Optional[Dict[str, Any]] = None


class ChipPlay(BaseModel):
    chip_name: str
    num_played: int


class TopElementInfo(BaseModel):
    id: int
    points: int


class Event(BaseModel):
    id: int
    name: str
    deadline_time: datetime
    release_time: Optional[datetime] = None
    average_entry_score: int
    finished: bool
    data_checked: bool
    highest_scoring_entry: Optional[int] = None
    deadline_time_epoch: int
    deadline_time_game_offset: int
    highest_score: Optional[int] = None
    is_previous: bool
    is_current: bool
    is_next: bool
    cup_leagues_created: bool
    h2h_ko_matches_created: bool
    can_enter: bool
    can_manage: bool
    released: bool
    ranked_count: int
    overrides: ChipOverride
    chip_plays: List[ChipPlay] = []
    most_selected: Optional[int] = None
    most_transferred_in: Optional[int] = None
    top_element: Optional[int] = None
    top_element_info: Optional[TopElementInfo] = None
    transfers_made: int
    most_captained: Optional[int] = None
    most_vice_captained: Optional[int] = None


class Chip(BaseModel):
    id: int
    name: str
    number: int
    start_event: int
    stop_event: int
    chip_type: str
    overrides: ChipOverride


class Team(BaseModel):
    code: int
    draw: int
    form: Optional[str] = None
    id: int
    loss: int
    name: str
    played: int
    points: int
    position: int
    short_name: str
    strength: Optional[int] = None
    team_division: Optional[int] = None
    unavailable: bool
    win: int
    strength_overall_home: int
    strength_overall_away: int
    strength_attack_home: int
    strength_attack_away: int
    strength_defence_home: int
    strength_defence_away: int
    pulse_id: int


class ElementStats(BaseModel):
    minutes: int = 0
    goals_scored: int = 0
    assists: int = 0
    clean_sheets: int = 0
    goals_conceded: int = 0
    own_goals: int = 0
    penalties_saved: int = 0
    penalties_missed: int = 0
    yellow_cards: int = 0
    red_cards: int = 0
    saves: int = 0
    bonus: int = 0
    bps: int = 0
    influence: str = "0.0"
    creativity: str = "0.0"
    threat: str = "0.0"
    ict_index: str = "0.0"
    clearances_blocks_interceptions: int = 0
    recoveries: int = 0
    tackles: int = 0
    defensive_contribution: int = 0
    starts: int = 0
    expected_goals: str = "0.00"
    expected_assists: str = "0.00"
    expected_goal_involvements: str = "0.00"
    expected_goals_conceded: str = "0.00"
    total_points: int = 0
    in_dreamteam: bool = False
    played: bool = False
    can_auto_sub_out: bool = False
    can_auto_sub_in: bool = False


class ExplainStat(BaseModel):
    identifier: str
    points: int
    value: int
    points_modification: int = 0


class ExplainEntry(BaseModel):
    fixture: int
    stats: List[ExplainStat]


class LiveElement(BaseModel):
    id: int
    stats: ElementStats
    explain: List[ExplainEntry]
    modified: bool


class LiveData(BaseModel):
    elements: List[LiveElement]


class Element(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    first_name: str
    second_name: str
    web_name: str
    team: int
    element_type: int
    now_cost: int
    selected_by_percent: str
    form: str
    points_per_game: str
    ep_next: str
    ep_this: str
    event_points: int
    status: str
    chance_of_playing_next_round: Optional[int] = None
    chance_of_playing_this_round: Optional[int] = None
    news: str
    news_added: Optional[datetime] = None
    photo: str
    dreamteam_count: int = 0
    in_dreamteam: bool = False
    removed: bool = False
    special: bool = False
    price_change_locked_until: Optional[datetime] = None
    price_change_calibrating: bool = False
    # Additional fields that may appear
    total_points: int = 0
    goals_scored: int = 0
    assists: int = 0
    clean_sheets: int = 0
    goals_conceded: int = 0
    own_goals: int = 0
    penalties_saved: int = 0
    penalties_missed: int = 0
    yellow_cards: int = 0
    red_cards: int = 0
    saves: int = 0
    bonus: int = 0
    bps: int = 0
    influence: str = "0.0"
    creativity: str = "0.0"
    threat: str = "0.0"
    ict_index: str = "0.0"
    starts: int = 0
    expected_goals: str = "0.00"
    expected_assists: str = "0.00"
    expected_goal_involvements: str = "0.00"
    expected_goals_conceded: str = "0.00"
    clearances_blocks_interceptions: int = 0
    recoveries: int = 0
    tackles: int = 0
    defensive_contribution: int = 0


class ElementSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Optional[int] = None
    first_name: Optional[str] = None
    second_name: Optional[str] = None
    web_name: Optional[str] = None
    team: Optional[int] = None
    element_type: Optional[int] = None
    now_cost: Optional[int] = None
    selected_by_percent: Optional[str] = None
    form: Optional[str] = None
    points_per_game: Optional[str] = None
    ep_next: Optional[str] = None
    ep_this: Optional[str] = None
    event_points: Optional[int] = None
    status: Optional[str] = None
    chance_of_playing_next_round: Optional[int] = None
    chance_of_playing_this_round: Optional[int] = None
    news: Optional[str] = None
    news_added: Optional[datetime] = None
    history: List[Dict[str, Any]] = []
    history_past: List[Dict[str, Any]] = []
    fixtures: List[Dict[str, Any]] = []


class Pick(BaseModel):
    element: int
    position: int
    multiplier: int
    is_captain: bool
    is_vice_captain: bool
    element_type: int


class EntryHistoryEvent(BaseModel):
    event: int
    points: int
    total_points: int
    rank: Optional[int] = None
    rank_sort: Optional[int] = None
    overall_rank: Optional[int] = None
    percentile_rank: Optional[int] = None
    overall_rank_percentage: Optional[str] = None
    bank: int
    value: int
    event_transfers: int
    event_transfers_cost: int
    points_on_bench: int


class EntryHistory(BaseModel):
    current: List[EntryHistoryEvent]
    past: List[Dict[str, Any]]
    chips: List[Dict[str, Any]]


class Transfer(BaseModel):
    event: int
    element_in: int
    element_out: int
    element_in_cost: int
    element_out_cost: int
    time: datetime


class PicksResponse(BaseModel):
    active_chip: Optional[str] = None
    automatic_subs: List[Dict[str, Any]] = []
    entry_history: EntryHistoryEvent
    picks: List[Pick]


class BootstrapStatic(BaseModel):
    model_config = ConfigDict(extra="ignore")

    events: List[Event]
    game_settings: Dict[str, Any]
    phases: List[Dict[str, Any]]
    teams: List[Team]
    total_players: int
    elements: List[Element]
    element_stats: List[Dict[str, Any]]
    element_types: List[Dict[str, Any]]
    chips: List[Chip]


# Fixtures models
class Fixture(BaseModel):
    id: int
    code: int
    team_h: int
    team_h_score: Optional[int] = None
    team_a: int
    team_a_score: Optional[int] = None
    event: int
    finished: bool
    minutes: int
    provisional_start_time: bool
    kickoff_time: datetime
    event_name: Optional[str] = None
    is_home: Optional[bool] = None
    difficulty: Optional[int] = None
    team_h_difficulty: int
    team_a_difficulty: int
    stats: List[Dict[str, Any]] = []


# Entry models
class Entry(BaseModel):
    id: int
    joined_time: datetime
    started_event: int
    favourite_team: Optional[int] = None
    player_first_name: str
    player_last_name: str
    player_region_id: int
    player_region_name: str
    years_active: int
    name: str
    name_change_blocked: bool
    entered_events: List[int]
    kit: Optional[str] = None
    last_deadline_bank: int
    last_deadline_value: int
    last_deadline_total_transfers: int


# Element summary history models
class HistoryEntry(BaseModel):
    element: int
    fixture: int
    opponent_team: int
    total_points: int
    was_home: bool
    kickoff_time: datetime
    team_h_score: int
    team_a_score: int
    round: int
    minutes: int
    goals_scored: int
    assists: int
    clean_sheets: int
    goals_conceded: int
    own_goals: int
    penalties_saved: int
    penalties_missed: int
    yellow_cards: int
    red_cards: int
    saves: int
    bonus: int
    bps: int
    influence: str
    creativity: str
    threat: str
    ict_index: str
    starts: int
    expected_goals: str
    expected_assists: str
    expected_goal_involvements: str
    expected_goals_conceded: str
    value: int
    transfers_balance: int
    selected: int
    transfers_in: int
    transfers_out: int


class HistoryPastEntry(BaseModel):
    season_name: str
    element_type: int
    total_points: int
    minutes: int
    goals_scored: int
    assists: int
    clean_sheets: int
    goals_conceded: int
    own_goals: int
    penalties_saved: int
    penalties_missed: int
    yellow_cards: int
    red_cards: int
    saves: int
    bonus: int
    bps: int
    influence: str
    creativity: str
    threat: str
    ict_index: str
    value: int
    transfers_balance: int
    selected: int
    transfers_in: int
    transfers_out: int