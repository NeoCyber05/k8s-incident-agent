import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ArrowLeft, Pencil, Trash2 } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { deleteRunbook, fetchRunbook, updateRunbook } from './api';
import '../integrations/integrations.css';
import './runbooks.css';

const SEVERITY_TONE: Record<string, StatusBadgeTone> = {
  critical: 'danger',
  high: 'danger',
  medium: 'warning',
  low: 'info',
};

export function RunbookDetailPage() {
  const { id = '' } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const [originalContent, setOriginalContent] = useState('');
  const detail = useQuery({ queryKey: ['runbook', id], queryFn: () => fetchRunbook(id), enabled: Boolean(id) });
  const remove = useMutation({
    mutationFn: () => deleteRunbook(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['runbooks'] });
      navigate('/settings/runbooks');
    },
  });
  const save = useMutation({
    mutationFn: () => updateRunbook(id, draft ?? '', originalContent),
    onSuccess: (result) => {
      queryClient.setQueryData(['runbook', id], result);
      queryClient.invalidateQueries({ queryKey: ['runbooks'] });
      setDraft(null);
    },
  });

  const confirmDelete = () => {
    if (window.confirm(`Xoá runbook "${id}"?`)) remove.mutate();
  };

  return (
    <div className="runbook-page">
      <PageHeader
        eyebrow="Hệ thống · Knowledge base"
        title={detail.data?.title ?? id}
        description={detail.data ? `${detail.data.service} · ${detail.data.severity}` : undefined}
        actions={
          <>
            <Link className="button" to="/settings/runbooks">
              <ArrowLeft size={15} aria-hidden="true" /> Quay lại
            </Link>
            {draft === null ? (
              <button type="button" className="button" disabled={!detail.data || remove.isPending} onClick={() => {
                save.reset();
                setOriginalContent(detail.data!.content);
                setDraft(detail.data!.content);
              }}>
                <Pencil size={14} aria-hidden="true" /> Chỉnh sửa
              </button>
            ) : null}
            <button
              type="button"
              className="button button-danger"
              onClick={confirmDelete}
              disabled={remove.isPending || !detail.data || draft !== null}
            >
              <Trash2 size={14} aria-hidden="true" /> Xoá
            </button>
          </>
        }
      />

      {detail.isLoading ? <StatePanel state="loading" title="Đang tải runbook…" /> : null}
      {detail.isError ? (
        <StatePanel state="error" title="Không tải được runbook" description={(detail.error as Error).message} />
      ) : null}
      {remove.isError ? (
        <StatePanel state="error" title="Không xoá được runbook" description={(remove.error as Error).message} />
      ) : null}
      {save.isError ? (
        <StatePanel state="error" title="Không lưu được runbook" description={(save.error as Error).message} />
      ) : null}

      {detail.data ? (
        <section className="integrations-panel runbook-preview-card">
          <dl>
            <dt>Mức độ</dt>
            <dd><StatusBadge tone={SEVERITY_TONE[detail.data.severity.toLowerCase()] ?? 'neutral'}>{detail.data.severity}</StatusBadge></dd>
            <dt>Triệu chứng</dt>
            <dd>{detail.data.symptoms.join(', ') || '—'}</dd>
            <dt>Tag</dt>
            <dd>{detail.data.tags.join(', ') || '—'}</dd>
            <dt>Xác minh</dt>
            <dd>{detail.data.verified_date || '—'}{detail.data.author ? ` · ${detail.data.author}` : ''}</dd>
          </dl>
          {draft !== null ? (
            <div className="runbook-editor">
              <label htmlFor="runbook-content">Nội dung Markdown</label>
              <textarea id="runbook-content" rows={18} value={draft} disabled={save.isPending}
                onChange={(event) => setDraft(event.target.value)} />
              <div className="logformat-actions">
                <button type="button" className="button button-primary"
                  disabled={save.isPending || !draft.trim() || draft === originalContent} onClick={() => save.mutate()}>
                  {save.isPending ? 'Đang lưu…' : 'Lưu thay đổi'}
                </button>
                <button type="button" className="button" disabled={save.isPending}
                  onClick={() => { setDraft(null); save.reset(); }}>Huỷ</button>
              </div>
              <h2>Xem trước</h2>
            </div>
          ) : null}
          <div className="assistant-markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{draft ?? detail.data.content}</ReactMarkdown>
          </div>
        </section>
      ) : null}
    </div>
  );
}
