import React from 'react';
import { Bot, BrainCircuit } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

interface AgentMessageProps {
  content: string;
  variant?: 'narration' | 'answer';
}

export const AgentMessage: React.FC<AgentMessageProps> = ({ content, variant = 'narration' }) => {
  return (
    <article className={`assistant-agent-message assistant-agent-message-${variant}`} data-testid="assistant-timeline-item">
      <span className="assistant-bot-avatar" aria-label="Trợ lý AI">
        <Bot size={17} strokeWidth={1.8} />
      </span>
      {variant === 'narration' ? (
        <div className="assistant-message-kicker"><BrainCircuit size={13} />Phân tích</div>
      ) : null}
      <div className="assistant-markdown">
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          components={{
            a: (props) => <a {...props} target="_blank" rel="noreferrer" />,
          }}
        >
          {content}
        </ReactMarkdown>
      </div>
    </article>
  );
};
