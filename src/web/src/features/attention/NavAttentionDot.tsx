import { useAttention } from './AttentionProvider';
import { attentionLabel, countsFor, type AttentionScope } from './attentionModel';
import './attention.css';

export function NavAttentionDot({ scope }: { scope: AttentionScope }) {
  const attention = useAttention();
  const counts = countsFor(attention?.summary ?? null, scope);
  if (counts.real === 0 && counts.predictive === 0) return null;
  const predictiveOnly = counts.real === 0;
  return (
    <span className={`nav-attention-dot${predictiveOnly ? ' is-predictive' : ''}`} role="img" aria-label={attentionLabel(counts)}>
      <span className="nav-attention-count" aria-hidden="true">
        {predictiveOnly ? counts.predictive : counts.real}
      </span>
    </span>
  );
}
