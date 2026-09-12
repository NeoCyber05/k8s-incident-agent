import { describe, expect, it } from 'vitest';
import { toolLabel } from './toolPresentation';

describe('toolLabel', () => {
  it('renders a friendly label for load_skill', () => {
    expect(toolLabel('load_skill')).toBe('Nạp playbook');
  });
});
