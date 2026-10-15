import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowLeft, UploadCloud } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { RunbookApiError, uploadRunbook } from './api';
import { parseFrontmatterPreview, type ParsedFrontmatterPreview } from './frontmatter';
import '../integrations/integrations.css';
import './runbooks.css';

export function RunbookUploadPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ParsedFrontmatterPreview | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);

  const upload = useMutation({
    mutationFn: ({ target, overwrite }: { target: File; overwrite: boolean }) => uploadRunbook(target, overwrite),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ['runbooks'] });
      navigate(`/settings/runbooks/${encodeURIComponent(result.id)}`);
    },
    onError: (error, variables) => {
      if (error instanceof RunbookApiError && error.status === 409) {
        if (window.confirm(`${error.message}\n\nGhi đè runbook hiện có?`)) {
          upload.mutate({ target: variables.target, overwrite: true });
        }
      }
    },
  });

  const loadFile = async (selected: File | null) => {
    setFile(selected);
    setPreview(null);
    if (!selected) return;
    try {
      const text = await selected.text();
      setPreview(parseFrontmatterPreview(text));
    } catch {
      setPreview(null);
    }
  };

  const handleSubmit = () => {
    if (file) upload.mutate({ target: file, overwrite: false });
  };

  return (
    <div className="runbook-page">
      <PageHeader
        eyebrow="Hệ thống · Knowledge base"
        title="Tải lên runbook"
        description="Chọn tệp Markdown (.md) có YAML frontmatter với trường id, title, service, symptoms, tags, severity."
        actions={
          <Link className="button" to="/settings/runbooks">
            <ArrowLeft size={15} aria-hidden="true" /> Quay lại
          </Link>
        }
      />

      <section className="integrations-panel runbook-upload-panel">
        <div
          className={`runbook-dropzone${isDragOver ? ' is-dragover' : ''}`}
          onClick={() => inputRef.current?.click()}
          onDragOver={(event) => {
            event.preventDefault();
            setIsDragOver(true);
          }}
          onDragLeave={() => setIsDragOver(false)}
          onDrop={(event) => {
            event.preventDefault();
            setIsDragOver(false);
            const dropped = event.dataTransfer.files?.[0] ?? null;
            if (dropped) void loadFile(dropped);
          }}
          role="button"
          tabIndex={0}
          aria-label="Chọn tệp runbook"
        >
          <UploadCloud size={28} aria-hidden="true" />
          <p>{file ? file.name : 'Kéo thả tệp .md vào đây, hoặc bấm để chọn'}</p>
          <input
            ref={inputRef}
            type="file"
            accept=".md"
            aria-label="Tệp runbook"
            onChange={(event) => void loadFile(event.target.files?.[0] ?? null)}
            style={{ display: 'none' }}
          />
        </div>

        {file && !preview ? (
          <StatePanel
            state="error"
            title="Không đọc được frontmatter"
            description="Tệp phải bắt đầu bằng khối YAML frontmatter (---…---) kèm trường id. Máy chủ sẽ kiểm tra lại khi tải lên."
          />
        ) : null}

        {preview ? (
          <div className="runbook-preview-card">
            <dl>
              <dt>ID</dt>
              <dd><code>{preview.id}</code></dd>
              <dt>Tiêu đề</dt>
              <dd>{preview.title}</dd>
              <dt>Service</dt>
              <dd>{preview.service}</dd>
              <dt>Mức độ</dt>
              <dd>{preview.severity}</dd>
              <dt>Triệu chứng</dt>
              <dd>{preview.symptoms.join(', ') || '—'}</dd>
              <dt>Tag</dt>
              <dd>{preview.tags.join(', ') || '—'}</dd>
            </dl>
          </div>
        ) : null}

        {upload.isError && !(upload.error instanceof RunbookApiError && upload.error.status === 409) ? (
          <StatePanel state="error" title="Không tải lên được" description={(upload.error as Error).message} />
        ) : null}

        <div className="logformat-actions">
          <button
            type="button"
            className="button button-primary"
            disabled={!file || upload.isPending}
            onClick={handleSubmit}
          >
            {upload.isPending ? 'Đang tải lên…' : 'Tải lên runbook'}
          </button>
        </div>
      </section>
    </div>
  );
}
