import React from 'react';
import type { LabScenarioExplanation } from '../../api/types';

export interface ScenarioStoryProps {
  explanation: LabScenarioExplanation;
}

/**
 * The Vietnamese narrative shown before a scenario is injected: what is
 * normal, what the fault changes, what should happen next, and how to tell
 * it recovered. This is intentionally shown ahead of the start button so a
 * presenter can narrate before clicking.
 */
export const ScenarioStory: React.FC<ScenarioStoryProps> = ({ explanation }) => {
  return (
    <section className="scenario-story" aria-label="Diễn giải kịch bản">
      <div className="scenario-story-block">
        <h3>Bối cảnh</h3>
        <p>{explanation.context}</p>
      </div>
      <div className="scenario-story-block">
        <h3>Hành vi bình thường</h3>
        <p>{explanation.normal_behavior}</p>
      </div>
      <div className="scenario-story-block">
        <h3>Thay đổi được inject</h3>
        <p>{explanation.injected_change}</p>
      </div>
      {explanation.expected_sequence.length > 0 ? (
        <div className="scenario-story-block">
          <h3>Diễn biến dự kiến</h3>
          <ol>
            {explanation.expected_sequence.map((step, index) => (
              <li key={index}>{step}</li>
            ))}
          </ol>
        </div>
      ) : null}
      {explanation.evidence_to_watch.length > 0 ? (
        <div className="scenario-story-block">
          <h3>Chứng cứ cần quan sát</h3>
          <ul>
            {explanation.evidence_to_watch.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {explanation.recovery_steps.length > 0 ? (
        <div className="scenario-story-block">
          <h3>Bước khôi phục</h3>
          <ul>
            {explanation.recovery_steps.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {explanation.success_criteria.length > 0 ? (
        <div className="scenario-story-block">
          <h3>Tiêu chí thành công</h3>
          <ul>
            {explanation.success_criteria.map((item, index) => (
              <li key={index}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
};
