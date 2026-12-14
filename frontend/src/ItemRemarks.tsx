/**
 * What was written on one requirement: every change of mark that carries a
 * reason (any change after the first mark, and any made after the lock, but
 * never a quiet one) and every comment, oldest first, each with who, when, and
 * whether it came after the lock or was edited. The one way the scoring rows,
 * the sealed evidence and the assessment record show them, so the permanent
 * record holds everything the marking screen does. Given `onEditComment` (the
 * marking screen), a comment its viewer may reword (`can_edit`) offers Edit.
 */
import { useRef, useState } from "react";

import type { CandidateAssessmentItem } from "./api";
import { formatShortDateTime } from "./dates";
import { ItemDraftBox } from "./ItemDraftBox";
import { isReasonedChange } from "./remarks";

type Remarked = Pick<CandidateAssessmentItem, "id" | "item_name" | "comments" | "changes">;

function ByLine({ name, at, afterLock, edited }: { name: string; at: string; afterLock: boolean; edited?: boolean }) {
  return (
    <span className="remarks__by">
      {" "}
      — {name}, {formatShortDateTime(at)}
      {afterLock ? ", after the lock" : ""}
      {edited ? ", edited" : ""}
    </span>
  );
}

export function ItemRemarks({
  item,
  onEditComment,
  offerEdit = true,
}: {
  item: Remarked;
  /** Saves a reworded comment; rejecting keeps the box open with the text in it. */
  onEditComment?: (commentId: number, body: string) => Promise<unknown>;
  /** Whether Edit is offered now (marks are open); a box already open stays. */
  offerEdit?: boolean;
}) {
  const [editingId, setEditingId] = useState<number | null>(null);
  // Closing the box brings Edit back; focus goes to it so a keyboard user is
  // not dropped onto the document.
  const returnFocusTo = useRef<number | null>(null);
  // An open box stays open if editing closes meanwhile (completed elsewhere):
  // the words typed stay to copy, and Save says the comment was not saved.

  const remarks = [
    ...item.changes.filter(isReasonedChange).map((change) => ({
      at: change.changed_at,
      line: (
        <li
          key={`change-${change.sequence}`}
          className="remarks__item remarks__item--change"
          data-testid={`remark-change-${item.id}-${change.sequence}`}
        >
          Changed from {change.from_result_display} to {change.to_result_display}
          {`: “${change.reason}”`}
          <ByLine name={change.changed_by_name} at={change.changed_at} afterLock={change.after_lock} />
        </li>
      ),
    })),
    ...item.comments.map((comment) => ({
      at: comment.created_at,
      line: (
        <li key={`comment-${comment.id}`} className="remarks__item" data-testid={`remark-comment-${comment.id}`}>
          {editingId === comment.id && onEditComment ? (
            <ItemDraftBox
              ariaLabel={`Your comment on ${item.item_name}`}
              placeholder="Reword your comment"
              saveLabel="Save comment"
              initial={comment.body}
              inputTestId={`caw-comment-edit-input-${comment.id}`}
              saveTestId={`btn-comment-edit-save-${comment.id}`}
              cancelTestId={`btn-comment-edit-cancel-${comment.id}`}
              onSubmit={(body) => onEditComment(comment.id, body)}
              onClose={() => {
                returnFocusTo.current = comment.id;
                setEditingId(null);
              }}
            />
          ) : (
            <>
              “{comment.body}”
              <ByLine
                name={comment.author_name}
                at={comment.created_at}
                afterLock={comment.after_lock}
                edited={comment.edited_at !== null}
              />
              {onEditComment && offerEdit && comment.can_edit && (
                <>
                  {" "}
                  <button
                    type="button"
                    className="caw-row-tool meta"
                    aria-label={`Edit your comment from ${formatShortDateTime(comment.created_at)} on ${item.item_name}`}
                    onClick={() => setEditingId(comment.id)}
                    ref={(button) => {
                      if (button && returnFocusTo.current === comment.id) {
                        returnFocusTo.current = null;
                        button.focus();
                      }
                    }}
                    data-testid={`btn-comment-edit-${comment.id}`}
                  >
                    Edit
                  </button>
                </>
              )}
            </>
          )}
        </li>
      ),
    })),
  ].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));

  if (remarks.length === 0) return null;
  return <ul className="remarks">{remarks.map((remark) => remark.line)}</ul>;
}
