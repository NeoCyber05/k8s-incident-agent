import React, { useState } from 'react';
import { Check, Clipboard, FileCode2 } from 'lucide-react';
import type { Evidence, LogEntry } from '../../api/types';

const ROW_LIMIT = 6;

const formatTime = (value?: string | null) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString(undefined, { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' });
};

const rowMessage = (row: LogEntry) =>
  row.message ?? (typeof row.line === 'string' ? row.line : JSON.stringify(row.attributes ?? row));

interface EvidenceBlockProps {
  evidence?: Evidence;
  evidenceId: string;
  tone?: 'support' | 'counter';
}

export const EvidenceBlock: React.FC<EvidenceBlockProps> = ({ evidence, evidenceId, tone = 'support' }) => {
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);

  if (!evidence) {
    return (
      <div className="inv-evidence" data-tone={tone} data-missing="true">
        <span className="inv-evidence-type">N/A</span>
        <span className="mono">{evidenceId}</span>
        <span className="subtle">Chứng cứ không còn trong lần chạy này</span>
      </div>
    );
  }

  const rows = evidence.parsed ?? [];
  const visibleRows = expanded ? rows : rows.slice(0, ROW_LIMIT);
  const copy = async () => {
    await navigator.clipboard?.writeText(evidence.redacted_excerpt);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <section className="inv-evidence" data-tone={tone} aria-label={`Chứng cứ ${evidence.id}`}>
      <header className="inv-evidence-head">
        <span className="inv-evidence-type">{evidence.type}</span>
        <span className="inv-evidence-query" title={evidence.query_template_id}>
          <FileCode2 size={12} aria-hidden="true" /> {evidence.query_template_id}
        </span>
        <span className="mono subtle inv-evidence-id">{evidence.id}</span>
        <button type="button" className="inv-icon-button" onClick={copy} aria-label="Sao chép excerpt">
          {copied ? <Check size={13} /> : <Clipboard size={13} />}
        </button>
      </header>
      {rows.length > 0 ? (
        <div className="inv-evidence-table-wrap">
          <table className="inv-evidence-table">
            <thead>
              <tr>
                <th>Thời gian</th>
                <th>Mức</th>
                <th>Dịch vụ</th>
                <th>Nội dung</th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row, index) => (
                <tr key={`${evidence.id}-${index}`}>
                  <td className="mono">{formatTime(row.timestamp)}</td>
                  <td>
                    <span className="inv-severity" data-severity={(row.severity || 'INFO').toUpperCase()}>
                      {(row.severity || 'INFO').toUpperCase()}
                    </span>
                  </td>
                  <td className="mono">{row.service || '—'}</td>
                  <td className="inv-evidence-message" title={rowMessage(row)}>{rowMessage(row)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length > ROW_LIMIT ? (
            <button type="button" className="inv-link-button" onClick={() => setExpanded((value) => !value)}>
              {expanded ? 'Thu gọn' : `Xem thêm ${rows.length - ROW_LIMIT} dòng`}
            </button>
          ) : null}
        </div>
      ) : (
        <pre className="inv-evidence-excerpt">{evidence.redacted_excerpt || 'Không có excerpt.'}</pre>
      )}
    </section>
  );
};
