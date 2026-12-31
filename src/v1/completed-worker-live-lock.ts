import type { TicketReasonFacts } from "./plain-ticket-reasons.js";
import {
  bodyWeightSnapshotMatchesRunners,
  resolveOfficialBodyWeights,
  type OfficialBodyWeightSnapshot,
} from "./bodyweight-refresh";
import { COMPLETED_MODEL_SHA256, COMPLETED_MODEL_VERSION, COMPLETED_FEATURE_NAMES, completedFeatureVector, buildTicketReasonFacts, loadCompletedFeatureStateForRace } from "./completed-feature-runtime";
import { loadCompletedModelRuntime, type CompletedModelRuntime } from "./completed-model-runtime";
import { completedRecencyBetFactor, loadCompletedRecencyLearning, type CompletedRecencyAudit, type CompletedRunnerRecencyDetail } from "./completed-recency-learning";
import {
  COMPLETED_COURSE_STAKES,
  chooseCompletedTwoTickets,
  completedCourseBets,
  normalizeCompletedWeights,
  type CompletedCourseBet,
  type CompletedTicket,
  type TicketSelectionComparison,
} from "./completed-ticket-runtime";
import { JRA_OFFICIAL_ODDS_PARSER_VERSION, fetchFastJraOfficialOddsForRace, type OfficialOddsRow } from "./jra-official-odds-fetch";
import { ensureCompletedFinalImmutability } from "./completed-final-invariants";
import { shadowCompletedPortfolioResearch, type CompletedShadowPortfolio } from "./completed-ticket-shadow-research";
import { roiFirstOfficialShadow, type RoiFirstPreT15Shadow } from "./roi-first-shadow-research";
import { COMPLETED_PREDICTION_POLICY } from "./completed-prediction-policy";
import type { Env, RaceRecord, RunnerRecord } from "./types";

const SELECTION_PREFIX = "final_daily_selection:";
const AUDIT_PREFIX = "worker_live_lock:";
const PREVIEW_PREFIX = "worker_live_preview:";
const FINAL_PREFIX = "worker_live_final:";
const PREVIEW_REQUIRED_MS = 30 * 60 * 1000;
const BODY_WEIGHT_ATTEMPT_OPEN_MS = 45 * 60 * 1000;
const FINAL_LOCK_ARM_MS = 30 * 60 * 1000;
const DEADLINE_MS = 15 * 60 * 1000;
const FINAL_REFLECTION_DEADLINE_MS = 15 * 60 * 1000;
const VERY_EARLY_PREVIEW_REFRESH_MS = 6 * 60 * 60 * 1000;
const EARLY_PREVIEW_REFRESH_MS = 60 * 60 * 1000;
const MID_PREVIEW_REFRESH_MS = 15 * 60 * 1000;
const NEAR_PREVIEW_REFRESH_MS = 3 * 60 * 1000;
const PREVIEW_HISTORY = 3;
const PREVIEW_VERSION = 1;
export const MAX_PREVIEW_GENERATIONS_PER_TICK = 1;
export const MAX_PREVIEW_ATTEMPTS_PER_TICK = 1;
const OFFICIAL_ODDS_SOURCES = new Set(["jra-fast-official", "jra-crawl-official"]);
const COURSES = Object.keys(COMPLETED_COURSE_STAKES) as Array<keyof typeof COMPLETED_COURSE_STAKES>;

type SelectionRow = { raceId?: string; venue?: string; raceNo?: number };
type SelectionPayload = {
  sourceModel?: string;
  resultDataUsedForTargetDay?: boolean;
  selected?: SelectionRow[];
  venueCounts?: Record<string, number>;
};

type PublicBetRow = {
  course: string;
  betType: string;
  combination: string;
  stakeYen: number;
  settlementStatus: string;
  sourcePredictionId: number | null;
};

type ModelMetaRow = { key: string; value: string };
type ModelChunkRow = { seq: number; dataB64: string };

type PreviewSnapshot = {
  version: 1;
  raceId: string;
  sourceModel: string;
  modelSha256: string;
  predictionPolicy: typeof COMPLETED_PREDICTION_POLICY;
  generatedAt: string;
  generationStartedAt?: string;
  bodyWeightApplied?: boolean;
  bodyWeightSnapshot?: OfficialBodyWeightSnapshot | null;
  bodyWeightError?: string | null;
  oddsFetchedAt: string;
  oddsSource: string;
  oddsParserVersion: string;
  oddsSnapshotSha256: string;
  onlineLearning?: CompletedRecencyAudit;
  runnerRecencyFactors?: CompletedRunnerRecencyDetail[];
  ticketReasonFacts?: TicketReasonFacts;
  tickets: CompletedTicket[];
  courseBets: CompletedCourseBet[];
  shadowResearch?: CompletedShadowPortfolio[];
  shadowResearchError?: string | null;
  roiFirstResearch?: RoiFirstPreT15Shadow | null;
  roiFirstResearchError?: string | null;
};

type PreviewEnvelope = {
  version: 1;
  raceId: string;
  snapshots: PreviewSnapshot[];
};

type Audit = {
  status: string;
  checkedAt: string;
  date: string;
  sourceModel: string;
  selectedRaceCount: number;
  completeBefore: number;
  completeAfter: number;
  lockedByWorker: string[];
  refreshedBodyWeightRaceIds: string[];
  bodyWeightPendingRaceIds: string[];
  bodyWeightBreachRaceIds: string[];
  refreshedPreviewRaceIds: string[];
  previewAvailableRaceIds: string[];
  previewMissingUrgentRaceIds: string[];
  finalizedFromFreshRaceIds: string[];
  finalizedFromFallbackRaceIds: string[];
  latePromotedRaceIds: string[];
  protectedRaceIds: string[];
  incompleteRaceIds: string[];
  deadlineBreachRaceIds: string[];
  notYetInWindowRaceIds: string[];
  alreadyStartedIncompleteRaceIds: string[];
  errors: Array<{ raceId: string; error: string }>;
};

function iso(now = new Date()): string {
  return now.toISOString();
}

