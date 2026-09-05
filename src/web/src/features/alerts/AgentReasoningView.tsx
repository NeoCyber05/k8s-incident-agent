import React, { useState } from 'react';
import {
  AlertCircle,
  BrainCircuit,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Code2,
  Cpu,
  Sparkles,
  Terminal,
  Wrench,
} from 'lucide-react';
import { ToolCall } from '../../api/types';

interface AgentReasoningViewProps {
  agentThoughts?: string[];
  toolCalls?: ToolCall[];
  model?: string;
  className?: string;
}

interface ParsedThought {
  badge: string;
  points: string[];
}

const parseThought = (thought: string, index: number): ParsedThought => {
  const normalized = thought.trim();
  const stepMatch = normalized.match(
    /^((?:Bước|Step)\s*\d+(?:\s*\([^)]*\))?|\d+[\.\)])\s*:?\s*(.*)$/iu
  );
  let badge = stepMatch ? stepMatch[1].trim() : `Step ${index + 1}`;
  if (badge.toLowerCase().startsWith('bước')) {
    badge = badge.replace(/^bước/iu, 'Step');
  }

  const detail = (stepMatch ? stepMatch[2] : normalized)
    .replace(/^[:\-–]\s*/, '')
    .trim();
  const points = detail
    .split(/(?<=[.!?])\s+(?=(?:[A-ZÀ-Ỹ\[]|["'“‘][A-ZÀ-Ỹ]))/u)
    .map((point) => point.trim())
    .filter(Boolean);

  return {
    badge,
    points: points.length > 0 ? points : [detail || normalized],
  };
};

const formatActionValue = (value: unknown) => {
  if (typeof value === 'string') return JSON.stringify(value);
  const serialized = JSON.stringify(value);
  return serialized === undefined ? String(value) : serialized;
};

const formatAction = (call: ToolCall) => {
  const args = Object.entries(call.args || {})
    .map(([key, value]) => `${key}=${formatActionValue(value)}`)
    .join(', ');
  return `${call.tool}[${args}]`;
};

export const AgentReasoningView: React.FC<AgentReasoningViewProps> = ({
  agentThoughts = [],
  toolCalls = [],
  model,
  className = '',
}) => {
  const [expandedTools, setExpandedTools] = useState<Record<number, boolean>>({});

  const hasThoughts = agentThoughts.length > 0;
  const hasTools = toolCalls.length > 0;

  if (!hasThoughts && !hasTools) {
    return null;
  }

  const toggleToolExpand = (index: number) => {
    setExpandedTools((prev) => ({
      ...prev,
      [index]: !prev[index],
    }));
  };

  const getToolIcon = (toolName: string) => {
    if (toolName.includes('prometheus') || toolName.includes('metric')) {
      return <Cpu size={14} className="tool-type-icon metric-icon" />;
    }
    if (toolName.includes('loki') || toolName.includes('log')) {
      return <Terminal size={14} className="tool-type-icon log-icon" />;
    }
    if (toolName.includes('runbook')) {
      return <Code2 size={14} className="tool-type-icon runbook-icon" />;
    }
    return <Wrench size={14} className="tool-type-icon" />;
  };

  const renderToolActivity = (continues: boolean) => (
    <div className="tool-activity-event">
      <div className="step-indicator">
        <span className="tool-event-marker" aria-hidden="true">
          <Wrench size={12} />
        </span>
        {continues && <span className="step-line" />}
      </div>

      <div className="tool-activity-card">
        <div className="tool-activity-title">
          <span className="step-tag tool-activity-tag">Tool activity ({toolCalls.length})</span>
          <span className="subtle">Telemetry evidence collection</span>
        </div>

        <div className="tool-calls-grid">
          {toolCalls.map((call, idx) => {
            const isExpanded = !!expandedTools[idx];
            const isSuccess = call.status === 'success';

            return (
              <div
                className={`tool-call-card ${isSuccess ? 'tool-success' : 'tool-unavailable'}`}
                key={`${call.tool}-${idx}`}
              >
                <div className="tool-card-main">
                  <div className="tool-header">
                    <div className="tool-identity">
                      {getToolIcon(call.tool)}
                      <span className="trace-kind trace-kind-action">
                        ACTION {String(idx + 1).padStart(2, '0')}
                      </span>
                    </div>
                    <div className="tool-badges">
                      <span
                        className="badge badge-square"
                        data-tone={isSuccess ? 'success' : 'warning'}
                      >
                        {isSuccess ? (
                          <>
                            <CheckCircle2 size={11} style={{ marginRight: 4 }} /> Success
                          </>
                        ) : (
                          <>
                            <AlertCircle size={11} style={{ marginRight: 4 }} /> Unavailable
                          </>
                        )}
                      </span>
                      {call.args && Object.keys(call.args).length > 0 && (
                        <button
                          type="button"
                          className="button button-ghost button-xs"
                          onClick={() => toggleToolExpand(idx)}
                          aria-label="View tool parameters"
                          aria-expanded={isExpanded}
                        >
                          {isExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                          <span className="mono">Params</span>
                        </button>
                      )}
                    </div>
                  </div>

                  <code className="tool-action-command">{formatAction(call)}</code>

                  <div className="tool-observation">
                    <span className="trace-kind trace-kind-observation">OBSERVATION</span>
                    <p className="tool-summary">{call.summary}</p>
                  </div>

                  {isExpanded && call.args && (
                    <div className="tool-args-drawer">
                      <span className="args-title">Tool arguments</span>
                      <pre className="tool-args-pre">{JSON.stringify(call.args, null, 2)}</pre>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );

  return (
    <section className={`agent-reasoning-panel ${className}`} aria-label="Agent Execution Trace">
      <div className="agent-reasoning-header">
        <div className="agent-reasoning-title">
          <Sparkles size={16} className="sparkle-icon" />
          <div>
            <h4>Agent Execution Trace</h4>
            <p className="subtle">
              {model ? `Model: ${model} · ` : ''}
              Persisted reasoning summaries and telemetry tool invocations
            </p>
          </div>
        </div>
      </div>

      <div className="agent-reasoning-content">
        <section className="trace-section" aria-label="Reasoning and tool activity">
          <div className="trace-section-heading">
            <BrainCircuit size={14} />
            <h5>
              {hasThoughts
                ? `Reasoning steps (${agentThoughts.length})`
                : `Tool activity (${toolCalls.length})`}
            </h5>
          </div>

          <div className="reasoning-timeline" aria-label="Execution timeline">
            {!hasThoughts && hasTools && renderToolActivity(false)}

            {agentThoughts.map((thought, idx) => {
              const parsedThought = parseThought(thought, idx);
              const showToolsAfterStep = idx === 0 && hasTools;
              const continues = idx < agentThoughts.length - 1 || showToolsAfterStep;

              return (
                <React.Fragment key={idx}>
                  <div className="reasoning-step">
                    <div className="step-indicator">
                      <span className="step-number">{idx + 1}</span>
                      {continues && <span className="step-line" />}
                    </div>
                    <div className="step-card">
                      <div className="step-header">
                        <span className="trace-kind trace-kind-thought">
                          THOUGHT {String(idx + 1).padStart(2, '0')}
                        </span>
                        <span className="thought-stage">{parsedThought.badge}</span>
                      </div>
                      <ul className="step-points" aria-label={`Step ${idx + 1} details`}>
                        {parsedThought.points.map((point, pointIdx) => (
                          <li className="step-point" key={pointIdx}>{point}</li>
                        ))}
                      </ul>
                    </div>
                  </div>

                  {showToolsAfterStep && renderToolActivity(idx < agentThoughts.length - 1)}
                </React.Fragment>
              );
            })}
          </div>
        </section>
      </div>
    </section>
  );
};
