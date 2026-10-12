import { Fragment, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, Copy, Lock, Pencil, Plus, Search, Sparkles, Trash2, X } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import { deleteLogFormat, listLogFormats, SEMANTIC_FIELDS, type LogFormat, type ParserKind } from './api';
import '../integrations/integrations.css';
import './logformats.css';

type SourceFilter = 'all' | 'builtin' | 'custom';

const PARSER_LABEL: Record<ParserKind, string> = {
  json: 'JSON',
  logfmt: 'logfmt',
  regexp: 'Regex',
  pattern: 'Pattern',
  raw: 'Raw text',
};

const SEMANTIC_LABEL: Record<string, string> = {
  timestamp: 'Thời gian',
  severity: 'Mức độ',
  message: 'Nội dung',
  event_type: 'Loại sự kiện',
};

function sourceBadge(format: LogFormat): { label: string; tone: StatusBadgeTone } {
  if (format.builtin) return { label: 'Hệ thống', tone: 'neutral' };
  if (format.source.llm_assisted) return { label: 'Tuỳ chỉnh · AI', tone: 'info' };
  return { label: 'Tuỳ chỉnh', tone: 'success' };
}

function formatUpdatedAt(value: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('vi-VN', { dateStyle: 'short', timeStyle: 'short' });
}

function mappedFieldCount(format: LogFormat): number {
  return SEMANTIC_FIELDS.filter((field) => format.field_mapping[field]).length;
}

function LogFormatDetail({ format }: { format: LogFormat }) {
  const severities = Object.entries(format.severity_mapping);
  const templates = Object.entries(format.query_templates);
  return (
    <div className="logformat-detail">
      <section>
        <h3>Ánh xạ trường</h3>
        <dl className="logformat-mapping">
          {SEMANTIC_FIELDS.map((field) => (
            <div key={field}>
              <dt>{SEMANTIC_LABEL[field]}</dt>
              <dd>{format.field_mapping[field] ? <code>{format.field_mapping[field]}</code> : <span className="logformat-muted">chưa ánh xạ</span>}</dd>
            </div>
          ))}
        </dl>
      </section>
      <section>
        <h3>Parser</h3>
        {format.parser_expression ? (
          <pre className="logformat-code">{format.parser_expression}</pre>
        ) : (
          <p className="logformat-muted">Không cần biểu thức ({PARSER_LABEL[format.parser]}).</p>
        )}
        <p className="logformat-muted">
          Multiline:{' '}
          {format.multiline ? (
            <>
              <code>{format.multiline.first_line_pattern}</code> · tối đa {format.multiline.max_lines} dòng
            </>
          ) : 'tắt'}
        </p>
      </section>
      <section>
        <h3>Ánh xạ mức độ</h3>
        {severities.length ? (
          <div className="logformat-chips">
            {severities.map(([raw, level]) => (
              <span className="logformat-chip" key={raw}><code>{raw}</code> → {level}</span>
            ))}
          </div>
        ) : (
          <p className="logformat-muted">Dùng giá trị gốc.</p>
        )}
        {templates.length ? (
          <>
            <h3>Query template</h3>
            {templates.map(([name, query]) => (
              <div key={name} className="logformat-template">
                <span>{name}</span>
                <pre className="logformat-code">{query}</pre>
              </div>
            ))}
          </>
        ) : null}
      </section>
    </div>
  );
}

