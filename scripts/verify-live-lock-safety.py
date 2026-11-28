#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def require_text(source: str, needle: str, label: str) -> None:
    require(needle in source, f"{label} missing required marker: {needle}")


def forbid_text(source: str, needle: str, label: str) -> None:
    require(needle not in source, f"{label} contains forbidden marker: {needle}")


def config(path: str) -> dict:
    return json.loads(read(path))


def main() -> None:
    public_cfg = config("wrangler.jsonc")
    primary_cfg = config("wrangler.live-deadline.jsonc")
    backup_cfg = config("wrangler.live-deadline-backup.jsonc")

    public_main = str(public_cfg.get("main") or "")
    primary_main = str(primary_cfg.get("main") or "")
    backup_main = str(backup_cfg.get("main") or "")

    allowed_public_entries = {
        "src/public-site-entry-recovery-20260906.ts",
        "src/public-site-entry-quota-recovery-20260912.ts",
        "src/public-site-entry-performance-history-fix-20260915.ts",
    }
    require(public_main in allowed_public_entries, f"unexpected public entry: {public_main}")
    require(primary_main == backup_main, "primary/backup must use the exact same live entry")
    require(primary_main == "src/live-deadline-entry-v3.ts", f"unexpected live entry: {primary_main}")
    require(primary_cfg.get("triggers", {}).get("crons", []) == ["* * * * *"], "primary cron must remain every minute")
    require(backup_cfg.get("triggers", {}).get("crons", []) == ["1-59/2 * * * *"], "backup cron must run every two minutes")
    require(primary_cfg.get("vars", {}).get("LIVE_DEADLINE_ROLE") == "primary", "primary role mismatch")
    require(backup_cfg.get("vars", {}).get("LIVE_DEADLINE_ROLE") == "backup", "backup role mismatch")

    public = read(public_main)
    public_sources = {public_main: public}

    if public_main == "src/public-site-entry-performance-history-fix-20260915.ts":
        require_text(
            public,
            'import base from "./public-site-entry-quota-recovery-20260912.js";',
            "public performance-history wrapper",
        )
        require_text(
            public,
            "if (base.scheduled) await base.scheduled(controller, env, ctx);",
            "public performance-history wrapper",
        )
        public_sources["src/public-site-entry-quota-recovery-20260912.ts"] = read(
            "src/public-site-entry-quota-recovery-20260912.ts"
        )

    quota_path = "src/public-site-entry-quota-recovery-20260912.ts"
    if quota_path in public_sources:
        quota_source = public_sources[quota_path]
        for needle in (
            'import recovery from "./public-site-entry-recovery-20260906.js";',
            "RECENT_PUBLIC_DAY_SNAPSHOT",
            'date === "2026-09-12"',
            "PUBLIC_D1_READ_LOCKOUT_SKIP",
            'fallbackSource: "recent-public-day-snapshot-v1-quota-lockout"',
            "if (recovery.scheduled) await recovery.scheduled(controller, env, ctx);",
        ):
            require_text(quota_source, needle, "public quota recovery")
        lockout = quota_source.index('if (date === "2026-09-12")')
        lockout_return = quota_source.index("return;", lockout)
        delegated_schedule = quota_source.index("recovery.scheduled", lockout_return)
        require(lockout < lockout_return < delegated_schedule, "public quota lockout must return before delegated D1 maintenance")
        public_sources["src/public-site-entry-recovery-20260906.ts"] = read(
            "src/public-site-entry-recovery-20260906.ts"
        )
    elif public_main == "src/public-site-entry-recovery-20260906.ts":
        public_sources["src/public-site-entry-recovery-20260906.ts"] = public

    for path, source in public_sources.items():
        for forbidden in (
            "runCompletedWorkerLiveLock",
            "runCompletedWorkerDeadlineGuard",
            "runDirectLiveTick",
            "publicSite.scheduled",
            "CREATE TABLE",
            "CREATE INDEX",
            "CREATE TRIGGER",
        ):
            forbid_text(source, forbidden, f"public Worker live isolation: {path}")

    live_entry = read(primary_main)
    for needle in (
        "await shouldRunOnJraRaceDay",
        "if (!raceDay.shouldRun)",
        'PRIMARY_HEARTBEAT_KEY = "live_deadline_primary_heartbeat:v2"',
        "PRIMARY_STALE_SECONDS = 150",
        'CRITICAL_GUARD_LEASE_KEY = "live_deadline_critical_guard:v1"',
        "runCriticalDeadlineProtection",
        "runCompletedWorkerDeadlineGuard",
        "acquireNamedLiveDeadlineLease",
        "releaseNamedLiveDeadlineLease",
        "restoreNewestOfficialPreviewArchives",
        'if (role === "backup" && await primaryIsAlive(env.DB)) return;',
        '"lease_busy"',
        "LIVE_DEADLINE_BACKUP_TAKEOVER",
        "function safeEnv",
        "const liveEnv = safeEnv(env);",
        "await runIsolatedLiveDeadlineTick",
    ):
        require_text(live_entry, needle, "live entry")
    forbid_text(live_entry, "await liveDeadlineV2.scheduled(controller, env);", "live entry raw DB path")
    require(live_entry.index("runCriticalDeadlineProtection") < live_entry.index("runIsolatedLiveDeadlineTick(liveEnv"), "critical guard must execute before heavy live work")

    runtime_schema_sensitive = {
        primary_main: live_entry,
        "src/live-deadline-entry-v2.ts": read("src/live-deadline-entry-v2.ts"),
        "src/v1/live-preview-safety.ts": read("src/v1/live-preview-safety.ts"),
        "src/v1/completed-final-invariants.ts": read("src/v1/completed-final-invariants.ts"),
        "src/v1/completed-worker-live-lock.ts": read("src/v1/completed-worker-live-lock.ts"),
        "src/v1/completed-worker-deadline-guard.ts": read("src/v1/completed-worker-deadline-guard.ts"),
    }
    for path, source in runtime_schema_sensitive.items():
        for forbidden in ("FROM sqlite_master", "PRAGMA table_info", "PRAGMA index_", "PRAGMA trigger_", "CREATE TABLE", "CREATE INDEX", "CREATE TRIGGER", "DROP TRIGGER"):
            forbid_text(source, forbidden, f"race-day runtime schema isolation: {path}")

    safety = runtime_schema_sensitive["src/v1/live-preview-safety.ts"]
    for needle in (
        "rt_live_deadline_lease",
        "acquireLiveDeadlineLease",
        "releaseLiveDeadlineLease",
        "restoreNewestOfficialPreviewArchives",
        "SLA_HEARTBEAT_INTERVAL_MS = 3 * 60_000",
        "persistSlaAuditIfNeeded",
        "previewMissingByT40RaceIds",
        "finalMissingByT30RaceIds",
        "finalMissingByT25RaceIds",
        "finalMissingByT16RaceIds",
        "deadlineMissedRaceIds",
    ):
        require_text(safety, needle, "live preview safety")
    require_text(safety, "export async function ensureLivePreviewSafetySchema(_db: D1Database)", "schema compatibility hook")

    invariants = runtime_schema_sensitive["src/v1/completed-final-invariants.ts"]
    require_text(invariants, "export async function ensureCompletedFinalImmutability(_db: D1Database)", "final invariant compatibility hook")

    driver = runtime_schema_sensitive["src/live-deadline-entry-v2.ts"]
    for needle in (
        "acquireLiveDeadlineLease",
        "runCompletedWorkerLiveLock",
        "selection_critical",
        "lease_busy",
        "Heavy work is intentionally isolated from critical finalization",
    ):
        require_text(driver, needle, "isolated live deadline driver")
    forbid_text(driver, "runCompletedWorkerDeadlineGuard", "heavy driver must not own critical guard")
    forbid_text(driver, "restoreNewestOfficialPreviewArchives", "heavy driver must not own archive rescue")
    forbid_text(driver, "auditLiveDeadlineSla", "heavy driver must avoid post-generation SLA overhead")
    forbid_text(driver, "/_ops/live-tick", "isolated live deadline driver")

    lock = runtime_schema_sensitive["src/v1/completed-worker-live-lock.ts"]
    for needle in (
        'const PREVIEW_PREFIX = "worker_live_preview:";',
        'const FINAL_PREFIX = "worker_live_final:";',
        "FINAL_LOCK_ARM_MS = 30 * 60 * 1000",
        "DEADLINE_MS = 15 * 60 * 1000",
        "FINAL_REFLECTION_DEADLINE_MS = 15 * 60 * 1000",
        "MAX_PREVIEW_GENERATIONS_PER_TICK = 1",
        "MAX_PREVIEW_ATTEMPTS_PER_TICK = 1",
        "WHERE race_date=? AND start_time_utc>?",
        "INSERT INTO rt_live_preview_archive",
        "WORKER_HARD_T15_START_MISSED",
        "WORKER_FRESH_GENERATION_STARTED_AFTER_T15",
        "WORKER_GENERATION_CROSSED_T15",
        "JRA_OFFICIAL_ODDS_PARSER_VERSION",
        'new Set(["jra-fast-official", "jra-crawl-official"])',
        "{ includeHistoricalDelta: true, includeSameDayDelta: false }",
        "const weights = normalizeCompletedWeights(raw);",
        "predictionPolicy: COMPLETED_PREDICTION_POLICY",
    ):
        require_text(lock, needle, "isolated live lock")
    # Optional two shadow model policies can enumerate many JRA outcomes; they
    # must never delay the real two-ticket lock during the final 30 minutes.
    require_text(lock,
                 "if (startMs - Date.now() > FINAL_LOCK_ARM_MS) {",
                 "optional research deferred during critical T30")
    require_text(lock,
                 'shadowResearchError = "SKIPPED_OPTIONAL_RESEARCH_TO_PROTECT_LIVE_T30";',
                 "shadow research has explicit T30 skip marker")
    require_text(lock,
                 'roiFirstResearchError = "SKIPPED_OPTIONAL_RESEARCH_TO_PROTECT_LIVE_T30";',
                 "ROI research has explicit T30 skip marker")
    require(
        lock.index("const courseBets = completedCourseBets(tickets);")
        < lock.index("if (startMs - Date.now() > FINAL_LOCK_ARM_MS) {")
        < lock.index("const snapshot: PreviewSnapshot = {"),
        "canonical ticket computation must precede optional T30 research"
    )
    # Prevent a Free-plan CPU spike whenever three venues overlap in T-30.
    # Existing primary/backup T-25 rescue remains guard-first and uses only
    # verified pre-T15 official previews; no betting result or dummy odds.
    require_text(lock,
                 "if (generatedThisTick >= MAX_PREVIEW_GENERATIONS_PER_TICK ||",
                 "T30 bounded generation")
    require_text(lock,
                 "attemptedThisTick >= MAX_PREVIEW_ATTEMPTS_PER_TICK)",
                 "T30 bounded attempts")
    require_text(lock,
                 "await commitSnapshot(env.DB, raceId, existingPreview, new Date(), \"last_good\");",
                 "T25 official last-good fallback")
    forbid_text(lock,
                "MAX_PREVIEW_ATTEMPTS_PER_TICK && remaining > FINAL_LOCK_ARM_MS",
                "T30 CPU cap bypass")
    forbid_text(lock,
                "MAX_PREVIEW_GENERATIONS_PER_TICK && remaining > FINAL_LOCK_ARM_MS",
                "T30 CPU cap bypass")
    forbid_text(lock, "PREVIEW_OPEN_MS", "selection-driven preview protection")
    forbid_text(lock, "start_time_utc<=?", "selection-driven preview protection")

    guard = runtime_schema_sensitive["src/v1/completed-worker-deadline-guard.ts"]
    for needle in (
        "DEADLINE_GUARD_MS = 15 * 60 * 1000",
        "DEADLINE_GUARD_ARM_MS = 25 * 60 * 1000",
        "FINAL_REFLECTION_DEADLINE_MS = 15 * 60 * 1000",
        "MAX_OFFICIAL_PREVIEW_AGE_MS = 12 * 60 * 60 * 1000",
        "isDeadlineGuardMissed",
        "&& remainingMs < DEADLINE_GUARD_MS;",
        "JRA_OFFICIAL_ODDS_PARSER_VERSION",
        'snapshot.oddsSource !== "jra-fast-official" && snapshot.oddsSource !== "jra-crawl-official"',
        "snapshot.predictionPolicy !== COMPLETED_PREDICTION_POLICY",
    ):
        require_text(guard, needle, "persistent deadline guard")
    forbid_text(guard, "chooseCompletedProbabilityFallbackTickets", "deadline guard fake odds fallback")
    forbid_text(guard, 'oddsMode: "probability_fallback"', "deadline guard fake odds fallback")
    require_text(guard, 'if (!official) return { status: "preview_missing"', "official last-good only")
    live_entry = read("src/live-deadline-entry-v2.ts")
    for needle in (
        'import { acquireEntryRepairLease, releaseEntryRepairLease } from "./v1/entry-repair-lease.js";',
        'import { runUpcomingEntryDerivedRepair } from "./v1/upcoming-entry-derived-repair.js";',
        "LIVE_SELECTION_REPAIR_THRESHOLD_MS = 30 * 60 * 1000",
        "LIVE_SELECTION_REPAIR_MIN_INTERVAL_MS = 5 * 60 * 1000",
        "runLiveSelectionEntryRepairIfDue(",
        "LIVE_SELECTION_T30_ENTRY_REPAIR",
    ):
        require_text(live_entry, needle, "bounded live T-30 selection self-heal")
    forbid_text(live_entry, "runPublishedEntryMaintenance", "live broad entry discovery fallback")
    forbid_text(live_entry, "runUpcomingEntryWorkerRepair", "live probe fallback ownership")

    recovery = read("src/public-site-entry-recovery-20260906.ts")
    quota_recovery = read("src/public-site-entry-quota-recovery-20260912.ts")
    settlement = read("src/v1/bounded-result-settlement.ts")
    for needle in (
        'import { runBoundedResultSettlement } from "./v1/bounded-result-settlement.js";',
        'await runBoundedResultSettlement(env, now, "public-bets-only")',
        'await runBoundedResultSettlement(env, now, "all")',
        "PUBLIC_URGENT_RESULT_SETTLEMENT",
        "PUBLIC_BOUNDED_RESULT_SETTLEMENT",
        "if (!quarterHourTick)",
        "runUrgentEntryRepairIfNeeded(env, now)",
        "PUBLIC_URGENT_ENTRY_REPAIR",
        "currentDayEntryReadiness(env.DB, date)",
        "acquireEntryRepairLease(env.DB, owner)",
        "releaseEntryRepairLease(env.DB, owner)",
    ):
        require_text(recovery, needle, "bounded automatic result settlement")
    entry_lease = read("src/v1/entry-repair-lease.ts")
    require_text(entry_lease, 'ENTRY_REPAIR_LEASE_KEY = "entry-readiness-repair:v1"', "shared entry repair lease")
    require_text(entry_lease, "ENTRY_REPAIR_LEASE_SECONDS = 360", "shared entry repair lease ttl")

    require_text(
        quota_recovery,
        'live.headers.get("x-race-current-day-bet-state") === "degraded"',
        "quota-degraded public-day snapshot fallback",
    )
    for needle in (
        "b.source_prediction_id=-2",
        "b.settlement_status='pending'",
        "MAX_CANDIDATES_PER_TICK = 15",
        "URGENT_RESULT_GRACE_MS = 2 * 60 * 1000",
        'SETTLEMENT_LEASE_KEY = "result-settlement:v1"',
        "hasPendingPublicBet DESC",
        "saveResultBundle(env.DB, bundle)",
        "settlement_status='settled'",
    ):
        require_text(settlement, needle, "bounded settlement implementation")
    for forbidden in ("date('now','-14 days')", "rt_prediction_runners", "rt_predictions"):
        forbid_text(settlement, forbidden, "bounded settlement broad/legacy scan")
    require_text(guard, "if (remaining <= 0)", "deadline guard ignores already-started races")
    require_text(guard, "if (remaining < DEADLINE_GUARD_MS)", "deadline guard audits sub-T15 races without retrying")

    migration_sql = read("scripts/install-race-day-runtime-guards.sql")
    for needle in (
        "rt_live_preview_archive",
        "idx_live_preview_archive_race_id",
        "rt_live_deadline_lease",
        "rt_guard_final_bet_insert_deadline",
        "rt_guard_final_state_insert_deadline",
        "rt_guard_official_odds_final_insert",
        "rt_guard_probability_fallback_final_insert",
        "rt_ignore_unchanged_system_state",
        "rt_ignore_unchanged_runner",
        "rt_ignore_unchanged_race",
    ):
        require_text(migration_sql, needle, "deploy-time D1 guards")

    migration = read(".github/workflows/migrate-live-runtime-guards.yml")
    require_text(migration, "wrangler d1 execute race-tantei-phase0 --remote", "D1 migration workflow")
    require_text(migration, "Verify required guards", "D1 migration workflow")

    deploy = read(".github/workflows/deploy-live-deadline.yml")
    require_text(deploy, "Deploy primary live deadline Worker", "live deploy")
    require_text(deploy, "Deploy backup live deadline Worker", "live deploy")
    for forbidden in ("wrangler d1 execute", "scripts/install-race-day-runtime-guards.sql"):
        forbid_text(deploy, forbidden, "normal live deploy must not touch D1 schema")

    readiness = read(".github/workflows/verify-live-deadline-production.yml")
    for needle in (
        "race-tantei-live-deadline.race-tantei.workers.dev/health",
        "race-tantei-live-deadline-backup.race-tantei.workers.dev/health",
        "race-tantei-phase0.race-tantei.workers.dev/_ops/live-tick",
        "rt_live_preview_archive",
        "rt_live_deadline_lease",
        "production/live-deadline-readiness",
    ):
        require_text(readiness, needle, "production readiness")

    for obsolete in (".github/workflows/drive-live-tick.yml", ".github/workflows/auto-final-live-bets.yml"):
        require(not (ROOT / obsolete).exists(), f"obsolete workflow must remain removed: {obsolete}")

    canonical_backup = read("scripts/run-ten-year-auto-final-live.py")
    require_text(canonical_backup, "base.MIN_LOCK_SECONDS=15*60", "canonical backup T15 lower bound")
    require_text(canonical_backup, "base.MAX_LOCK_SECONDS=45*60", "canonical backup T45 upper bound")
    forbid_text(canonical_backup, "base.MIN_LOCK_SECONDS=0", "canonical backup post-T15 generation")

    critical = read("scripts/run-critical-auto-bet-generation.py")
    require_text(critical, "RECOVERY_OPEN_SECONDS = 45 * 60", "critical recovery T45 open")
    require_text(critical, "HARD_DEADLINE_SECONDS < (starts[rid] - now).total_seconds() <= base.MAX_LOCK_SECONDS", "critical recovery pre-T15 only")

    critical_workflow = read(".github/workflows/critical-auto-bet-generation.yml")
    forbid_text(critical_workflow, "schedule:", "critical recovery must stay manual-only")
    require_text(critical_workflow, "python scripts/run-critical-auto-bet-generation.py", "critical per-race generator")

    policy = read("src/v1/completed-prediction-policy.ts")
    tickets = read("src/v1/completed-ticket-runtime.ts")
    python_tickets = read("scripts/generate-ten-year-live-bets.py")
    require_text(policy, "completed-4317-restored-v2", "production policy identity")
    require_text(tickets, "COMPLETED_ODDS_SCORE_POWER = 0.4", "ticket scoring")
    require_text(python_tickets, "ODDS_SCORE_POWER=0.4", "Python ticket parity")
    require_text(tickets, "candidates.slice(0, 5)", "frozen five-candidate shortlist")
    require_text(tickets, "candidates.sort((a, b) => (b.valueProduct", "frozen EV ranking")
    forbid_text(lock, "loadCompletedRecencyLearning(", "no online runner overlay")
    forbid_text(lock, "completedRecencyBetFactor(", "no online ticket overlay")

    print("LIVE_LOCK_SAFETY_OK runtime_schema_probe=false runtime_ddl=false primary=1m backup=2m guard_before_heavy=true public_live_mutation=false canonical_learning=false prediction_policy=completed-4317-restored-v2 quota_budgeted=true")


if __name__ == "__main__":
    main()