function jstDate(now = new Date()): string {
  return new Date(now.getTime() + 9 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function errorText(error: unknown): string {
  return error instanceof Error ? `${error.name}:${error.message}` : String(error);
}

function decodeBase64(value: string): Uint8Array {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

async function sha256Hex(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function canonicalOddsRows(rows: OfficialOddsRow[]): string {
  return JSON.stringify(
    rows
      .map((row) => [row.betType, row.combination, Number(row.oddsMin), Number(row.oddsMax)] as const)
      .sort((a, b) => `${a[0]}\u0001${a[1]}`.localeCompare(`${b[0]}\u0001${b[1]}`)),
  );
}

let cachedWorkerModel: { identity: string; runtime: CompletedModelRuntime } | null = null;

export async function loadWorkerModel(db: D1Database): Promise<CompletedModelRuntime> {
  const metaResult = await db.prepare("SELECT key,value FROM rt_ml_model_meta").all<ModelMetaRow>();
  const meta = new Map((metaResult.results ?? []).map((row) => [row.key, row.value]));
  if (meta.get("ready") !== "1") throw new Error("WORKER_MODEL_NOT_READY");
  if (meta.get("modelVersion") !== COMPLETED_MODEL_VERSION || meta.get("sourceSha256") !== COMPLETED_MODEL_SHA256) {
    throw new Error("WORKER_MODEL_IDENTITY_MISMATCH");
  }
  const generation = meta.get("generation") || "";
  const chunkCount = Number(meta.get("chunkCount") || 0);
  const byteLength = Number(meta.get("byteLength") || 0);
  if (!generation || !Number.isInteger(chunkCount) || chunkCount <= 0 || !Number.isInteger(byteLength) || byteLength <= 0) {
    throw new Error("WORKER_MODEL_META_INVALID");
  }
  const identity = `${generation}:${COMPLETED_MODEL_SHA256}:${byteLength}:${chunkCount}`;
  if (cachedWorkerModel?.identity === identity) return cachedWorkerModel.runtime;
  const chunkResult = await db.prepare("SELECT seq,data_b64 AS dataB64 FROM rt_ml_model_chunk WHERE generation=? ORDER BY seq").bind(generation).all<ModelChunkRow>();
  const rows = chunkResult.results ?? [];
  if (rows.length !== chunkCount || rows.some((row, index) => Number(row.seq) !== index)) throw new Error("WORKER_MODEL_CHUNKS_INCOMPLETE");
  const decoded = rows.map((row) => decodeBase64(row.dataB64));
  const actualBytes = decoded.reduce((sum, row) => sum + row.byteLength, 0);
  if (actualBytes !== byteLength) throw new Error(`WORKER_MODEL_BYTE_LENGTH_MISMATCH:${actualBytes}:${byteLength}`);
  const merged = new Uint8Array(byteLength);
  let offset = 0;
  for (const row of decoded) { merged.set(row, offset); offset += row.byteLength; }
  const runtime = loadCompletedModelRuntime(merged.buffer);
  cachedWorkerModel = { identity, runtime };
  return runtime;
}

function validateSelection(payload: SelectionPayload): string[] {
  if (payload.sourceModel !== COMPLETED_MODEL_VERSION) throw new Error(`WORKER_SELECTION_MODEL_INVALID:${payload.sourceModel}`);
  if (payload.resultDataUsedForTargetDay !== false) throw new Error("WORKER_SELECTION_TARGET_RESULT_LEAK");
  if (!Array.isArray(payload.selected) || !payload.selected.length) throw new Error("WORKER_SELECTION_EMPTY");
  const venueCounts = payload.venueCounts && typeof payload.venueCounts === "object" ? Object.entries(payload.venueCounts) : [];
  if (venueCounts.length < 1 || venueCounts.some(([venue, count]) => !venue || Number(count) !== 12)) {
    throw new Error(`WORKER_SELECTION_PROGRAM_INVALID:${JSON.stringify(payload.venueCounts ?? null)}`);
  }
  const counts = new Map<string, number>();
  const ids: string[] = [];
  for (const row of payload.selected) {
    const raceId = String(row.raceId || "");
    const venue = String(row.venue || "");
    if (!raceId || !venue) throw new Error("WORKER_SELECTION_ROW_INVALID");
    ids.push(raceId);
    counts.set(venue, (counts.get(venue) ?? 0) + 1);
  }
  const expectedVenues = new Set(venueCounts.map(([venue]) => venue));
  if (
    ids.length !== expectedVenues.size * 5 ||
    new Set(ids).size !== ids.length ||
    counts.size !== expectedVenues.size ||
    [...counts.entries()].some(([venue, count]) => !expectedVenues.has(venue) || count !== 5) ||
    [...expectedVenues].some((venue) => counts.get(venue) !== 5)
  ) {
    throw new Error(`WORKER_SELECTION_NOT_FIVE_PER_ACTIVE_VENUE:${JSON.stringify(Object.fromEntries(counts))}`);
  }
  return ids;
}

async function loadSelection(db: D1Database, date: string): Promise<SelectionPayload | null> {
  const result = await db.prepare("SELECT state_value AS value FROM rt_system_state WHERE state_key=? LIMIT 1").bind(`${SELECTION_PREFIX}${date}`).first<{ value: string }>();
  if (!result?.value) return null;
  return JSON.parse(result.value) as SelectionPayload;
}

async function loadRace(db: D1Database, raceId: string): Promise<{ race: RaceRecord; runners: RunnerRecord[] }> {
  const race = await db.prepare(`
    SELECT race_id AS raceId,race_date AS raceDate,venue,meeting_no AS meetingNo,meeting_day AS meetingDay,race_no AS raceNo,
           race_name AS raceName,conditions,surface,distance_m AS distanceM,direction,start_time_jst AS startTimeJst,start_time_utc AS startTimeUtc,
           weather,track_condition AS trackCondition,entry_url AS entryUrl,result_url AS resultUrl,status
    FROM rt_races WHERE race_id=? LIMIT 1
  `).bind(raceId).first<RaceRecord>();
  if (!race) throw new Error(`WORKER_RACE_NOT_FOUND:${raceId}`);
  const runnerResult = await db.prepare(`
    SELECT horse_no AS horseNo,frame_no AS frameNo,horse_name AS horseName,sex_age AS sexAge,coat_color AS coatColor,
           horse_weight AS horseWeight,weight_change AS weightChange,jockey,assigned_weight AS assignedWeight,trainer,stable,
           win_odds AS winOdds,popularity,runner_status AS runnerStatus
    FROM rt_runners WHERE race_id=? ORDER BY horse_no
  `).bind(raceId).all<RunnerRecord>();
  const runners = (runnerResult.results ?? []).filter((runner) => (runner.runnerStatus || "active") === "active" && Number.isInteger(Number(runner.horseNo)));
  if (runners.length < 3) throw new Error(`WORKER_ACTIVE_RUNNERS_TOO_FEW:${raceId}:${runners.length}`);
  return { race, runners };
}

async function publicBetRows(db: D1Database, raceId: string): Promise<PublicBetRow[]> {
  const result = await db.prepare(`
    SELECT course,bet_type AS betType,combination,stake_yen AS stakeYen,settlement_status AS settlementStatus,source_prediction_id AS sourcePredictionId
    FROM rt_public_bets WHERE race_id=? ORDER BY course,bet_type,combination
  `).bind(raceId).all<PublicBetRow>();
  return result.results ?? [];
}

function isStrictComplete(rows: PublicBetRow[]): boolean {
  if (rows.length !== 6) return false;
  const signatures: string[] = [];
  for (const course of COURSES) {
    const current = rows.filter((row) => row.course === course);
    const stakes = COMPLETED_COURSE_STAKES[course];
    if (current.length !== 2 || new Set(current.map((row) => row.betType)).size !== 2) return false;
    if (current.some((row) => Number(row.sourcePredictionId) !== -2)) return false;
    if (current.reduce((sum, row) => sum + Number(row.stakeYen), 0) !== stakes[0] + stakes[1]) return false;
    signatures.push(current.map((row) => `${row.betType}\u0001${row.combination}`).sort().join("\u0002"));
  }
  return new Set(signatures).size === 1;
}

function validBodyWeightSnapshot(snapshot: OfficialBodyWeightSnapshot | null | undefined, raceId: string): boolean {
  if (!snapshot || snapshot.version !== 1 || snapshot.raceId !== raceId) return false;
  if (!Number.isFinite(Date.parse(snapshot.fetchedAt)) || !snapshot.sourceUrl || !/^[0-9a-f]{64}$/.test(snapshot.snapshotSha256)) return false;
  if (!Array.isArray(snapshot.activeRunners) || snapshot.activeRunners.length < 3) return false;
  const ids = new Set<number>();
  for (const row of snapshot.activeRunners) {
    const horseNo = Number(row.horseNo);
    const weight = Number(row.horseWeight);
    if (!Number.isInteger(horseNo) || horseNo <= 0 || ids.has(horseNo) || !Number.isInteger(weight) || weight < 250 || weight > 700) return false;
    if (row.weightChange != null && (!Number.isInteger(Number(row.weightChange)) || Math.abs(Number(row.weightChange)) > 100)) return false;
    ids.add(horseNo);
  }
  return true;
}

function snapshotHasOfficialBodyWeight(snapshot: PreviewSnapshot): boolean {
  return snapshot.bodyWeightApplied === true && validBodyWeightSnapshot(snapshot.bodyWeightSnapshot, snapshot.raceId);
}

function validSnapshot(snapshot: PreviewSnapshot, raceId: string): boolean {
  // Previous experimental payout model failed the requested trimmed-ROI >=200
  // production acceptance gate. Do not create *new* finalized tickets from its
  // earlier uncommitted previews after rollback; immutable finalized bets stay intact.
  if ((snapshot as PreviewSnapshot & { ticketSelectionModel?: string }).ticketSelectionModel ===
      "nov2026-payout-hurdle-experimental-live-v1") return false;
  if (snapshot.version !== PREVIEW_VERSION || snapshot.raceId !== raceId) return false;
  if (snapshot.sourceModel !== COMPLETED_MODEL_VERSION || snapshot.modelSha256 !== COMPLETED_MODEL_SHA256) return false;
  if (snapshot.predictionPolicy !== COMPLETED_PREDICTION_POLICY) return false;
  if (!Number.isFinite(Date.parse(snapshot.generatedAt)) || !Number.isFinite(Date.parse(snapshot.oddsFetchedAt))) return false;
  if (snapshot.generationStartedAt != null && !Number.isFinite(Date.parse(snapshot.generationStartedAt))) return false;
  if (snapshot.bodyWeightApplied === true && !validBodyWeightSnapshot(snapshot.bodyWeightSnapshot, raceId)) return false;
  if (snapshot.oddsParserVersion !== JRA_OFFICIAL_ODDS_PARSER_VERSION) return false;
  if (!OFFICIAL_ODDS_SOURCES.has(snapshot.oddsSource) || !/^[0-9a-f]{64}$/.test(snapshot.oddsSnapshotSha256)) return false;
  if (!Array.isArray(snapshot.tickets) || snapshot.tickets.length !== 2 || new Set(snapshot.tickets.map((ticket) => ticket.betType)).size !== 2) return false;
  if (snapshot.tickets.some((ticket) => !ticket.combination || !Number.isFinite(ticket.officialOdds) || ticket.officialOdds <= 0 || !Number.isFinite(ticket.predictedProbability) || ticket.predictedProbability <= 0)) return false;
  if (!Array.isArray(snapshot.courseBets) || snapshot.courseBets.length !== 6) return false;
  const ticketSignature = snapshot.tickets.map((ticket) => `${ticket.betType}\u0001${ticket.combination}`).sort().join("\u0002");
  const signatures: string[] = [];
  for (const course of COURSES) {
    const rows = snapshot.courseBets.filter((row) => row.course === course);
    const stakes = COMPLETED_COURSE_STAKES[course];
    if (rows.length !== 2 || new Set(rows.map((row) => row.betType)).size !== 2) return false;
    if (rows.reduce((sum, row) => sum + Number(row.stakeYen), 0) !== stakes[0] + stakes[1]) return false;
    if (rows.some((row) => !Number.isFinite(row.assumedOdds) || row.assumedOdds <= 0)) return false;
    signatures.push(rows.map((row) => `${row.betType}\u0001${row.combination}`).sort().join("\u0002"));
  }
  return signatures.every((signature) => signature === ticketSignature);
}

async function loadPreviewEnvelope(db: D1Database, raceId: string): Promise<PreviewEnvelope | null> {
  const row = await db.prepare("SELECT state_value AS value FROM rt_system_state WHERE state_key=? LIMIT 1").bind(`${PREVIEW_PREFIX}${raceId}`).first<{ value: string }>();
  if (!row?.value) return null;
  try {
    const parsed = JSON.parse(row.value) as PreviewEnvelope;
    if (parsed.version !== PREVIEW_VERSION || parsed.raceId !== raceId || !Array.isArray(parsed.snapshots)) return null;
    const snapshots = parsed.snapshots.filter((snapshot) => validSnapshot(snapshot, raceId)).slice(0, PREVIEW_HISTORY);
    return snapshots.length ? { version: PREVIEW_VERSION, raceId, snapshots } : null;
  } catch {
    return null;
  }
}

async function latestPreview(db: D1Database, raceId: string): Promise<PreviewSnapshot | null> {
  return (await loadPreviewEnvelope(db, raceId))?.snapshots[0] ?? null;
}

async function latestOfficialBodyWeightPreview(db: D1Database, raceId: string): Promise<PreviewSnapshot | null> {
  return (await loadPreviewEnvelope(db, raceId))?.snapshots.find(snapshotHasOfficialBodyWeight) ?? null;
}

function previewRefreshIntervalMs(remainingMs: number): number {
  if (remainingMs > 180 * 60_000) return VERY_EARLY_PREVIEW_REFRESH_MS;
  if (remainingMs > 45 * 60_000) return EARLY_PREVIEW_REFRESH_MS;
  if (remainingMs > 30 * 60_000) return MID_PREVIEW_REFRESH_MS;
  return NEAR_PREVIEW_REFRESH_MS;
}

function previewIsFreshEnough(snapshot: PreviewSnapshot, remainingMs: number, now: Date): boolean {
  const generatedMs = Date.parse(snapshot.generatedAt);
  if (!Number.isFinite(generatedMs)) return false;
  return now.getTime() - generatedMs < previewRefreshIntervalMs(remainingMs);
}

export type LivePreviewPriorityInput = {
  remainingMs: number;
  hasPreview: boolean;
  previewFresh: boolean;
};

export function livePreviewPriorityRank(row: LivePreviewPriorityInput): number {
  if (!Number.isFinite(row.remainingMs) || row.remainingMs <= 0) return 99;
  if (row.remainingMs <= FINAL_LOCK_ARM_MS) return 0;
  if (!row.hasPreview && row.remainingMs <= PREVIEW_REQUIRED_MS) return 1;
  if (!row.hasPreview) return 2;
  if (!row.previewFresh) return 3;
  return 4;
}

async function orderLiveRaceIdsByPreviewPriority(db: D1Database, date: string, ids: string[], now: Date): Promise<string[]> {
  const result = await db.prepare("SELECT race_id AS raceId,start_time_utc AS startTimeUtc FROM rt_races WHERE race_date=?").bind(date).all<{ raceId: string; startTimeUtc: string | null }>();
  const starts = new Map((result.results ?? []).map((row) => [String(row.raceId), Date.parse(String(row.startTimeUtc || ""))]));
  const rows = await Promise.all(ids.map(async (raceId) => {
    const startMs = starts.get(raceId);
    const remainingMs = Number.isFinite(startMs) ? Number(startMs) - now.getTime() : Number.POSITIVE_INFINITY;
    const preview = await latestPreview(db, raceId);
    return { raceId, remainingMs, hasPreview: Boolean(preview), previewFresh: Boolean(preview && previewIsFreshEnough(preview, remainingMs, now)) };
  }));
  return rows
    .sort((a, b) => livePreviewPriorityRank(a) - livePreviewPriorityRank(b) || a.remainingMs - b.remainingMs || a.raceId.localeCompare(b.raceId))
    .map((row) => row.raceId);
}

async function savePreview(db: D1Database, snapshot: PreviewSnapshot): Promise<void> {
  if (!validSnapshot(snapshot, snapshot.raceId)) throw new Error(`WORKER_PREVIEW_INVALID:${snapshot.raceId}`);
  const existing = await loadPreviewEnvelope(db, snapshot.raceId);
  const prior = existing?.snapshots.filter((row) => row.oddsSnapshotSha256 !== snapshot.oddsSnapshotSha256 || row.generatedAt !== snapshot.generatedAt) ?? [];
  const candidates = [snapshot, ...prior];
  let snapshots = candidates.slice(0, PREVIEW_HISTORY);
  const official = candidates.find(snapshotHasOfficialBodyWeight);
  if (official && !snapshots.includes(official)) snapshots = [...snapshots.slice(0, PREVIEW_HISTORY - 1), official];
  const envelope: PreviewEnvelope = { version: PREVIEW_VERSION, raceId: snapshot.raceId, snapshots };
  await db.prepare(`
    INSERT INTO rt_system_state(state_key,state_value,updated_at) VALUES(?,?,CURRENT_TIMESTAMP)
    ON CONFLICT(state_key) DO UPDATE SET state_value=excluded.state_value,updated_at=CURRENT_TIMESTAMP
  `).bind(`${PREVIEW_PREFIX}${snapshot.raceId}`, JSON.stringify(envelope)).run();
  const saved = await latestPreview(db, snapshot.raceId);
  if (!saved || saved.generatedAt !== snapshot.generatedAt || saved.oddsSnapshotSha256 !== snapshot.oddsSnapshotSha256) {
    throw new Error(`WORKER_PREVIEW_SAVE_VERIFY_FAILED:${snapshot.raceId}`);
  }

  // Keep one append-only JRA-official insurance copy per selected race. The old
  // database triggers archived every refresh and doubled race-day writes; archive
  // only the first valid preview, reusing the pre-save lookup above so later
  // refreshes add no archive read/write cost.
  if (!existing) {
    await db.prepare(`
      INSERT INTO rt_live_preview_archive(race_id,envelope_json,newest_generated_at,archived_at)
      VALUES(?,?,?,CURRENT_TIMESTAMP)
    `).bind(snapshot.raceId, JSON.stringify(envelope), snapshot.generatedAt).run();
  }
}


const EXPLANATION_LABELS:Record<string,string>={
 horseNoRaw:"馬番",horseNo:"馬番",frameNo:"枠番",drawPct:"馬番の内外",sex:"性別",age:"馬齢",horseWeight:"馬体重",weightChange:"馬体重増減",assignedWeight:"斤量",
 horseStarts:"通算出走数",horseWinRate:"通算勝率",horseTop3Rate:"通算3着内率",daysSinceLast:"前走からの日数",debutFlag:"初出走か",
 lastFinishPct:"前走の着順",avg3FinishPct:"直近3走の着順",avg5FinishPct:"直近5走の着順",lastTop3:"前走3着以内か",top3Last3:"直近3走の3着以内回数",
 lastFinal3fPct:"前走の上がり3ハロン",avg3Final3fPct:"直近3走の上がり3ハロン",avg5Final3fPct:"直近5走の上がり3ハロン",lastSpeedMps:"前走の平均速度",avg3SpeedMps:"直近3走の平均速度",avg5SpeedMps:"直近5走の平均速度",
 sameSurfaceStarts:"同じ走路の出走数",sameSurfaceWinRate:"同じ走路の勝率",sameSurfaceTop3Rate:"同じ走路の3着内率",sameDistStarts:"同距離帯の出走数",sameDistWinRate:"同距離帯の勝率",sameDistTop3Rate:"同距離帯の3着内率",sameVenueStarts:"同競馬場の出走数",sameVenueWinRate:"同競馬場の勝率",sameVenueTop3Rate:"同競馬場の3着内率",distanceChange:"前走からの距離差",surfaceSwitch:"走路変更の有無",
 jockeyStarts:"騎手の騎乗数",jockeyWinRate:"騎手の勝率",jockeyTop3Rate:"騎手の3着内率",trainerStarts:"調教師の出走数",trainerWinRate:"調教師の勝率",trainerTop3Rate:"調教師の3着内率",pairStarts:"馬と騎手のコンビ出走数",pairWinRate:"馬と騎手のコンビ勝率",pairTop3Rate:"馬と騎手のコンビ3着内率"
};
function explanationValue(name:string,v:number):string {
 if(/Rate$/.test(name))return (100*v).toFixed(1)+"%（モデルの少数実績補正込み）";
 if(/FinishPct$|Final3fPct$/.test(name))return (100*v).toFixed(1)+"%（相対順位、上位ほど100%に近い。欠測時の既定値を含む）";
 if(/SpeedMps$/.test(name))return (v*3.6).toFixed(1)+"km/h";
 if(name==="drawPct")return (100*v).toFixed(0)+"%（内側ほど小さい）";
 if(name==="sex")return ["牡","牝","せん"][v]??"不明";
 if(["debutFlag","lastTop3","surfaceSwitch"].includes(name))return v===1?"該当":"非該当";
 if(name==="daysSinceLast")return v===999?"記録なし・上限":" "+v+"日";
 if(name==="distanceChange")return v+"m";
 if(["horseWeight","weightChange","assignedWeight"].includes(name))return v+"kg";
 if(name==="age")return v+"歳";
 if(name==="horseNo"||name==="horseNoRaw"||name==="frameNo")return v+"番";
 if(name==="top3Last3")return v+"回";
 return v+"戦";
}
export function attachModelExplanations(facts:TicketReasonFacts,model:CompletedModelRuntime,vectors:readonly number[][],raw:readonly number[],runners:readonly RunnerRecord[],leaves?:readonly Float64Array[]):void {
 if(!model.explainAgainst||runners.length<2)return;
 const ordered=raw.map((_,i)=>i).sort((a,b)=>raw[b]-raw[a]||a-b);
 for(const f of facts.horses){
  const i=runners.findIndex(r=>Number(r.horseNo)===f.horseNo);
  if(i<0)continue;
  const others=ordered.filter(j=>j!==i), j=others[Math.floor((others.length-1)/2)];
  const result=model.explainAgainst(vectors[i],vectors[j],leaves?.[i],leaves?.[j]);
  const factors=result.contributions.flatMap((effect,k)=>{
    const name=COMPLETED_FEATURE_NAMES[k],label=EXPLANATION_LABELS[name];
    return label&&Math.abs(effect)>1e-10?[{label,actual:explanationValue(name,vectors[i][k]),reference:explanationValue(name,vectors[j][k]),effect}]:[];
  }).sort((a,b)=>Math.abs(b.effect)-Math.abs(a.effect));
  f.modelExplanation={referenceName:String(runners[j].horseName),referenceNo:Number(runners[j].horseNo),referenceRank:1+raw.filter(v=>v>raw[j]).length,actualProbability:raw[i],referenceProbability:raw[j],factors};
 }
}

async function generatePreview(db: D1Database, model: CompletedModelRuntime, raceId: string, now: Date): Promise<PreviewSnapshot> {
  const initial = await loadRace(db, raceId);
  const race = initial.race;
  if (!race.startTimeUtc) throw new Error(`WORKER_START_TIME_MISSING:${raceId}`);
  const startMs = Date.parse(race.startTimeUtc);
  if (!Number.isFinite(startMs) || startMs <= now.getTime()) throw new Error(`WORKER_REFUSES_POST_START_PREVIEW:${raceId}`);
  if (!race.entryUrl) throw new Error(`WORKER_ENTRY_URL_MISSING:${raceId}`);

  let bodyWeightSnapshot: OfficialBodyWeightSnapshot | null = null;
  let bodyWeightError: string | null = null;
  const remainingAtGenerationStart = startMs - now.getTime();
  if (remainingAtGenerationStart <= BODY_WEIGHT_ATTEMPT_OPEN_MS) {
    try {
      bodyWeightSnapshot = await resolveOfficialBodyWeights(db, race, initial.runners, now);
    } catch (error) {
      bodyWeightError = errorText(error);
    }
  } else {
    // First-good protection must be cheap enough to survive the Free Worker CPU
    // budget. Bodyweight is optional this early and will be picked up by later
    // refreshes once the race is close enough.
    bodyWeightError = "BODYWEIGHT_DEFERRED_UNTIL_T45";
  }

  const refreshed = await loadRace(db, raceId);
  if (bodyWeightSnapshot && !bodyWeightSnapshotMatchesRunners(bodyWeightSnapshot, refreshed.runners)) {
    bodyWeightError = `WORKER_BODYWEIGHT_FEATURE_INPUT_MISMATCH:${raceId}`;
    bodyWeightSnapshot = null;
  }

  const learningCutoff = iso(now);
  // Canonical production behavior: advance the completed feature state through
  // historical/same-day finished races, then apply the 30-day recency learning
  // used by the completed production generator. Do not silently substitute a
  // neutral model when learning fails: fail closed and let the stored official
  // last-good preview protect the T-15 deadline.
  const state = await loadCompletedFeatureStateForRace(
    db,
    refreshed.race,
    refreshed.runners,
    learningCutoff,
  );
  const vectors = refreshed.runners.map((runner) => completedFeatureVector(state, refreshed.race, runner, refreshed.runners.length));
  // Same predictor and summation order; capture leaf values for read-only explanation.
  const traced=model.predictWithLeaves?vectors.map(vector=>model.predictWithLeaves!(vector)):undefined;
  const raw = traced?traced.map(x=>x.probability):vectors.map((vector) => model.predict(vector));
  const baseWeights = normalizeCompletedWeights(raw);
  const learning = await loadCompletedRecencyLearning(
    db,
    refreshed.race,
    refreshed.runners,
    learningCutoff,
  );
  const weights = normalizeCompletedWeights(baseWeights.map((value, index) => value * learning.runnerFactors[index]));
  const fetched = await fetchFastJraOfficialOddsForRace(refreshed.race.entryUrl, { raceDate: refreshed.race.raceDate, venue: refreshed.race.venue, raceNo: refreshed.race.raceNo });
  const oddsFetchedAt = iso();
  const selectionComparisons:TicketSelectionComparison[]=[];
  const tickets = chooseCompletedTwoTickets(
    refreshed.runners.map((runner) => Number(runner.horseNo)),
    weights,
    fetched.rows,
    (betType, odds) => completedRecencyBetFactor(learning, betType, refreshed.race.venue, odds),
    selectionComparisons,
  );
  const courseBets = completedCourseBets(tickets);
  const ticketReasonFacts = buildTicketReasonFacts(state, refreshed.race, refreshed.runners, weights, tickets.flatMap(t=>t.horses));
  ticketReasonFacts.selectionComparisons=selectionComparisons.map(c=>({betType:c.selected.betType,combination:c.selected.combination,sameType:c.sameTypeAlternative?{betType:c.sameTypeAlternative.betType,combination:c.sameTypeAlternative.combination,probability:c.sameTypeAlternative.predictedProbability,odds:c.sameTypeAlternative.officialOdds}:undefined,otherType:c.unselectedTypeAlternative?{betType:c.unselectedTypeAlternative.betType,combination:c.unselectedTypeAlternative.combination,probability:c.unselectedTypeAlternative.predictedProbability,odds:c.unselectedTypeAlternative.officialOdds}:undefined}));
  // Explain already-computed predictions only; never feed explanation results into selection.
  // The public renderer consumes these frozen, horse-specific facts; deploy both deadline workers when this contract changes.
  // Reuse already visited leaf values; only walk the common prefix of each tree.
  // No extra full predictions, DB reads, or external requests even in the final window.
  if (model.explainAgainst && traced) {
    try { attachModelExplanations(ticketReasonFacts, model, vectors, raw, refreshed.runners,traced.map(x=>x.leaves)); }
    catch { /* explanation is optional; the canonical prediction is unchanged */ }
  }
  // Both optional research policies are CPU-heavy and counterfactual.
  // NEVER run either when we are inside the T-30 live ticket protection window.
  // This is evaluated AFTER JRA odds fetch, at the actual current time, so a
  // long fetch crossing T-30 cannot accidentally start research on the deadline.
  // Canonical tickets and official six-market odds were already computed above.
  let shadowResearch: CompletedShadowPortfolio[] | undefined;
  let shadowResearchError: string | null = null;
  let roiFirstResearch: RoiFirstPreT15Shadow | null = null;
  let roiFirstResearchError: string | null = null;
  if (startMs - Date.now() > FINAL_LOCK_ARM_MS) {
    try {
      shadowResearch = shadowCompletedPortfolioResearch(
        refreshed.runners.map((runner) => Number(runner.horseNo)), weights, fetched.rows,
      );
      if (shadowResearch.some((row) => row.tickets.length !== 2 || row.tickets[0]?.betType === row.tickets[1]?.betType)) {
        throw new Error("SHADOW_TWO_DISTINCT_TYPES_REQUIRED");
      }
    } catch (error) {
      shadowResearchError = errorText(error);
      shadowResearch = undefined;
    }
    try {
      roiFirstResearch = roiFirstOfficialShadow(
        refreshed.runners.map((runner) => Number(runner.horseNo)), weights,
        fetched.rows, oddsFetchedAt, String(refreshed.race.startTimeUtc),
      );
    } catch (error) {
      roiFirstResearchError = errorText(error);
    }
  } else {
    shadowResearchError = "SKIPPED_OPTIONAL_RESEARCH_TO_PROTECT_LIVE_T30";
    roiFirstResearchError = "SKIPPED_OPTIONAL_RESEARCH_TO_PROTECT_LIVE_T30";
  }
  const snapshot: PreviewSnapshot = {
    version: PREVIEW_VERSION,
    raceId,
    sourceModel: COMPLETED_MODEL_VERSION,
    modelSha256: COMPLETED_MODEL_SHA256,
    predictionPolicy: COMPLETED_PREDICTION_POLICY,
    generatedAt: iso(),
    generationStartedAt: iso(now),
    bodyWeightApplied: Boolean(bodyWeightSnapshot),
    bodyWeightSnapshot,
    bodyWeightError,
    oddsFetchedAt,
    oddsSource: fetched.source,
    oddsParserVersion: JRA_OFFICIAL_ODDS_PARSER_VERSION,
    oddsSnapshotSha256: await sha256Hex(canonicalOddsRows(fetched.rows)),
    onlineLearning: learning.audit,
    runnerRecencyFactors: learning.runnerDetails,
    tickets,
    ticketReasonFacts,
    courseBets,
    shadowResearch,
    shadowResearchError,
    roiFirstResearch,
    roiFirstResearchError,
  };
  if (!validSnapshot(snapshot, raceId)) throw new Error(`WORKER_GENERATED_PREVIEW_GATE_FAILED:${raceId}`);
  await savePreview(db, snapshot);
  return snapshot;
}

async function commitSnapshot(db: D1Database, raceId: string, snapshot: PreviewSnapshot, now: Date, finalizedFrom: "fresh" | "last_good" | "deadline_watchdog"): Promise<void> {
  if (!validSnapshot(snapshot, raceId)) throw new Error(`WORKER_FINAL_SNAPSHOT_INVALID:${raceId}`);
  const { race } = await loadRace(db, raceId);
  if (!race.startTimeUtc) throw new Error(`WORKER_START_TIME_MISSING:${raceId}`);
  const startMs = Date.parse(race.startTimeUtc);
  if (!Number.isFinite(startMs) || startMs <= now.getTime()) throw new Error(`WORKER_REFUSES_POST_START_LOCK:${raceId}`);
  const remainingAtCommit = startMs - now.getTime();
  const generationStartedMs = Date.parse(String(snapshot.generationStartedAt || snapshot.generatedAt));
  if (finalizedFrom === "fresh") {
    if (!Number.isFinite(generationStartedMs) || startMs - generationStartedMs <= DEADLINE_MS) throw new Error(`WORKER_FRESH_GENERATION_STARTED_AFTER_T15:${raceId}`);
    if (remainingAtCommit < FINAL_REFLECTION_DEADLINE_MS) throw new Error(`WORKER_FRESH_REFLECTION_CROSSED_T15:${raceId}`);
  } else if (remainingAtCommit < DEADLINE_MS) {
    throw new Error(`WORKER_NONFRESH_REFLECTION_CROSSED_T15:${raceId}`);
  }
  const existing = await publicBetRows(db, raceId);
  if (isStrictComplete(existing)) return;
  if (existing.length && existing.some((row) => Number(row.sourcePredictionId) !== -2 || row.settlementStatus !== "pending")) throw new Error(`WORKER_UNSAFE_PARTIAL_ROWS:${raceId}`);
  const lockedAt = iso(now);
  const hasBodyWeight = snapshotHasOfficialBodyWeight(snapshot);
  const bodyWeightSnapshot = hasBodyWeight ? snapshot.bodyWeightSnapshot as OfficialBodyWeightSnapshot : null;
  const statements: D1PreparedStatement[] = [];
  if (existing.length) statements.push(db.prepare("DELETE FROM rt_public_bets WHERE race_id=? AND source_prediction_id=-2 AND settlement_status='pending'").bind(raceId));
  statements.push(db.prepare(`
    INSERT INTO rt_system_state(state_key,state_value,updated_at) VALUES(?,?,CURRENT_TIMESTAMP)
    ON CONFLICT(state_key) DO UPDATE SET state_value=excluded.state_value,updated_at=CURRENT_TIMESTAMP
  `).bind(`${FINAL_PREFIX}${raceId}`, JSON.stringify({
    status: "locked", raceId, lockedAt, finalizedFrom,
    generationStartedAt: snapshot.generationStartedAt ?? null,
    reflectionDeadlineMinutes: 15,
    sourceModel: COMPLETED_MODEL_VERSION, modelSha256: COMPLETED_MODEL_SHA256,
    predictionPolicy: COMPLETED_PREDICTION_POLICY,
    previewGeneratedAt: snapshot.generatedAt,
    bodyWeightApplied: hasBodyWeight,
    bodyWeightFetchedAt: bodyWeightSnapshot?.fetchedAt ?? null,
    bodyWeightSource: bodyWeightSnapshot?.sourceUrl ?? null,
    bodyWeightSnapshotSha256: bodyWeightSnapshot?.snapshotSha256 ?? null,
    bodyWeights: bodyWeightSnapshot?.activeRunners ?? null,
    bodyWeightError: snapshot.bodyWeightError ?? null,
    oddsFetchedAt: snapshot.oddsFetchedAt, oddsSource: snapshot.oddsSource,
    oddsParserVersion: snapshot.oddsParserVersion,
    oddsSnapshotSha256: snapshot.oddsSnapshotSha256,
    onlineLearning: snapshot.onlineLearning ?? null,
    runnerRecencyFactors: snapshot.runnerRecencyFactors ?? null,
    tickets: snapshot.tickets,
    ticketReasonFacts: snapshot.ticketReasonFacts ?? null,
    // Immutable research-only candidate comparison, not a public prediction.
    shadowResearch: snapshot.shadowResearch ?? null,
    shadowResearchError: snapshot.shadowResearchError ?? null,
    roiFirstResearch: snapshot.roiFirstResearch ?? null,
    roiFirstResearchError: snapshot.roiFirstResearchError ?? null,
  })));
  for (const bet of snapshot.courseBets) {
    statements.push(db.prepare(`
      INSERT INTO rt_public_bets(race_id,course,bet_type,combination,stake_yen,assumed_odds,return_yen,settlement_status,locked_at,source_prediction_id)
      VALUES(?,?,?,?,?,?,NULL,'pending',?,-2)
    `).bind(raceId, bet.course, bet.betType, bet.combination, bet.stakeYen, Number(bet.assumedOdds.toFixed(6)), lockedAt));
  }
  await db.batch(statements);
  const saved = await publicBetRows(db, raceId);
  if (!isStrictComplete(saved)) throw new Error(`WORKER_POST_WRITE_GATE_FAILED:${raceId}`);
}

async function saveAudit(db: D1Database, audit: Audit): Promise<void> {
  await db.prepare(`
    INSERT INTO rt_system_state(state_key,state_value,updated_at) VALUES(?,?,CURRENT_TIMESTAMP)
    ON CONFLICT(state_key) DO UPDATE SET state_value=excluded.state_value,updated_at=CURRENT_TIMESTAMP
  `).bind(`${AUDIT_PREFIX}${audit.date}`, JSON.stringify(audit)).run();
}

function emptyAudit(date: string, status: string): Audit {
  return {
    status,
    checkedAt: iso(),
    date,
    sourceModel: COMPLETED_MODEL_VERSION,
    selectedRaceCount: 0,
    completeBefore: 0,
    completeAfter: 0,
    lockedByWorker: [],
    refreshedBodyWeightRaceIds: [],
    bodyWeightPendingRaceIds: [],
    bodyWeightBreachRaceIds: [],
    refreshedPreviewRaceIds: [],
    previewAvailableRaceIds: [],
    previewMissingUrgentRaceIds: [],
    finalizedFromFreshRaceIds: [],
    finalizedFromFallbackRaceIds: [],
    latePromotedRaceIds: [],
    protectedRaceIds: [],
    incompleteRaceIds: [],
    deadlineBreachRaceIds: [],
    notYetInWindowRaceIds: [],
    alreadyStartedIncompleteRaceIds: [],
    errors: [],
  };
}

async function orderLiveRaceIdsByStart(db: D1Database, date: string, ids: string[]): Promise<string[]> {
  const result = await db.prepare("SELECT race_id AS raceId,start_time_utc AS startTimeUtc FROM rt_races WHERE race_date=?").bind(date).all<{ raceId: string; startTimeUtc: string | null }>();
  const starts = new Map((result.results ?? []).map((row) => [String(row.raceId), Date.parse(String(row.startTimeUtc || ""))]));
  return [...ids].sort((a,b) => { const av=Number.isFinite(starts.get(a))?Number(starts.get(a)):Number.POSITIVE_INFINITY; const bv=Number.isFinite(starts.get(b))?Number(starts.get(b)):Number.POSITIVE_INFINITY; return av-bv || a.localeCompare(b); });
}

export async function runCompletedWorkerLiveLock(env: Env, now = new Date()): Promise<Audit> {
  const date = jstDate(now);
  await ensureCompletedFinalImmutability(env.DB);
  const selection = await loadSelection(env.DB, date);
  if (!selection) {
    const audit = emptyAudit(date, "selection_missing");
    audit.checkedAt = iso(now);
    await saveAudit(env.DB, audit);
    return audit;
  }
  const selectedIds = await orderLiveRaceIdsByStart(env.DB, date, validateSelection(selection));
  // Protect every selected future race as soon as the frozen selection exists.
  // There is deliberately no T-90/T-180 opening gate: after JRA odds become
  // available, first-good coverage is filled one race per successful tick.
  const futureResult = await env.DB.prepare(`
    SELECT race_id AS raceId FROM rt_races
    WHERE race_date=? AND start_time_utc>?
      AND lower(COALESCE(status,'scheduled')) NOT IN ('cancelled','canceled','postponed')
  `).bind(date, iso(now)).all<{ raceId: string }>();
  const futureSet = new Set((futureResult.results ?? []).map((row) => String(row.raceId)));
  const ids = await orderLiveRaceIdsByPreviewPriority(env.DB, date, selectedIds.filter((raceId) => futureSet.has(raceId)), now);
  const beforeStates = await Promise.all(ids.map(async (raceId) => isStrictComplete(await publicBetRows(env.DB, raceId))));
  const completeBefore = beforeStates.filter(Boolean).length;
  const lockedByWorker: string[] = [];
  const refreshedBodyWeightRaceIds = new Set<string>();
  const bodyWeightPendingRaceIds = new Set<string>();
  const bodyWeightBreachRaceIds = new Set<string>();
  const refreshedPreviewRaceIds: string[] = [];
  const finalizedFromFreshRaceIds: string[] = [];
  const finalizedFromFallbackRaceIds: string[] = [];
  const latePromotedRaceIds: string[] = [];
  const notYetInWindowRaceIds: string[] = [];
  const alreadyStartedIncompleteRaceIds: string[] = [];
  const errors: Array<{ raceId: string; error: string }> = [];
  let model: CompletedModelRuntime | null = null;
  let generatedThisTick = 0;
  let attemptedThisTick = 0;

  for (const raceId of ids) {
    const existing = await publicBetRows(env.DB, raceId);
    if (isStrictComplete(existing)) continue;
    try {
      const { race } = await loadRace(env.DB, raceId);
      if (!race.startTimeUtc) throw new Error(`WORKER_START_TIME_MISSING:${raceId}`);
      const startMs = Date.parse(race.startTimeUtc);
      const raceNow = new Date();
      const remaining = startMs - raceNow.getTime();
      if (remaining <= 0) { alreadyStartedIncompleteRaceIds.push(raceId); continue; }

      if (remaining <= DEADLINE_MS) {
        errors.push({ raceId, error: `WORKER_HARD_T15_START_MISSED:${raceId}` });
        continue;
      }
      const existingPreview = await latestPreview(env.DB, raceId);
      if (remaining > FINAL_LOCK_ARM_MS && existingPreview && previewIsFreshEnough(existingPreview, remaining, raceNow)) continue;
      // Cloudflare Free CPU safeguard: being within T-30 must NOT bypass the
      // per-cron cap on costly JRA six-market odds and model generation.
      if (generatedThisTick >= MAX_PREVIEW_GENERATIONS_PER_TICK ||
          attemptedThisTick >= MAX_PREVIEW_ATTEMPTS_PER_TICK) {
        // The T-25 watchdog finalizes saved official last-good independently.
        // This additional bounded path protects when other races spent the
        // cron's generation allowance first. No artificial/final odds.
        if (remaining <= 25 * 60 * 1000 && existingPreview) {
          if (!snapshotHasOfficialBodyWeight(existingPreview)) bodyWeightBreachRaceIds.add(raceId);
          await commitSnapshot(env.DB, raceId, existingPreview, new Date(), "last_good");
          lockedByWorker.push(raceId);
          finalizedFromFallbackRaceIds.push(raceId);
        }
        continue;
      }
      attemptedThisTick += 1;
      const generationStartedAt = new Date();
      const remainingAtGenerationStart = startMs - generationStartedAt.getTime();
      if (remainingAtGenerationStart <= DEADLINE_MS) {
        errors.push({ raceId, error: `WORKER_FRESH_GENERATION_STARTED_AFTER_T15:${raceId}` });
        continue;
      }
      let fresh: PreviewSnapshot | null = null;
      try {
        model ??= await loadWorkerModel(env.DB);
        fresh = await generatePreview(env.DB, model, raceId, generationStartedAt);
        generatedThisTick += 1;
        refreshedPreviewRaceIds.push(raceId);
        if (snapshotHasOfficialBodyWeight(fresh)) refreshedBodyWeightRaceIds.add(raceId); else bodyWeightPendingRaceIds.add(raceId);
      } catch (error) { errors.push({ raceId, error: errorText(error) }); }
      const commitNow = new Date();
      const remainingAfterGeneration = startMs - commitNow.getTime();
      if (remainingAfterGeneration < FINAL_REFLECTION_DEADLINE_MS) {
        errors.push({ raceId, error: `WORKER_GENERATION_CROSSED_T15:${raceId}` });
        continue;
      }
      if (!fresh && remainingAfterGeneration < DEADLINE_MS) {
        errors.push({ raceId, error: `WORKER_FALLBACK_CROSSED_T15:${raceId}` });
        continue;
      }
      if (remainingAfterGeneration <= FINAL_LOCK_ARM_MS) {
        const stored = fresh ?? await latestOfficialBodyWeightPreview(env.DB, raceId) ?? await latestPreview(env.DB, raceId);
        if (!stored) throw new Error(`WORKER_T17_PREVIEW_MISSING:${raceId}`);
        if (!snapshotHasOfficialBodyWeight(stored)) bodyWeightBreachRaceIds.add(raceId);
        await commitSnapshot(env.DB, raceId, stored, commitNow, fresh ? "fresh" : "last_good");
        lockedByWorker.push(raceId);
        if (fresh) finalizedFromFreshRaceIds.push(raceId); else finalizedFromFallbackRaceIds.push(raceId);
      }
    } catch (error) {
      errors.push({ raceId, error: errorText(error) });
    }
  }

  const previewAvailableRaceIds: string[] = [];
  const previewMissingUrgentRaceIds: string[] = [];
  const protectedRaceIds: string[] = [];
  const incompleteRaceIds: string[] = [];
  const deadlineBreachRaceIds = new Set<string>(latePromotedRaceIds);
  for (const raceId of ids) {
    const complete = isStrictComplete(await publicBetRows(env.DB, raceId));
    if (complete) {
      protectedRaceIds.push(raceId);
      continue;
    }
    incompleteRaceIds.push(raceId);
    const preview = await latestPreview(env.DB, raceId);
    if (preview) {
      previewAvailableRaceIds.push(raceId);
      protectedRaceIds.push(raceId);
    }
    try {
      const { race } = await loadRace(env.DB, raceId);
      if (race.startTimeUtc) {
        const remaining = Date.parse(race.startTimeUtc) - Date.now();
        if (!preview && remaining > DEADLINE_MS && remaining <= PREVIEW_REQUIRED_MS) previewMissingUrgentRaceIds.push(raceId);
        if (remaining < FINAL_REFLECTION_DEADLINE_MS) deadlineBreachRaceIds.add(raceId);
      }
    } catch {
      deadlineBreachRaceIds.add(raceId);
    }
  }
  const completeAfter = ids.length - incompleteRaceIds.length;
  const breaches = [...deadlineBreachRaceIds];
  const bodyWeightBreaches = [...bodyWeightBreachRaceIds];
  const audit: Audit = {
    status: breaches.length ? "deadline_breach" : previewMissingUrgentRaceIds.length ? "preview_critical" : bodyWeightBreaches.length ? "body_weight_breach" : errors.length ? "retrying" : "ok",
    checkedAt: iso(now),
    date,
    sourceModel: COMPLETED_MODEL_VERSION,
    selectedRaceCount: selectedIds.length,
    completeBefore,
    completeAfter,
    lockedByWorker,
    refreshedBodyWeightRaceIds: [...refreshedBodyWeightRaceIds],
    bodyWeightPendingRaceIds: [...bodyWeightPendingRaceIds],
    bodyWeightBreachRaceIds: bodyWeightBreaches,
    refreshedPreviewRaceIds,
    previewAvailableRaceIds,
    previewMissingUrgentRaceIds,
    finalizedFromFreshRaceIds,
    finalizedFromFallbackRaceIds,
    latePromotedRaceIds,
    protectedRaceIds,
    incompleteRaceIds,
    deadlineBreachRaceIds: breaches,
    notYetInWindowRaceIds,
    alreadyStartedIncompleteRaceIds,
    errors,
  };
  await saveAudit(env.DB, audit);
  return audit;
}
