# Hard rules for any FPL Advisor session

1. Ground every number — from DB, code, or tool output. If unverified, say so.
2. No invented stats. This has been violated 3x: "4 goals", "0.882 P(CS)",
   "fabricated β table". Any calibration that fails must say FAILED, not estimate.
3. ONE STEP PER TURN — raw output, STOP and wait.
4. DO NOT COMMIT without explicit approval.
5. If a number contradicts football reality or basic arithmetic, that's the bug.
6. When two computations disagree, resolve the disagreement — don't wave it away.

# Do not re-litigate (already tested and rejected)
- Phase D: odds adjustment (β) does NOT beat raw PPG at n=14. Commit 55d9f56.
- Minutes scaling hurts (1.984 vs 1.903). No minutes/p_start in engines.
- Fixture factor (both SeasonAvgXpts and odds-based) loses to raw PPG.
- Default engine = season_avg_naive (raw PPG). Do not change without a
  backtest showing out-of-sample improvement.