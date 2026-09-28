import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  Loader2,
  MessageSquare,
  Plus,
  Search,
  X,
} from 'lucide-react';
import type { ChatSessionSummary } from './sessionTypes';

export interface SessionRailProps {
  sessions: ChatSessionSummary[];
  activeSessionId?: string;
  onSelectSession: (session: ChatSessionSummary) => void;
  onNewSession: () => void;
  onArchiveSession?: (sessionId: string) => void;
  isCreating?: boolean;
  collapsed?: boolean;
  hasMore?: boolean;
  isLoadingMore?: boolean;
  onLoadMore?: () => void;
  /** Injectable clock so recency grouping is deterministic in tests. */
  now?: Date;
}

// Long lists stay scannable: each group previews a few rows and expands on demand.
const PREVIEW_LIMIT = 8;
const DAY_MS = 86_400_000;

type RecencyBucket = 'Hôm nay' | 'Hôm qua' | '7 ngày qua' | 'Cũ hơn';
const BUCKET_ORDER: RecencyBucket[] = ['Hôm nay', 'Hôm qua', '7 ngày qua', 'Cũ hơn'];

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

function recencyBucket(iso: string, now: Date): RecencyBucket {
  const dayDiff = Math.round((startOfDay(now) - startOfDay(new Date(iso))) / DAY_MS);
  if (dayDiff <= 0) return 'Hôm nay';
  if (dayDiff === 1) return 'Hôm qua';
  if (dayDiff < 7) return '7 ngày qua';
  return 'Cũ hơn';
}

