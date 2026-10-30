import type { CSSProperties } from 'react';
import { useState } from 'react';

import { useSearchMode } from '../contexts/SearchModeContext';
import type { Book, ButtonStateInfo } from '../types';
import { BookBrowseButton } from './BookBrowseButton';
import { BookDownloadButton } from './BookDownloadButton';
import { BookGetButton } from './BookGetButton';

type ButtonSize = 'sm' | 'md';
type ButtonVariant = 'default' | 'icon';

interface BookActionButtonProps {
  book: Book;
  buttonState: ButtonStateInfo;
  onDownload: (book: Book) => Promise<void>;
  onGetReleases: (book: Book) => Promise<void>;
  onBrowseReleases: (book: Book) => Promise<void>;
  size?: ButtonSize;
  variant?: ButtonVariant;
  fullWidth?: boolean;
  className?: string;
  style?: CSSProperties;
}

export function BookActionButton({
  book,
  buttonState,
  onDownload,
  onGetReleases,
  onBrowseReleases,
  size,
  variant = 'default',
  fullWidth,
  className,
  style,
}: BookActionButtonProps) {
  const { searchMode } = useSearchMode();
  const [activeAction, setActiveAction] = useState<'get' | 'browse' | null>(null);

  const runAction = async (action: 'get' | 'browse', callback: () => Promise<void>) => {
    if (activeAction) return;
    setActiveAction(action);
    try {
      await callback();
    } catch {
      // App-level action handlers own user-visible error reporting.
    } finally {
      setActiveAction(null);
    }
  };

  if (searchMode === 'universal') {
    return (
      <div
        className={`flex flex-row gap-1.5 ${fullWidth ? 'w-full' : ''} ${className}`.trim()}
        style={style}
      >
        <BookGetButton
          book={book}
          onGetReleases={() => {
            void runAction('get', () => onGetReleases(book));
          }}
          buttonState={buttonState}
          isLoading={activeAction === 'get'}
          disabled={activeAction === 'browse'}
          size={size}
          variant={variant}
          fullWidth={fullWidth}
          className={fullWidth ? 'flex-1' : ''}
        />
        <BookBrowseButton
          book={book}
          onBrowse={() => {
            void runAction('browse', () => onBrowseReleases(book));
          }}
          isLoading={activeAction === 'browse'}
          disabled={activeAction !== null}
          size={size}
          variant={variant}
          fullWidth={fullWidth}
          className={fullWidth ? 'flex-1' : ''}
        />
      </div>
    );
  }

  return (
    <BookDownloadButton
      buttonState={buttonState}
      onDownload={() => onDownload(book)}
      size={size}
      variant={variant === 'default' ? 'primary' : 'icon'}
      fullWidth={fullWidth}
      className={className}
      style={style}
      ariaLabel={buttonState.text}
    />
  );
}
