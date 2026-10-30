import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { BookActionButton } from '../components/BookActionButton';
import { SearchModeProvider } from '../contexts/SearchModeContext';

describe('BookActionButton', () => {
  it('renders primary Get and secondary Browse actions on the same row in universal mode', () => {
    const markup = renderToStaticMarkup(
      <SearchModeProvider searchMode="universal">
        <BookActionButton
          book={{ id: 'hardcover:1', title: 'Dune', author: 'Frank Herbert' }}
          buttonState={{ state: 'download', text: 'Get' }}
          onDownload={async () => undefined}
          onGetReleases={async () => undefined}
          onBrowseReleases={async () => undefined}
          fullWidth
        />
      </SearchModeProvider>,
    );

    expect(markup).toContain('class="flex flex-row');
    expect(markup).toContain('bg-sky-700');
    expect(markup).toContain('aria-label="Get Dune"');
    expect(markup).toContain('border-sky-700');
    expect(markup).toContain('aria-label="Browse releases for Dune"');
    expect(markup.indexOf('Get Dune')).toBeLessThan(markup.indexOf('Browse releases for Dune'));
  });
});
