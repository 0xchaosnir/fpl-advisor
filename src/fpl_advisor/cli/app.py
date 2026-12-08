"""Main CLI application."""
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from fpl_advisor.clock import FixedClock, SystemClock
from fpl_advisor.config import load_settings, load_rules, reset_config, get_settings, get_rules
from fpl_advisor.data.fetcher import FplFetcher
from fpl_advisor.data.raw_store import RawStore
from fpl_advisor.data.db import Database
from fpl_advisor.data.normalize import Normalizer
from fpl_advisor.logging import configure_logging, get_logger
from fpl_advisor.paths import Paths, get_paths, set_paths
from fpl_advisor.services.context import ServiceContext, get_context, set_context, reset_context
from fpl_advisor.services.health import HealthService
from fpl_advisor.validate.runner import ValidationRunner
from fpl_advisor.domain.review import ReviewEngine
from fpl_advisor.cli.schemas import create_base_output, GwContext

app = typer.Typer(
    name="fpl",
    help="FPL Advisor - deterministic CLI tool for Fantasy Premier League",
    add_completion=False,
)
console = Console()
logger = get_logger(__name__)


def setup_context(
    base_path: Optional[Path] = None,
    clock_time: Optional[str] = None,
) -> ServiceContext:
    """Set up service context."""
    paths = Paths(base_path) if base_path else get_paths()
    set_paths(paths)
    paths.ensure_dirs()

    settings = load_settings()
    rules = load_rules()

    if clock_time:
        fixed_time = datetime.fromisoformat(clock_time.replace("Z", "+00:00"))
        clock = FixedClock(fixed_time)
    else:
        clock = SystemClock()

    from fpl_advisor.clock import set_clock
    set_clock(clock)

    db = Database(paths.db_file)
    raw_store = RawStore(paths)
    fetcher = FplFetcher()
    validator = ValidationRunner(db, raw_store)

    ctx = ServiceContext(
        settings=settings,
        rules=rules,
        paths=paths,
        clock=clock,
        db=db,
        raw_store=raw_store,
        fetcher=fetcher,
        validator=validator,
    )
    set_context(ctx)
    return ctx


def output_json(obj: dict) -> None:
    """Output JSON to stdout."""
    console.print(json.dumps(obj, default=str))


def output_rich(obj: dict) -> None:
    """Output rich formatted to stdout."""
    console.print_json(json.dumps(obj, default=str))


@app.callback()
def callback(
    base_path: Optional[Path] = typer.Option(None, "--base-path", "-b", help="Base path for data"),
    log_level: str = typer.Option("INFO", "--log-level", help="Log level"),
    log_format: str = typer.Option("json", "--log-format", help="Log format (json/console)"),
    clock_time: Optional[str] = typer.Option(None, "--clock", help="Fixed clock time (ISO format) for testing"),
):
    """FPL Advisor - deterministic CLI tool for Fantasy Premier League."""
    configure_logging(log_level, log_format)
    setup_context(base_path, clock_time)


@app.command()
def version() -> None:
    """Show version."""
    settings = get_settings()
    console.print(f"fpl_advisor {settings.model_version} (schema {settings.schema_version})")


@app.command()
def init(
    team_id: int = typer.Option(2219909, "--team-id", "-t", help="FPL Manager ID"),
    display_timezone: str = typer.Option("UTC", "--timezone", "-z", help="Display timezone"),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing settings.yaml"),
):
    """Initialize settings.yaml with team ID and timezone."""
    paths = get_paths()
    settings_file = paths.settings_file

    if settings_file.exists() and not force:
        console.print("[red]settings.yaml already exists. Use --force to overwrite.[/red]")
        raise typer.Exit(1)

    settings_content = f"""# FPL Advisor Settings
team_id: {team_id}
display_timezone: "{display_timezone}"
model_version: "1.0.0"
schema_version: "1.0.0"
"""

    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(settings_content)
    console.print(f"[green]Created {settings_file}[/green]")


