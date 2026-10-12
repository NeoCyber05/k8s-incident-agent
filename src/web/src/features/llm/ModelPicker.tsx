import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Cpu, ExternalLink, Search, Sparkles, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { ChatModelOptions, LlmModelInfo, LlmSelection } from './types';
import './llm-shared.css';

interface Props {
  value: LlmSelection | null;
  options: ChatModelOptions;
  disabled?: boolean;
  pending?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onChange: (selection: LlmSelection | null) => void;
}

export const providerDisplayName = (provider: string) => {
  switch (provider) {
    case 'gemini':
      return 'Google Gemini';
    case 'openai_compatible':
      return 'Custom Gateway';
    case 'litellm':
      return 'LiteLLM';
    default:
      return provider || 'AI Gateway';
  }
};

export const sanitizeConnectionName = (name: string, provider: string) => {
  if (!name) return providerDisplayName(provider);
  const lower = name.toLowerCase();
  if (lower.includes('cấu hình cũ') || lower.includes('cau hinh cu')) {
    return providerDisplayName(provider);
  }
  return name;
};

export const ModelPicker: React.FC<Props> = ({
  value,
  options,
  disabled = false,
  pending = false,
  error = null,
  onRetry,
  onChange,
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [customInputOpen, setCustomInputOpen] = useState(false);
  const [customModelId, setCustomModelId] = useState('');
  const [selectedConnectionForCustom, setSelectedConnectionForCustom] = useState<string>('');

  const containerRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  const assistantDefault = options.assistant_default;
  const selectedOption = useMemo(
    () => options.items.find((item) => item.connection_id === value?.connection_id),
    [options.items, value?.connection_id],
  );

  const selectValue = value
    ? `${value.connection_id}|${value.model ?? '__default__'}`
    : '';

  // Close when clicking outside
  useEffect(() => {
    if (!isOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setIsOpen(false);
        setCustomInputOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setIsOpen(false);
        setCustomInputOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen]);

  // Focus search input when opening dropdown
  useEffect(() => {
    if (isOpen) {
      setSearchQuery('');
      setTimeout(() => searchInputRef.current?.focus(), 50);
    }
  }, [isOpen]);

  // Compute trigger button label and badge
  const triggerLabel = useMemo(() => {
    if (!value) {
      if (assistantDefault) {
        return {
          model: assistantDefault.requested_model,
          isDefault: true,
          provider: sanitizeConnectionName(assistantDefault.connection_name, assistantDefault.provider),
        };
      }
      return {
        model: 'Mặc định của Trợ lý AI',
        isDefault: true,
        provider: '',
      };
    }

    if (!selectedOption) {
      return {
        model: value.model || 'Model không khả dụng',
        isDefault: false,
        provider: 'Không khả dụng',
      };
    }

    const providerName = sanitizeConnectionName(selectedOption.name, selectedOption.provider);
    if (!value.model) {
      return {
        model: selectedOption.default_model,
        isDefault: true,
        provider: providerName,
      };
    }

    const matchedModel = selectedOption.models.find((m) => m.id === value.model);
    return {
      model: matchedModel ? matchedModel.name : value.model,
      isDefault: false,
      provider: providerName,
    };
  }, [value, assistantDefault, selectedOption]);

  // Filter models based on search query
  const filteredGroups = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return options.items
      .map((conn) => {
        const connName = sanitizeConnectionName(conn.name, conn.provider);
        const connProvider = providerDisplayName(conn.provider);
        const isConnMatch =
          !q || connName.toLowerCase().includes(q) || connProvider.toLowerCase().includes(q);

        const chatModels = conn.models.filter((m) => m.kind === 'chat');
        const filtered = chatModels.filter((model) => {
          if (!q || isConnMatch) return true;
          return (
            model.name.toLowerCase().includes(q) ||
            model.id.toLowerCase().includes(q) ||
            (model.vendor && model.vendor.toLowerCase().includes(q))
          );
        });

        return {
          connection: conn,
          displayName: connName,
          providerLabel: connProvider,
          models: filtered,
          hasDefaultMatch: !q || isConnMatch || conn.default_model.toLowerCase().includes(q),
        };
      })
      .filter((group) => group.models.length > 0 || group.hasDefaultMatch);
  }, [options.items, searchQuery]);

  const handleSelectDefault = () => {
    onChange(null);
    setIsOpen(false);
  };

  const handleSelectModel = (connectionId: string, modelId: string | null) => {
    onChange({ connection_id: connectionId, model: modelId });
    setIsOpen(false);
  };

  const handleCustomSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const connId = selectedConnectionForCustom || options.items[0]?.connection_id;
    if (connId && customModelId.trim()) {
      onChange({ connection_id: connId, model: customModelId.trim() });
      setCustomModelId('');
      setCustomInputOpen(false);
      setIsOpen(false);
    }
  };

  return (
    <div className="llm-picker" ref={containerRef} aria-label="Chọn model cho cuộc chat">
      <Cpu size={14} aria-hidden="true" className="llm-picker-icon" />

      {/* Visually-hidden native select for screen readers, accessibility, and automation/tests */}
      <label htmlFor="assistant-model-picker" className="assistant-sr-only">
        Model
      </label>
      <select
        id="assistant-model-picker"
        className="llm-picker-sr-select"
        value={selectValue}
        disabled={disabled || pending || options.items.length === 0}
        aria-describedby="assistant-model-scope"
        onChange={(event) => {
          const [connectionId, model] = event.target.value.split('|');
          onChange(
            connectionId && model
              ? { connection_id: connectionId, model: model === '__default__' ? null : model }
              : null,
          );
        }}
      >
        <option value="">
          {assistantDefault
            ? `Mặc định · ${sanitizeConnectionName(assistantDefault.connection_name, assistantDefault.provider)} · ${assistantDefault.requested_model}`
            : 'Mặc định của Trợ lý AI'}
        </option>
        {options.items.map((option) => (
          <optgroup
            key={option.connection_id}
            label={`${sanitizeConnectionName(option.name, option.provider)} · ${providerDisplayName(option.provider)}`}
          >
            <option value={`${option.connection_id}|__default__`}>
              Model mặc định · {option.default_model}
            </option>
            {option.models
              .filter((model) => model.kind === 'chat')
              .map((model) => (
                <option
                  key={`${option.connection_id}:${model.id}`}
                  value={`${option.connection_id}|${model.id}`}
                >
                  {model.name} · {model.id}
                </option>
              ))}
          </optgroup>
        ))}
      </select>

      {/* Main trigger button styled cleanly */}
      <button
        type="button"
        id="assistant-model-picker-button"
        className={`llm-picker-trigger ${isOpen ? 'is-open' : ''}`}
        disabled={disabled || pending || options.items.length === 0}
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        onClick={() => setIsOpen((prev) => !prev)}
      >
        <span className="llm-picker-trigger-content">
          {triggerLabel.isDefault ? (
            <span className="llm-picker-default-tag">Mặc định:</span>
          ) : null}
          <strong className="llm-picker-model-title">{triggerLabel.model}</strong>
          {triggerLabel.provider ? (
            <span className="llm-picker-provider-tag">{triggerLabel.provider}</span>
          ) : null}
        </span>
        <ChevronDown size={13} aria-hidden="true" className="llm-picker-chevron" />
      </button>

      {/* Model Popover Menu styled like Image 2 */}
      {isOpen ? (
        <div className="llm-picker-popover" role="dialog" aria-label="Chọn model AI">
          <div className="llm-picker-header">
            <div className="llm-picker-header-title">
              <Sparkles size={13} />
              <span>Chọn model</span>
            </div>
            <button
              type="button"
              className="llm-picker-close-btn"
              onClick={() => setIsOpen(false)}
              aria-label="Đóng"
            >
              <X size={13} />
            </button>
          </div>

          {/* Search Input */}
          <div className="llm-picker-search-bar">
            <Search size={13} className="llm-picker-search-icon" />
            <input
              ref={searchInputRef}
              type="text"
              className="llm-picker-search-input"
              placeholder="Search / Tìm model..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') {
                  if (searchQuery) setSearchQuery('');
                  else setIsOpen(false);
                }
              }}
            />
            {searchQuery ? (
              <button
                type="button"
                className="llm-picker-search-clear"
                onClick={() => setSearchQuery('')}
                aria-label="Xóa tìm kiếm"
              >
                <X size={12} />
              </button>
            ) : null}
          </div>

          <div className="llm-picker-scroll-area">
            {/* System Default Group (Recent / Default) */}
            {!searchQuery && (
              <div className="llm-model-group">
                <div className="llm-group-header is-system">
                  <span>Mặc định hệ thống</span>
                </div>
                <button
                  type="button"
                  className={`llm-model-item ${!value ? 'is-selected' : ''}`}
                  onClick={handleSelectDefault}
                >
                  <span className="llm-model-bullet" />
                  <div className="llm-model-item-text">
                    <span className="llm-model-name">
                      {assistantDefault
                        ? `Mặc định (${assistantDefault.requested_model})`
                        : 'Mặc định của Trợ lý AI'}
                    </span>
                    {assistantDefault ? (
                      <span className="llm-model-sub">
                        {sanitizeConnectionName(
                          assistantDefault.connection_name,
                          assistantDefault.provider,
                        )}
                      </span>
                    ) : null}
                  </div>
                  {!value ? <Check size={14} className="llm-model-check" /> : null}
                </button>
              </div>
            )}

            {/* Provider Groups */}
            {filteredGroups.map((group) => {
              const { connection, displayName, providerLabel, models, hasDefaultMatch } = group;
              const providerClass = `is-provider-${connection.provider}`;

              return (
                <div key={connection.connection_id} className="llm-model-group">
                  <div className={`llm-group-header ${providerClass}`}>
                    <span className="llm-group-provider-name">{displayName}</span>
                    <span className="llm-group-provider-badge">{providerLabel}</span>
                  </div>

                  {/* Connection default model */}
                  {hasDefaultMatch && (
                    <button
                      type="button"
                      className={`llm-model-item ${
                        value?.connection_id === connection.connection_id && value.model === null
                          ? 'is-selected'
                          : ''
                      }`}
                      onClick={() => handleSelectModel(connection.connection_id, null)}
                    >
                      <span className="llm-model-bullet" />
                      <div className="llm-model-item-text">
                        <span className="llm-model-name">Model mặc định của kết nối</span>
                        <span className="llm-model-sub">{connection.default_model}</span>
                      </div>
                      {value?.connection_id === connection.connection_id && value.model === null ? (
                        <Check size={14} className="llm-model-check" />
                      ) : null}
                    </button>
                  )}

                  {/* Individual chat models */}
                  {models.map((model: LlmModelInfo) => {
                    const isSelected =
                      value?.connection_id === connection.connection_id && value?.model === model.id;

                    return (
                      <button
                        type="button"
                        key={`${connection.connection_id}:${model.id}`}
                        className={`llm-model-item ${isSelected ? 'is-selected' : ''}`}
                        onClick={() => handleSelectModel(connection.connection_id, model.id)}
                      >
                        <span className="llm-model-bullet" />
                        <div className="llm-model-item-text">
                          <span className="llm-model-name">{model.name}</span>
                          {model.id !== model.name || model.vendor ? (
                            <span className="llm-model-sub">
                              {model.id}
                              {model.vendor ? ` · ${model.vendor}` : ''}
                            </span>
                          ) : null}
                        </div>
                        {isSelected ? <Check size={14} className="llm-model-check" /> : null}
                      </button>
                    );
                  })}
                </div>
              );
            })}

            {filteredGroups.length === 0 && (
              <div className="llm-picker-empty-results">
                <span>Không tìm thấy model nào khớp với &quot;{searchQuery}&quot;</span>
              </div>
            )}
          </div>

          {/* Footer with custom ID & Provider config link */}
          <div className="llm-picker-footer">
            {!customInputOpen ? (
              <button
                type="button"
                className="llm-picker-custom-toggle-btn"
                onClick={() => {
                  setCustomInputOpen(true);
                  setSelectedConnectionForCustom(
                    value?.connection_id || options.items[0]?.connection_id || '',
                  );
                }}
              >
                Nhập model ID tùy chỉnh…
              </button>
            ) : (
              <form className="llm-picker-custom-form" onSubmit={handleCustomSubmit}>
                {options.items.length > 1 && (
                  <select
                    className="llm-picker-custom-conn-select"
                    value={selectedConnectionForCustom}
                    onChange={(e) => setSelectedConnectionForCustom(e.target.value)}
                  >
                    {options.items.map((c) => (
                      <option key={c.connection_id} value={c.connection_id}>
                        {sanitizeConnectionName(c.name, c.provider)}
                      </option>
                    ))}
                  </select>
                )}
                <div className="llm-picker-custom-input-row">
                  <input
                    type="text"
                    className="llm-picker-custom-input"
                    placeholder="Nhập ID model (vd: glm-5-3-flash)"
                    value={customModelId}
                    onChange={(e) => setCustomModelId(e.target.value)}
                    autoFocus
                  />
                  <button
                    type="submit"
                    className="button button-primary button-small"
                    disabled={!customModelId.trim()}
                  >
                    Áp dụng
                  </button>
                  <button
                    type="button"
                    className="button button-small"
                    onClick={() => setCustomInputOpen(false)}
                  >
                    Hủy
                  </button>
                </div>
              </form>
            )}

            <div className="llm-picker-footer-meta">
              <span id="assistant-model-scope" className="llm-picker-scope-note">
                Chỉ cuộc chat này{pending ? ' · Đang lưu' : ''}
              </span>
              <Link
                to="/settings/ai"
                className="llm-picker-manage-link"
                onClick={() => setIsOpen(false)}
              >
                Quản lý Provider <ExternalLink size={11} />
              </Link>
            </div>
          </div>
        </div>
      ) : null}

      {options.items.length === 0 ? (
        <Link className="llm-picker-configure" to="/settings/ai">
          Provider <ExternalLink size={11} />
        </Link>
      ) : null}

      {error ? (
        <span className="llm-picker-error" role="status">
          Không tải được danh sách model.
          {onRetry ? <button type="button" onClick={onRetry}>Thử lại</button> : null}
        </span>
      ) : null}
    </div>
  );
};
