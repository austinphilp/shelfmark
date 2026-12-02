import type { FormatPreference, Release } from '../types';
import { getReleaseFormats } from './releaseFormats';

interface RankedRelease {
  release: Release;
  formatRank: number;
  seedRatio: number;
  seeders: number;
}

function buildEnabledFormatRanks(preferences: FormatPreference[]): Map<string, number> {
  const ranks = new Map<string, number>();
  preferences.forEach((preference, index) => {
    const normalized = preference.id.trim().toLowerCase();
    if (preference.enabled && normalized && !ranks.has(normalized)) {
      ranks.set(normalized, index);
    }
  });
  return ranks;
}

function getFormatRank(
  release: Release,
  enabledRanks: Map<string, number>,
  configuredFormats: Set<string>,
  fallbackRank: number,
): number | null {
  const formats = getReleaseFormats(release);
  let bestRank = fallbackRank;
  let hasEligibleFormat = formats.length === 0;

  for (const format of formats) {
    const configuredRank = enabledRanks.get(format);
    if (configuredRank !== undefined) {
      hasEligibleFormat = true;
      bestRank = Math.min(bestRank, configuredRank);
    } else if (!configuredFormats.has(format)) {
      hasEligibleFormat = true;
    }
  }

  return hasEligibleFormat ? bestRank : null;
}

function rankRelease(
  release: Release,
  enabledRanks: Map<string, number>,
  configuredFormats: Set<string>,
  fallbackRank: number,
): RankedRelease | null {
  const formatRank = getFormatRank(release, enabledRanks, configuredFormats, fallbackRank);
  if (formatRank === null) {
    return null;
  }

  const rawSeeders = release.seeders;
  const rawLeechers = release.leechers;
  const hasSwarmData =
    typeof rawSeeders === 'number' &&
    Number.isFinite(rawSeeders) &&
    rawSeeders >= 0 &&
    typeof rawLeechers === 'number' &&
    Number.isFinite(rawLeechers);
  const seeders = hasSwarmData ? rawSeeders : -1;
  let seedRatio = -1;
  if (hasSwarmData) {
    const leechers = Math.max(0, rawLeechers);
    seedRatio = leechers === 0 ? (seeders > 0 ? Number.POSITIVE_INFINITY : 0) : seeders / leechers;
  }

  return { release, formatRank, seedRatio, seeders };
}

function compareRankedReleases(a: RankedRelease, b: RankedRelease): number {
  if (a.formatRank !== b.formatRank) return a.formatRank - b.formatRank;
  if (a.seedRatio !== b.seedRatio) return b.seedRatio - a.seedRatio;
  if (a.seeders !== b.seeders) return b.seeders - a.seeders;

  const sourceComparison = a.release.source.localeCompare(b.release.source);
  if (sourceComparison !== 0) return sourceComparison;
  const idComparison = a.release.source_id.localeCompare(b.release.source_id);
  if (idComparison !== 0) return idComparison;
  return a.release.title.localeCompare(b.release.title);
}

// KEEP IN SYNC: shelfmark/core/quick_get.py ports this for the MCP quick_get tool.
// Change the ordering or payload fields in both copies.
/**
 * Select the best eligible release by format preference, then torrent seed ratio.
 *
 * Only releases the server marked `book_match` are eligible: the ranking never looks at
 * the title or author, so without that gate the best-seeded release of a same-titled
 * book by someone else would win.
 */
export function selectBestRelease(
  releases: Release[],
  preferences: FormatPreference[],
): Release | null {
  const enabledRanks = buildEnabledFormatRanks(preferences);
  const configuredFormats = new Set(
    preferences.map((preference) => preference.id.trim().toLowerCase()).filter(Boolean),
  );
  const fallbackRank = preferences.length;

  const ranked = releases
    .filter((release) => release.book_match === true)
    .map((release) => rankRelease(release, enabledRanks, configuredFormats, fallbackRank))
    .filter((candidate): candidate is RankedRelease => candidate !== null)
    .toSorted(compareRankedReleases);

  return ranked[0]?.release ?? null;
}