@app.command()
def fetch(
    force: bool = typer.Option(False, "--force", "-f", help="Force re-fetch even if data exists"),
):
    """Fetch all data from FPL API."""
    ctx = get_context()

    async def _fetch():
        async with ctx.fetcher as fetcher:
            console.print("Fetching bootstrap-static...")
            bootstrap = await fetcher.fetch_bootstrap()

            console.print("Fetching fixtures...")
            fixtures = await fetcher.fetch_fixtures()

            console.print(f"Fetching entry/{ctx.settings.team_id}...")
            entry = await fetcher.fetch_entry(ctx.settings.team_id)

            console.print(f"Fetching entry history...")
            entry_history = await fetcher.fetch_entry_history(ctx.settings.team_id)

            console.print(f"Fetching entry transfers...")
            entry_transfers = await fetcher.fetch_entry_transfers(ctx.settings.team_id)

            # Normalize core data
            normalizer = Normalizer(ctx.db)
            normalizer.normalize_bootstrap(bootstrap)
            normalizer.normalize_fixtures(fixtures)
            normalizer.normalize_entry_history(entry_history)
            normalizer.normalize_transfers(entry_transfers, ctx.settings.team_id)

            # Fetch picks and live for all gameweeks with data
            finished_gws = ctx.db.get_finished_gameweeks()
            console.print(f"Found {len(finished_gws)} gameweeks with data: {finished_gws}")

            for gw in finished_gws:
                console.print(f"  Fetching GW{gw} picks and live...")
                picks = await fetcher.fetch_picks(ctx.settings.team_id, gw)
                live = await fetcher.fetch_live(gw)

                normalizer.normalize_picks(picks, gw)
                normalizer.normalize_live(live, gw)

            # Fetch element-summary for all players in picks
            all_player_ids = set()
            for gw in finished_gws:
                picks_data = ctx.db.get_my_picks(gw)
                for pick in picks_data:
                    all_player_ids.add(pick["player_id"])

            console.print(f"Fetching element-summary for {len(all_player_ids)} players...")
            for i, player_id in enumerate(sorted(all_player_ids), 1):
                console.print(f"  [{i}/{len(all_player_ids)}] Player {player_id}...", end=" ")
                try:
                    summary = await fetcher.fetch_element_summary(player_id)
                    normalizer.normalize_element_summary(summary)
                    console.print("[green]OK[/green]")
                except Exception as e:
                    console.print(f"[red]FAILED: {e}[/red]")

            console.print("[green]Fetch complete![/green]")

    import asyncio
    asyncio.run(_fetch())


@app.command()
def health(
    strict: bool = typer.Option(False, "--strict", help="Exit 1 on any warning"),
    format: str = typer.Option("rich", "--format", "-f", help="Output format (rich/json/plain)"),
    allow_stale: bool = typer.Option(False, "--allow-stale", help="Allow stale data"),
):
    """Check data health and validity."""
    ctx = get_context()
    health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
    result = health_service.check(strict=strict)

    # Build output
    gw_context = GwContext(**result.gw_context)
    output = create_base_output(
        command="health",
        gw_context=gw_context,
        data_as_of=result.data_as_of,
        model_version=result.model_version,
        result={"ok": result.ok},
        warnings=result.warnings,
    )

    if format == "json":
        output_json(output.to_dict())
    elif format == "plain":
        console.print(f"OK: {result.ok}")
        console.print(f"Season: {result.gw_context['season']}")
        console.print(f"Decision GW: {result.gw_context['decision_gw']}")
        console.print(f"Live GW: {result.gw_context['live_gw']}")
        console.print(f"Review GW: {result.gw_context['review_gw']}")
        if result.warnings:
            console.print("Warnings:")
            for w in result.warnings:
                console.print(f"  - {w}")
    else:
        output_rich(output.to_dict())

    if strict and not result.ok:
        raise typer.Exit(1)


