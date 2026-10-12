import { memo } from 'react';
import { Handle, Position } from '@xyflow/react';
import type { NodeProps } from '@xyflow/react';
import {
  AlertOctagon,
  CheckCircle2,
  CircleDashed,
  CircleHelp,
  GitBranch,
  Loader2,
  Sparkles,
  Target,
  XCircle,
} from 'lucide-react';
import type { HypothesisStatus } from '../../api/types';
import { STATUS_LABEL } from './model';
import type { InvestigationFlowNode, StepTone } from './model';

type Props = NodeProps<InvestigationFlowNode>;

const Handles = () => (
  <>
    <Handle type="target" position={Position.Top} isConnectable={false} />
    <Handle type="source" position={Position.Bottom} isConnectable={false} />
  </>
);

export const HypothesisStatusIcon = ({ status, size = 15 }: { status: HypothesisStatus; size?: number }) =>
  status === 'VALIDATED' ? (
    <CheckCircle2 size={size} aria-hidden="true" />
  ) : status === 'INVALIDATED' ? (
    <XCircle size={size} aria-hidden="true" />
  ) : (
    <CircleHelp size={size} aria-hidden="true" />
  );

const TONE_LABEL: Record<StepTone, string> = {
  pending: 'Đang chờ',
  running: 'Đang chạy',
  completed: 'Hoàn tất',
  failed: 'Lỗi',
  unavailable: 'Không khả dụng',
};

