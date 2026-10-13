import { Fragment, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, Plus, Search, Trash2, X } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import { deleteRunbook, fetchRunbook, listRunbooks, type RunbookListItem } from './api';
import '../integrations/integrations.css';
import '../logformats/logformats.css';
import './runbooks.css';

type SeverityFilter = 'all' | string;

const SEVERITY_TONE: Record<string, StatusBadgeTone> = {
  critical: 'danger',
  high: 'danger',
  medium: 'warning',
  low: 'info',
};

function severityBadge(severity: string): { label: string; tone: StatusBadgeTone } {
  return { label: severity, tone: SEVERITY_TONE[severity.toLowerCase()] ?? 'neutral' };
}

function formatDate(value: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('vi-VN');
}

function RunbookPreviewRow({ id, colSpan }: { id: string; colSpan: number }) {
  const detail = useQuery({ queryKey: ['runbook', id], queryFn: () => fetchRunbook(id) });
  return (
    <tr className="runbook-detail-row">
      <td colSpan={colSpan}>
        {detail.isLoading ? <StatePanel state="loading" title="Đang tải nội dung…" /> : null}
        {detail.isError ? (
          <StatePanel state="error" title="Không tải được nội dung" description={(detail.error as Error).message} />
        ) : null}
        {detail.data ? <pre className="runbook-detail-content">{detail.data.content}</pre> : null}
      </td>
    </tr>
  );
}

