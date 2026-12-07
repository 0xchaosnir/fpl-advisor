# FPL Advisor

Deterministic CLI tool for Fantasy Premier League management.

## Commands

- `fpl init` - Initialize settings
- `fpl fetch` - Fetch data from FPL API
- `fpl health` - Check data health
- `fpl squad` - Show squad for a gameweek
- `fpl review` - Review a gameweek (Phase 5)
- `fpl plan` - Plan for next gameweek (Phase 8-9)
- `fpl journal` - Show decision journal (Phase 10)
- `fpl archive` - Archive season (Phase 10)

## Installation

```bash
uv sync --dev
```

## Usage

```bash
fpl init --team-id 2219909
fpl fetch
fpl health
fpl squad
```