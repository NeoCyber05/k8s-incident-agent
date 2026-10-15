import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Maximize2, Minimize2, X } from 'lucide-react';

function canRestoreFocus(element: Element | null): element is HTMLElement | SVGElement {
  return (element instanceof HTMLElement || element instanceof SVGElement) && typeof element.focus === 'function';
}

interface FocusOrigin {
  element: HTMLElement | SVGElement;
  graph?: { root: Element; selector: string; id: string };
}

function captureOrigin(element: Element | null): FocusOrigin | null {
  if (!canRestoreFocus(element) || element === document.body) return null;
  const id = element.getAttribute('data-id');
  const selector = element.matches('.react-flow__edge') ? '.react-flow__edge[data-id][tabindex]'
    : element.matches('.react-flow__node') ? '.react-flow__node[data-id][tabindex]' : null;
  const root = selector ? element.closest('.react-flow') : null;
  return { element, graph: root && selector && id ? { root, selector, id } : undefined };
}

function resolveOrigin(origin: FocusOrigin | null): HTMLElement | SVGElement | null {
  if (!origin) return null;
  if (origin.element.isConnected) return origin.element;
  const graph = origin.graph;
  if (!graph?.root.isConnected) return null;
  // React Flow can replace an SVG edge while selection changes. Resolve only
  // inside its original graph, comparing IDs literally (they may contain JSON).
  const replacement = Array.from(graph.root.querySelectorAll(graph.selector))
    .find(element => element.getAttribute('data-id') === graph.id);
  return replacement && canRestoreFocus(replacement) ? replacement : null;
}

// Ported from versus-incident PeekPanel (MIT); see ./versus-incident.LICENSE.
// Non-modal drawer keeps the page behind interactive for selecting another item.
export function PeekPanel({
  open,
  onClose,
  title,
  eyebrow,
  ariaLabel,
  children,
  focusKey,
  scrollKey,
  expandable = true,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  eyebrow?: ReactNode;
  ariaLabel: string;
  children: ReactNode;
  focusKey?: string;
  scrollKey?: string;
  expandable?: boolean;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const triggerRef = useRef<FocusOrigin | null>(null);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    if (!open) {
      setExpanded(false);
      return;
    }
    triggerRef.current = captureOrigin(document.activeElement);
    return () => {
      const active = document.activeElement;
      // Keep focus if a newer page control or drawer already owns it.
      if (active && active !== document.body && !panelRef.current?.contains(active)) return;
      resolveOrigin(triggerRef.current)?.focus();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const active = document.activeElement;
    // A fresh selection may come from the page while this non-modal drawer stays open.
    // Links inside the drawer retain the last external origin for closing.
    if (canRestoreFocus(active) && active !== document.body && !panelRef.current?.contains(active)) {
      triggerRef.current = captureOrigin(active);
    }
    closeRef.current?.focus();
  }, [open, focusKey]);

  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = 0;
  }, [scrollKey]);

  if (!open) return null;
  return (
    <aside
      ref={panelRef}
      className="ui-peek"
      data-expanded={expanded}
      role="complementary"
      aria-label={ariaLabel}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation();
          onClose();
        }
      }}
    >
      <header className="ui-peek-head">
        <div className="ui-peek-title">
          {eyebrow && <span>{eyebrow}</span>}
          <h2>{title}</h2>
        </div>
        {expandable && (
          <button type="button" aria-label={expanded ? 'Thu nhỏ' : 'Mở rộng'} aria-pressed={expanded} onClick={() => setExpanded((value) => !value)}>
            {expanded ? <Minimize2 size={15} aria-hidden="true" /> : <Maximize2 size={15} aria-hidden="true" />}
          </button>
        )}
        <button ref={closeRef} type="button" aria-label="Đóng chi tiết" onClick={onClose}>
          <X size={16} aria-hidden="true" />
        </button>
      </header>
      <div ref={bodyRef} className="ui-peek-body">{children}</div>
    </aside>
  );
}