function activityLabel(iso: string, now: Date): string {
  const date = new Date(iso);
  if (startOfDay(date) === startOfDay(now)) {
    return date.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
  }
  // Built by hand: ICU data differs between Node and browsers (01-08 vs 01/08).
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}`;
}

function scopeLabel(session: ChatSessionSummary): string {
  if (session.scope.type === 'TARGET') return session.scope.target_id;
  if (session.scope.type === 'LAB_SCENARIO') return session.scope.scenario_id;
  return 'Hệ thống';
}

function byRecentActivity(a: ChatSessionSummary, b: ChatSessionSummary): number {
  return new Date(b.last_activity_at).getTime() - new Date(a.last_activity_at).getTime();
}

function previewSessions(
  sessions: ChatSessionSummary[],
  expanded: boolean,
  activeSessionId: string | undefined,
): ChatSessionSummary[] {
  if (expanded || sessions.length <= PREVIEW_LIMIT) return sessions;
  // Never hide the session the operator is looking at.
  return sessions.filter((s, index) => index < PREVIEW_LIMIT || s.id === activeSessionId);
}

interface SessionRowProps {
  session: ChatSessionSummary;
  active: boolean;
  now: Date;
  onSelect: (session: ChatSessionSummary) => void;
  onArchive?: (sessionId: string) => void;
}

const SessionRow: React.FC<SessionRowProps> = ({ session, active, now, onSelect, onArchive }) => {
  const Icon =
    session.kind === 'INCIDENT' ? (session.status === 'CLOSED' ? CircleCheck : AlertTriangle) : MessageSquare;
  const iconClass =
    session.kind === 'INCIDENT' ? (session.status === 'CLOSED' ? 'closed-icon' : 'incident-icon') : 'adhoc-icon';
  return (
    <li className="assistant-session-item">
      <div
        role="button"
        tabIndex={0}
        className={`assistant-session-card ${active ? 'active' : ''}`}
        onClick={() => onSelect(session)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onSelect(session);
          }
        }}
        aria-current={active ? 'page' : undefined}
      >
        <div className="assistant-session-card-header">
          <Icon size={14} className={iconClass} />
          <span className="assistant-session-title" title={session.title}>
            {session.title}
          </span>
          {onArchive ? (
            <button
              type="button"
              className="assistant-archive-btn"
              title="Lưu trữ"
              aria-label={`Lưu trữ phiên ${session.title}`}
              onClick={(e) => {
                e.stopPropagation();
                onArchive(session.id);
              }}
            >
              <Archive size={12} />
            </button>
          ) : null}
        </div>
        <div className="assistant-session-meta">
          <span className="assistant-scope-tag">{scopeLabel(session)}</span>
          <time className="assistant-time-text" dateTime={session.last_activity_at}>
            {activityLabel(session.last_activity_at, now)}
          </time>
        </div>
      </div>
    </li>
  );
};

interface ExpandToggleProps {
  hidden: number;
  expanded: boolean;
  onToggle: () => void;
}

const ExpandToggle: React.FC<ExpandToggleProps> = ({ hidden, expanded, onToggle }) =>
  hidden > 0 || expanded ? (
    <button type="button" className="assistant-rail-more" onClick={onToggle}>
      {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
      <span>{expanded ? 'Thu gọn' : `Xem thêm ${hidden} phiên`}</span>
    </button>
  ) : null;

export const SessionRail: React.FC<SessionRailProps> = ({
  sessions,
  activeSessionId,
  onSelectSession,
  onNewSession,
  onArchiveSession,
  isCreating = false,
  collapsed = false,
  hasMore = false,
  isLoadingMore = false,
  onLoadMore,
  now: nowProp,
}) => {
  const [query, setQuery] = useState('');
  const [expandedIncidents, setExpandedIncidents] = useState(false);
  const [expandedAdhoc, setExpandedAdhoc] = useState(false);
  const [showClosed, setShowClosed] = useState(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const now = nowProp ?? new Date();

  const folded = query.trim().toLocaleLowerCase('vi');
  const searching = folded.length > 0;

  const { openIncidents, closedIncidents, adhocSessions } = useMemo(() => {
    const matches = (s: ChatSessionSummary) =>
      !folded ||
      s.title.toLocaleLowerCase('vi').includes(folded) ||
      scopeLabel(s).toLocaleLowerCase('vi').includes(folded);
    const visible = sessions.filter(matches).sort(byRecentActivity);
    return {
      openIncidents: visible.filter((s) => s.kind === 'INCIDENT' && s.status !== 'CLOSED'),
      closedIncidents: visible.filter((s) => s.kind === 'INCIDENT' && s.status === 'CLOSED'),
      adhocSessions: visible.filter((s) => s.kind === 'ADHOC' && s.status !== 'ARCHIVED'),
    };
  }, [sessions, folded]);

  const unassignedCount = openIncidents.filter((s) => !s.has_operator_activity).length;

  const shownIncidents = previewSessions(openIncidents, expandedIncidents || searching, activeSessionId);
  const shownAdhoc = previewSessions(adhocSessions, expandedAdhoc || searching, activeSessionId);
  const closedOpen = showClosed || searching || closedIncidents.some((s) => s.id === activeSessionId);

  const adhocBuckets = BUCKET_ORDER.map((bucket) => ({
    bucket,
    items: shownAdhoc.filter((s) => recencyBucket(s.last_activity_at, now) === bucket),
  })).filter((group) => group.items.length > 0);

  // Bring the selected session into view when it changes (e.g. deep link from Lab).
  useEffect(() => {
    const activeRow = scrollRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
    activeRow?.scrollIntoView?.({ block: 'nearest' });
  }, [activeSessionId]);

  const row = (s: ChatSessionSummary, archivable: boolean) => (
    <SessionRow
      key={s.id}
      session={s}
      active={s.id === activeSessionId}
      now={now}
      onSelect={onSelectSession}
      onArchive={archivable ? onArchiveSession : undefined}
    />
  );

  return (
    <nav
      className={`assistant-session-rail ${collapsed ? 'collapsed' : ''}`}
      aria-label="Danh sách phiên làm việc"
    >
      <div className="assistant-rail-header">
        <button
          type="button"
          className="assistant-new-session-btn"
          onClick={onNewSession}
          disabled={isCreating}
        >
          <Plus size={16} />
          <span>Cuộc hội thoại mới</span>
        </button>
        <label className="assistant-rail-search">
          <Search size={13} aria-hidden="true" />
          <input
            type="search"
            aria-label="Tìm phiên"
            placeholder="Tìm theo tên hoặc đối tượng…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query ? (
            <button type="button" aria-label="Xóa tìm kiếm" onClick={() => setQuery('')}>
              <X size={12} />
            </button>
          ) : null}
        </label>
      </div>

      <div className="assistant-rail-scroll" ref={scrollRef}>
        <section className="assistant-rail-group" aria-labelledby="incident-group-heading">
          <div className="assistant-group-header">
            <h3 id="incident-group-heading" className="assistant-group-title">
              Đang xử lý
            </h3>
            {unassignedCount > 0 ? (
              <span className="assistant-unassigned-badge">Chưa tiếp nhận · {unassignedCount}</span>
            ) : null}
          </div>
          <ul className="assistant-session-list" role="list">
            {shownIncidents.length === 0 ? (
              <li className="assistant-empty-group-text">
                {searching ? 'Không có sự cố phù hợp' : 'Không có sự cố nào đang mở'}
              </li>
            ) : (
              shownIncidents.map((s) => row(s, false))
            )}
          </ul>
          {!searching ? (
            <ExpandToggle
              hidden={openIncidents.length - shownIncidents.length}
              expanded={expandedIncidents}
              onToggle={() => setExpandedIncidents((v) => !v)}
            />
          ) : null}
        </section>

        <section className="assistant-rail-group" aria-labelledby="adhoc-group-heading">
          <div className="assistant-group-header">
            <h3 id="adhoc-group-heading" className="assistant-group-title">
              Điều tra riêng
            </h3>
            {adhocSessions.length > 0 ? (
              <span className="assistant-group-count">{adhocSessions.length}</span>
            ) : null}
          </div>
          {adhocBuckets.length === 0 ? (
            <ul className="assistant-session-list" role="list">
              <li className="assistant-empty-group-text">
                {searching ? 'Không có phiên phù hợp' : 'Chưa có phiên điều tra riêng'}
              </li>
            </ul>
          ) : (
            adhocBuckets.map(({ bucket, items }) => (
              <div key={bucket} className="assistant-rail-bucket">
                <h4 className="assistant-bucket-title">{bucket}</h4>
                <ul className="assistant-session-list" role="list">
                  {items.map((s) => row(s, true))}
                </ul>
              </div>
            ))
          )}
          {!searching ? (
            <ExpandToggle
              hidden={adhocSessions.length - shownAdhoc.length}
              expanded={expandedAdhoc}
              onToggle={() => setExpandedAdhoc((v) => !v)}
            />
          ) : null}
        </section>

        {closedIncidents.length > 0 ? (
          <section className="assistant-rail-group" aria-labelledby="closed-group-heading">
            <h3 id="closed-group-heading" className="assistant-group-title assistant-group-toggle-heading">
              <button
                type="button"
                className="assistant-group-toggle"
                aria-expanded={closedOpen}
                onClick={() => setShowClosed((v) => !v)}
              >
                {closedOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                <span>Sự cố đã đóng</span>
                <span className="assistant-group-count">{closedIncidents.length}</span>
              </button>
            </h3>
            {closedOpen ? (
              <ul className="assistant-session-list" role="list">
                {closedIncidents.map((s) => row(s, false))}
              </ul>
            ) : null}
          </section>
        ) : null}

        {hasMore && onLoadMore ? (
          <button
            type="button"
            className="assistant-rail-load-more"
            onClick={onLoadMore}
            disabled={isLoadingMore}
          >
            {isLoadingMore ? <Loader2 size={13} className="is-spinning" /> : null}
            <span>{isLoadingMore ? 'Đang tải…' : 'Tải thêm phiên cũ hơn'}</span>
          </button>
        ) : null}
      </div>
    </nav>
  );
};
