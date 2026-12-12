import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { SessionNotes } from "./SessionParts";

describe("SessionNotes", () => {
  it("keeps what was typed, unsaveable, once the notes may no longer be changed", async () => {
    const user = userEvent.setup();
    const notes = (editable: boolean) => (
      <SessionNotes notes="Bring belts." editable={editable} saving={false} onSave={vi.fn()} />
    );
    const { rerender } = render(notes(true));

    await user.click(screen.getByTestId("gsd-edit-notes-btn"));
    expect(screen.getByTestId("gsd-notes-textarea")).toBeVisible();

    await user.type(screen.getByTestId("gsd-notes-textarea"), " And water.");

    // The grading was locked meanwhile: the server's flag turned false.
    rerender(notes(false));
    expect(screen.getByTestId("gsd-notes-textarea")).toHaveValue("Bring belts. And water.");
    expect(screen.getByText("This grading can no longer be changed.")).toBeVisible();
    expect(screen.getByTestId("gsd-save-notes-btn")).toBeDisabled();
  });
});
