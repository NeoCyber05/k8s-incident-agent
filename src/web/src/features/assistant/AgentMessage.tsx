import React, { useMemo } from 'react';
import { BrainCircuit } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import type { Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { AppLogo } from '../../components/AppLogo';
import { CopyButton } from './ToolCallCard';
import { buildMentionPattern, chipChildren, ServiceChip, useKnownServices } from './serviceMentions';

interface AgentMessageProps {
  content: string;
  variant?: 'narration' | 'answer';
  streaming?: boolean;
}

export const AgentMessage: React.FC<AgentMessageProps> = ({ content, variant = 'narration', streaming = false }) => {
  const services = useKnownServices();
  const components = useMemo<Components>(() => {
    const pattern = buildMentionPattern(services);
    return {
      a: (props) => <a {...props} target="_blank" rel="noreferrer" />,
      code: ({ className, children, node: _node, ...props }) => {
        const text = String(children);
        if (!className && !text.includes('\n') && services.has(text.trim())) {
          return <ServiceChip name={text.trim()} />;
        }
        return <code className={className} {...props}>{children}</code>;
      },
      p: ({ children, node: _node, ...props }) => <p {...props}>{chipChildren(children, pattern)}</p>,
      li: ({ children, node: _node, ...props }) => <li {...props}>{chipChildren(children, pattern)}</li>,
      td: ({ children, node: _node, ...props }) => <td {...props}>{chipChildren(children, pattern)}</td>,
    };
  }, [services]);

  return (
    <article className={`assistant-agent-message assistant-agent-message-${variant}`} data-streaming={streaming} data-testid="assistant-timeline-item">
      <span className="assistant-bot-avatar" role="img" aria-label="Trợ lý AI">
        <AppLogo size={28} />
      </span>
      <div className="assistant-message-author">
        <span className="assistant-message-author-name">Trợ lý AI</span>
        {variant === 'narration' ? (
          <span className="assistant-message-kicker"><BrainCircuit size={12} />Phân tích</span>
        ) : null}
        {variant === 'answer' && !streaming ? <CopyButton text={content} label="Sao chép câu trả lời" /> : null}
      </div>
      <div className="assistant-markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
          {content}
        </ReactMarkdown>
      </div>
    </article>
  );
};