export function RunbookListPage() {
  const queryClient = useQueryClient();
  const runbooks = useQuery({ queryKey: ['runbooks'], queryFn: listRunbooks });
  const remove = useMutation({
    mutationFn: (id: string) => deleteRunbook(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['runbooks'] }),
  });
  const [search, setSearch] = useState('');
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>('all');
  const [expanded, setExpanded] = useState<string | null>(null);

  const items = useMemo(() => runbooks.data?.items ?? [], [runbooks.data]);
  const severities = useMemo(() => Array.from(new Set(items.map((item) => item.severity))), [items]);
  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return items.filter((item: RunbookListItem) => {
      if (severityFilter !== 'all' && item.severity !== severityFilter) return false;
      if (!needle) return true;
      return [item.id, item.title, item.service, ...item.tags, ...item.symptoms].some((value) =>
        value.toLowerCase().includes(needle),
      );
    });
  }, [items, search, severityFilter]);

  const servicesCount = new Set(items.map((item) => item.service)).size;
  const highSeverityCount = items.filter((item) => ['high', 'critical'].includes(item.severity.toLowerCase())).length;

  const resetFilters = () => {
    setSearch('');
    setSeverityFilter('all');
  };

  const confirmDelete = (item: RunbookListItem) => {
    if (window.confirm(`Xoá runbook "${item.title}" (${item.id})?`)) remove.mutate(item.id);
  };

  return (
    <div className="runbook-page">
      <PageHeader
        eyebrow="Hệ thống · Knowledge base"
        title="Runbooks"
        description="Quản lý runbook và SOP dạng Markdown (YAML frontmatter) mà trợ lý AI dùng để tra cứu khi xử lý sự cố."
        actions={
          <Link className="button button-primary" to="/settings/runbooks/new">
            <Plus size={15} aria-hidden="true" /> Tải lên runbook
          </Link>
        }
      />

      {runbooks.data ? (
        <StatusSummary
          items={[
            { label: 'Tổng runbook', value: items.length },
            { label: 'Mức độ cao', value: highSeverityCount },
            { label: 'Service có runbook', value: servicesCount },
          ]}
        />
      ) : null}

      {remove.isError ? (
        <StatePanel state="error" title="Không xoá được runbook" description={(remove.error as Error).message} />
      ) : null}

      <section className="integrations-panel">
        <Toolbar>
          <div className="search-field">
            <Search size={15} aria-hidden="true" />
            <input
              type="search"
              placeholder="Tìm theo id, tiêu đề, service, tag…"
              aria-label="Tìm runbook"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            {search ? (
              <button type="button" className="button button-ghost button-xs search-clear" aria-label="Xoá tìm kiếm" onClick={() => setSearch('')}>
                <X size={13} aria-hidden="true" />
              </button>
            ) : null}
          </div>
          <div className="runbook-filters">
            <select
              className="select"
              aria-label="Lọc theo mức độ"
              value={severityFilter}
              onChange={(event) => setSeverityFilter(event.target.value)}
            >
              <option value="all">Mọi mức độ</option>
              {severities.map((severity) => <option key={severity} value={severity}>{severity}</option>)}
            </select>
          </div>
        </Toolbar>

        {runbooks.isLoading ? <StatePanel state="loading" title="Đang tải runbook…" /> : null}
        {runbooks.isError ? (
          <StatePanel state="error" title="Không tải được runbook" description={(runbooks.error as Error).message} />
        ) : null}
        {runbooks.data && items.length === 0 ? (
          <StatePanel
            state="empty"
            title="Chưa có runbook nào"
            description="Tải lên tệp Markdown có YAML frontmatter để thêm runbook đầu tiên."
            action={<Link className="button button-primary" to="/settings/runbooks/new">Tải lên runbook</Link>}
          />
        ) : null}
        {runbooks.data && items.length > 0 && visible.length === 0 ? (
          <StatePanel
            state="empty"
            title="Không có runbook khớp bộ lọc"
            action={<button type="button" className="button" onClick={resetFilters}>Xoá bộ lọc</button>}
          />
        ) : null}

        {visible.length > 0 ? (
          <div className="integrations-table-scroll">
            <table className="integrations-table runbook-list">
              <thead>
                <tr>
                  <th aria-label="Mở rộng" />
                  <th>Runbook</th>
                  <th>Service</th>
                  <th>Mức độ</th>
                  <th>Tag</th>
                  <th>Đã xác minh</th>
                  <th className="runbook-actions-col">Thao tác</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((item) => {
                  const isOpen = expanded === item.id;
                  const badge = severityBadge(item.severity);
                  return (
                    <Fragment key={item.id}>
                      <tr className={isOpen ? 'is-open' : undefined}>
                        <td className="logformat-toggle-cell">
                          <button
                            type="button"
                            className="button button-ghost button-xs"
                            aria-expanded={isOpen}
                            aria-label={`${isOpen ? 'Ẩn' : 'Xem trước'} ${item.id}`}
                            onClick={() => setExpanded(isOpen ? null : item.id)}
                          >
                            {isOpen ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
                          </button>
                        </td>
                        <td>
                          <div className="runbook-name">
                            <strong>{item.title}</strong>
                            <span className="runbook-muted"><code>{item.id}</code></span>
                          </div>
                        </td>
                        <td>{item.service}</td>
                        <td><StatusBadge tone={badge.tone}>{badge.label}</StatusBadge></td>
                        <td>
                          {item.tags.length ? (
                            <div className="runbook-chips">
                              {item.tags.map((tag) => <span className="runbook-chip" key={tag}>{tag}</span>)}
                            </div>
                          ) : (
                            <span className="runbook-muted">—</span>
                          )}
                        </td>
                        <td className="integrations-meta">{formatDate(item.verified_date)}</td>
                        <td className="runbook-actions-col">
                          <div className="runbook-row-actions">
                            <Link
                              className="button button-xs"
                              to={`/settings/runbooks/${encodeURIComponent(item.id)}`}
                              aria-label={`Xem chi tiết ${item.id}`}
                            >
                              Xem
                            </Link>
                            <button
                              type="button"
                              className="button button-xs button-danger"
                              aria-label={`Xoá ${item.id}`}
                              title="Xoá runbook"
                              disabled={remove.isPending}
                              onClick={() => confirmDelete(item)}
                            >
                              <Trash2 size={12} aria-hidden="true" />
                            </button>
                          </div>
                        </td>
                      </tr>
                      {isOpen ? <RunbookPreviewRow id={item.id} colSpan={7} /> : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
    </div>
  );
}