function Sparkline({ points }: { points: number[] }) {
  const width = 280;
  const height = 34;
  const max = Math.max(...points);
  const min = Math.min(...points);
  const span = max - min || 1;
  const path = points
    .map((value, index) => {
      const x = (index / Math.max(1, points.length - 1)) * width;
      const y = height - 3 - ((value - min) / span) * (height - 6);
      return `${index === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  return (
    <svg className="inv-sparkline" viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
      <path d={`${path} L${width},${height} L0,${height} Z`} className="inv-sparkline-area" />
      <path d={path} className="inv-sparkline-line" />
    </svg>
  );
}

export const FrameNode = memo(function FrameNode({ data }: Props) {
  if (data.kind !== 'frame') return null;
  return (
    <div className="inv-frame" style={{ width: data.width, height: data.height }}>
      <span className="inv-frame-label">{data.label}</span>
    </div>
  );
});

export const AlertNode = memo(function AlertNode({ data, selected }: Props) {
  if (data.kind !== 'alert') return null;
  const { alert, sparkline } = data;
  return (
    <div className="inv-node inv-alert" data-selected={selected} data-severity={alert.severity}>
      <Handles />
      <div className="inv-kicker inv-kicker-danger">
        <AlertOctagon size={12} aria-hidden="true" /> Cảnh báo giám sát
      </div>
      <strong className="inv-title" title={alert.name}>{alert.name}</strong>
      {sparkline && sparkline.length > 1 ? (
        <Sparkline points={sparkline} />
      ) : (
        <p className="inv-copy inv-clamp-2">{alert.summary || `Dịch vụ ${alert.service}`}</p>
      )}
      <div className="inv-node-foot">
        <span className="inv-chip mono">{alert.service}</span>
        <span className="inv-foot-meta">{alert.severity}</span>
      </div>
    </div>
  );
});

export const StepNode = memo(function StepNode({ data, selected }: Props) {
  if (data.kind !== 'step') return null;
  const { step } = data;
  const actions = step.events.filter((event) => event.kind === 'tool_action').length;
  return (
    <div className="inv-node inv-step" data-selected={selected} data-tone={step.tone}>
      <Handles />
      <div className="inv-kicker">{step.label}</div>
      <p className="inv-copy inv-clamp-2" title={step.headline}>{step.headline}</p>
      <div className="inv-node-foot">
        <span className="inv-tone" data-tone={step.tone}>
          {step.tone === 'running' ? <Loader2 size={11} className="is-spinning" aria-hidden="true" /> : <i aria-hidden="true" />}
          {TONE_LABEL[step.tone]}
        </span>
        <span className="inv-foot-meta">
          {actions > 0 ? `${actions} truy vấn` : `${step.events.length} bước`}
        </span>
      </div>
    </div>
  );
});

export const FindingsNode = memo(function FindingsNode({ data, selected }: Props) {
  if (data.kind !== 'findings') return null;
  const text =
    data.phase === 'none'
      ? 'Chưa có phân tích RCA cho sự cố này.'
      : data.phase === 'running'
        ? 'Đang tổng hợp chứng cứ thành phát hiện ban đầu…'
        : data.phase === 'failed'
          ? 'Phân tích thất bại trước khi có kết luận có căn cứ.'
          : data.summary || 'Không đủ telemetry để đưa ra kết luận đáng tin cậy.';
  return (
    <div className="inv-node inv-findings" data-selected={selected} data-phase={data.phase}>
      <Handles />
      <div className="inv-kicker inv-kicker-accent">
        <Sparkles size={12} aria-hidden="true" /> Phát hiện ban đầu
      </div>
      <ul className="inv-bullets">
        <li className="inv-clamp-3">{text}</li>
      </ul>
      <div className="inv-node-foot">
        {data.confidence != null ? (
          <span className="inv-confidence">
            <span className="inv-confidence-track">
              <span style={{ width: `${Math.round(data.confidence * 100)}%` }} />
            </span>
            {Math.round(data.confidence * 100)}% tin cậy
          </span>
        ) : (
          <span />
        )}
        {data.missing.length > 0 ? (
          <span className="inv-foot-meta inv-warning">Thiếu {data.missing.length} nguồn</span>
        ) : null}
      </div>
    </div>
  );
});

export const HubNode = memo(function HubNode({ data }: Props) {
  if (data.kind !== 'hub') return null;
  const { counts } = data;
  return (
    <div className="inv-hub" data-pending={data.pending}>
      <Handles />
      <GitBranch size={13} aria-hidden="true" />
      <span>Điều tra giả thuyết</span>
      {counts.VALIDATED + counts.INCONCLUSIVE + counts.INVALIDATED > 0 ? (
        <span className="inv-hub-counts" aria-label="Phân bố trạng thái giả thuyết">
          <b data-status="VALIDATED">{counts.VALIDATED}</b>
          <b data-status="INCONCLUSIVE">{counts.INCONCLUSIVE}</b>
          <b data-status="INVALIDATED">{counts.INVALIDATED}</b>
        </span>
      ) : null}
    </div>
  );
});

export const HypothesisNode = memo(function HypothesisNode({ data, selected }: Props) {
  if (data.kind !== 'hypothesis') return null;
  const { hypothesis } = data;
  return (
    <div className="inv-node inv-hypothesis" data-selected={selected} data-status={hypothesis.status}>
      <Handles />
      <span className="inv-hyp-icon" title={STATUS_LABEL[hypothesis.status]}>
        <HypothesisStatusIcon status={hypothesis.status} size={16} />
      </span>
      <div className="inv-hyp-head">
        <strong className="inv-title inv-clamp-2" title={hypothesis.title}>{hypothesis.title}</strong>
        {hypothesis.root_cause_rank ? <span className="inv-rank">#{hypothesis.root_cause_rank}</span> : null}
      </div>
      <div className="inv-node-foot">
        {hypothesis.service ? <span className="inv-chip mono">{hypothesis.service}</span> : <span className="inv-foot-meta">{STATUS_LABEL[hypothesis.status]}</span>}
        <span className="inv-foot-meta">{Math.round(hypothesis.confidence * 100)}%</span>
      </div>
    </div>
  );
});

export const PlaceholderNode = memo(function PlaceholderNode({ data }: Props) {
  if (data.kind !== 'placeholder') return null;
  return (
    <div className="inv-node inv-placeholder">
      <Handles />
      <CircleDashed size={15} aria-hidden="true" />
      <span>{data.label}</span>
    </div>
  );
});

export const ConclusionNode = memo(function ConclusionNode({ data, selected }: Props) {
  if (data.kind !== 'conclusion') return null;
  return (
    <div className="inv-node inv-conclusion" data-selected={selected}>
      <Handles />
      <div className="inv-kicker inv-kicker-success">
        <Target size={12} aria-hidden="true" /> Kết luận
      </div>
      <strong className="inv-title inv-clamp-2" title={data.title}>{data.title}</strong>
      <div className="inv-node-foot">
        <span className="inv-foot-meta">{Math.round(data.confidence * 100)}% tin cậy</span>
        <span className="inv-foot-meta">{data.actions} hành động khuyến nghị</span>
      </div>
    </div>
  );
});

export const investigationNodeTypes = {
  frame: FrameNode,
  alert: AlertNode,
  step: StepNode,
  findings: FindingsNode,
  hub: HubNode,
  hypothesis: HypothesisNode,
  placeholder: PlaceholderNode,
  conclusion: ConclusionNode,
};