export function LogFormatListPage() {
  const queryClient = useQueryClient();
  const formats = useQuery({ queryKey: ['log-formats'], queryFn: listLogFormats });
  const remove = useMutation({
    mutationFn: ({ logType, force }: { logType: string; force: boolean }) => deleteLogFormat(logType, force),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['log-formats'] }),
  });
  const [search, setSearch] = useState('');
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>('all');
  const [parserFilter, setParserFilter] = useState<ParserKind | 'all'>('all');
  const [expanded, setExpanded] = useState<string | null>(null);

  const items = useMemo(() => formats.data?.items ?? [], [formats.data]);
  const parsers = useMemo(() => Array.from(new Set(items.map((format) => format.parser))), [items]);
  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return items.filter((format) => {
      if (sourceFilter === 'builtin' && !format.builtin) return false;
      if (sourceFilter === 'custom' && format.builtin) return false;
      if (parserFilter !== 'all' && format.parser !== parserFilter) return false;
      if (!needle) return true;
      return [format.log_type, format.parser, ...format.services].some((value) => value.toLowerCase().includes(needle));
    });
  }, [items, search, sourceFilter, parserFilter]);

  const builtinCount = items.filter((format) => format.builtin).length;
  const boundServices = new Set(items.flatMap((format) => format.services)).size;

  const resetFilters = () => {
    setSearch('');
    setSourceFilter('all');
    setParserFilter('all');
  };

  const confirmDelete = (format: LogFormat) => {
    const bound = format.services.length > 0;
    const message = bound
      ? `Profile ${format.log_type} đang gắn với: ${format.services.join(', ')}. RCA của các service này sẽ quay về raw_text. Xoá?`
      : `Xoá profile ${format.log_type}?`;
    if (window.confirm(message)) remove.mutate({ logType: format.log_type, force: bound });
  };

  return (
    <div className="logformat-page">
      <PageHeader
        eyebrow="Hệ thống · RCA"
        title="Định dạng log"
        description={
          <>
            Quy định cách RCA tách trường thời gian, mức độ và nội dung từ log của từng service. Profile hệ thống
            nạp từ <code>config/log_profiles.yaml</code> và chỉ đọc — dùng làm mẫu để tạo bản tuỳ chỉnh.
          </>
        }
        actions={
          <Link className="button button-primary" to="/settings/log-formats/new">
            <Plus size={15} aria-hidden="true" /> Tạo định dạng mới
          </Link>
        }
      />

      {formats.data ? (
        <StatusSummary
          items={[
            { label: 'Tổng profile', value: items.length },
            { label: 'Hệ thống', value: builtinCount },
            { label: 'Tuỳ chỉnh', value: items.length - builtinCount },
            { label: 'Service đã gắn', value: boundServices },
          ]}
        />
      ) : null}

      {remove.isError ? (
        <StatePanel state="error" title="Không xoá được profile" description={(remove.error as Error).message} />
      ) : null}

      <section className="integrations-panel">
        <Toolbar>
          <div className="search-field">
            <Search size={15} aria-hidden="true" />
            <input
              type="search"
              placeholder="Tìm theo log_type, parser hoặc service…"
              aria-label="Tìm định dạng log"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            {search ? (
              <button type="button" className="button button-ghost button-xs search-clear" aria-label="Xoá tìm kiếm" onClick={() => setSearch('')}>
                <X size={13} aria-hidden="true" />
              </button>
            ) : null}
          </div>
          <div className="logformat-filters">
            <select className="select" aria-label="Lọc theo nguồn" value={sourceFilter} onChange={(event) => setSourceFilter(event.target.value as SourceFilter)}>
              <option value="all">Mọi nguồn</option>
              <option value="builtin">Hệ thống</option>
              <option value="custom">Tuỳ chỉnh</option>
            </select>
            <select className="select" aria-label="Lọc theo parser" value={parserFilter} onChange={(event) => setParserFilter(event.target.value as ParserKind | 'all')}>
              <option value="all">Mọi parser</option>
              {parsers.map((parser) => <option key={parser} value={parser}>{PARSER_LABEL[parser]}</option>)}
            </select>
          </div>
        </Toolbar>

        {formats.isLoading ? <StatePanel state="loading" title="Đang tải định dạng log…" /> : null}
        {formats.isError ? (
          <StatePanel state="error" title="Không tải được định dạng log" description={(formats.error as Error).message} />
        ) : null}
        {formats.data && items.length === 0 ? (
          <StatePanel
            state="empty"
            title="Chưa có định dạng log"
            description="Dán vài dòng log mẫu, hệ thống sẽ tự nhận diện parser và ánh xạ trường."
            action={<Link className="button button-primary" to="/settings/log-formats/new">Tạo định dạng đầu tiên</Link>}
          />
        ) : null}
        {formats.data && items.length > 0 && visible.length === 0 ? (
          <StatePanel
            state="empty"
            title="Không có profile khớp bộ lọc"
            action={<button type="button" className="button" onClick={resetFilters}>Xoá bộ lọc</button>}
          />
        ) : null}

        {visible.length > 0 ? (
          <div className="integrations-table-scroll">
            <table className="integrations-table logformat-list">
              <thead>
                <tr>
                  <th aria-label="Mở rộng" />
                  <th>Định dạng</th>
                  <th>Parser</th>
                  <th>Nguồn</th>
                  <th>Service đang dùng</th>
                  <th>Cập nhật</th>
                  <th className="logformat-actions-col">Thao tác</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((format) => {
                  const isOpen = expanded === format.log_type;
                  const badge = sourceBadge(format);
                  const mapped = mappedFieldCount(format);
                  return (
                    <Fragment key={format.log_type}>
                      <tr className={isOpen ? 'is-open' : undefined}>
                        <td className="logformat-toggle-cell">
                          <button
                            type="button"
                            className="button button-ghost button-xs"
                            aria-expanded={isOpen}
                            aria-label={`${isOpen ? 'Ẩn' : 'Xem'} chi tiết ${format.log_type}`}
                            onClick={() => setExpanded(isOpen ? null : format.log_type)}
                          >
                            {isOpen ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
                          </button>
                        </td>
                        <td>
                          <div className="integrations-name">
                            <strong className="logformat-name">
                              {format.builtin ? <Lock size={12} aria-label="Chỉ đọc" /> : null}
                              <code>{format.log_type}</code>
                            </strong>
                            <span>
                              {mapped}/{SEMANTIC_FIELDS.length} trường ánh xạ{format.multiline ? ' · multiline' : ''}
                            </span>
                          </div>
                        </td>
                        <td><span className="logformat-parser">{PARSER_LABEL[format.parser]}</span></td>
                        <td>
                          <StatusBadge tone={badge.tone}>
                            {format.source.llm_assisted && !format.builtin ? <Sparkles size={11} aria-hidden="true" /> : null}
                            {badge.label}
                          </StatusBadge>
                        </td>
                        <td>
                          {format.services.length ? (
                            <div className="logformat-chips">
                              {format.services.map((service) => <span className="logformat-chip" key={service}>{service}</span>)}
                            </div>
                          ) : (
                            <span className="logformat-muted">Chưa gắn</span>
                          )}
                        </td>
                        <td className="integrations-meta">
                          {format.builtin ? '—' : (
                            <>
                              {formatUpdatedAt(format.updated_at)}
                              {format.revision != null ? <div>rev {format.revision}</div> : null}
                            </>
                          )}
                        </td>
                        <td className="logformat-actions-col">
                          <div className="integrations-row-actions logformat-row-actions">
                            {format.builtin ? (
                              <Link
                                className="button button-xs"
                                to={`/settings/log-formats/new?from=${encodeURIComponent(format.log_type)}`}
                                aria-label={`Dùng làm mẫu ${format.log_type}`}
                                title="Tạo profile tuỳ chỉnh dựa trên profile này"
                              >
                                <Copy size={12} aria-hidden="true" /> Dùng làm mẫu
                              </Link>
                            ) : (
                              <>
                                <Link
                                  className="button button-xs"
                                  to={`/settings/log-formats/${encodeURIComponent(format.log_type)}/edit`}
                                  aria-label={`Chỉnh sửa ${format.log_type}`}
                                >
                                  <Pencil size={12} aria-hidden="true" /> Chỉnh sửa
                                </Link>
                                <Link
                                  className="button button-xs"
                                  to={`/settings/log-formats/new?from=${encodeURIComponent(format.log_type)}`}
                                  aria-label={`Dùng làm mẫu ${format.log_type}`}
                                  title="Tạo profile mới dựa trên profile này"
                                >
                                  <Copy size={12} aria-hidden="true" />
                                </Link>
                                <button
                                  type="button"
                                  className="button button-xs button-danger"
                                  aria-label={`Xoá ${format.log_type}`}
                                  title="Xoá profile"
                                  disabled={remove.isPending}
                                  onClick={() => confirmDelete(format)}
                                >
                                  <Trash2 size={12} aria-hidden="true" />
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isOpen ? (
                        <tr className="logformat-detail-row">
                          <td colSpan={7}><LogFormatDetail format={format} /></td>
                        </tr>
                      ) : null}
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
