"""Main CLI application."""
import json
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Tuple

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
from fpl_advisor.validate.invariants import assert_gw_complete
from fpl_advisor.validate.runner import ValidationRunner
from fpl_advisor.domain.review import ReviewEngine
from fpl_advisor.domain.fixtures import FixturesModel
from fpl_advisor.domain.minutes import MinutesModel
from fpl_advisor.domain.xpts import XptsEngine
from fpl_advisor.domain.chips import ChipsService
from fpl_advisor.services.advise import AdviceService
from fpl_advisor.services.squad import SquadLoader, enrich_squad_players, apply_transfers, BaseSquad
from fpl_advisor.domain.captain import determine_captain
from fpl_advisor.domain.rules import get_rules_engine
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
def refresh(
    force: bool = typer.Option(False, "--force", "-f", help="Force refresh even if data is fresh"),
):
    """Refresh all data: fetch latest, normalize, and write snapshots."""
    ctx = get_context()

    async def _refresh():
        # 1. Fetch latest data
        console.print("Fetching latest data...")
        async with ctx.fetcher as fetcher:
            console.print("  Fetching bootstrap-static...")
            bootstrap = await fetcher.fetch_bootstrap()

            console.print("  Fetching fixtures...")
            fixtures = await fetcher.fetch_fixtures()

            console.print(f"  Fetching entry/{ctx.settings.team_id}...")
            entry = await fetcher.fetch_entry(ctx.settings.team_id)

            console.print("  Fetching entry history...")
            entry_history = await fetcher.fetch_entry_history(ctx.settings.team_id)

            console.print("  Fetching entry transfers...")
            entry_transfers = await fetcher.fetch_entry_transfers(ctx.settings.team_id)

            # Normalize core data
            normalizer = Normalizer(ctx.db)
            normalizer.normalize_bootstrap(bootstrap)
            normalizer.normalize_fixtures(fixtures)
            normalizer.normalize_entry_history(entry_history)
            normalizer.normalize_transfers(entry_transfers, ctx.settings.team_id)

            # Fetch picks and live for all finished gameweeks
            finished_gws = ctx.db.get_finished_gameweeks()
            console.print(f"  Found {len(finished_gws)} gameweeks with data: {finished_gws}")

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

            console.print(f"  Fetching element-summary for {len(all_player_ids)} players...")
            for i, player_id in enumerate(sorted(all_player_ids), 1):
                console.print(f"  [{i}/{len(all_player_ids)}] Player {player_id}...", end=" ")
                try:
                    summary = await fetcher.fetch_element_summary(player_id)
                    normalizer.normalize_element_summary(summary, player_id=player_id)
                    console.print("[green]OK[/green]")
                except Exception as e:
                    console.print(f"[red]FAILED: {e}[/red]")

        import asyncio
        await asyncio.run(_refresh())

        # 2. Write snapshots
        console.print("Writing snapshots...")
        # TODO: implement snapshot writing
        console.print("[yellow]Snapshot writing not yet implemented[/yellow]")

        # Print last update timestamp
        from datetime import datetime
        console.print(f"[green]Refresh complete at {datetime.now().isoformat()}[/green]")

    import asyncio
    asyncio.run(_refresh())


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
            es_ok = 0
            es_fail = 0
            for i, player_id in enumerate(sorted(all_player_ids), 1):
                console.print(f"  [{i}/{len(all_player_ids)}] Player {player_id}...", end=" ")
                try:
                    summary = await fetcher.fetch_element_summary(player_id)
                    normalizer.normalize_element_summary(summary, player_id=player_id)
                    console.print("[green]OK[/green]")
                    es_ok += 1
                except Exception as e:
                    console.print(f"[red]FAILED: {e}[/red]")
                    es_fail += 1

            total = es_ok + es_fail
            if total > 0:
                console.print(f"element-summary: {es_ok}/{total} succeeded")
            if es_fail > 0 and es_ok == 0:
                console.print("[red]All element-summary fetches failed[/red]")
                return 1
            console.print("[green]Fetch complete![/green]")
            return 0

    import asyncio
    exit_code = asyncio.run(_fetch())
    raise typer.Exit(exit_code)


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


def _validate_squad(squad: BaseSquad) -> None:
    """Validate squad constraints: 11 starters, 4 bench, max 3 per club."""
    starters = [p for p in squad.players if p.slot <= 11]
    bench = [p for p in squad.players if p.slot > 11]

    if len(starters) != 11:
        console.print(f"[red]Squad must have 11 starters, got {len(starters)}[/red]")
        raise typer.Exit(1)

    if len(bench) != 4:
        console.print(f"[red]Squad must have 4 bench players, got {len(bench)}[/red]")
        raise typer.Exit(1)

    club_counts = {}
    for p in squad.players:
        club_counts[p.team_short] = club_counts.get(p.team_short, 0) + 1

    max_club = max(club_counts.values()) if club_counts else 0
    if max_club > 3:
        console.print(f"[red]Squad cannot have more than 3 players from same club (found 4+)[/red]")
        raise typer.Exit(1)


