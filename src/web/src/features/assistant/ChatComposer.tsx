import React, { useEffect, useRef } from 'react';
import { ArrowUp, Square } from 'lucide-react';

interface ChatComposerProps {
  value: string;
  disabled?: boolean;
  running?: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onCancel: () => void;
}

export const ChatComposer: React.FC<ChatComposerProps> = ({ value, disabled = false, running = false, onChange, onSubmit, onCancel }) => {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 160)}px`;
  }, [value]);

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
        placeholder="Nhập yêu cầu điều tra metrics, logs hoặc sự cố…"
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey) {
            event.preventDefault();
            if (!running && value.trim()) onSubmit();
          }
        }}
      />
      <div className="assistant-composer-footer">
        <span>Enter để gửi · Shift+Enter để xuống dòng</span>
        {running ? (
          <button type="button" className="assistant-send-button is-stop" onClick={onCancel} aria-label="Dừng phân tích">
            <Square size={14} fill="currentColor" />
          </button>
        ) : (
          <button type="submit" className="assistant-send-button" disabled={disabled || !value.trim()} aria-label="Gửi yêu cầu">
            <ArrowUp size={16} />
          </button>
        )}
      </div>
    </form>
  );
};
