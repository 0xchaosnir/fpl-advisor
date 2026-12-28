# FPL Advisor — Decisions Log

## 2026-12-22 — Multi-season backtest (2019-20 to 2025-26)

### Data
- 162,637 player-gameweek rows across 7 seasons (vaastav merged_gw + real fixtures.csv)
- Evaluated per-GW points (0 for non-appearances), not per-appearance
- Gameweek-block bootstrap CIs; c fitted OOS on TRAIN (2019-20..2023-24), tested on 2024-25..2025-26

### Results — Player MAE
| Method | MAE | CI vs A | Season wins | Verdict |
|---|---|---|---|---|
| A: season PPG (baseline) | 1.1345 | — | 7/7 | baseline |
| B: last-5 avg | 1.1131 | [-0.025,-0.016] | 7/7 | adopted (weak) |
| C: home/away | 1.1608 | [+0.023,+0.031] | 0/7 | rejected |
| D: A x opponent factor | 1.1443 | [+0.007,+0.015] | 0/7 | REJECTED (all 7 seasons worse than A) |
| E: A x p_start | 1.0088 | [-0.130,-0.117] | 7/7 | ADOPTED |
| F: D x E | 1.0149 | [-0.125,-0.108] | 7/7 | adopted (D part is dead weight) |
| G: A x c=0.54 | 1.0055 | [-0.134,-0.126] | 7/7 | adopted (best MAE, no re-rank) |
| H: A x p_play | 1.0565 | [-0.082,-0.072] | 7/7 | adopted |

### Results — Captaincy (244 GWs, top-10 ownership pool)
| Method | Mean pts/GW | CI vs A | Same pick as A |
|---|---|---|---|
| A | 5.8443 | — | 100% |
| E | 6.2254 | [+0.008,+0.807] | 83.2% |
| F | 6.2254 | [+0.008,+0.787] | 83.2% |
| G | 5.8443 | [0,0] | 100% |
| H | 5.8443 | [0,0] | 100% |

### Conclusions
1. Method E (A x p_start) is the validated winner: best captaincy, near-best MAE, re-ranks 16.8% of GWs vs A.
2. Fixture factor (D) is dead — worse than plain season PPG in every season (CI above zero, 0/7 wins).
3. Constant shrinkage (G) improves MAE but does NOT re-rank — captaincy unchanged from A. Not useful for decisions.
4. Player-specific appearance rate (H) is noisier than global shrinkage; not better than E for captaincy.

### Implications for the live engine
- XptsEngine (current live default) has: minutes model (E-like, useful) + fixture factor (D-like, drag) + odds.
- Multi-season evidence says the fixture component costs points, whatever minutes model gains.
- Not yet directly compared XptsEngine vs E on 2025-26 data. Do that before changing the default.
- The 1.902 "season_avg_naive winner" from earlier sessions was LEAKY (read points_per_game). Ignore.
- engine_decision table was NOT updated. The backtest is the evidence, not the table.

### What was fixed along the way
- NaiveBaseline season_avg now uses historical player_gw PPG (gameweek < gw, minutes > 0), not points_per_game.
- XptsEngine passes backtest_mode to minutes.predict in all 3 call sites.
- Status values in DB are full words: available, injured, suspended, unavailable, doubtful, not_in_squad. NOT_AVAILABLE_STATUSES constant in domain/constants.py.
- 93 unit tests pass. data/fpl.db is untracked (git-ignored) and must never be committed.

## 2026-12-26 — XptsEngine vs Method E on 2026-27

GW5-16, n=4522 predictions, >=3 prior appearances.

| Metric | XptsEngine | Method E |
|---|---|---|
| MAE | 1.8930 | 2.0098 |
| RMSE | 2.8152 | 2.9245 |
| Spearman | 0.4534 | 0.3734 |
| Captaincy (12 GWs, top-10 pool) | 6.25 | 5.25 |

MAE diff (E - Xpts): 0.1193, GW-block bootstrap CI [0.0918, 0.1489] — significant
Captaincy diff: -1.00, CI [-4.67, +2.00] — not significant (12 GWs)

Backtest mode verified: XptsEngine(backtest_mode=True) -> minutes.predict
receives flag -> ignores current status/chance/news. Fixtures model uses only
range(1, current_gw) finished fixtures.

Verdict: keep XptsEngine as default. Beats the validated simple method on
MAE (significant) and Spearman (large gap).

Caveat: does NOT reinstate the fixture factor. Vaastav backtest said D
(fixture factor alone) is a drag. XptsEngine wins as a combined model —
the minutes component is probably doing the work. Follow-up: isolate the
fixture component by testing XptsEngine with _opponent_factor forced to 1.0.

## 2026-12-28 — Element-summary fetch failure fixed

Since 2026-12-23 every `fpl fetch` ended with `element-summary: 0/44 succeeded`
and exit code 1. Root cause: the `ElementSummary` Pydantic model required 15
player metadata fields (id, first_name, web_name, team, status, now_cost,
...) that the FPL `/api/element-summary/{player_id}/` endpoint does not return.
The API returns only `{fixtures, history, history_past}`. So every
fetch_element_summary call failed validation, and after 5 failures the
circuit breaker opened — all 44 failed.

Fix (commit 71f585e):
- Make all 15 metadata fields Optional in `ElementSummary`; add `fixtures`
- Remove `upsert_player(...)` call from `normalize_element_summary` — the
  metadata is not in this API response, and upserting it would overwrite
  good bootstrap-static data with Nones. Same fix applied to
  `normalize_element_summary_from_file`
- Add `player_id: Optional[int] = None` param to `normalize_element_summary`
  (caller already has it in scope); `summary.id` replaced by `pid`
- Update both call sites in `cli/app.py` (refresh + fetch commands)

Verified: fetch now prints `element-summary: 44/44 succeeded` and
`Fetch complete!`, exit code 0.

## 2026-12-28 — CLI plan captain UnboundLocalError fixed

`fpl plan captain` (default `--format rich`) crashed with `UnboundLocalError:
output`. Root cause: `plan()`'s `if subcommand == "captain"` branch called
`_display_captain_plan()` (which handles all output formats internally) but
did not `return`. Code fell through to the format-handling block at the
bottom, where `output` is undefined for the captain path. Fix (commit
3de916c): added `return` after the call.