def _build_squad_display(
    ctx, gw: int, format: str, allow_stale: bool,
    transfers: List[Tuple[str, str]], bank_override: Optional[float],
) -> None:
    """Build and display squad with transfer overlay."""
    # Check staleness
    health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
    staleness = health_service.check_staleness()
    if staleness["gate_status"] == "blocked" and not allow_stale:
        console.print(f"[red]{staleness['gate_message']}[/red]")
        raise typer.Exit(1)
    elif staleness["gate_status"] == "warning":
        console.print(f"[yellow]{staleness['gate_message']}[/yellow]")

    # Validate
    try:
        result = ctx.validator.run_for_gameweek(gw, allow_stale=allow_stale, require_reconciliation=False)
    except Exception as e:
        console.print(f"[red]Validation failed: {e}[/red]")
        raise typer.Exit(1)

    # Load base squad (skips Free Hit)
    loader = SquadLoader(ctx.db)
    base_squad = loader.get_base_squad(gw)

    # Apply transfers in memory
    base_squad, applied_transfers = apply_transfers(base_squad, transfers, ctx.db)

    # Override bank if provided
    if bank_override is not None:
        base_squad.bank = bank_override
        base_squad.total_value = base_squad.squad_value + bank_override

    # Enrich with xPts, p_start, fixture, status
    fixtures_model = FixturesModel(ctx.db)
    minutes_model = MinutesModel(ctx.db)
    xpts_engine = XptsEngine(ctx.db, fixtures_model, minutes_model)
    enrich_squad_players(base_squad, xpts_engine, minutes_model, fixtures_model, backtest_mode=False)

    # Build display
    _display_squad(console, base_squad, format, ctx.settings.model_version, applied_transfers)


def _display_squad(console: Console, squad: BaseSquad, format: str, model_version: str, applied_transfers: List[str]):
    """Display squad in the required format."""
    # Starting XI (slots 1-11)
    starters = [p for p in squad.players if p.slot <= 11]
    bench = [p for p in squad.players if p.slot > 11]

    # Group starters by position and sort by xPts descending
    pos_order = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}
    starters_by_pos = {}
    for p in starters:
        starters_by_pos.setdefault(p.position, []).append(p)
    for pos in starters_by_pos:
        starters_by_pos[pos].sort(key=lambda x: -x.xpts_next)

    # Formation from starting XI
    pos_counts = {pos: len(starters_by_pos.get(pos, [])) for pos in ["GK", "DEF", "MID", "FWD"]}
    formation = f"{pos_counts['GK']}-{pos_counts['DEF']}-{pos_counts['MID']}-{pos_counts['FWD']}"

    # Engine info
    console.print(f"engine: xpts-v1")

    if format == "plain":
        console.print(f"GW{squad.planning_gw} Squad (source: {squad.source_label}" +
                      (f", transfers: {', '.join(applied_transfers)}" if applied_transfers else "") + ")")
        console.print(f"Formation: {formation}")
        console.print()

        # Starting XI
        console.print("STARTING XI:")
        for pos in ["GK", "DEF", "MID", "FWD"]:
            for p in starters_by_pos.get(pos, []):
                cap = " C" if p.is_captain else (" VC" if p.is_vice_captain else "")
                status_str = f" [{p.status_flag}]" if p.status_flag else ""
                console.print(f"  {p.position:3} {p.web_name:>15} {p.team_short:>3} {p.opp:>12} £{p.price:>5.1f} xPts={p.xpts_next:.3f} p_start={p.p_start:.3f}{cap}{status_str}")

        # Bench
        console.print()
        console.print("BENCH:")
        for p in bench:
            cap = " C" if p.is_captain else (" VC" if p.is_vice_captain else "")
            status_str = f" [{p.status_flag}]" if p.status_flag else ""
            console.print(f"  {p.position:3} {p.web_name:>15} {p.team_short:>3} {p.opp:>12} £{p.price:>5.1f} xPts={p.xpts_next:.3f} p_start={p.p_start:.3f}{cap}{status_str}")

        # Footer
        xi_total = sum(p.xpts_next * (2 if p.is_captain else 1) for p in starters)
        bench_total = sum(p.xpts_next for p in bench)
        console.print()
        console.print(f"XI total (C doubled): {xi_total:.2f}")
        console.print(f"Bench total: {bench_total:.2f}")
        console.print(f"Bank: £{squad.bank:.1f}m")

        # Club counts
        club_counts = {}
        for p in squad.players:
            club_counts[p.team_short] = club_counts.get(p.team_short, 0) + 1
        max_club = max(club_counts.values()) if club_counts else 0
        club_str = ", ".join(f"{c}:{n}" for c, n in sorted(club_counts.items()))
        console.print(f"Checks: 11 starters, 4 bench, max 3 per club ({'OK' if max_club <= 3 else 'FAIL'}): {club_str}")

    elif format == "json":
        # Build JSON output
        players_output = []
        for p in squad.players:
            players_output.append({
                "slot": p.slot,
                "player_id": p.player_id,
                "name": p.web_name,
                "position": p.position,
                "team": p.team_short,
                "opponent": p.opp,
                "price": p.price,
                "xpts_next": p.xpts_next,
                "p_start": p.p_start,
                "status_flag": p.status_flag,
                "multiplier": p.multiplier,
                "is_captain": p.is_captain,
                "is_vice_captain": p.is_vice_captain,
            })

        xi_total = sum(p.xpts_next * (2 if p.is_captain else 1) for p in starters)
        bench_total = sum(p.xpts_next for p in bench)

        output = create_base_output(
            command="squad",
            gw_context=GwContext(
                review_gw=None,
                decision_gw=squad.planning_gw,
                live_gw=squad.planning_gw,
                reason="cli_override",
                status="pre_deadline",
                deadline_utc=None,
                season="2026-27",
            ),
            data_as_of={},
            model_version=model_version,
            result={
                "gameweek": squad.planning_gw,
                "source": squad.source_label,
                "transfers": applied_transfers,
                "formation": formation,
                "players": players_output,
                "bank": squad.bank,
                "squad_value": squad.squad_value,
                "total_value": squad.total_value,
                "xi_total": xi_total,
                "bench_total": bench_total,
            },
        )
        output_json(output.to_dict())
    else:
        # Rich format - build dict and use output_rich
        players_output = []
        for p in squad.players:
            players_output.append({
                "slot": p.slot,
                "player_id": p.player_id,
                "name": p.web_name,
                "position": p.position,
                "team": p.team_short,
                "opponent": p.opp,
                "price": p.price,
                "xpts_next": p.xpts_next,
                "p_start": p.p_start,
                "status_flag": p.status_flag,
                "multiplier": p.multiplier,
                "is_captain": p.is_captain,
                "is_vice_captain": p.is_vice_captain,
            })

        xi_total = sum(p.xpts_next * (2 if p.is_captain else 1) for p in starters)
        bench_total = sum(p.xpts_next for p in bench)

        output = create_base_output(
            command="squad",
            gw_context=GwContext(
                review_gw=None,
                decision_gw=squad.planning_gw,
                live_gw=squad.planning_gw,
                reason="cli_override",
                status="pre_deadline",
                deadline_utc=None,
                season="2026-27",
            ),
            data_as_of={},
            model_version=model_version,
            result={
                "gameweek": squad.planning_gw,
                "source": squad.source_label,
                "transfers": applied_transfers,
                "formation": formation,
                "players": players_output,
                "bank": squad.bank,
                "squad_value": squad.squad_value,
                "total_value": squad.total_value,
                "xi_total": xi_total,
                "bench_total": bench_total,
            },
        )
        output_rich(output.to_dict())


