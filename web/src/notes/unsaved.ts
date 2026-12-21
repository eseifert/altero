/**
 * Edits typed and not yet written, for whatever is about to make writing them
 * impossible: the trash, which the server refuses to edit, and signing out.
 *
 * An editor closing saves for itself. This is for what happens *before* it is
 * closed and would leave its save nothing to succeed at.
 */
const writers = new Set<() => Promise<void>>()

/** Has ``write`` called before such a change; the answer takes it back out. */
export function holdsEdits(write: () => Promise<void>): () => void {
  writers.add(write)
  return () => writers.delete(write)
}

/** Writes everything waiting. An edit that cannot be written says so itself. */
export async function writeEdits(): Promise<void> {
  await Promise.allSettled([...writers].map((write) => write()))
}
