import { describe, expect, it } from 'vitest';

import type { Book } from '../types';
import { mergeDuplicateMetadataBooks } from '../utils/metadataBookMerge';

const book = (overrides: Partial<Book>): Book => ({
  id: 'hardcover:1',
  provider: 'hardcover',
  provider_id: '1',
  title: "The Emperor's Finest",
  author: 'Sandy Mitchell',
  authors: ['Sandy Mitchell'],
  ...overrides,
});

describe('mergeDuplicateMetadataBooks', () => {
  it('merges complementary metadata while preserving the first provider identity', () => {
    const primary = book({
      preview: '/cover.jpg',
      description: undefined,
      year: undefined,
      source: 'primary-source',
      series_id: 'series-1',
      cover_aspect: undefined,
      info: { Rating: '' },
      titles_by_language: { en: '' },
      extra: { rating: '', details: { narrator: '', tags: ['classic'] } },
    });
    const duplicate = book({
      id: 'hardcover:2',
      provider_id: '2',
      source: 'secondary-source',
      source_url: 'https://hardcover.app/books/2',
      provider_display_name: 'Hardcover',
      preview: undefined,
      cover_aspect: 'portrait',
      description: 'Ciaphas Cain returns.',
      year: '2010',
      publisher: 'Black Library',
      content_type: 'ebook',
      format: 'epub',
      size: '1 MB',
      info: { Rating: '4.3' },
      titles_by_language: { en: "The Emperor's Finest" },
      extra: {
        rating: 4.3,
        details: { narrator: 'Stephen Perring', tags: ['classic', 'warhammer'] },
      },
      downloads: 42,
      username: 'reader',
      series_id: 'series-1',
      series_name: 'Ciaphas Cain',
    });

    const [merged] = mergeDuplicateMetadataBooks([], [primary, duplicate]);

    expect(merged).toMatchObject({
      id: 'hardcover:1',
      provider: 'hardcover',
      provider_id: '1',
      source: 'primary-source',
      source_url: 'https://hardcover.app/books/2',
      provider_display_name: 'Hardcover',
      preview: '/cover.jpg',
      cover_aspect: 'portrait',
      description: 'Ciaphas Cain returns.',
      year: '2010',
      publisher: 'Black Library',
      content_type: 'ebook',
      format: 'epub',
      size: '1 MB',
      extra: {
        rating: 4.3,
        details: { narrator: 'Stephen Perring', tags: ['classic', 'warhammer'] },
      },
      info: { Rating: '4.3' },
      titles_by_language: { en: "The Emperor's Finest" },
      downloads: 42,
      username: 'reader',
      series_id: 'series-1',
      series_name: 'Ciaphas Cain',
    });
  });

  it('normalizes punctuation, case, diacritics, whitespace, and author order', () => {
    const primary = book({
      title: 'Léviathan Wakes',
      author: 'James S. A. Corey, Jane Doe',
      authors: ['James S. A. Corey', 'Jane Doe'],
    });
    const duplicate = book({
      id: 'hardcover:2',
      provider_id: '2',
      title: '  leviathan—wakes ',
      author: 'Jane Doe, James S A Corey',
      authors: ['Jane Doe', 'James S A Corey'],
      year: '2011',
    });

    expect(mergeDuplicateMetadataBooks([], [primary, duplicate])).toHaveLength(1);
  });

  it('retains complementary author spellings after normalized identity matching', () => {
    const primary = book({ authors: ['Sandy Mitchell'] });
    const duplicate = book({
      id: 'hardcover:2',
      provider_id: '2',
      authors: ['Sandy-Mitchell'],
    });

    const [merged] = mergeDuplicateMetadataBooks([], [primary, duplicate]);

    expect(merged?.authors).toEqual(['Sandy Mitchell', 'Sandy-Mitchell']);
  });

  it('does not collapse records whose title or author is unknown', () => {
    const first = book({ id: 'hardcover:1', provider_id: '1', author: 'Unknown', authors: [] });
    const second = book({ id: 'hardcover:2', provider_id: '2', author: 'Unknown', authors: [] });

    expect(mergeDuplicateMetadataBooks([], [first, second])).toHaveLength(2);
  });

  it('keeps the first conflicting values and merges collections and ownership', () => {
    const primary = book({
      year: '2010',
      genres: ['Science Fiction'],
      display_fields: [{ label: 'Rating', value: '4.1', icon: 'star' }],
      info: { ISBN: 'first' },
      titles_by_language: { en: 'First title' },
      library: { ebook: 'collection' },
    });
    const duplicate = book({
      id: 'hardcover:2',
      provider_id: '2',
      year: '2011',
      genres: ['Science Fiction', 'War'],
      display_fields: [
        { label: 'Rating', value: '4.9', icon: 'star' },
        { label: 'Pages', value: '416', icon: 'book' },
      ],
      info: { ISBN: 'second', Edition: 'Paperback' },
      titles_by_language: { en: 'Second title', de: 'Der Titel' },
      library: { ebook: 'owned', audiobook: 'collection' },
    });

    const [merged] = mergeDuplicateMetadataBooks([], [primary, duplicate]);

    expect(merged?.year).toBe('2010');
    expect(merged?.genres).toEqual(['Science Fiction', 'War']);
    expect(merged?.display_fields).toEqual([
      { label: 'Rating', value: '4.1', icon: 'star' },
      { label: 'Pages', value: '416', icon: 'book' },
    ]);
    expect(merged?.info).toEqual({ ISBN: 'first', Edition: 'Paperback' });
    expect(merged?.titles_by_language).toEqual({ en: 'First title', de: 'Der Titel' });
    expect(merged?.library).toEqual({ ebook: 'owned', audiobook: 'collection' });
  });

  // Series id, name, position and count describe one series, so a duplicate from a
  // different series must not fill in the first record's missing fields.
  it('does not mix series fields from two different series', () => {
    const primary = book({ series_id: 'series-a', series_name: 'A' });
    const duplicate = book({
      id: 'hardcover:2',
      provider_id: '2',
      series_id: 'series-b',
      series_name: 'B',
      series_position: 3,
      series_count: 5,
    });

    const [merged] = mergeDuplicateMetadataBooks([], [primary, duplicate]);

    expect(merged).toMatchObject({ series_id: 'series-a', series_name: 'A' });
    expect(merged?.series_position).toBeUndefined();
    expect(merged?.series_count).toBeUndefined();
  });

  it('merges duplicates arriving on later pages into the earlier canonical record', () => {
    const existing = [book({ id: 'hardcover:1', provider_id: '1' })];
    const incoming = [book({ id: 'hardcover:2', provider_id: '2', year: '2010' })];

    const result = mergeDuplicateMetadataBooks(existing, incoming);

    expect(result).toHaveLength(1);
    expect(result[0]).toMatchObject({ id: 'hardcover:1', provider_id: '1', year: '2010' });
  });
});
