/**
 * The settings page's subjects: what its list at the left names and what each holds. The page's
 * own blocks and the installed modules' are put together here, so that a module that is not
 * installed leaves no empty subject or group.
 */
export const SUBJECT_GROUPS = ["mine", "data", "manage"] as const;
export type SubjectGroup = (typeof SUBJECT_GROUPS)[number];

/** Where a block stands; ``label`` is a message key. Blocks naming the same ``id`` share it. */
export type Subject = { id: string; label: string; group: SubjectGroup };
export type SubjectBlock = { id: string; order: number; subject: Subject };
export type FilledSubject<B extends SubjectBlock> = Subject & { blocks: B[] };

/** The subjects by group, both by the first block's order; a group without one is left out. */
export function subjectGroups<B extends SubjectBlock>(blocks: readonly B[]) {
  const subjects = new Map<string, FilledSubject<B>>();
  for (const block of [...blocks].sort((a, b) => a.order - b.order)) {
    const own = subjects.get(block.subject.id);
    if (own) own.blocks.push(block);
    else subjects.set(block.subject.id, { ...block.subject, blocks: [block] });
  }
  return SUBJECT_GROUPS
    .map((group) => ({ group, subjects: [...subjects.values()].filter((item) => item.group === group) }))
    .filter(({ subjects }) => subjects.length > 0);
}

/**
 * The subject an address asks for: by name (?tab=), by the anchor of one of its blocks
 * (#data-requests; "#data-health/…" is one entry inside a block), or the tasks by their filters,
 * as links from before the subjects had addresses do. Otherwise the first one with ``fallback``.
 */
export function wantedSubject<B extends SubjectBlock>(subjects: readonly FilledSubject<B>[],
  { search, hash }: { search: string; hash: string }, tasks: string, fallback: string) {
  const query = new URLSearchParams(search);
  const anchor = decodeURIComponent(hash.replace(/^#/, "")).split("/")[0];
  const holding = anchor && subjects.find((subject) => subject.blocks.some((block) => block.id === anchor));
  if (holding) return holding.id;
  const named = query.get("tab");
  if (named && subjects.some((subject) => subject.id === named)) return named;
  return ["category", "kind", "by"].some((name) => query.has(name)) ? tasks : fallback;
}
