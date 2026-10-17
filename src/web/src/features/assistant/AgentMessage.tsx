import React, { useMemo } from 'react';
import { Bot, BrainCircuit } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import type { Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { buildMentionPattern, chipChildren, ServiceChip, useKnownServices } from './serviceMentions';

interface AgentMessageProps {
  content: string;
  variant?: 'narration' | 'answer';
}

export const AgentMessage: React.FC<AgentMessageProps> = ({ content, variant = 'narration' }) => {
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
    <article className={`assistant-agent-message assistant-agent-message-${variant}`} data-testid="assistant-timeline-item">
      <span className="assistant-bot-avatar" aria-label="Trợ lý AI">
        <Bot size={17} strokeWidth={1.8} />
      </span>
      <div className="assistant-message-author">
        <span className="assistant-message-author-name">Trợ lý AI</span>
        {variant === 'narration' ? (
          <span className="assistant-message-kicker"><BrainCircuit size={12} />Phân tích</span>
        ) : null}
      </div>
      <div className="assistant-markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
          {content}
        </ReactMarkdown>
      </div>
    </article>
  );
};
