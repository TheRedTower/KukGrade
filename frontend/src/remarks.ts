import type { CandidateAssessmentItem } from "./api";

/**
 * A change worth showing with its reason: any change after the first mark, and
 * any change made after the lock (even a first mark, which then needs a reason),
 * but never a quiet one (a person fixing their own mark while marking).
 */
export function isReasonedChange(change: { sequence: number; after_lock: boolean; quiet: boolean }): boolean {
  return !change.quiet && (change.sequence > 1 || change.after_lock);
}

/** Whether an item has anything for ItemRemarks to show: a comment or a reasoned change. */
export function hasRemarks(item: Pick<CandidateAssessmentItem, "comments" | "changes">): boolean {
  return item.comments.length > 0 || item.changes.some(isReasonedChange);
}
