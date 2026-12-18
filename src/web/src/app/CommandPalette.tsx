import React, { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { CornerDownLeft, Search } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { navigationGroups } from './navigation';

interface CommandPaletteProps { isOpen: boolean; onClose: () => void; }

const entries = navigationGroups.flatMap((group) => group.items.map((item) => ({ ...item, group: group.label })));

// Accent-insensitive match so "dinh dang" finds "Định dạng log".
export const foldSearchText = (text: string) => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').replace(/đ/gi, 'd').toLowerCase();

export const CommandPalette: React.FC<CommandPaletteProps> = ({ isOpen, onClose }) => {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();

  const results = useMemo(() => {
    const needle = foldSearchText(query.trim());
    return needle ? entries.filter((entry) => foldSearchText(`${entry.label} ${entry.group}`).includes(needle)) : entries;
  }, [query]);

  useLayoutEffect(() => {
    if (!isOpen) return undefined;
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setQuery('');
    setActive(0);
    inputRef.current?.focus();
    return () => previouslyFocused?.focus();
  }, [isOpen]);

  if (!isOpen) return null;

  const go = (to: string) => { onClose(); navigate(to); };
  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Escape') { event.preventDefault(); onClose(); return; }
    if (!results.length) return;
    if (event.key === 'ArrowDown') { event.preventDefault(); setActive((index) => (index + 1) % results.length); }
    if (event.key === 'ArrowUp') { event.preventDefault(); setActive((index) => (index - 1 + results.length) % results.length); }
    if (event.key === 'Enter') { event.preventDefault(); go(results[Math.min(active, results.length - 1)].to); }
  };

  return <div className="command-layer">
    <button className="command-backdrop" type="button" tabIndex={-1} onClick={onClose} aria-label="Đóng bảng lệnh" />
    <div className="command-palette" role="dialog" aria-modal="true" aria-label="Chuyển nhanh tới trang" onKeyDown={onKeyDown}>
      <label className="command-input"><Search size={17} aria-hidden="true" />
        <input ref={inputRef} value={query} onChange={(event) => { setQuery(event.target.value); setActive(0); }} placeholder="Tìm trang, ví dụ: runbooks, topology…" role="combobox" aria-expanded="true" aria-controls="command-results" aria-activedescendant={results.length ? `command-option-${active}` : undefined} aria-label="Tìm trang" />
        <kbd>Esc</kbd>
      </label>
      <ul className="command-results" id="command-results" role="listbox" aria-label="Kết quả">
        {results.length === 0 ? <li className="command-empty">Không có trang nào khớp “{query}”</li> : results.map((entry, index) => {
          const Icon = entry.icon;
          const showGroup = index === 0 || results[index - 1].group !== entry.group;
          return <React.Fragment key={entry.to}>
            {showGroup ? <li className="command-group" role="presentation">{entry.group}</li> : null}
            <li id={`command-option-${index}`} className="command-option" role="option" aria-selected={index === active} onMouseMove={() => setActive(index)} onClick={() => go(entry.to)}>
              <Icon size={16} aria-hidden="true" /><span>{entry.label}</span>{index === active ? <CornerDownLeft className="command-enter" size={14} aria-hidden="true" /> : null}
            </li>
          </React.Fragment>;
        })}
      </ul>
      <div className="command-footer" aria-hidden="true"><span><kbd>↑</kbd><kbd>↓</kbd> chọn</span><span><kbd>Enter</kbd> mở</span><span><kbd>Ctrl</kbd><kbd>K</kbd> bật/tắt</span></div>
    </div>
  </div>;
};