@app.command()
def squad(
    gw: Optional[int] = typer.Option(None, "--gw", "-g", help="Gameweek (default: current)"),
    format: str = typer.Option("rich", "--format", "-f", help="Output format (rich/json/plain)"),
):
    """Show squad for a gameweek."""
    ctx = get_context()

    # Determine GW
    if gw is None:
        health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
        health_result = health_service.check()
        gw = health_result.gw_context["decision_gw"] or health_result.gw_context["live_gw"]

    if gw is None:
        console.print("[red]No gameweek determined[/red]")
        raise typer.Exit(1)

    # Validate
    try:
        result = ctx.validator.run_for_gameweek(gw, allow_stale=True, require_reconciliation=False)
    except Exception as e:
        console.print(f"[red]Validation failed: {e}[/red]")
        raise typer.Exit(1)

    # Get picks
    picks = ctx.db.get_my_picks(gw)
    my_gw = ctx.db.get_my_gw(gw)

    # Build output
    players = []
    for pick in picks:
        player = ctx.db.get_player(pick["player_id"])
        if player:
            players.append({
                "slot": pick["slot"],
                "player_id": pick["player_id"],
                "name": f"{player['first_name']} {player['second_name']}",
                "team_id": player["team_id"],
                "position": ["GK", "DEF", "MID", "FWD"][player["element_type"] - 1],
                "price": player["now_cost"] / 10,
                "multiplier": pick["multiplier"],
                "is_captain": pick["is_captain"],
                "is_vice_captain": pick["is_vice_captain"],
            })

    gw_context = GwContext(
        review_gw=None,
        decision_gw=gw,
        live_gw=gw,
        reason="cli_override" if gw else "clock_derived",
        status="pre_deadline",
        deadline_utc=None,
        season=ctx.rules.season,
    )

    output = create_base_output(
        command="squad",
        gw_context=gw_context,
        data_as_of={},
        model_version=ctx.settings.model_version,
        result={
            "gameweek": gw,
            "formation": "4-4-2",  # Would compute from positions
            "players": players,
            "bank": my_gw["bank"] / 10 if my_gw else 0,
            "value": my_gw["value"] / 10 if my_gw else 0,
        },
    )

    if format == "json":
        output_json(output.to_dict())
    elif format == "plain":
        console.print(f"GW{gw} Squad:")
        for p in players:
            cap = " (C)" if p["is_captain"] else " (VC)" if p["is_vice_captain"] else ""
            console.print(f"  {p['slot']:2d}. {p['name']} ({p['position']}, £{p['price']:.1f}m){cap}")
    else:
        output_rich(output.to_dict())


