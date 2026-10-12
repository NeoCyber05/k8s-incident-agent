import React, { useEffect, useRef } from 'react';
import { ArrowUp, Sparkles, Square } from 'lucide-react';

export interface QuickPrompt {
  label: string;
  prompt: string;
}

interface ChatComposerProps {
  value: string;
  disabled?: boolean;
  running?: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onCancel: () => void;
  modelSelector?: React.ReactNode;
  placeholder?: string;
  quickPrompts?: QuickPrompt[];
  autoFocusKey?: number;
}

export const ChatComposer: React.FC<ChatComposerProps> = ({
  value,
  disabled = false,
  running = false,
  onChange,
  onSubmit,
  onCancel,
  modelSelector,
  placeholder = 'Nhập yêu cầu điều tra metrics, logs hoặc sự cố…',
  quickPrompts = [],
  autoFocusKey,
}) => {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 160)}px`;
  }, [value]);

  useEffect(() => {
    if (autoFocusKey === undefined) return;
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.focus();
    textarea.setSelectionRange(textarea.value.length, textarea.value.length);
  }, [autoFocusKey]);

  return (
    <form
      className="assistant-composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (!running && value.trim()) onSubmit();
      }}
    >
      <label htmlFor="assistant-message" className="assistant-sr-only">Tin nhắn / Yêu cầu điều tra</label>
      <textarea
        id="assistant-message"
        aria-label="Tin nhắn / Yêu cầu điều tra"
        ref={textareaRef}
        rows={1}
        value={value}
        disabled={disabled}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            if (!running && value.trim()) onSubmit();
          }
        }}
      />
      <div className="assistant-composer-footer">
        <div className="assistant-composer-tools">
          {modelSelector}
          {quickPrompts.map((item) => (
            <button
              type="button"
              key={item.label}
              className="assistant-quick-prompt"
              disabled={disabled || running}
              onClick={() => {
                onChange(item.prompt);
                textareaRef.current?.focus();
              }}
              title={item.prompt}
            >
              <Sparkles size={12} aria-hidden="true" />
              {item.label}
            </button>
          ))}
        </div>
        {running ? (
          <button type="button" className="assistant-send-button is-stop" onClick={onCancel} aria-label="Dừng phân tích">
            <Square size={14} fill="currentColor" />
          </button>
        ) : (
          <button type="submit" className="assistant-send-button" disabled={disabled || !value.trim()} aria-label="Gửi yêu cầu" title="Enter để gửi · Shift+Enter để xuống dòng">
            <ArrowUp size={16} />
          </button>
        )}
      </div>
    </form>
  );
};