def _display_captain_plan(
    console: Console,
    squad: BaseSquad,
    format: str,
    advice_service: AdviceService,
    applied_transfers: List[str],
    gw_context: GwContext,
    model_version: str,
) -> None:
    """Display captain plan using squad and single-GW xPts."""
    starters = [p for p in squad.players if p.slot <= 11]
    rules = get_rules_engine()

    # Determine current captain/VC
    current_captain = next((p for p in starters if p.is_captain), None)
    current_vc = next((p for p in starters if p.is_vice_captain), None)

    # Evaluate each starter as captain option
    options = []
    for starter in starters:
        pid = starter.player_id
        player = advice_service.db.get_player(pid)
        if not player:
            continue

        # Filter injured players
        if not advice_service._is_available(player):
            continue

        xpts_est = advice_service.xpts.predict_player_gw(pid, squad.planning_gw)
        pred = advice_service.minutes.predict(pid, squad.planning_gw)

        options.append({
            "player_id": pid,
            "name": starter.web_name,
            "position": starter.position,
            "team": starter.team_short,
            "xpts": xpts_est.mean,
            "ci_90": xpts_est.ci_90,
            "p_start": pred.p_start,
            "expected_minutes": pred.expected_minutes,
            "is_current_captain": starter.is_captain,
            "is_current_vc": starter.is_vice_captain,
            "opp": starter.opp,
            "status_flag": starter.status_flag,
        })

    # Sort by xPts descending
    options.sort(key=lambda o: -o["xpts"])

    # Top is recommended
    recommended = options[0] if options else None

    if format == "plain":
        console.print(f"engine: xpts-v1")
        console.print(f"GW{squad.planning_gw} Captain (source: {squad.source_label}" +
                      (f", transfers: {', '.join(applied_transfers)}" if applied_transfers else "") + ")")
        console.print()

        if recommended:
            console.print(f"Recommended: {recommended['name']} ({recommended['position']}, {recommended['team']}) - xPts: {recommended['xpts']:.3f} {recommended['opp']} p_start={recommended['p_start']:.3f}")
        if current_captain:
            cap_xpts = next((o["xpts"] for o in options if o["player_id"] == current_captain.player_id), 0)
            console.print(f"Current C: {current_captain.web_name} - xPts: {cap_xpts:.3f}")
        if current_vc:
            vc_xpts = next((o["xpts"] for o in options if o["player_id"] == current_vc.player_id), 0)
            console.print(f"Current VC: {current_vc.web_name} - xPts: {vc_xpts:.3f}")

        console.print()
        console.print("All starters (within 1.0 of top flagged):")
        top_xpts = options[0]["xpts"] if options else 0
        threshold = top_xpts - 1.0
        for o in options:
            flag = " FLAG" if o["xpts"] >= threshold else ""
            status_str = f" [{o['status_flag']}]" if o['status_flag'] else ""
            console.print(f"  {o['name']:>15} ({o['position']}, {o['team']}) xPts={o['xpts']:.3f} {o['opp']:>12} p_start={o['p_start']:.3f}{status_str}{flag}")

        # Vice-captain from different match
        if len(options) >= 2:
            rec_match = options[0]["opp"]
            vc_candidate = next((o for o in options[1:] if o["opp"] != rec_match), options[1] if len(options) > 1 else None)
            if vc_candidate:
                console.print(f"\nSuggested VC (different match): {vc_candidate['name']} ({vc_candidate['position']}, {vc_candidate['team']}) xPts={vc_candidate['xpts']:.3f} {vc_candidate['opp']}")

    elif format == "json":
        output = create_base_output(
            command="plan captain",
            gw_context=gw_context,
            data_as_of={},
            model_version=model_version,
            result={
                "gameweek": squad.planning_gw,
                "source": squad.source_label,
                "transfers": applied_transfers,
                "recommended": recommended,
                "alternatives": options[1:],
                "current_captain": {
                    "player_id": current_captain.player_id,
                    "name": current_captain.web_name,
                    "xpts": next((o["xpts"] for o in options if o["player_id"] == current_captain.player_id), 0)
                } if current_captain else None,
                "current_vc": {
                    "player_id": current_vc.player_id,
                    "name": current_vc.web_name,
                    "xpts": next((o["xpts"] for o in options if o["player_id"] == current_vc.player_id), 0)
                } if current_vc else None,
            },
            reasons=["Based on single-GW xPts", "VC from different match"],
            warnings=[],
        )
        output_json(output.to_dict())
    else:
        # Rich format
        output = create_base_output(
            command="plan captain",
            gw_context=gw_context,
            data_as_of={},
            model_version=model_version,
            result={
                "gameweek": squad.planning_gw,
                "source": squad.source_label,
                "transfers": applied_transfers,
                "recommended": recommended,
                "alternatives": options[1:],
                "current_captain": {
                    "player_id": current_captain.player_id,
                    "name": current_captain.web_name,
                    "xpts": next((o["xpts"] for o in options if o["player_id"] == current_captain.player_id), 0)
                } if current_captain else None,
                "current_vc": {
                    "player_id": current_vc.player_id,
                    "name": current_vc.web_name,
                    "xpts": next((o["xpts"] for o in options if o["player_id"] == current_vc.player_id), 0)
                } if current_vc else None,
            },
            reasons=["Based on single-GW xPts", "VC from different match"],
            warnings=[],
        )
        output_rich(output.to_dict())


