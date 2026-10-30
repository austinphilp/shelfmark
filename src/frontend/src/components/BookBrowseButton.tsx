import type { CSSProperties } from 'react';

import type { Book } from '../types';

type ButtonSize = 'sm' | 'md';
type ButtonVariant = 'default' | 'icon';

interface BookBrowseButtonProps {
  book: Book;
  onBrowse: (book: Book) => void;
  isLoading?: boolean;
  disabled?: boolean;
  size?: ButtonSize;
  variant?: ButtonVariant;
  fullWidth?: boolean;
  className?: string;
  style?: CSSProperties;
}

const sizeClasses: Record<ButtonSize, string> = {
  sm: 'px-2.5 py-1.5 text-xs',
  md: 'px-4 py-2.5 text-sm',
};

const iconSizeClasses: Record<ButtonSize, string> = { sm: 'p-1.5', md: 'p-1.5 sm:p-2' };
const iconSizes: Record<ButtonSize, string> = { sm: 'h-3.5 w-3.5', md: 'h-4 w-4 sm:h-5 sm:w-5' };

export function BookBrowseButton({
  book,
  onBrowse,
  isLoading = false,
  disabled = false,
  size = 'md',
  variant = 'default',
  fullWidth = false,
  className = '',
  style,
}: BookBrowseButtonProps) {
  const isIcon = variant === 'icon';
  const sizeClass = isIcon ? iconSizeClasses[size] : sizeClasses[size];
  const stateClasses = isIcon
    ? 'hover-action text-gray-600 dark:text-gray-200'
    : 'border border-sky-700 bg-transparent text-sky-700 hover:bg-sky-50 dark:border-sky-400 dark:text-sky-300 dark:hover:bg-sky-950/40';

  return (
    <button
      type="button"
      className={`${isIcon ? 'flex rounded-full' : 'inline-flex rounded-sm'} ${fullWidth ? 'w-full' : ''} items-center justify-center gap-1.5 transition-all duration-200 focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2 focus-visible:outline-hidden disabled:cursor-not-allowed disabled:opacity-60 ${sizeClass} ${stateClasses} ${className}`.trim()}
      onClick={() => onBrowse(book)}
      disabled={disabled || isLoading}
      style={style}
      aria-label={`Browse releases for ${book.title}`}
    >
      {isLoading ? (
        <span
          className={`${iconSizes[size]} animate-spin rounded-full border-2 border-current border-t-transparent`}
        />
      ) : (
        <svg className={iconSizes[size]} fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="m21 21-4.35-4.35m1.35-5.65a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z"
          />
        </svg>
      )}
      {!isIcon && <span>{isLoading ? 'Loading' : 'Browse'}</span>}
    </button>
  );
}
