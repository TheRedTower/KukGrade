import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";

import { AssessmentItemRow } from "./AssessmentParts";
import type { CandidateAssessmentItem } from "./api";
import { CHOICES, jsonResponse, stubFetch } from "./appTestSupport";

const mine = (id: number, body: string) => ({
  id,
  author_name: "Lee Coach",
  body,
  created_at: "2026-09-18T10:30:00Z",
  after_lock: false,
  edited_at: null,
  can_edit: true,
});

const item: CandidateAssessmentItem = {
  id: 1002,
  item_name: "Ap Cha Gi (Front Kick)",
  korean_name: "앞차기",
  category: "KICKING",
  category_display: "Kicking",
  category_is_core: true,
  reason_required: false,
  can_clear: true,
  position: 2,
  required: true,
  display_range: "",
  requirement_notes: "",
  notation: "",
  result: "MET",
  result_display: "Met",
  assessor_name: "KSN Lee Coach",
  assessed_at: "2026-09-18T10:15:00Z",
  comments: [mine(801, "Good kicks"), mine(802, "Steady stance")],
  changes: [],
};

function row(canEdit: boolean, isCommentOpen = false): ReactElement {
  return (
    <AssessmentItemRow
      item={item}
      canEdit={canEdit}
      pendingResult={null}
      isCommentOpen={isCommentOpen}
      onMark={() => {}}
      onAskChange={() => {}}
      onCancelChange={() => {}}
      onChangeResult={() => Promise.resolve()}
      onToggleComment={() => {}}
      onCloseComment={() => {}}
      onAddComment={() => Promise.resolve()}
      onEditComment={() => Promise.resolve()}
    />
  );
}

// Marking can close while a box is open (completed or locked elsewhere): what
// was typed stays to copy, and nothing new is offered.
describe("an open comment box when marking closes", () => {
  let client: QueryClient;
  const wrap = (element: ReactElement) => <QueryClientProvider client={client}>{element}</QueryClientProvider>;

  beforeEach(() => {
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    stubFetch(() => jsonResponse(200, CHOICES));
  });

  it("keeps a new comment's words", async () => {
    const user = userEvent.setup();
    const { rerender } = render(wrap(row(true, true)));
    await user.type(screen.getByTestId("caw-comment-input-1002"), "Low chamber");

    rerender(wrap(row(false, true)));

    expect(screen.getByTestId("caw-comment-input-1002")).toHaveValue("Low chamber");
  });

  it("keeps a reworded comment's words and offers no other Edit", async () => {
    const user = userEvent.setup();
    const { rerender } = render(wrap(row(true)));
    await user.click(screen.getByTestId("btn-comment-edit-801"));
    await user.type(screen.getByTestId("caw-comment-edit-input-801"), ", low chamber");

    rerender(wrap(row(false)));

    expect(screen.getByTestId("caw-comment-edit-input-801")).toHaveValue("Good kicks, low chamber");
    expect(screen.queryByTestId("btn-comment-edit-802")).toBeNull();
  });
});
