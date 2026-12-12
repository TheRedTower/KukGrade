import { useState, type FormEvent } from "react";

import type { GradingSession, updateGradingSession } from "./api";
import { Alert } from "./Alert";
import { Button } from "./Button";
import { Dialog } from "./Dialog";
import { Field } from "./Field";
import { requiredErrors, SESSION_CLOSED, SESSION_LABELS, type useServerForm } from "./forms";

type Details = Pick<GradingSession, "title" | "grading_date" | "location">;

/** Changing a grading's title, date and location; its notes are edited in their own card. */
export function SessionEditDialog({
  session,
  form,
  saving,
  onSave,
  onClose,
}: {
  session: GradingSession;
  form: ReturnType<typeof useServerForm>;
  saving: boolean;
  onSave: (changes: Parameters<typeof updateGradingSession>[1]) => void;
  onClose: () => void;
}) {
  // As the dialog opened: a refetch while it is open must not turn someone else's saved change into "changed here".
  const [start] = useState<Details>({
    title: session.title,
    grading_date: session.grading_date,
    location: session.location ?? "",
  });
  const [details, setDetails] = useState<Details>(start);
  const change = (changes: Partial<Details>) => setDetails((current) => ({ ...current, ...changes }));
  // Fixed meanwhile (someone was registered): the grading's saved date, and the field says why.
  const date = session.can_change_date ? details.grading_date : session.grading_date;
  // Locked or finished meanwhile: what was typed stays, to copy, but is not saved.
  const closed = !session.can_edit_details;

  function save(event: FormEvent) {
    event.preventDefault();
    form.reset();
    const errors = requiredErrors({
      title: [details.title, SESSION_LABELS.title],
      grading_date: [date, SESSION_LABELS.grading_date],
    });
    if (Object.keys(errors).length > 0) {
      form.setClientErrors(errors);
      return;
    }
    const typed: Details = {
      title: details.title.trim(),
      // A fixed date is never sent: it is not this dialog's to change.
      grading_date: session.can_change_date ? date : start.grading_date,
      location: details.location?.trim(),
    };
    // Only what was changed here is sent, so a change someone else saved meanwhile is not written back.
    const changes = Object.fromEntries(
      Object.entries(typed).filter(([field, value]) => value !== start[field as keyof Details]),
    );
    if (Object.keys(changes).length === 0) onClose();
    else onSave(changes);
  }

  return (
    <Dialog title="Edit grading details" closeLabel="Close dialog" onClose={onClose} canClose={!saving}>
      <form className="stack" onSubmit={save} noValidate>
        {(form.banner || closed) && <Alert>{form.banner ?? SESSION_CLOSED}</Alert>}
        <Field label={SESSION_LABELS.title} required error={form.errorFor("title")}>
          {(control) => (
            <input
              {...control}
              type="text"
              value={details.title}
              onChange={(e) => change({ title: e.target.value })}
              disabled={saving}
            />
          )}
        </Field>
        <Field
          label={SESSION_LABELS.grading_date}
          required
          error={
            // Only a date changed here, then fixed meanwhile, is put back.
            details.grading_date !== start.grading_date && details.grading_date !== date
              ? "Someone was registered meanwhile, so the date stays as it was."
              : form.errorFor("grading_date")
          }
          hint={session.can_change_date ? undefined : "The date is fixed once candidates are registered."}
        >
          {(control) => (
            <input
              {...control}
              type="date"
              value={date}
              onChange={(e) => session.can_change_date && change({ grading_date: e.target.value })}
              disabled={saving}
              // Read-only rather than disabled, so it can still be reached and its reason read.
              readOnly={!session.can_change_date}
            />
          )}
        </Field>
        <Field
          label={
            <>
              {SESSION_LABELS.location} <small>(optional)</small>
            </>
          }
          error={form.errorFor("location")}
        >
          {(control) => (
            <input
              {...control}
              type="text"
              value={details.location}
              onChange={(e) => change({ location: e.target.value })}
              disabled={saving}
            />
          )}
        </Field>

        <div className="action-row action-row--end">
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={saving || closed}>
            {saving ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
