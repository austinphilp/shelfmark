import { describe, expect, it } from 'vitest';

import type { FormatPreference, Release } from '../types';
import { selectBestRelease } from '../utils/releaseRanking';

const preferences: FormatPreference[] = [
  { id: 'epub', enabled: true },
  { id: 'azw3', enabled: true },
  { id: 'pdf', enabled: true },
];

const release = (overrides: Partial<Release>): Release => ({
  source: 'prowlarr',
  source_id: 'release',
  title: 'Book',
  book_match: true,
  ...overrides,
});

describe('selectBestRelease', () => {
  it('prefers the highest-ranked enabled format before swarm availability', () => {
    const epub = release({ source_id: 'epub', format: 'epub', seeders: 1, leechers: 20 });
    const azw3 = release({ source_id: 'azw3', format: 'azw3', seeders: 100, leechers: 1 });

    expect(selectBestRelease([azw3, epub], preferences)).toBe(epub);
  });

  it('breaks same-format ties by seed ratio and then seeders', () => {
    const lowerRatio = release({ source_id: 'lower', format: 'epub', seeders: 20, leechers: 10 });
    const higherRatio = release({ source_id: 'higher', format: 'epub', seeders: 8, leechers: 2 });
    const sameRatioMoreSeeds = release({
      source_id: 'more-seeds',
      format: 'epub',
      seeders: 16,
      leechers: 4,
    });

    expect(selectBestRelease([lowerRatio, higherRatio], preferences)).toBe(higherRatio);
    expect(selectBestRelease([higherRatio, sameRatioMoreSeeds], preferences)).toBe(
      sameRatioMoreSeeds,
    );
  });

  it('prefers a known swarm over missing swarm data and handles zero leechers', () => {
    const unknown = release({ source_id: 'unknown', format: 'epub' });
    const noLeechers = release({
      source_id: 'no-leechers',
      format: 'epub',
      seeders: 1,
      leechers: 0,
    });

    expect(selectBestRelease([unknown, noLeechers], preferences)).toBe(noLeechers);
  });

  it('uses unconfigured formats as Others after configured formats', () => {
    const other = release({ source_id: 'other', format: 'lit', seeders: 50, leechers: 1 });
    const pdf = release({ source_id: 'pdf', format: 'pdf' });

    expect(selectBestRelease([other, pdf], preferences)).toBe(pdf);
  });

  it('skips disabled configured formats while retaining unknown Others', () => {
    const disabled = release({ source_id: 'disabled', format: 'azw3' });
    const other = release({ source_id: 'other', format: 'lit' });
    const configured = preferences.map((item) =>
      item.id === 'azw3' ? { ...item, enabled: false } : item,
    );

    expect(selectBestRelease([disabled, other], configured)).toBe(other);
    expect(selectBestRelease([disabled], configured)).toBeNull();
  });

  it('skips releases the server did not mark as this book', () => {
    // Ranking ignores title and author; only book_match keeps a well-seeded book of the
    // same title by another author from winning.
    const otherAuthor = release({
      source_id: 'other',
      format: 'epub',
      seeders: 99,
      book_match: false,
    });
    const unmarked = release({ source_id: 'unmarked', format: 'epub', book_match: undefined });
    const wanted = release({ source_id: 'wanted', format: 'pdf', seeders: 1, leechers: 5 });

    expect(selectBestRelease([otherAuthor, unmarked, wanted], preferences)).toBe(wanted);
    expect(selectBestRelease([otherAuthor, unmarked], preferences)).toBeNull();
  });

  it('uses a deterministic source and source-id fallback', () => {
    const later = release({ source: 'prowlarr', source_id: 'z', format: 'epub' });
    const earlier = release({ source: 'newznab', source_id: 'a', format: 'epub' });

    expect(selectBestRelease([later, earlier], preferences)).toBe(earlier);
  });
});
