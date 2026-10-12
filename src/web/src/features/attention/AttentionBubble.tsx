import { useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { AlertTriangle, BellRing, Check, X } from 'lucide-react';
import { useAttention, type AttentionToast } from './AttentionProvider';
import { attentionLabel, type AttentionItem } from './attentionModel';
import './attention.css';

export const TOAST_DURATION_MS = 8_000;
export const PANEL_LIMIT = 6;

const toneOf = (item: AttentionItem) => (item.predictive ? 'predictive' : 'real');
const domainLabel = (item: AttentionItem) => (item.domain === 'its' ? 'ITS' : 'Dịch vụ');

function toastHeading(toast: AttentionToast) {
  if (toast.kind === 'escalated') return 'Dự báo đã thành sự cố';
  if (toast.item.predictive) return 'Cảnh báo sớm';
  return `Sự cố · ${toast.item.severity.toUpperCase()}`;
}

function AttentionToastCard({ toast, onDismiss }: { toast: AttentionToast; onDismiss: (key: string) => void }) {
  useEffect(() => {
    const timer = window.setTimeout(() => onDismiss(toast.key), TOAST_DURATION_MS);
    return () => window.clearTimeout(timer);
  }, [toast.key, onDismiss]);

  const critical = !toast.item.predictive && toast.item.severity === 'critical';
  const Icon = toast.item.predictive ? AlertTriangle : BellRing;
  return (
    <div className="attention-toast" data-tone={toneOf(toast.item)} role={critical ? 'alert' : 'status'}>
      <div className="attention-toast-heading">
        <Icon size={14} aria-hidden="true" />
        <strong>{toastHeading(toast)}</strong>
        <span>{domainLabel(toast.item)}</span>
      </div>
      <p>{toast.item.title}</p>
      <div className="attention-toast-actions">
        <Link to={`/incidents/${toast.item.id}`} onClick={() => onDismiss(toast.key)}>Xem</Link>
        <button type="button" aria-label="Đóng thông báo" onClick={() => onDismiss(toast.key)}>
          <X size={14} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

function AttentionPanel({ items }: { items: AttentionItem[] }) {
  const visible = items.slice(0, PANEL_LIMIT);
  return (
    <section className="attention-panel" aria-label="Sự cố đang mở">
      <header>
        <strong>Sự cố đang mở</strong>
        <span>{items.length}</span>
      </header>
      {visible.length === 0 ? (
        <p className="attention-panel-empty">Không có sự cố đang mở.</p>
      ) : (
        <ul>
          {visible.map((item) => (
            <li key={item.id}>
              <Link to={`/incidents/${item.id}`} data-tone={toneOf(item)}>
                <i aria-hidden="true" />
                <span className="attention-panel-title">{item.title}</span>
                <span className="attention-tag">{domainLabel(item)}</span>
                {item.predictive ? <span className="attention-tag is-predictive">Cảnh báo sớm</span> : null}
              </Link>
            </li>
          ))}
        </ul>
      )}
      <footer>
        <Link to="/">Xem tất cả</Link>
      </footer>
    </section>
  );
}

export function AttentionBubble() {
  const attention = useAttention();
  const { pathname } = useLocation();
  const [isOpen, setIsOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setIsOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setIsOpen(false);
    };
    const closeOnOutside = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setIsOpen(false);
    };
    window.addEventListener('keydown', closeOnEscape);
    document.addEventListener('mousedown', closeOnOutside);
    return () => {
      window.removeEventListener('keydown', closeOnEscape);
      document.removeEventListener('mousedown', closeOnOutside);
    };
  }, [isOpen]);

  if (!attention) return null;
  const { summary, isError, toasts, dismissToast } = attention;
  const real = summary?.total.real ?? 0;
  const predictive = summary?.total.predictive ?? 0;
  const tone = isError ? 'error' : real > 0 ? 'real' : predictive > 0 ? 'predictive' : 'clear';
  const label = isError ? 'Không tải được sự cố' : attentionLabel({ real, predictive });

  return (
    <div className={`attention-root${pathname.startsWith('/assistant') ? ' is-lifted' : ''}`} ref={rootRef}>
      <div className="attention-toasts">
        {toasts.map((toast) => (
          <AttentionToastCard key={toast.key} toast={toast} onDismiss={dismissToast} />
        ))}
      </div>
      {isOpen ? <AttentionPanel items={summary?.items ?? []} /> : null}
      <button
        type="button"
        className="attention-bubble"
        data-tone={tone}
        aria-label={`${label}. Mở danh sách sự cố`}
        aria-expanded={isOpen}
        title={label}
        onClick={() => setIsOpen((open) => !open)}
      >
        {tone === 'clear' ? <Check size={20} aria-hidden="true" /> : null}
        {tone === 'error' ? <AlertTriangle size={20} aria-hidden="true" /> : null}
        {tone === 'real' || tone === 'predictive' ? (
          <span className="attention-bubble-counts" aria-hidden="true">
            {real > 0 ? <b>{real}</b> : null}
            {predictive > 0 ? <i>▲{predictive}</i> : null}
          </span>
        ) : null}
      </button>
    </div>
  );
}
