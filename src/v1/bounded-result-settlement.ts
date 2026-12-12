import { saveResultBundle } from "./db.js";
import { extractResultLinks, fetchJraPage, pageLooksLikeResult, parseEntryPage, parseResultPage, toResultUrl } from "./jra.js";
import { parseJraPayoutsFromHtml } from "./jra-payout-fallback.js";
import { acquireNamedLiveDeadlineLease, releaseNamedLiveDeadlineLease } from "./live-preview-safety.js";
import type { Env } from "./types.js";

const MAX_CANDIDATES_PER_TICK = 15;
const RESULT_GRACE_MS = 4 * 60 * 1000;
const URGENT_RESULT_GRACE_MS = 2 * 60 * 1000;
const SETTLEMENT_LEASE_KEY = "result-settlement:v1";
const SETTLEMENT_LEASE_SECONDS = 180;
const UNORDERED = new Set(["ワイド", "馬連", "3連複"]);

export type SettlementMode = "all" | "public-bets-only";

type Candidate = {
  raceId: string;
  raceDate: string;
  entryUrl: string;
  resultUrl: string | null;
  startTimeUtc: string;
};

type PublicBet = {
  id: number;
  betType: string;
  combination: string;
  stakeYen: number;
};

type PayoutRow = {
  betType: string;
  combination: string;
  payoutYen: number;
};

export type BoundedSettlementAudit = {
  checkedAt: string;
  mode: SettlementMode;
  leaseAcquired: boolean;
  skippedReason: string | null;
  candidates: string[];
  resultSavedRaceIds: string[];
  settledRaceIds: string[];
  settledRows: number;
  waitingRaceIds: string[];
  errors: Array<{ raceId: string; error: string }>;
};

function errorText(error: unknown): string {
  return error instanceof Error ? `${error.name}:${error.message}` : String(error);
}

function jstDate(now: Date, offsetDays = 0): string {
  return new Date(now.getTime() + 9 * 60 * 60 * 1000 + offsetDays * 86400_000).toISOString().slice(0, 10);
}

function canonical(betType: string, combination: string): string {
  const nums = (String(combination).match(/\d{1,2}/g) ?? []).map(Number);
  if (UNORDERED.has(betType)) nums.sort((a, b) => a - b);
  return nums.join("-");
}

