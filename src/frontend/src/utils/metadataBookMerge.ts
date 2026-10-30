import type { Book, DisplayField, LibraryHolding, LibraryOwnership } from '../types';

function normalizeIdentityText(value: string): string {
  return value
    .normalize('NFKD')
    .replace(/\p{M}+/gu, '')
    .toLocaleLowerCase()
    .replace(/[\p{P}\p{S}\p{Z}]+/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function normalizeAuthors(authors: string[]): string[] {
  return Array.from(
    new Set(
      authors
        .map((author) => normalizeIdentityText(author))
        .filter((author) => author && author !== 'unknown' && author !== 'unknown author'),
    ),
  ).toSorted();
}

function getNormalizedAuthors(book: Book): string[] {
  const displayedAuthors = normalizeAuthors(book.author.split(','));
  return displayedAuthors.length > 0 ? displayedAuthors : normalizeAuthors(book.authors ?? []);
}

function getMergeKey(book: Book): string {
  const title = normalizeIdentityText(book.title);
  const authors = getNormalizedAuthors(book);
  if (!title || title === 'unknown' || authors.length === 0) {
    return `id:${book.id}`;
  }
  return `metadata:${title}\0${authors.join('\0')}`;
}

function hasText(value: string | undefined): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function mergeUniqueStrings(primary: string[] | undefined, secondary: string[] | undefined) {
  const merged = Array.from(new Set([...(primary ?? []), ...(secondary ?? [])]));
  return merged.length > 0 ? merged : undefined;
}

function mergeDisplayFields(
  primary: DisplayField[] | undefined,
  secondary: DisplayField[] | undefined,
): DisplayField[] | undefined {
  const merged = [...(primary ?? [])];
  const indexes = new Map(
    merged.map((field, index) => [`${field.icon ?? ''}\0${field.label}`, index]),
  );
  for (const field of secondary ?? []) {
    const key = `${field.icon ?? ''}\0${field.label}`;
    const existingIndex = indexes.get(key);
    if (existingIndex === undefined) {
      indexes.set(key, merged.length);
      merged.push(field);
    } else if (isMissingValue(merged[existingIndex]?.value) && !isMissingValue(field.value)) {
      merged[existingIndex] = field;
    }
  }
  return merged.length > 0 ? merged : undefined;
}

const holdingStrength: Record<LibraryHolding, number> = { collection: 1, owned: 2 };

function strongestHolding(
  primary: LibraryHolding | null | undefined,
  secondary: LibraryHolding | null | undefined,
): LibraryHolding | null | undefined {
  if (!primary) return secondary;
  if (!secondary) return primary;
  return holdingStrength[primary] >= holdingStrength[secondary] ? primary : secondary;
}

function mergeLibrary(
  primary: LibraryOwnership | undefined,
  secondary: LibraryOwnership | undefined,
): LibraryOwnership | undefined {
  if (!primary && !secondary) return undefined;
  return {
    ebook: strongestHolding(primary?.ebook, secondary?.ebook),
    audiobook: strongestHolding(primary?.audiobook, secondary?.audiobook),
  };
}

function mergeOptionalRecord<T>(
  primary: Record<string, T> | undefined,
  secondary: Record<string, T> | undefined,
): Record<string, T> | undefined {
  if (!primary && !secondary) return undefined;
  const merged = { ...secondary, ...primary };
  for (const key of Object.keys(secondary ?? {})) {
    const secondaryValue = secondary?.[key];
    if (
      secondaryValue !== undefined &&
      isMissingValue(primary?.[key]) &&
      !isMissingValue(secondaryValue)
    ) {
      merged[key] = secondaryValue;
    }
  }
  return merged;
}

function isUnknownRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isUnknownArray(value: unknown): value is unknown[] {
  return Array.isArray(value);
}

function mergeUnknownValue(primary: unknown, secondary: unknown): unknown {
  if (isMissingValue(primary)) return secondary;
  if (isUnknownArray(primary) && isUnknownArray(secondary)) {
    return Array.from(new Set([...primary, ...secondary]));
  }
  if (isUnknownRecord(primary) && isUnknownRecord(secondary)) {
    return mergeUnknownRecords(primary, secondary);
  }
  return primary;
}

function mergeUnknownRecords(
  primary: Record<string, unknown> | undefined,
  secondary: Record<string, unknown> | undefined,
): Record<string, unknown> | undefined {
  if (!primary && !secondary) return undefined;
  const merged = { ...secondary, ...primary };
  for (const [key, secondaryValue] of Object.entries(secondary ?? {})) {
    merged[key] = mergeUnknownValue(primary?.[key], secondaryValue);
  }
  return merged;
}

function isMissingValue(value: unknown): boolean {
  return (
    value === undefined ||
    value === null ||
    (typeof value === 'string' && value.trim().length === 0) ||
    (Array.isArray(value) && value.length === 0)
  );
}

function preferPresent<T>(primary: T, secondary: T): T {
  return isMissingValue(primary) && !isMissingValue(secondary) ? secondary : primary;
}

function mergeBook(primary: Book, secondary: Book): Book {
  const useSecondaryCover = !hasText(primary.preview) && hasText(secondary.preview);

  return {
    ...primary,
    request_id: preferPresent(primary.request_id, secondary.request_id),
    year: preferPresent(primary.year, secondary.year),
    language: preferPresent(primary.language, secondary.language),
    format: preferPresent(primary.format, secondary.format),
    size: preferPresent(primary.size, secondary.size),
    preview: useSecondaryCover ? secondary.preview : primary.preview,
    cover_aspect: useSecondaryCover
      ? secondary.cover_aspect
      : preferPresent(primary.cover_aspect, secondary.cover_aspect),
    publisher: preferPresent(primary.publisher, secondary.publisher),
    description: preferPresent(primary.description, secondary.description),
    download_path: preferPresent(primary.download_path, secondary.download_path),
    progress: preferPresent(primary.progress, secondary.progress),
    status_message: preferPresent(primary.status_message, secondary.status_message),
    added_time: preferPresent(primary.added_time, secondary.added_time),
    content_type: preferPresent(primary.content_type, secondary.content_type),
    source_display_name: preferPresent(primary.source_display_name, secondary.source_display_name),
    provider_display_name: preferPresent(
      primary.provider_display_name,
      secondary.provider_display_name,
    ),
    isbn_10: preferPresent(primary.isbn_10, secondary.isbn_10),
    isbn_13: preferPresent(primary.isbn_13, secondary.isbn_13),
    source_url: preferPresent(primary.source_url, secondary.source_url),
    series_id: preferPresent(primary.series_id, secondary.series_id),
    series_name: preferPresent(primary.series_name, secondary.series_name),
    series_position: preferPresent(primary.series_position, secondary.series_position),
    series_count: preferPresent(primary.series_count, secondary.series_count),
    subtitle: preferPresent(primary.subtitle, secondary.subtitle),
    search_title: preferPresent(primary.search_title, secondary.search_title),
    search_author: preferPresent(primary.search_author, secondary.search_author),
    authors: mergeUniqueStrings(primary.authors, secondary.authors),
    username: preferPresent(primary.username, secondary.username),
    retry_available: preferPresent(primary.retry_available, secondary.retry_available),
    downloads: preferPresent(primary.downloads, secondary.downloads),
    genres: mergeUniqueStrings(primary.genres, secondary.genres),
    titles_by_language: mergeOptionalRecord(
      primary.titles_by_language,
      secondary.titles_by_language,
    ),
    display_fields: mergeDisplayFields(primary.display_fields, secondary.display_fields),
    info: mergeOptionalRecord(primary.info, secondary.info),
    extra: mergeUnknownRecords(primary.extra, secondary.extra),
    library: mergeLibrary(primary.library, secondary.library),
  };
}

/**
 * Collapse metadata editions with the same normalized title and authors.
 * The first record owns provider identity and all conflicting non-empty values.
 */
export function mergeDuplicateMetadataBooks(existing: Book[], incoming: Book[]): Book[] {
  const merged = [...existing];
  const indexByKey = new Map(merged.map((book, index) => [getMergeKey(book), index]));

  for (const book of incoming) {
    const key = getMergeKey(book);
    const existingIndex = indexByKey.get(key);
    if (existingIndex === undefined) {
      indexByKey.set(key, merged.length);
      merged.push(book);
      continue;
    }

    const current = merged[existingIndex];
    if (current) {
      merged[existingIndex] = mergeBook(current, book);
    }
  }

  return merged;
}
