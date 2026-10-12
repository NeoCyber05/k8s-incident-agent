import React, { createContext, useContext } from 'react';
import { Boxes } from 'lucide-react';

/** Service names the surrounding page knows about; agent messages render them as chips. */
export const KnownServicesContext = createContext<ReadonlySet<string>>(new Set());

export const useKnownServices = () => useContext(KnownServicesContext);

export const ServiceChip: React.FC<{ name: string }> = ({ name }) => (
  <span className="service-chip" title={`Dịch vụ ${name}`}>
    <Boxes size={11} aria-hidden="true" />
    {name}
  </span>
);

const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * Plain prose only chips distinctive identifiers (containing "-", "_" or ".") so
 * ordinary words such as "search" or "frontend" are not mistaken for services.
 * Inline code is matched on any known name: the agent quoted it deliberately.
 */
const isDistinctive = (name: string) => /[-_.]/.test(name) && name.length >= 4;

export function buildMentionPattern(services: ReadonlySet<string>): RegExp | null {
  const names = Array.from(services).filter(isDistinctive).sort((left, right) => right.length - left.length);
  if (names.length === 0) return null;
  return new RegExp(`(?<![\\w-])(${names.map(escapeRegExp).join('|')})(?![\\w-])`, 'g');
}

export function chipText(text: string, pattern: RegExp | null): React.ReactNode {
  if (!pattern) return text;
  const parts = text.split(pattern);
  if (parts.length === 1) return text;
  // split() with one capture group alternates plain text and matched names.
  return parts.map((part, index) => (index % 2 === 1 ? <ServiceChip key={`${part}-${index}`} name={part} /> : part));
}

export function chipChildren(children: React.ReactNode, pattern: RegExp | null): React.ReactNode {
  if (!pattern) return children;
  return React.Children.map(children, (child) => (typeof child === 'string' ? chipText(child, pattern) : child));
}
