#!/usr/bin/env python3
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
cfg=json.loads((ROOT/"config/ten-year-completed-model.json").read_text(encoding="utf-8"))
audit=json.loads((ROOT/"analysis-results/ten-year-model-completion-20260812.json").read_text(encoding="utf-8"))
live=(ROOT/"src/v1/completed-worker-live-lock.ts").read_text(encoding="utf-8")
guard=(ROOT/"src/v1/completed-worker-deadline-guard.ts").read_text(encoding="utf-8")
policy=(ROOT/"src/v1/completed-prediction-policy.ts").read_text(encoding="utf-8")
hist=(ROOT/"scripts/build-ten-year-public-history-assets.py").read_text(encoding="utf-8")
py=(ROOT/"scripts/generate-ten-year-live-bets.py").read_text(encoding="utf-8")
expected="63e35910123b6b187b6f29a6036e2362a6a6f1fd15e331525dd5e323ada453a5"
assert cfg["runnerProbabilityModel"]["modelWeightsSha256"]==expected
assert abs(float(audit["full"]["roiPct"])-431.6505899903346)<1e-9
# The 431.65% figure is an immutable historical backtest, not the active policy.
# Verify the explicitly restored 2026-11-27 canonical recency method separately.
for needle in (
    "loadCompletedRecencyLearning(",
    "completedRecencyBetFactor(learning, betType, refreshed.race.venue, odds)",
    "const baseWeights = normalizeCompletedWeights(raw);",
    "baseWeights.map((value, index) => value * learning.runnerFactors[index])",
    "onlineLearning: learning.audit",
    "runnerRecencyFactors: learning.runnerDetails",
    "predictionPolicy: COMPLETED_PREDICTION_POLICY",
):
    assert needle in live, needle
assert "includeSameDayDelta: false" not in live
assert 'COMPLETED_PREDICTION_POLICY = "completed-recency-v3-consistent-p02"' in policy
assert "snapshot.predictionPolicy !== COMPLETED_PREDICTION_POLICY" in guard
for needle in (
    "candidates.append((pr*ov,c,ov,pr))",
    "math.log(pr)+0.4*math.log(ov)",
):
    assert needle in hist, needle
for needle in ("live-recency-learning", "learning.bet_factor(", "same_day", "learning.load_recent_learning_rows"):
    assert needle in py, needle
assert "neutral_fallback" not in py
tickets=(ROOT/"src/v1/completed-ticket-runtime.ts").read_text(encoding="utf-8")
assert "COMPLETED_ODDS_SCORE_POWER = 0.2" in tickets
assert "candidates.slice(0, 5)" not in tickets
assert "ODDS_SCORE_POWER=0.2" in py
assert "retained=candidates[:5]" not in py
print("COMPLETED_RECENCY_POLICY_PARITY_OK modelSha="+expected+" recency=true sameDay=true policy=completed-recency-v3-consistent-p02 historical_backtest_preserved=true")