@app.command()
def squad(
    gw: Optional[int] = typer.Option(None, "--gw", "-g", help="Gameweek (default: current)"),
    format: str = typer.Option("plain", "--format", "-f", help="Output format (rich/json/plain)"),
    allow_stale: bool = typer.Option(False, "--allow-stale", help="Allow stale data"),
    transfer: Optional[List[str]] = typer.Option(None, "--transfer", help="Transfer in format 'Out:In' (repeatable)"),
    bank: Optional[float] = typer.Option(None, "--bank", help="Bank override in millions"),
):
    """Show squad for a gameweek with optional transfer overlay."""
    ctx = get_context()

    # Determine GW
    if gw is None:
        health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
        health_result = health_service.check()
        gw = health_result.gw_context["decision_gw"] or health_result.gw_context["live_gw"]

    if gw is None:
        console.print("[red]No gameweek determined[/red]")
        raise typer.Exit(1)

    # Refuse to plan on incomplete fixtures
    try:
        assert_gw_complete(ctx.db, gw)
    except RuntimeError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)

    # Parse transfers
    transfers = []
    if transfer:
        for t in transfer:
            if ":" not in t:
                console.print(f"[red]Invalid transfer format: '{t}'. Use 'Out:In'[/red]")
                raise typer.Exit(1)
            out_name, in_name = t.split(":", 1)
            transfers.append((out_name.strip(), in_name.strip()))

    _build_squad_display(ctx, gw, format, allow_stale, transfers, bank)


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

    # Scoring is per-fixture: refuse on incomplete fixtures
    try:
        assert_gw_complete(ctx.db, gw)
    except RuntimeError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)

    # Check staleness
    health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
    staleness = health_service.check_staleness()
    if staleness["gate_status"] == "blocked" and not allow_stale:
        console.print(f"[red]{staleness['gate_message']}[/red]")
        raise typer.Exit(1)
    elif staleness["gate_status"] == "warning":
        console.print(f"[yellow]{staleness['gate_message']}[/yellow]")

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
    subcommand: str = typer.Argument(..., help="Subcommand: captain, transfers, compare, chips"),
    gw: Optional[int] = typer.Option(None, "--gw", "-g", help="Gameweek (default: next)"),
    format: str = typer.Option("rich", "--format", "-f", help="Output format (rich/json/plain)"),
    allow_stale: bool = typer.Option(False, "--allow-stale", help="Allow stale data"),
    out_player: Optional[int] = typer.Option(None, "--out", help="Player ID to transfer out (for compare)"),
    in_player: Optional[int] = typer.Option(None, "--in", help="Player ID to transfer in (for compare)"),
    transfer: Optional[List[str]] = typer.Option(None, "--transfer", help="Transfer in format 'Out:In' (repeatable)"),
):
    """Plan for next gameweek: captain, transfers, compare, chips."""
    ctx = get_context()

    # Determine GW
    if gw is None:
        health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
        health_result = health_service.check()
        gw = health_result.gw_context["decision_gw"] or health_result.gw_context["live_gw"]

    if gw is None:
        console.print("[red]No gameweek determined[/red]")
        raise typer.Exit(1)

    # Refuse to plan on incomplete fixtures (captain/transfers/compare/chips)
    try:
        assert_gw_complete(ctx.db, gw)
    except RuntimeError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)

    # Check staleness
    health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
    staleness = health_service.check_staleness()
    if staleness["gate_status"] == "blocked" and not allow_stale:
        console.print(f"[red]{staleness['gate_message']}[/red]")
        raise typer.Exit(1)
    elif staleness["gate_status"] == "warning":
        console.print(f"[yellow]{staleness['gate_message']}[/yellow]")

    # Validate
    try:
        result = ctx.validator.run_for_gameweek(gw, allow_stale=allow_stale, require_reconciliation=False)
    except Exception as e:
        console.print(f"[red]Validation failed: {e}[/red]")
        raise typer.Exit(1)

    # Parse transfers
    transfers = []
    if transfer:
        for t in transfer:
            if ":" not in t:
                console.print(f"[red]Invalid transfer format: '{t}'. Use 'Out:In'[/red]")
                raise typer.Exit(1)
            out_name, in_name = t.split(":", 1)
            transfers.append((out_name.strip(), in_name.strip()))

    # Load base squad (skips Free Hit)
    loader = SquadLoader(ctx.db)
    base_squad = loader.get_base_squad(gw)

    # Apply transfers in memory
    base_squad, applied_transfers = apply_transfers(base_squad, transfers, ctx.db)

    # Enrich with xPts, p_start, fixture, status
    fixtures_model = FixturesModel(ctx.db)
    minutes_model = MinutesModel(ctx.db)
    xpts_engine = XptsEngine(ctx.db, fixtures_model, minutes_model)
    enrich_squad_players(base_squad, xpts_engine, minutes_model, fixtures_model, backtest_mode=False)

    # Build AdviceService with the same models
    advice_service = AdviceService(ctx.db, fixtures_model, minutes_model, xpts_engine)

    gw_context = GwContext(
        review_gw=None,
        decision_gw=gw,
        live_gw=gw,
        reason="cli_override" if gw else "clock_derived",
        status="pre_deadline",
        deadline_utc=None,
        season=ctx.rules.season,
    )

    if subcommand == "captain":
        _display_captain_plan(console, base_squad, format, advice_service, applied_transfers, gw_context, ctx.settings.model_version)
        return  # _display_captain_plan handles all output format branches

    elif subcommand == "transfers":
        transfers_advice = advice_service.get_transfer_advice(gw)

        output = create_base_output(
            command="plan transfers",
            gw_context=gw_context,
            data_as_of={},
            model_version=ctx.settings.model_version,
            result={
                "gameweek": gw,
                "free_transfers": transfers_advice.free_transfers,
                "bank": transfers_advice.bank,
                "no_transfer_baseline": transfers_advice.no_transfer_baseline,
                "candidates_out": [
                    {
                        "player_id": c.player_id,
                        "name": c.name,
                        "position": c.position,
                        "team": c.team,
                        "price": c.price,
                        "xpts_next_gw": c.xpts_next_gw,
                        "xpts_5gw": c.xpts_5gw,
                        "ci_90": c.ci_90,
                        "p_start": c.p_start,
                        "expected_minutes": c.expected_minutes,
                        "confidence": c.confidence,
                    }
                    for c in transfers_advice.candidates_out
                ],
                "candidates_in": [
                    {
                        "player_id": c.player_id,
                        "name": c.name,
                        "position": c.position,
                        "team": c.team,
                        "price": c.price,
                        "xpts_next_gw": c.xpts_next_gw,
                        "xpts_5gw": c.xpts_5gw,
                        "ci_90": c.ci_90,
                        "p_start": c.p_start,
                        "expected_minutes": c.expected_minutes,
                        "confidence": c.confidence,
                    }
                    for c in transfers_advice.candidates_in
                ],
                "best_transfer": {
                    "out_player": {
                        "player_id": transfers_advice.best_transfer.out_player.player_id,
                        "name": transfers_advice.best_transfer.out_player.name,
                        "xpts_next_gw": transfers_advice.best_transfer.out_player.xpts_next_gw,
                        "xpts_5gw": transfers_advice.best_transfer.out_player.xpts_5gw,
                    } if transfers_advice.best_transfer and transfers_advice.best_transfer.out_player else None,
                    "in_player": {
                        "player_id": transfers_advice.best_transfer.in_player.player_id,
                        "name": transfers_advice.best_transfer.in_player.name,
                        "xpts_next_gw": transfers_advice.best_transfer.in_player.xpts_next_gw,
                        "xpts_5gw": transfers_advice.best_transfer.in_player.xpts_5gw,
                    } if transfers_advice.best_transfer and transfers_advice.best_transfer.in_player else None,
                    "xpts_gain": transfers_advice.best_transfer.xpts_gain if transfers_advice.best_transfer else 0,
                    "net_gain": transfers_advice.best_transfer.net_gain if transfers_advice.best_transfer else 0,
                    "hit_cost": transfers_advice.best_transfer.hit_cost if transfers_advice.best_transfer else 0,
                    "valid": transfers_advice.best_transfer.valid if transfers_advice.best_transfer else False,
                } if transfers_advice.best_transfer else None,
                "no_transfer_baseline": transfers_advice.no_transfer_baseline,
                "per_gw_table": transfers_advice.per_gw_table,
            },
            reasons=transfers_advice.reasons,
            warnings=[],
        )

    elif subcommand == "transfers":
        transfers_advice = advice_service.get_transfer_advice(gw)

        output = create_base_output(
            command="plan transfers",
            gw_context=gw_context,
            data_as_of={},
            model_version=ctx.settings.model_version,
            result={
                "gameweek": gw,
                "free_transfers": transfers_advice.free_transfers,
                "bank": transfers_advice.bank,
                "no_transfer_baseline": transfers_advice.no_transfer_baseline,
                "candidates_out": [
                    {
                        "player_id": c.player_id,
                        "name": c.name,
                        "position": c.position,
                        "team": c.team,
                        "price": c.price,
                        "xpts_next_gw": c.xpts_next_gw,
                        "xpts_5gw": c.xpts_5gw,
                        "ci_90": c.ci_90,
                        "p_start": c.p_start,
                        "expected_minutes": c.expected_minutes,
                        "confidence": c.confidence,
                    }
                    for c in transfers_advice.candidates_out
                ],
                "candidates_in": [
                    {
                        "player_id": c.player_id,
                        "name": c.name,
                        "position": c.position,
                        "team": c.team,
                        "price": c.price,
                        "xpts_next_gw": c.xpts_next_gw,
                        "xpts_5gw": c.xpts_5gw,
                        "ci_90": c.ci_90,
                        "p_start": c.p_start,
                        "expected_minutes": c.expected_minutes,
                        "confidence": c.confidence,
                    }
                    for c in transfers_advice.candidates_in
                ],
                "best_transfer": {
                    "out_player": {
                        "player_id": transfers_advice.best_transfer.out_player.player_id,
                        "name": transfers_advice.best_transfer.out_player.name,
                        "xpts_next_gw": transfers_advice.best_transfer.out_player.xpts_next_gw,
                        "xpts_5gw": transfers_advice.best_transfer.out_player.xpts_5gw,
                    } if transfers_advice.best_transfer and transfers_advice.best_transfer.out_player else None,
                    "in_player": {
                        "player_id": transfers_advice.best_transfer.in_player.player_id,
                        "name": transfers_advice.best_transfer.in_player.name,
                        "xpts_next_gw": transfers_advice.best_transfer.in_player.xpts_next_gw,
                        "xpts_5gw": transfers_advice.best_transfer.in_player.xpts_5gw,
                    } if transfers_advice.best_transfer and transfers_advice.best_transfer.in_player else None,
                    "xpts_gain": transfers_advice.best_transfer.xpts_gain if transfers_advice.best_transfer else 0,
                    "net_gain": transfers_advice.best_transfer.net_gain if transfers_advice.best_transfer else 0,
                    "hit_cost": transfers_advice.best_transfer.hit_cost if transfers_advice.best_transfer else 0,
                    "valid": transfers_advice.best_transfer.valid if transfers_advice.best_transfer else False,
                } if transfers_advice.best_transfer else None,
                "no_transfer_baseline": transfers_advice.no_transfer_baseline,
                "per_gw_table": transfers_advice.per_gw_table,
            },
            reasons=transfers_advice.reasons,
            warnings=[],
        )

    elif subcommand == "compare":
        if out_player is None or in_player is None:
            console.print("[red]--out and --in required for compare subcommand[/red]")
            raise typer.Exit(1)

        comparison = advice_service.compare_players(out_player, in_player, gw)

        output = create_base_output(
            command="plan compare",
            gw_context=gw_context,
            data_as_of={},
            model_version=ctx.settings.model_version,
            result={
                "gameweek": gw,
                "out_player": {
                    "player_id": comparison.out_player.player_id,
                    "name": comparison.out_player.name,
                    "position": comparison.out_player.position,
                    "team": comparison.out_player.team,
                    "price": comparison.out_player.price,
                    "xpts_horizon": comparison.out_player.xpts_horizon,
                    "ci_90": comparison.out_player.ci_90,
                },
                "in_player": {
                    "player_id": comparison.in_player.player_id,
                    "name": comparison.in_player.name,
                    "position": comparison.in_player.position,
                    "team": comparison.in_player.team,
                    "price": comparison.in_player.price,
                    "xpts_horizon": comparison.in_player.xpts_horizon,
                    "ci_90": comparison.in_player.ci_90,
                },
                "xpts_gain": comparison.xpts_gain,
                "xpts_gain_ci": comparison.xpts_gain_ci,
                "hit_cost": comparison.hit_cost,
                "net_gain": comparison.net_gain,
                "net_gain_ci": comparison.net_gain_ci,
                "valid": comparison.valid,
                "validation_errors": comparison.validation_errors,
            },
            reasons=[],
            warnings=[],
        )

    elif subcommand == "chips":
        chips_advice = advice_service.get_chips_advice(gw)

        output = create_base_output(
            command="plan chips",
            gw_context=gw_context,
            data_as_of={},
            model_version=ctx.settings.model_version,
            result={
                "gameweek": gw,
                "blank_double_gws": [
                    {
                        "gameweek": bd.gameweek,
                        "type": bd.type,
                        "teams_blank": bd.teams_blank,
                        "teams_double": bd.teams_double,
                        "affected_players": bd.affected_players,
                    }
                    for bd in chips_advice.blank_double_gws
                ],
                "chip_status": [
                    {
                        "name": cs.name,
                        "available": cs.available,
                        "used_gw": cs.used_gw,
                        "half_season": cs.half_season,
                        "gws_remaining": cs.gws_remaining,
                        "expires_gw": cs.expires_gw,
                    }
                    for cs in chips_advice.chip_status
                ],
                "fh_recommendation": {
                    "target_gw": chips_advice.fh_recommendation.target_gw,
                    "reason": chips_advice.fh_recommendation.reason,
                    "blank_teams": chips_advice.fh_recommendation.blank_teams,
                    "blank_players_count": chips_advice.fh_recommendation.blank_players_count,
                    "xpts_gain_vs_normal": chips_advice.fh_recommendation.xpts_gain_vs_normal,
                } if chips_advice.fh_recommendation else None,
                "bb_candidates": [
                    {
                        "gameweek": c.gameweek,
                        "bench_xpts": c.bench_xpts,
                        "bench_ci_90": c.bench_ci_90,
                        "net_gain_vs_normal": c.net_gain_vs_normal,
                        "reason": c.reason,
                    }
                    for c in chips_advice.bb_candidates
                ],
                "tc_candidates": [
                    {
                        "gameweek": c.gameweek,
                        "player_id": c.player_id,
                        "player_name": c.player_name,
                        "captain_xpts": c.captain_xpts,
                        "triple_xpts": c.triple_xpts,
                        "net_gain_vs_normal": c.net_gain_vs_normal,
                        "reason": c.reason,
                    }
                    for c in chips_advice.tc_candidates
                ],
                "warnings": chips_advice.warnings,
            },
            reasons=[],
            warnings=chips_advice.warnings,
        )

    else:
        console.print(f"[red]Unknown subcommand: {subcommand}. Use: captain, transfers, compare, chips[/red]")
        raise typer.Exit(1)

    if format == "json":
        output_json(output.to_dict())
    elif format == "plain":
        engine_line = advice_service.get_engine_info()
        console.print(f"{engine_line}")
        if subcommand == "captain":
            # Already displayed by _display_captain_plan
            pass

        elif subcommand == "transfers":
            console.print(f"GW{gw} Transfer Advice:")
            console.print(f"  Free transfers: {transfers_advice.free_transfers}")
            console.print(f"  Bank: £{transfers_advice.bank:.1f}m")
            console.print(f"  No-transfer baseline: {transfers_advice.no_transfer_baseline:.1f} xPts")

            console.print("\n  Candidates OUT (lowest 5-GW xPts):")
            for c in transfers_advice.candidates_out:
                console.print(f"  {c.name} ({c.position}, {c.team}) - £{c.price:.1f}m - GW15: {c.xpts_next_gw:.1f}, 5-GW: {c.xpts_5gw:.1f}")

            console.print("\n  Candidates IN (top replacements):")
            for c in transfers_advice.candidates_in[:5]:
                console.print(f"  {c.name} ({c.position}, {c.team}) - £{c.price:.1f}m - GW15: {c.xpts_next_gw:.1f}, 5-GW: {c.xpts_5gw:.1f}")

            if transfers_advice.best_transfer:
                bt = transfers_advice.best_transfer
                console.print(f"\n  Best transfer: {bt.out_player.name} -> {bt.in_player.name}")
                console.print(f"    xPts gain: {bt.xpts_gain:.1f}, Net gain (after hit): {bt.net_gain:.1f}")
            else:
                console.print("\n  No beneficial transfer found")

        elif subcommand == "compare":
            comp = comparison
            console.print(f"GW{gw} Compare: {comp.out_player.name} -> {comp.in_player.name}")
            console.print(f"  Out: {comp.out_player.name} ({comp.out_player.position}) - xPts: {comp.out_player.xpts_horizon:.1f}")
            console.print(f"  In:  {comp.in_player.name} ({comp.in_player.position}) - xPts: {comp.in_player.xpts_horizon:.1f}")
            console.print(f"  xPts gain: {comp.xpts_gain:.1f} (CI: {comp.xpts_gain_ci[0]:.1f}-{comp.xpts_gain_ci[1]:.1f})")
            console.print(f"  Hit cost: {comp.hit_cost}")
            console.print(f"  Net gain: {comp.net_gain:.1f} (CI: {comp.net_gain_ci[0]:.1f}-{comp.net_gain_ci[1]:.1f})")
            console.print(f"  Valid: {comp.valid}")
            if comp.validation_errors:
                console.print(f"  Errors: {', '.join(comp.validation_errors)}")

        elif subcommand == "chips":
            chips_advice = advice_service.get_chips_advice(gw)

            output = create_base_output(
                command="plan chips",
                gw_context=gw_context,
                data_as_of={},
                model_version=ctx.settings.model_version,
                result={
                    "gameweek": gw,
                    "blank_double_gws": [
                        {
                            "gameweek": bd.gameweek,
                            "type": bd.type,
                            "teams_blank": bd.teams_blank,
                            "teams_double": bd.teams_double,
                            "affected_players": bd.affected_players,
                        }
                        for bd in chips_advice.blank_double_gws
                    ],
                    "chip_status": [
                        {
                            "name": cs.name,
                            "available": cs.available,
                            "used_gw": cs.used_gw,
                            "half_season": cs.half_season,
                            "gws_remaining": cs.gws_remaining,
                            "expires_gw": cs.expires_gw,
                        }
                        for cs in chips_advice.chip_status
                    ],
                    "fh_recommendation": {
                        "target_gw": chips_advice.fh_recommendation.target_gw,
                        "reason": chips_advice.fh_recommendation.reason,
                        "blank_teams": chips_advice.fh_recommendation.blank_teams,
                        "blank_players_count": chips_advice.fh_recommendation.blank_players_count,
                        "xpts_gain_vs_normal": chips_advice.fh_recommendation.xpts_gain_vs_normal,
                    } if chips_advice.fh_recommendation else None,
                    "bb_candidates": [
                        {
                            "gameweek": c.gameweek,
                            "bench_xpts": c.bench_xpts,
                            "bench_ci_90": c.bench_ci_90,
                            "net_gain_vs_normal": c.net_gain_vs_normal,
                            "reason": c.reason,
                        }
                        for c in chips_advice.bb_candidates
                    ],
                    "tc_candidates": [
                        {
                            "gameweek": c.gameweek,
                            "player_id": c.player_id,
                            "player_name": c.player_name,
                            "captain_xpts": c.captain_xpts,
                            "triple_xpts": c.triple_xpts,
                            "net_gain_vs_normal": c.net_gain_vs_normal,
                            "reason": c.reason,
                        }
                        for c in chips_advice.tc_candidates
                    ],
                    "warnings": chips_advice.warnings,
                },
                reasons=[],
                warnings=chips_advice.warnings,
            )

            if format == "json":
                output_json(output.to_dict())
            elif format == "plain":
                console.print(f"GW{gw} Chips Analysis:")

                if chips_advice.blank_double_gws:
                    console.print("\n  Blank/Double GWs:")
                    for bd in chips_advice.blank_double_gws:
                        console.print(f"  GW{bd.gameweek}: {bd.type.upper()} - {bd.affected_players} players affected")
                        if bd.teams_blank:
                            console.print(f"    Blank teams: {', '.join(map(str, bd.teams_blank))}")
                        if bd.teams_double:
                            console.print(f"    Double teams: {', '.join(map(str, bd.teams_double))}")
                else:
                    console.print("\n  No blank/double GWs detected in horizon")

                console.print("\n  Chip Status:")
                for cs in chips_advice.chip_status:
                    status = "Available" if cs.available else f"Used GW{cs.used_gw}"
                    console.print(f"  {cs.name} (Set {cs.half_season}): {status} - expires GW{cs.expires_gw} ({cs.gws_remaining} GWs left)")

                if chips_advice.fh_recommendation:
                    fh = chips_advice.fh_recommendation
                    console.print(f"\n  Free Hit Target: GW{fh.target_gw} (+{fh.xpts_gain_vs_normal:.1f} xPts)")
                    console.print(f"    {fh.reason}")

                if chips_advice.bb_candidates:
                    console.print("\n  Bench Boost Candidates:")
                    for c in chips_advice.bb_candidates:
                        console.print(f"  GW{c.gameweek}: Bench xPts {c.bench_xpts:.1f} (CI {c.bench_ci_90[0]:.1f}-{c.bench_ci_90[1]:.1f}) - Gain: +{c.net_gain_vs_normal:.1f}")

                if chips_advice.tc_candidates:
                    console.print("\n  Triple Captain Candidates:")
                    for c in chips_advice.tc_candidates[:3]:
                        console.print(f"  GW{c.gameweek}: {c.player_name} - Triple: {c.triple_xpts:.1f} (Gain: +{c.net_gain_vs_normal:.1f})")

                if chips_advice.warnings:
                    console.print("\n  Warnings:")
                    for w in chips_advice.warnings:
                        console.print(f"  ⚠ {w}")

    else:
        if advice_service.fallback_used:
            engine_info = advice_service.get_engine_info()
            console.print(f"[yellow]Note: {engine_info}[/yellow]")
        output_rich(output.to_dict())