function jraRaceKey(url: string): string | null {
  try {
    const cname = decodeURIComponent(new URL(url).searchParams.get("CNAME") ?? "");
    const match = cname.match(/(?:pw|sw)01(?:dde01|dde10|sde01|sde10)(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(\d{8})\//i);
    return match ? match.slice(1, 7).join(":") : null;
  } catch {
    return null;
  }
}

function decodeHref(value: string): string {
  return value
    .replace(/&amp;/g, "&")
    .replace(/&#38;/g, "&")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

function matchingResultUrl(entryHtml: string, entryUrl: string): string | null {
  const targetKey = jraRaceKey(entryUrl);
  if (!targetKey) return null;
  const matches: string[] = [];
  for (const match of entryHtml.matchAll(/href=["']([^"']*accessS\.html[^"']*)["']/gi)) {
    try {
      const href = new URL(decodeHref(match[1] ?? ""), entryUrl).href;
      const cname = decodeURIComponent(new URL(href).searchParams.get("CNAME") ?? "");
      if (/(?:pw|sw)01sde(?:01|10)/i.test(cname) && jraRaceKey(href) === targetKey) matches.push(href);
    } catch {
      // Ignore unrelated or malformed JRA links and keep searching this page.
    }
  }
  if (!matches.length) return null;
  return matches.find((url) => /(?:pw|sw)01sde01/i.test(decodeURIComponent(new URL(url).searchParams.get("CNAME") ?? "")))
    ?? matches[0]
    ?? null;
}

/**
 * JRA uses checksum-protected CNAMEs. A smartphone "sw..." race-link is valid on
 * sp.jra.jp, but returns a parameter-error page when its hostname is stored as
 * www.jra.go.jp. Rewriting CNAME to "pw..." also invalidates the checksum.
 *
 * Normalize ONLY the hostname and keep JRA's original signed CNAME intact.
 * Never accept any third-party domain and never infer/result-guess a CNAME.
 */
export function officialSettlementEntryUrl(entryUrl: string): string {
  const url = new URL(entryUrl);
  if (!["www.jra.go.jp", "jra.jp", "sp.jra.jp"].includes(url.hostname)) return entryUrl;
  const cname = url.searchParams.get("CNAME") ?? "";
  if (/^sw01dde/i.test(cname)) url.hostname = "sp.jra.jp";
  return url.toString();
}

async function pendingCandidates(db: D1Database, now: Date, mode: SettlementMode): Promise<Candidate[]> {
  const fromDate = jstDate(now, -1);
  const throughDate = jstDate(now);
  const graceMs = mode === "public-bets-only" ? URGENT_RESULT_GRACE_MS : RESULT_GRACE_MS;
  const dueBefore = new Date(now.getTime() - graceMs).toISOString();
  const result = await db.prepare(`
    WITH candidate_state AS (
      SELECT
        r.race_id AS raceId,
        r.race_date AS raceDate,
        r.entry_url AS entryUrl,
        r.result_url AS resultUrl,
        r.start_time_utc AS startTimeUtc,
        CASE WHEN EXISTS (
          SELECT 1 FROM rt_public_bets b
          WHERE b.race_id=r.race_id AND b.source_prediction_id=-2 AND b.settlement_status='pending'
        ) THEN 1 ELSE 0 END AS hasPendingPublicBet,
        CASE WHEN EXISTS (
          SELECT 1 FROM rt_system_state l
          WHERE l.state_key='case95:locked:'||r.race_id
            AND NOT EXISTS (SELECT 1 FROM rt_system_state s WHERE s.state_key='case95:settled:'||r.race_id)
        ) THEN 1 ELSE 0 END AS hasPendingCase95,
        CASE WHEN EXISTS (
          SELECT 1 FROM rt_results x WHERE x.race_id=r.race_id AND x.finish_position IS NOT NULL
        ) THEN 1 ELSE 0 END AS hasResult,
        CASE WHEN EXISTS (
          SELECT 1 FROM rt_payouts p WHERE p.race_id=r.race_id
        ) THEN 1 ELSE 0 END AS hasPayout
      FROM rt_races r
      WHERE r.race_date>=? AND r.race_date<=?
        AND lower(COALESCE(r.status,'scheduled')) NOT IN ('cancelled','canceled','postponed')
        AND r.entry_url IS NOT NULL AND LENGTH(TRIM(r.entry_url))>0
        AND r.start_time_utc IS NOT NULL
        AND datetime(r.start_time_utc)<=datetime(?)
    )
    SELECT raceId,raceDate,entryUrl,resultUrl,startTimeUtc
    FROM candidate_state
    WHERE hasPendingPublicBet=1
       OR (hasPendingCase95=1 AND (hasResult=0 OR hasPayout=0))
       OR (?='all' AND (hasResult=0 OR hasPayout=0))
    ORDER BY hasPendingPublicBet DESC,hasPendingCase95 DESC,startTimeUtc,raceId
    LIMIT ?
  `).bind(fromDate, throughDate, dueBefore, mode, MAX_CANDIDATES_PER_TICK).all<Candidate>();
  return result.results ?? [];
}

async function pendingPublicBetCount(db: D1Database, raceId: string): Promise<number> {
  const row = await db.prepare(`
    SELECT COUNT(*) AS n FROM rt_public_bets
    WHERE race_id=? AND source_prediction_id=-2 AND settlement_status='pending'
  `).bind(raceId).first<{ n: number }>();
  return Number(row?.n ?? 0);
}

async function settlePublicRows(db: D1Database, raceId: string, refundHorseNos: number[]): Promise<number> {
  const [betResult, payoutResult] = await db.batch([
    db.prepare(`
      SELECT id,bet_type AS betType,combination,stake_yen AS stakeYen
      FROM rt_public_bets
      WHERE race_id=? AND source_prediction_id=-2 AND settlement_status='pending'
      ORDER BY id
    `).bind(raceId),
    db.prepare(`
      SELECT bet_type AS betType,combination,payout_yen AS payoutYen
      FROM rt_payouts WHERE race_id=?
    `).bind(raceId),
  ]);

  const bets = (betResult.results ?? []) as unknown as PublicBet[];
  if (!bets.length) return 0;
  const payouts = (payoutResult.results ?? []) as unknown as PayoutRow[];
  if (!payouts.length) return 0;

  const payoutTypes = new Set(payouts.map((row) => String(row.betType)));
  const payoutMap = new Map(
    payouts.map((row) => [
      `${row.betType}:${canonical(row.betType, row.combination)}`,
      Number(row.payoutYen),
    ]),
  );
  const refunds = new Set(refundHorseNos.map(Number).filter(Number.isInteger));
  const updates: D1PreparedStatement[] = [];

  for (const bet of bets) {
    const horses = (String(bet.combination).match(/\d{1,2}/g) ?? []).map(Number);
    let returnYen: number;
    if (horses.some((horseNo) => refunds.has(horseNo))) {
      returnYen = Number(bet.stakeYen);
    } else {
      if (!payoutTypes.has(String(bet.betType))) continue;
      const payout = payoutMap.get(`${bet.betType}:${canonical(bet.betType, bet.combination)}`) ?? 0;
      returnYen = Math.round(Number(bet.stakeYen) / 100 * payout);
    }
    updates.push(
      db.prepare("UPDATE rt_public_bets SET settlement_status='settled',return_yen=? WHERE id=?")
        .bind(returnYen, Number(bet.id)),
    );
  }
  if (updates.length) await db.batch(updates);
  return updates.length;
}

export async function runBoundedResultSettlement(
  env: Env,
  now = new Date(),
  mode: SettlementMode = "all",
): Promise<BoundedSettlementAudit> {
  const audit: BoundedSettlementAudit = {
    checkedAt: now.toISOString(),
    mode,
    leaseAcquired: false,
    skippedReason: null,
    candidates: [],
    resultSavedRaceIds: [],
    settledRaceIds: [],
    settledRows: 0,
    waitingRaceIds: [],
    errors: [],
  };

  // Cheap preflight: if nothing is due, avoid a lease write entirely.
  let candidates = await pendingCandidates(env.DB, now, mode);
  if (!candidates.length) return audit;

  const owner = `result-settlement:${mode}:${crypto.randomUUID()}`;
  const acquired = await acquireNamedLiveDeadlineLease(
    env.DB,
    SETTLEMENT_LEASE_KEY,
    owner,
    SETTLEMENT_LEASE_SECONDS,
  );
  if (!acquired) {
    audit.skippedReason = "lease_busy";
    return audit;
  }
  audit.leaseAcquired = true;

  try {
    // Re-read after acquiring the lease so two cron paths cannot settle the same
    // pending rows based on a stale preflight view.
    candidates = await pendingCandidates(env.DB, new Date(), mode);
    audit.candidates = candidates.map((race) => race.raceId);

    for (const race of candidates) {
      try {
        // The canonical race ID and original database URL stay immutable.
        // Only the network source is corrected for the official mobile CNAME.
        const sourceEntryUrl = officialSettlementEntryUrl(race.entryUrl);
        const entry = await fetchJraPage(sourceEntryUrl);
        // An error page or wrong race must not be used to settle public bets.
        if (!pageLooksLikeResult(entry.html) && !/出馬表/.test(entry.html)) {
          audit.waitingRaceIds.push(race.raceId);
          continue;
        }
        const resultUrls: string[] = [];
        const seen = new Set<string>();
        const addResultUrl = (value: string | null | undefined) => {
          if (!value || seen.has(value)) return;
          seen.add(value);
          resultUrls.push(value);
        };

        // Prefer only same-race result links that JRA actually advertises on the
        // freshly fetched entry page. Persisted result_url may be an old
        // deterministic dde->sde guess with the wrong checksum suffix; trying it
        // first can spend the whole scheduled invocation on a timeout and starve
        // every later selected race.
        const targetKey = jraRaceKey(sourceEntryUrl);
        const publishedSameRaceLinks = extractResultLinks(entry.html, entry.url)
          .filter((value) => targetKey !== null && jraRaceKey(value) === targetKey);
        for (const value of publishedSameRaceLinks) addResultUrl(value);
        try {
          const parsedResultUrl = parseEntryPage(entry.html, entry.url).race.resultUrl;
          if (parsedResultUrl && targetKey !== null && jraRaceKey(parsedResultUrl) === targetKey) addResultUrl(parsedResultUrl);
        } catch { /* keep other candidates */ }
        addResultUrl(matchingResultUrl(entry.html, entry.url));

        // Urgent pending-bet settlement never brute-forces a guessed result URL.
        // If JRA has not published the same-race link yet, move on immediately so
        // one race cannot starve the rest. The 15-minute all-race backfill retains
        // the persisted/deterministic fallbacks for eventual recovery.
        if (!resultUrls.length && mode === "public-bets-only") {
          audit.waitingRaceIds.push(race.raceId);
          continue;
        }
        if (!resultUrls.length) {
          const persistedKey = race.resultUrl ? jraRaceKey(race.resultUrl) : null;
          if (race.resultUrl && targetKey !== null && persistedKey === targetKey) addResultUrl(race.resultUrl);
          addResultUrl(toResultUrl(race.entryUrl));
        }

        let page: Awaited<ReturnType<typeof fetchJraPage>> | null = null;
        let bundle: ReturnType<typeof parseResultPage> | null = null;
        for (const candidate of resultUrls) {
          try {
            const fetched = await fetchJraPage(candidate);
            if (!pageLooksLikeResult(fetched.html)) continue;
            const parsed = parseResultPage(fetched.html, fetched.url);
            if (parsed.race.raceId !== race.raceId || parsed.results.length < 3) continue;

            const payoutMap = new Map<string, (typeof parsed.payouts)[number]>();
            for (const payout of [...parsed.payouts, ...parseJraPayoutsFromHtml(fetched.html)]) {
              const key = `${payout.betType}:${canonical(payout.betType, payout.combination)}`;
              payoutMap.set(key, { ...payout, combination: canonical(payout.betType, payout.combination) });
            }
            const payouts = [...payoutMap.values()];
            if (!payouts.length) continue;

            page = fetched;
            bundle = { ...parsed, payouts };
            break;
          } catch {
            // One stale official candidate must not block the other valid JRA URLs.
          }
        }
        if (!page || !bundle) {
          audit.waitingRaceIds.push(race.raceId);
          continue;
        }

        await saveResultBundle(env.DB, bundle);
        await env.DB.batch([
          env.DB.prepare(`
            UPDATE rt_races
            SET result_url=?,result_updated_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
            WHERE race_id=?
          `).bind(page.url, race.raceId),
          env.DB.prepare(`
            UPDATE rt_race_sources
            SET result_url=?,status='complete',last_result_fetch_at=CURRENT_TIMESTAMP,
                last_error=NULL,updated_at=CURRENT_TIMESTAMP
            WHERE race_id=? AND entry_url=?
          `).bind(page.url, race.raceId, race.entryUrl),
        ]);
        audit.resultSavedRaceIds.push(race.raceId);

        const settled = await settlePublicRows(env.DB, race.raceId, bundle.refundHorseNos ?? []);
        if (settled > 0) {
          audit.settledRaceIds.push(race.raceId);
          audit.settledRows += settled;
        }
        if (await pendingPublicBetCount(env.DB, race.raceId) > 0) {
          audit.waitingRaceIds.push(race.raceId);
        }
      } catch (error) {
        audit.errors.push({ raceId: race.raceId, error: errorText(error) });
      }
    }
    return audit;
  } finally {
    try {
      await releaseNamedLiveDeadlineLease(env.DB, SETTLEMENT_LEASE_KEY, owner);
    } catch (error) {
      console.error("RESULT_SETTLEMENT_LEASE_RELEASE_FAILED", errorText(error));
    }
  }
}
