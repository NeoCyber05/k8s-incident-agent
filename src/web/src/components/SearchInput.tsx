import { useEffect, useRef } from 'react';
import { Search, X } from 'lucide-react';

// Ported from versus-incident (MIT); see ./versus-incident.LICENSE.
// Controlled search field with a slash shortcut and Escape-to-clear behavior.
export function SearchInput({
  value,
  onChange,
  placeholder,
  ariaLabel,
  shortcut = true,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  ariaLabel?: string;
  shortcut?: boolean;
}) {
  const ref = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!shortcut) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target;
      if (!(target instanceof Element)) return;
      const inEditable = (target instanceof HTMLElement && target.isContentEditable)
        || target.closest('[contenteditable]:not([contenteditable="false"])')
        || target.closest('[role="textbox"]')
        || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName.toUpperCase());
      if (inEditable) return;
      event.preventDefault();
      ref.current?.focus();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [shortcut]);

  return (
    <div className="ui-search">
      <Search size={13} aria-hidden="true" />
      <input
        ref={ref}
        aria-label={ariaLabel ?? placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && value) {
            event.stopPropagation();
            onChange('');
          }
        }}
      />
      {value ? (
        <button type="button" aria-label="Xoá tìm kiếm" onClick={() => { onChange(''); ref.current?.focus(); }}>
          <X size={12} aria-hidden="true" />
        </button>
      ) : (
        shortcut && <kbd aria-hidden="true">/</kbd>
      )}
    </div>
  );
}