@app.command()
def journal(
    gw: Optional[int] = typer.Option(None, "--gw", "-g", help="Gameweek"),
    format: str = typer.Option("rich", "--format", "-f", help="Output format"),
    allow_stale: bool = typer.Option(False, "--allow-stale", help="Allow stale data"),
):
    """Show decision journal (Phase 10)."""
    ctx = get_context()

    # Determine GW
    if gw is None:
        health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
        health_result = health_service.check()
        gw = health_result.gw_context["review_gw"] or health_result.gw_context["live_gw"]

    if gw is None:
        console.print("[red]No gameweek determined[/red]")
        raise typer.Exit(1)

    # Check staleness
    health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
    staleness = health_service.check_staleness()
    if staleness["gate_status"] == "blocked" and not allow_stale:
        console.print(f"[red]{staleness['gate_message']}[/red]")
        raise typer.Exit(1)
    elif staleness["gate_status"] == "warning":
        console.print(f"[yellow]{staleness['gate_message']}[/yellow]")

    console.print("[yellow]Not implemented yet - Phase 10[/yellow]")


@app.command()
def archive(
    force: bool = typer.Option(False, "--force", help="Overwrite existing archive"),
    allow_stale: bool = typer.Option(False, "--allow-stale", help="Allow stale data"),
):
    """Archive season (Phase 10)."""
    ctx = get_context()

    # Check staleness
    health_service = HealthService(ctx.db, ctx.raw_store, ctx.validator)
    staleness = health_service.check_staleness()
    if staleness["gate_status"] == "blocked" and not allow_stale:
        console.print(f"[red]{staleness['gate_message']}[/red]")
        raise typer.Exit(1)
    elif staleness["gate_status"] == "warning":
        console.print(f"[yellow]{staleness['gate_message']}[/yellow]")

    console.print("[yellow]Not implemented yet - Phase 10[/yellow]")


if __name__ == "__main__":
    app()