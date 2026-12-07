"""Configuration loading for FPL Advisor."""
from pathlib import Path
from typing import Any, Dict, Optional

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from .paths import get_paths


class FreshnessLimits(BaseModel):
    bootstrap: int = 4
    fixtures: int = 4
    live: int = 4
    element_summary: int = 24
    entry: int = 4
    entry_history: int = 4
    entry_transfers: int = 4
    picks: int = 4


class XptsConfig(BaseModel):
    lookback_gws: int = 6
    decay_half_life_gws: int = 3
    horizon_gws: int = 5
    min_gws_for_confidence: int = 6
    simulation_draws: int = 1000
    naive_baseline: str = "ep_next"


class TransfersConfig(BaseModel):
    candidate_pool: str = "auto"
    margin_vs_median: float = 0.5
    max_candidates_per_position: int = 5
    hit_cost_points: int = 4


class ChipsConfig(BaseModel):
    warn_expiring_gws_before: int = 3


class LoggingConfig(BaseModel):
    level: str = "INFO"
    format: str = "json"


class PathsConfig(BaseModel):
    raw_dir: str = "raw"
    data_dir: str = "data"
    snapshots_dir: str = "snapshots"
    config_dir: str = "config"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FPL_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    team_id: int = 2219909
    display_timezone: str = "UTC"
    model_version: str = "1.0.0"
    schema_version: str = "1.0.0"
    freshness_limits: FreshnessLimits = Field(default_factory=FreshnessLimits)
    freshness_limit_idle: int = 24
    xpts: XptsConfig = Field(default_factory=XptsConfig)
    transfers: TransfersConfig = Field(default_factory=TransfersConfig)
    chips: ChipsConfig = Field(default_factory=ChipsConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)


class Rules(BaseModel):
    season: str
    points: Dict[str, Any]
    defcon: Dict[str, Any]
    free_transfers: Dict[str, Any]
    squad: Dict[str, Any]
    chips: Dict[str, Any]
    autosub: Dict[str, Any]
    captain: Dict[str, Any]
    bench_boost: Dict[str, Any]
    provisional: Dict[str, Any]
    chance_of_playing: Dict[str, Any]
    sell_price: Dict[str, Any]
    fixtures: Dict[str, Any]
    money_tenths: bool


_settings: Optional[Settings] = None
_rules: Optional[Rules] = None


def load_settings(settings_path: Optional[Path] = None) -> Settings:
    """Load settings from YAML file."""
    global _settings
    if _settings is not None:
        return _settings

    paths = get_paths()
    if settings_path is None:
        settings_path = paths.settings_file

    if not settings_path.exists():
        # Try example
        if paths.settings_example.exists():
            with open(paths.settings_example) as f:
                data = yaml.safe_load(f)
        else:
            data = {}
    else:
        with open(settings_path) as f:
            data = yaml.safe_load(f)

    _settings = Settings(**data)
    return _settings


def load_rules(rules_path: Optional[Path] = None) -> Rules:
    """Load rules from YAML file."""
    global _rules
    if _rules is not None:
        return _rules

    paths = get_paths()
    if rules_path is None:
        rules_path = paths.rules_file

    with open(rules_path) as f:
        data = yaml.safe_load(f)

    _rules = Rules(**data)
    return _rules


def get_settings() -> Settings:
    """Get current settings."""
    if _settings is None:
        return load_settings()
    return _settings


def get_rules() -> Rules:
    """Get current rules."""
    if _rules is None:
        return load_rules()
    return _rules


def reset_config() -> None:
    """Reset cached config (for testing)."""
    global _settings, _rules
    _settings = None
    _rules = None


def get_unverified_rules() -> Dict[str, str]:
    """Get list of unverified rules with their paths."""
    rules = get_rules()
    unverified = {}

    def check_dict(d: Dict[str, Any], prefix: str = "") -> None:
        for key, value in d.items():
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                if value.get("verified") is False:
                    unverified[path] = "unverified"
                check_dict(value, path)

    check_dict(rules.model_dump())
    return unverified