@app.command()
def review(
    gw: Optional[int] = typer.Option(None, "--gw", "-g", help="Gameweek to review"),
    format: str = typer.Option("rich", "--format", "-f", help="Output format (rich/json/plain)"),
    allow_stale: bool = typer.Option(False, "--allow-stale", help="Allow stale data"),
):
    """Review a gameweek with full score breakdown and reconciliation."""
    ctx = get_context()

    # Determine GW
    if gw is None:
        health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
        health_result = health_service.check()
        gw = health_result.gw_context["review_gw"] or health_result.gw_context["live_gw"]

    if gw is None:
        console.print("[red]No gameweek determined[/red]")
        raise typer.Exit(1)

    # Validate
    try:
        result = ctx.validator.run_for_gameweek(gw, allow_stale=allow_stale, require_reconciliation=True)
    except Exception as e:
        console.print(f"[red]Validation failed: {e}[/red]")
        raise typer.Exit(1)

    # Generate review
    review_engine = ReviewEngine(ctx.db)
    try:
        review_result = review_engine.review_gameweek(gw)
    except Exception as e:
        console.print(f"[red]Review failed: {e}[/red]")
        raise typer.Exit(1)

    # Build output
    gw_context = GwContext(
        review_gw=gw,
        decision_gw=gw,
        live_gw=gw,
        reason="cli_override" if gw else "clock_derived",
        status=review_result.gw_status,
        deadline_utc=None,
        season=ctx.rules.season,
    )

    # Build players output
    players_output = []
    for p in review_result.players:
        players_output.append({
            "slot": p.slot,
            "player_id": p.player_id,
            "name": p.name,
            "position": p.position,
            "team": p.team,
            "minutes": p.minutes,
            "started": p.started,
            "raw_points": p.raw_points,
            "multiplier": p.multiplier,
            "counted_points": p.counted_points,
            "breakdown": p.breakdown,
            "is_captain": p.is_captain,
            "is_vice_captain": p.is_vice_captain,
            "autosub_in": p.autosub,
            "autosub_out": p.autosub_out,
            "original_slot": p.original_slot,
        })

    output = create_base_output(
        command="review",
        gw_context=gw_context,
        data_as_of={},  # TODO: populate
        model_version=ctx.settings.model_version,
        result={
            "gameweek": gw,
            "chip": review_result.chip,
            "official_points": review_result.official_points,
            "computed_points": review_result.computed_points,
            "transfers_cost": review_result.transfers_cost,
            "points_on_bench": review_result.points_on_bench,
            "reconciliation_match": review_result.reconciliation_match,
            "reconciliation_details": review_result.reconciliation_details,
            "players": players_output,
            "autosubs": [
                {
                    "out_player": s["out_player"],
                    "out_slot": s["out_slot"],
                    "in_player": s["in_player"],
                    "in_slot": s["in_slot"],
                }
                for s in review_result.autosub_result.triggered
            ],
            "formation_before": review_result.autosub_result.formation_before,
            "formation_after": review_result.autosub_result.formation_after,
            "skipped_bench": review_result.autosub_result.skipped_bench,
            "captain": {
                "effective_captain": review_result.captain_result.effective_captain,
                "multiplier": review_result.captain_result.multiplier,
                "fallback_used": review_result.captain_result.fallback_used,
                "reason": review_result.captain_result.reason,
                "is_triple_captain": review_result.captain_result.is_triple_captain,
            },
        },
        reasons=[],
        warnings=result.freshness_warnings + result.fixture_warnings + result.squad_warnings,
    )

    if format == "json":
        output_json(output.to_dict())
    elif format == "plain":
        console.print(f"GW{gw} Review")
        console.print(f"  Official: {review_result.official_points}, Computed: {review_result.computed_points}")
        console.print(f"  Reconciliation: {'MATCH' if review_result.reconciliation_match else 'MISMATCH'} - {review_result.reconciliation_details}")
        console.print(f"  Chip: {review_result.chip or 'None'}")
        console.print(f"  Transfers cost: {review_result.transfers_cost}")
        console.print(f"  Points on bench: {review_result.points_on_bench}")
        console.print("\nPlayers:")
        for p in review_result.players:
            cap = " (C)" if p.is_captain else " (VC)" if p.is_vice_captain else ""
            auto_in = " [AUTO-IN]" if p.autosub else ""
            auto_out = " [AUTO-OUT]" if p.autosub_out else ""
            console.print(
                f"  {p.slot:2d}. {p.name} ({p.position}, {p.team}) "
                f"{p.minutes}min {p.raw_points}pts x{p.multiplier} = {p.counted_points}{cap}{auto_in}{auto_out}"
            )
    else:
        output_rich(output.to_dict())

    if not review_result.reconciliation_match:
        raise typer.Exit(1)


@app.command()
def plan(
    subcommand: str = typer.Argument(..., help="Subcommand: captain, transfers, compare, chips, watchlist, price"),
    format: str = typer.Option("rich", "--format", "-f", help="Output format"),
):
    """Plan for next gameweek (Phase 8-9)."""
    console.print(f"[yellow]Not implemented yet - Phase 8/9 (subcommand: {subcommand})[/yellow]")


@app.command()
def journal(
    gw: Optional[int] = typer.Option(None, "--gw", "-g", help="Gameweek"),
    format: str = typer.Option("rich", "--format", "-f", help="Output format"),
):
    """Show decision journal (Phase 10)."""
    console.print("[yellow]Not implemented yet - Phase 10[/yellow]")


@app.command()
def archive(
    force: bool = typer.Option(False, "--force", help="Overwrite existing archive"),
):
    """Archive season (Phase 10)."""
    console.print("[yellow]Not implemented yet - Phase 10[/yellow]")


if __name__ == "__main__":
    app()