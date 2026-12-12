import { useState, type FormEvent } from "react";

import type { StudentDetail, updateStudent } from "./api";
import { Alert } from "./Alert";
import { Button } from "./Button";
import { Dialog } from "./Dialog";
import { Field } from "./Field";
import { requiredErrors, STUDENT_LABELS, type useServerForm } from "./forms";
import { useRanksQuery } from "./queries";
import { StudentFields, type StudentValues } from "./StudentFields";
import { StripesBeforeField } from "./StripesBeforeField";

/** Correcting a student's record: WKSA ID, names, date of birth and, for an administrator, rank; checked here and by the server. */
export function StudentEditDialog({
  student,
  form,
  saving,
  onSave,
  onClose,
}: {
  student: StudentDetail;
  form: ReturnType<typeof useServerForm>;
  saving: boolean;
  onSave: (changes: Parameters<typeof updateStudent>[1]) => void;
  onClose: () => void;
}) {
  const [details, setDetails] = useState<StudentValues>({
    wksa_id: student.wksa_id,
    first_name: student.first_name,
    last_name: student.last_name,
    date_of_birth: student.date_of_birth,
  });
  const [stripesBefore, setStripesBefore] = useState(String(student.stripes_before ?? 0));
  // Null until the administrator picks one, so a refetched student is never sent back as a correction.
  const [rank, setRank] = useState<number | null>(null);
  const ranksQuery = useRanksQuery();
  const active = ranksQuery.data?.results ?? [];
  // A rank no longer in use is not listed, but it is still the one they hold.
  const ranks = active.some((choice) => choice.id === student.current_rank)
    ? active
    : [{ id: student.current_rank, name: student.current_rank_name }, ...active];

  function save(event: FormEvent) {
    event.preventDefault();
    form.reset();

    const errors = requiredErrors({
      first_name: [details.first_name, STUDENT_LABELS.first_name],
      last_name: [details.last_name, STUDENT_LABELS.last_name],
      date_of_birth: [details.date_of_birth, STUDENT_LABELS.date_of_birth],
    });

    if (Object.keys(errors).length > 0) {
      form.setClientErrors(errors);
      return;
    }

    onSave({
      // Sent only when changed: the server allows one change, a student ID
      // to the black belt ID, and refuses any other.
      ...(details.wksa_id !== student.wksa_id ? { wksa_id: details.wksa_id } : {}),
      first_name: details.first_name.trim(),
      last_name: details.last_name.trim(),
      date_of_birth: details.date_of_birth,
      // Sent only when changed: only an administrator may correct it.
      ...(rank !== null && rank !== student.current_rank ? { current_rank: rank } : {}),
      // Sent only when changed: once fixed, the server refuses any change.
      ...(student.can_set_stripes_before && stripesBefore !== String(student.stripes_before ?? 0)
        ? { stripes_before: stripesBefore === "" ? 0 : Number(stripesBefore) }
        : {}),
    });
  }

  return (
    <Dialog title="Edit student record" closeLabel="Close dialog" onClose={onClose} canClose={!saving}>
      {form.banner && <Alert className="form-alert">{form.banner}</Alert>}

      <form className="stack" onSubmit={save} noValidate>
        <div className="stack">
          <StudentFields
            parts={["wksa_id", "names", "date_of_birth"]}
            values={details}
            onChange={(changes) => setDetails((current) => ({ ...current, ...changes }))}
            form={form}
            disabled={saving}
            wksaIdHint={
              student.wksa_id_can_change
                ? "Correct a mistyped ID, or record the black belt ID handed out at the national grading."
                : "Correct a mistyped black belt ID. It never goes back to a student ID."
            }
            focusFirstName
          />
          {student.rank_can_change && (
            <Field
              label="Current rank"
              hint="Correct a rank entered by mistake. A promotion at a grading changes it on its own."
              error={
                form.errorFor("current_rank") ??
                (ranksQuery.isError ? "The ranks could not be loaded. Reload the page to try again." : undefined)
              }
            >
              {(control) => (
                <select
                  {...control}
                  value={rank ?? student.current_rank}
                  onChange={(event) => setRank(Number(event.target.value))}
                  disabled={saving || active.length === 0}
                >
                  {ranks.map((choice) => (
                    <option key={choice.id} value={choice.id}>
                      {choice.name}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          )}
          {student.can_set_stripes_before && (
            <StripesBeforeField
              value={stripesBefore}
              onChange={setStripesBefore}
              error={form.errorFor("stripes_before")}
              disabled={saving}
            />
          )}
        </div>

        <div className="action-row action-row--end">
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={saving}>
            {saving ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
