/** Minimal best-effort YAML-frontmatter reader for client-side preview only.
 *
 * This is NOT a general YAML parser: it only understands the handful of
 * scalar and simple list shapes runbooks actually use (`key: value` and
 * `key:` followed by `- item` lines). The server is the source of truth for
 * validation; this just gives the uploader an instant preview before the
 * round-trip.
 */
export interface ParsedFrontmatterPreview {
  id: string;
  title: string;
  service: string;
  severity: string;
  tags: string[];
  symptoms: string[];
}

function stripQuotes(value: string): string {
  const trimmed = value.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function parseInlineList(value: string): string[] {
  const trimmed = value.trim();
  if (!trimmed.startsWith('[') || !trimmed.endsWith(']')) return [];
  return trimmed
    .slice(1, -1)
    .split(',')
    .map((item) => stripQuotes(item))
    .filter(Boolean);
}

export function parseFrontmatterPreview(text: string): ParsedFrontmatterPreview | null {
  const match = /^---\s*\n([\s\S]*?)\n---\s*\n/.exec(text);
  if (!match) return null;
  const lines = match[1].split('\n');

  const scalars: Record<string, string> = {};
  const lists: Record<string, string[]> = {};
  let currentListKey: string | null = null;

  for (const rawLine of lines) {
    const listItem = /^\s*-\s*(.*)$/.exec(rawLine);
    if (listItem && currentListKey) {
      lists[currentListKey] = [...(lists[currentListKey] ?? []), stripQuotes(listItem[1])];
      continue;
    }
    const kv = /^([A-Za-z0-9_]+):\s*(.*)$/.exec(rawLine);
    if (!kv) {
      currentListKey = null;
      continue;
    }
    const [, key, value] = kv;
    if (value.trim() === '') {
      currentListKey = key;
      continue;
    }
    currentListKey = null;
    const inline = parseInlineList(value);
    if (inline.length) lists[key] = inline;
    else scalars[key] = stripQuotes(value);
  }

  const id = scalars.id ?? '';
  if (!id) return null;

  return {
    id,
    title: scalars.title ?? id,
    service: scalars.service ?? '*',
    severity: scalars.severity ?? 'medium',
    tags: lists.tags ?? [],
    symptoms: lists.symptoms ?? [],
  };
}
