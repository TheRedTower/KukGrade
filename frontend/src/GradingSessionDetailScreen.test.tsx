import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GradingSessionDetailScreen } from "./GradingSessionDetailScreen";
import { ApiError, type AuthUser, type GradingCandidateRoster, type GradingSession } from "./api";
import { sessionServed } from "./appTestSupport";

let currentUser: AuthUser;
const mockGetGradingSession = vi.fn();
const mockGetAllGradingCandidates = vi.fn();
const mockDeleteGradingSession = vi.fn();
const mockGetAllGradingSessions = vi.fn();
const mockMoveGradingCandidate = vi.fn();
const mockDeleteGradingCandidate = vi.fn();
const mockUpdateGradingSession = vi.fn();
const mockArchiveGradingSession = vi.fn();
const mockRestoreGradingSession = vi.fn();
const mockDownloadCandidateRecords = vi.fn();
const mockPrintGradingSheets = vi.fn();
const mockDownloadSessionSummary = vi.fn();
const mockSaveFile = vi.fn();

vi.mock("./saveFile", () => ({
  saveFile: (...args: unknown[]) => mockSaveFile(...args),
}));

vi.mock("./auth", () => ({
  useAuth: () => ({ user: currentUser, status: "authenticated" }),
}));

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return {
    ...actual,
    getGradingSession: (...args: unknown[]) => mockGetGradingSession(...args),
    getAllGradingCandidates: (...args: unknown[]) => mockGetAllGradingCandidates(...args),
    deleteGradingSession: (...args: unknown[]) => mockDeleteGradingSession(...args),
    getAllGradingSessions: (...args: unknown[]) => mockGetAllGradingSessions(...args),
    moveGradingCandidate: (...args: unknown[]) => mockMoveGradingCandidate(...args),
    deleteGradingCandidate: (...args: unknown[]) => mockDeleteGradingCandidate(...args),
    updateGradingSession: (...args: unknown[]) => mockUpdateGradingSession(...args),
    archiveGradingSession: (...args: unknown[]) => mockArchiveGradingSession(...args),
    restoreGradingSession: (...args: unknown[]) => mockRestoreGradingSession(...args),
    downloadCandidateRecords: (...args: unknown[]) => mockDownloadCandidateRecords(...args),
    printGradingSheets: (...args: unknown[]) => mockPrintGradingSheets(...args),
    downloadSessionSummary: (...args: unknown[]) => mockDownloadSessionSummary(...args),
  };
});

const adminUser: AuthUser = {
  id: "admin-user",
  email: "admin@example.com",
  first_name: "Admin",
  last_name: "User",
  full_name: "Admin User",
  role_display: "Administrator",
  can_make_final_grading_decision: false,
  can_promote_student: true,
  can_override_locked_session: true,
  can_view_grading_audit_log: false,
  can_manage_users: true,
  can_import_data: true,
  can_reconcile_imported_history: true,
  can_delete_students: true,
  can_read_audit_log: true,
  can_set_stripes_before: false,
  must_change_password: false,
};

const instructorUser: AuthUser = {
  ...adminUser,
  id: "instructor-user",
  email: "instructor@example.com",
  role_display: "Instructor",
  can_promote_student: false,
  can_override_locked_session: false,
  can_manage_users: false,
  can_import_data: false,
  can_reconcile_imported_history: false,
  can_delete_students: false,
  can_read_audit_log: false,
  can_set_stripes_before: false,
};

function lockedSession(): GradingSession {
  return {
    id: 7,
    title: "March 2027 Riverside Grading",
    grading_date: "2027-03-20",
    status: "LOCKED",
    status_display: "Locked",
    candidate_count: 0,
    completed_assessment_count: 0,
    awaiting_decision_count: 0,
    ...sessionServed("LOCKED"),
    can_be_deleted: false,
    archived_at: null,
    can_be_archived: false,
    can_be_restored: false,
    can_download_summary: false,
    can_print_grading_sheets: false,
    location: "Riverside",
    notes: "",
  };
}

function emptyPage() {
  return { count: 0, next: null, previous: null, results: [] };
}

function renderScreen() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/gradings/7"]}>
        <Routes>
          <Route path="/gradings/:id" element={<GradingSessionDetailScreen />} />
          <Route path="/gradings" element={<h1>Gradings list</h1>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("GradingSessionDetailScreen delete action on a locked session", () => {
  beforeEach(() => {
    mockGetGradingSession.mockReset().mockResolvedValue(lockedSession());
    mockGetAllGradingCandidates.mockReset().mockResolvedValue(emptyPage());
    mockDeleteGradingSession.mockReset().mockResolvedValue(undefined);
  });

  it("does not offer a delete menu item for a non-administrator", async () => {
    currentUser = instructorUser;
    const user = userEvent.setup();

    renderScreen();
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "March 2027 Riverside Grading" })).toBeInTheDocument(),
    );

    await user.click(screen.getByRole("button", { name: /Session actions/i }));

    expect(screen.queryByRole("menuitem", { name: "Delete session" })).not.toBeInTheDocument();
  });

  it("offers no Session actions button when a finished session leaves the viewer nothing to do", async () => {
    currentUser = instructorUser;
    mockGetGradingSession.mockResolvedValue({
      ...lockedSession(),
      status: "COMPLETED",
      status_display: "Completed",
      ...sessionServed("COMPLETED"),
    });
    renderScreen();

    await screen.findByRole("heading", { name: "March 2027 Riverside Grading" });
    expect(screen.queryByTestId("gsd-actions-btn")).not.toBeInTheDocument();
  });

  it("moves focus to the heading when completing a session takes the menu away", async () => {
    currentUser = instructorUser;
    const completed = {
      ...lockedSession(),
      status: "COMPLETED",
      status_display: "Completed",
      ...sessionServed("COMPLETED"),
    };
    mockUpdateGradingSession.mockImplementation(async () => {
      mockGetGradingSession.mockResolvedValue(completed);
      return completed;
    });
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByTestId("gsd-actions-btn"));
    await user.click(screen.getByRole("menuitem", { name: "Complete session" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(screen.queryByTestId("gsd-actions-btn")).not.toBeInTheDocument());
    expect(screen.getByRole("heading", { name: "March 2027 Riverside Grading" })).toHaveFocus();
  });

  it("keeps Session actions on a finished session for someone who can read its audit events", async () => {
    currentUser = adminUser;
    mockGetGradingSession.mockResolvedValue({
      ...lockedSession(),
      status: "COMPLETED",
      status_display: "Completed",
      ...sessionServed("COMPLETED"),
    });
    renderScreen();

    expect(await screen.findByTestId("gsd-actions-btn")).toBeVisible();
  });

  it("lets an administrator delete a locked session after confirming", async () => {
    currentUser = adminUser;
    // The server decides per user: an administrator may delete any status.
    // Locking needs every assessment complete, so a locked session holds work.
    mockGetGradingSession.mockResolvedValue({ ...lockedSession(), can_be_deleted: true, has_recorded_work: true });
    const user = userEvent.setup();

    renderScreen();
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "March 2027 Riverside Grading" })).toBeInTheDocument(),
    );

    await user.click(screen.getByRole("button", { name: /Session actions/i }));
    await user.click(screen.getByRole("menuitem", { name: "Delete session" }));

    const dialog = await screen.findByRole("dialog", {
      name: "Delete Grading Session",
    });
    expect(dialog).toHaveTextContent("every assessment recorded in it");

    await user.click(screen.getByRole("button", { name: "Delete session" }));

    await waitFor(() => expect(mockDeleteGradingSession).toHaveBeenCalledWith(7));
    await waitFor(() => expect(screen.getByText("Gradings list")).toBeInTheDocument());
  });

  it("offers the final decisions and the ledger only when the server says results are open", async () => {
    currentUser = adminUser;
    mockGetGradingSession.mockResolvedValue({ ...lockedSession(), results_open: false });
    renderScreen();

    expect(await screen.findByRole("heading", { name: "March 2027 Riverside Grading" })).toBeVisible();
    expect(screen.queryByTestId("gsd-final-decisions-btn")).not.toBeInTheDocument();
    expect(screen.queryByTestId("gsd-promotion-ledger-btn")).not.toBeInTheDocument();
  });

  it("warns of erased assessments only when the server says work is recorded", async () => {
    currentUser = adminUser;
    mockGetGradingSession.mockResolvedValue({ ...lockedSession(), can_be_deleted: true, has_recorded_work: false });
    const user = userEvent.setup();

    renderScreen();
    await user.click(await screen.findByRole("button", { name: /Session actions/i }));
    await user.click(screen.getByRole("menuitem", { name: "Delete session" }));

    const dialog = await screen.findByRole("dialog", { name: "Delete Grading Session" });
    expect(dialog).not.toHaveTextContent("every assessment recorded in it");
    expect(dialog).toHaveTextContent("This action cannot be undone.");
  });
});

describe("GradingSessionDetailScreen archiving", () => {
  const completed = (): GradingSession => ({
    ...lockedSession(),
    status: "COMPLETED",
    status_display: "Completed",
    ...sessionServed("COMPLETED"),
  });

  beforeEach(() => {
    currentUser = adminUser;
    mockGetAllGradingCandidates.mockReset().mockResolvedValue(emptyPage());
    mockArchiveGradingSession.mockReset();
    mockRestoreGradingSession.mockReset();
  });

  it("archives a finished session after confirming, and says it is kept", async () => {
    mockGetGradingSession.mockReset().mockResolvedValue({ ...completed(), can_be_archived: true });
    const archived = { ...completed(), archived_at: "2027-04-01T10:00:00Z", can_be_restored: true };
    mockArchiveGradingSession.mockImplementation(async () => {
      mockGetGradingSession.mockResolvedValue(archived);
      return archived;
    });
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByTestId("gsd-actions-btn"));
    await user.click(screen.getByRole("menuitem", { name: "Archive session" }));
    const dialog = await screen.findByRole("dialog", { name: "Archive Grading Session" });
    expect(dialog).toHaveTextContent("Nothing is erased");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(mockArchiveGradingSession).toHaveBeenCalledWith(7));
    expect(await screen.findByTestId("gsd-archived-note")).toBeVisible();
    await user.click(screen.getByTestId("gsd-actions-btn"));
    expect(screen.queryByRole("menuitem", { name: "Archive session" })).toBeNull();
    expect(screen.getByRole("menuitem", { name: "Restore from archive" })).toBeVisible();
  });

  it("restores an archived session", async () => {
    mockGetGradingSession.mockReset().mockResolvedValue({
      ...completed(),
      archived_at: "2027-04-01T10:00:00Z",
      can_be_restored: true,
      can_download_summary: false,
      can_print_grading_sheets: false,
    });
    mockRestoreGradingSession.mockResolvedValue(completed());
    const user = userEvent.setup();
    renderScreen();

    await screen.findByTestId("gsd-archived-note");
    await user.click(screen.getByTestId("gsd-actions-btn"));
    await user.click(screen.getByRole("menuitem", { name: "Restore from archive" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(mockRestoreGradingSession).toHaveBeenCalledWith(7));
  });

  it("shows the reason when the server refuses", async () => {
    mockGetGradingSession.mockReset().mockResolvedValue({ ...completed(), can_be_archived: true });
    mockArchiveGradingSession.mockRejectedValue(
      new ApiError("Only an administrator can archive a grading session.", 400),
    );
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByTestId("gsd-actions-btn"));
    await user.click(screen.getByRole("menuitem", { name: "Archive session" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText(/Only an administrator can archive/)).toBeVisible();
  });

  it("offers nothing to a viewer the server does not allow", async () => {
    currentUser = instructorUser;
    mockGetGradingSession.mockReset().mockResolvedValue(completed());
    renderScreen();

    await screen.findByRole("heading", { name: "March 2027 Riverside Grading" });
    expect(screen.queryByTestId("gsd-actions-btn")).toBeNull();
    expect(screen.queryByTestId("gsd-archived-note")).toBeNull();
  });
});

function openSession(overrides: Partial<GradingSession> = {}): GradingSession {
  return { ...lockedSession(), status: "OPEN", status_display: "Open", ...sessionServed("OPEN"), ...overrides };
}

function registeredCandidate(overrides: Partial<GradingCandidateRoster> = {}): GradingCandidateRoster {
  return {
    id: 31,
    session: 7,
    student: 131,
    student_display_name: "Mia Ndlovu",
    student_first_name: "Mia",
    student_wksa_id: "KG-31",
    from_rank: 1,
    from_rank_name: "White",
    testing_for_rank: 2,
    testing_for_rank_name: "Yellow Stripe",
    age_band_display: "18+",
    status: "REGISTERED",
    withdrawal_reason: "",
    withdrawal_reason_display: "",
    can_be_moved: true,
    can_be_removed: true,
    withdrawal_note: "",
    assessment: null,
    outcome: null,
    promotion: null,
    next_action: "PREPARE_ASSESSMENT",
    can_propose: false,
    is_withdrawn: false,
    can_be_withdrawn_after_lock: false,
    can_be_marked_absent: true,
    can_prepare_assessment: true,
    prepare_assessment_blocked_by: null,
    can_be_finalised: false,
    can_download_record: false,
    can_print_grading_sheet: false,
    ...overrides,
  };
}

describe("GradingSessionDetailScreen registration actions", () => {
  beforeEach(() => {
    currentUser = instructorUser;
    mockGetGradingSession.mockReset().mockResolvedValue(openSession());
    mockGetAllGradingCandidates
      .mockReset()
      .mockResolvedValue({ ...emptyPage(), count: 1, results: [registeredCandidate()] });
    mockGetAllGradingSessions.mockReset().mockResolvedValue({
      ...emptyPage(),
      count: 3,
      results: [
        openSession(),
        openSession({ id: 8, title: "April Grading", status: "DRAFT", grading_date: "2027-04-17" }),
        openSession({ id: 10, title: "May Grading", grading_date: "2027-05-15" }),
      ],
    });
    mockMoveGradingCandidate.mockReset().mockResolvedValue(registeredCandidate());
    mockDeleteGradingCandidate.mockReset().mockResolvedValue(undefined);
  });

  it("moves a registration to another draft or open session", async () => {
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole("button", { name: "Move Mia Ndlovu to another session" }));
    const dialog = screen.getByRole("dialog", { name: "Move Mia Ndlovu" });
    const select = within(dialog).getByLabelText("Move to");
    await waitFor(() => expect(within(select).getAllByRole("option")).toHaveLength(3));
    // The server is asked for only the sessions that accept candidates, and
    // this one is not offered as its own destination.
    expect(mockGetAllGradingSessions).toHaveBeenCalledWith({ roster_open: true });
    expect(within(select).queryByRole("option", { name: /March 2027/ })).toBeNull();

    await user.selectOptions(select, "10");
    await user.click(within(dialog).getByRole("button", { name: "Move registration" }));

    await waitFor(() => expect(mockMoveGradingCandidate).toHaveBeenCalledWith(31, 10));
    const moved = await screen.findByText("Mia Ndlovu was moved to another session.");
    expect(moved).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Dismiss message" }));
    expect(moved).not.toBeInTheDocument();
  });

  it("keeps the move dialog open with the server's reason when it is refused", async () => {
    mockMoveGradingCandidate.mockRejectedValue(
      new ApiError(
        "Session and testing-for rank cannot be changed after an assessment snapshot has been generated.",
        400,
      ),
    );
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole("button", { name: "Move Mia Ndlovu to another session" }));
    const dialog = screen.getByRole("dialog", { name: "Move Mia Ndlovu" });
    await waitFor(() => expect(within(dialog).getAllByRole("option").length).toBeGreaterThan(1));
    await user.selectOptions(within(dialog).getByLabelText("Move to"), "8");
    await user.click(within(dialog).getByRole("button", { name: "Move registration" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "cannot be changed after an assessment snapshot",
    );
  });

  it("removes a registration after confirming", async () => {
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole("button", { name: "Remove Mia Ndlovu's registration" }));
    const dialog = screen.getByRole("dialog", { name: "Remove Mia Ndlovu" });
    expect(dialog).toHaveTextContent("its assessment, which has not been started");
    await user.click(within(dialog).getByRole("button", { name: "Remove registration" }));

    await waitFor(() => expect(mockDeleteGradingCandidate).toHaveBeenCalledWith(31));
    expect(await screen.findByText("Mia Ndlovu was removed from this session.")).toBeVisible();
  });

  it("offers only the actions the server says the registration allows", async () => {
    mockGetAllGradingCandidates.mockResolvedValue({
      ...emptyPage(),
      count: 2,
      results: [
        registeredCandidate({ can_be_moved: false }),
        registeredCandidate({
          id: 32,
          student: 132,
          student_display_name: "Ben Hall",
          can_be_moved: false,
          can_be_removed: false,
        }),
      ],
    });
    renderScreen();

    await screen.findByText("Ben Hall");
    expect(screen.queryByRole("button", { name: /to another session/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove Mia Ndlovu's registration" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Remove Ben Hall's registration" })).toBeNull();
  });
});

describe("GradingSessionDetailScreen opening a draft session", () => {
  // The roster count the confirmation states is the server's (candidate_count,
  // which leaves withdrawn candidates out).
  const draftSession = (candidateCount = 2) => ({
    ...lockedSession(),
    status: "DRAFT" as const,
    status_display: "Draft",
    candidate_count: candidateCount,
    ...sessionServed("DRAFT"),
  });

  beforeEach(() => {
    currentUser = instructorUser;
    mockGetGradingSession.mockReset().mockResolvedValue(draftSession());
    mockGetAllGradingCandidates.mockReset().mockResolvedValue({
      ...emptyPage(),
      count: 2,
      results: [registeredCandidate(), registeredCandidate({ id: 32, student: 132, student_display_name: "Ben Hall" })],
    });
    mockUpdateGradingSession
      .mockReset()
      .mockResolvedValue({ ...draftSession(), status: "OPEN", status_display: "Open", ...sessionServed("OPEN") });
  });

  async function chooseOpenSession(user: ReturnType<typeof userEvent.setup>) {
    renderScreen();
    await screen.findByText("Ben Hall");
    await user.click(screen.getByRole("button", { name: /Session actions/i }));
    await user.click(screen.getByRole("menuitem", { name: "Open session" }));
    return screen.findByRole("dialog", { name: "Open Grading Session" });
  }

  it("asks for confirmation, with the roster count, before opening", async () => {
    const user = userEvent.setup();
    const dialog = await chooseOpenSession(user);

    expect(dialog).toHaveTextContent("2 candidates are registered");
    expect(dialog).toHaveTextContent("cannot be undone");
    expect(mockUpdateGradingSession).not.toHaveBeenCalled();

    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(mockUpdateGradingSession).toHaveBeenCalledWith(7, { status: "OPEN" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("does not count withdrawn candidates as registered", async () => {
    mockGetGradingSession.mockResolvedValue({ ...draftSession(1), withdrawn_count: 1 });
    mockGetAllGradingCandidates.mockResolvedValue({
      ...emptyPage(),
      count: 2,
      results: [
        registeredCandidate(),
        registeredCandidate({
          id: 32,
          student: 132,
          student_display_name: "Ben Hall",
          status: "WITHDRAWN",
          is_withdrawn: true,
        }),
      ],
    });
    const user = userEvent.setup();
    const dialog = await chooseOpenSession(user);

    expect(dialog).toHaveTextContent("1 candidate is registered");
  });

  it("leaves the session in draft when the confirmation is cancelled", async () => {
    const user = userEvent.setup();
    const dialog = await chooseOpenSession(user);

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(mockUpdateGradingSession).not.toHaveBeenCalled();
  });

  it("keeps the confirmation open with the server's reason when opening is refused", async () => {
    mockUpdateGradingSession.mockRejectedValue(
      new ApiError("Cannot transition grading session from DRAFT to OPEN.", 400),
    );
    const user = userEvent.setup();
    const dialog = await chooseOpenSession(user);

    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText(/Cannot transition grading session from DRAFT to OPEN/)).toBeVisible();
    expect(screen.getByRole("dialog", { name: "Open Grading Session" })).toBeVisible();
  });
});

describe("GradingSessionDetailScreen editing its details", () => {
  beforeEach(() => {
    currentUser = instructorUser;
    mockGetGradingSession.mockReset().mockResolvedValue(openSession());
    mockGetAllGradingCandidates.mockReset().mockResolvedValue(emptyPage());
    mockUpdateGradingSession.mockReset();
  });

  async function openDetailsDialog(user: ReturnType<typeof userEvent.setup>) {
    renderScreen();
    await user.click(await screen.findByTestId("gsd-actions-btn"));
    await user.click(screen.getByRole("menuitem", { name: "Edit details" }));
    return screen.findByRole("dialog", { name: "Edit grading details" });
  }

  it("renames the grading from its actions, with its details filled in", async () => {
    mockUpdateGradingSession.mockResolvedValue(openSession({ title: "Junior grading" }));
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);

    const title = within(dialog).getByLabelText(/session title/i);
    expect(title).toHaveValue("March 2027 Riverside Grading");
    expect(within(dialog).getByLabelText(/grading date/i)).toHaveValue("2027-03-20");
    expect(within(dialog).getByLabelText(/location/i)).toHaveValue("Riverside");
    await user.clear(title);
    await user.type(title, "Junior grading");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      // Only what changed, so a change saved meanwhile by someone else is kept.
      expect(mockUpdateGradingSession).toHaveBeenCalledWith(7, { title: "Junior grading" }),
    );
    expect(await screen.findByRole("heading", { name: "Junior grading" })).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes without saving when nothing was changed", async () => {
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);

    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(mockUpdateGradingSession).not.toHaveBeenCalled();
  });

  it("never sends back a change someone else saved while the dialog was open", async () => {
    mockUpdateGradingSession
      .mockRejectedValueOnce(new ApiError("Please try again.", 400))
      .mockResolvedValueOnce(openSession({ title: "Renamed elsewhere", location: "Main hall" }));
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);
    // The refusal reads the session again, and someone has renamed it meanwhile.
    mockGetGradingSession.mockResolvedValue(openSession({ title: "Renamed elsewhere" }));

    const location = within(dialog).getByLabelText(/location/i);
    await user.clear(location);
    await user.type(location, "Main hall");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("Please try again.")).toBeVisible();
    await waitFor(() => expect(mockGetGradingSession).toHaveBeenCalledTimes(2));

    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(mockUpdateGradingSession).toHaveBeenLastCalledWith(7, { location: "Main hall" }));
  });

  it("shows the date as fixed when the server says it can no longer change", async () => {
    mockGetGradingSession.mockReset().mockResolvedValue(openSession({ can_change_date: false }));
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);

    expect(within(dialog).getByLabelText(/grading date/i)).toHaveAttribute("readonly");
    expect(within(dialog).getByText("The date is fixed once candidates are registered.")).toBeVisible();
  });

  it("puts back a date fixed meanwhile, says why, and still saves the rest", async () => {
    mockUpdateGradingSession
      .mockRejectedValueOnce(new ApiError("Please try again.", 400))
      .mockResolvedValueOnce(openSession({ title: "Junior grading", can_change_date: false }));
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);
    // The refusal reads the session again: someone registered a candidate meanwhile.
    mockGetGradingSession.mockResolvedValue(openSession({ can_change_date: false }));

    const date = within(dialog).getByLabelText(/grading date/i);
    await user.clear(date);
    await user.type(date, "2027-04-01");
    const title = within(dialog).getByLabelText(/session title/i);
    await user.clear(title);
    await user.type(title, "Junior grading");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(date).toHaveAttribute("readonly"));

    expect(date).toHaveValue("2027-03-20");
    expect(within(dialog).getByText("Someone was registered meanwhile, so the date stays as it was.")).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(mockUpdateGradingSession).toHaveBeenLastCalledWith(7, { title: "Junior grading" }));
  });

  it("keeps what was typed, unsaveable, once the server says the details are closed", async () => {
    const refusal = "Once a grading is locked, only an administrator can change its details.";
    mockUpdateGradingSession.mockRejectedValueOnce(new ApiError(refusal, 400));
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);
    // The refusal reads the session again: a colleague locked it meanwhile.
    mockGetGradingSession.mockResolvedValue(lockedSession());

    await user.type(within(dialog).getByLabelText(/location/i), " hall");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    // The server's own reason stays; what was typed stays, and cannot be sent again.
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save changes" })).toBeDisabled());
    expect(within(dialog).getByText(refusal)).toBeVisible();
    expect(within(dialog).getByLabelText(/location/i)).toHaveValue("Riverside hall");
  });

  it("asks for a title before saving", async () => {
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);

    await user.clear(within(dialog).getByLabelText(/session title/i));
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    expect(within(dialog).getByText("Session title is required.")).toBeVisible();
    expect(mockUpdateGradingSession).not.toHaveBeenCalled();
  });

  it("keeps the dialog open with the server's reason when it is refused", async () => {
    mockUpdateGradingSession.mockRejectedValue(
      new ApiError("Invalid input.", 400, "invalid", {
        location: ["Ensure this field has no more than 200 characters."],
      }),
    );
    const user = userEvent.setup();
    const dialog = await openDetailsDialog(user);

    await user.type(within(dialog).getByLabelText(/location/i), " hall");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));

    expect(await within(dialog).findByText("Ensure this field has no more than 200 characters.")).toBeVisible();
  });

  it("offers no edit, of the details or the notes, when the server says no", async () => {
    currentUser = adminUser;
    mockGetGradingSession.mockReset().mockResolvedValue(lockedSession());
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByTestId("gsd-actions-btn"));
    expect(screen.queryByRole("menuitem", { name: "Edit details" })).toBeNull();
    expect(screen.queryByTestId("gsd-edit-notes-btn")).toBeNull();
  });
});

describe("GradingSessionDetailScreen PDF downloads", () => {
  const pdf = (name: string) => ({ blob: new Blob(["%PDF"], { type: "application/pdf" }), name });
  const ben = (overrides: Partial<GradingCandidateRoster> = {}) =>
    registeredCandidate({ id: 32, student: 132, student_display_name: "Ben Hall", ...overrides });

  function roster(...results: GradingCandidateRoster[]) {
    mockGetAllGradingCandidates.mockReset().mockResolvedValue({ ...emptyPage(), count: results.length, results });
  }

  beforeEach(() => {
    currentUser = instructorUser;
    mockGetGradingSession.mockReset().mockResolvedValue(openSession({ can_print_grading_sheets: true }));
    roster(
      registeredCandidate({ can_print_grading_sheet: true }),
      ben({ can_print_grading_sheet: true, can_download_record: true }),
    );
    mockDownloadCandidateRecords.mockReset().mockResolvedValue(pdf("2027-03-20 March – Records (1).pdf"));
    mockPrintGradingSheets.mockReset().mockResolvedValue(pdf("2027-03-20 March – Grading sheets.pdf"));
    mockDownloadSessionSummary.mockReset().mockResolvedValue(pdf("2027-03-20 March – Summary.pdf"));
    mockSaveFile.mockReset();
  });

  it("prints the grading sheets of everyone chosen and saves them under the server's name", async () => {
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByLabelText("Select all (2)"));
    expect(screen.getByText("2 selected")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Print grading sheets (PDF)" }));

    await waitFor(() => expect(mockPrintGradingSheets).toHaveBeenCalledWith(7, [31, 32]));
    expect(await screen.findByRole("status")).toHaveTextContent("Saved as 2027-03-20 March – Grading sheets.pdf");
    expect(mockSaveFile).toHaveBeenCalledWith(expect.any(Blob), "2027-03-20 March – Grading sheets.pdf");
  });

  it("downloads records only once every candidate chosen has a sealed record", async () => {
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByLabelText("Select all (2)"));
    const records = screen.getByRole("button", { name: "Download records (PDF)" });
    expect(records).toBeDisabled();
    expect(screen.getByText(/1 of the 2 selected is not sealed yet/)).toBeVisible();

    await user.click(screen.getByLabelText("Select Mia Ndlovu"));
    expect(records).toBeEnabled();
    await user.click(records);

    await waitFor(() => expect(mockDownloadCandidateRecords).toHaveBeenCalledWith(7, [32]));
  });

  it("says each button is busy while the PDF is being made", async () => {
    mockPrintGradingSheets.mockReturnValue(new Promise(() => {}));
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByLabelText("Select Ben Hall"));
    await user.click(screen.getByRole("button", { name: "Print grading sheets (PDF)" }));

    expect(await screen.findByRole("button", { name: "Preparing PDF…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Download records (PDF)" })).toBeDisabled();
  });

  it("offers a row only for what the server says it is ready for", async () => {
    mockGetGradingSession.mockResolvedValue(lockedSession());
    roster(registeredCandidate(), ben({ can_download_record: true }));
    renderScreen();

    expect(await screen.findByLabelText("Select Mia Ndlovu")).toBeDisabled();
    expect(screen.getByText("Only candidates with a sealed record can be chosen.")).toBeVisible();
    expect(screen.getByLabelText("Select Ben Hall")).toBeEnabled();
    expect(screen.getByLabelText("Select all that can be downloaded (1)")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Print grading sheets (PDF)" })).toBeNull();
  });

  it("shows no selection when nothing can be downloaded", async () => {
    mockGetGradingSession.mockResolvedValue(lockedSession());
    roster(registeredCandidate());
    renderScreen();

    await screen.findByText("Mia Ndlovu");
    expect(screen.queryByTestId("gsd-download-bar")).toBeNull();
    expect(screen.queryByLabelText("Select Mia Ndlovu")).toBeNull();
  });

  it("names the candidates refused, saves nothing, and refreshes the list on request", async () => {
    mockPrintGradingSheets.mockRejectedValue(
      new ApiError("Invalid input.", 400, "invalid", { "31": ["Withdrawn from this grading."] }),
    );
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByLabelText("Select all (2)"));
    await user.click(screen.getByRole("button", { name: "Print grading sheets (PDF)" }));

    const refusal = await screen.findByTestId("pdf-refusal");
    expect(refusal).toHaveTextContent("Nothing was downloaded");
    expect(refusal).toHaveTextContent("Mia Ndlovu: Withdrawn from this grading.");
    expect(mockSaveFile).not.toHaveBeenCalled();

    const loads = mockGetAllGradingCandidates.mock.calls.length;
    await user.click(within(refusal).getByRole("button", { name: "Refresh the list" }));
    await waitFor(() => expect(mockGetAllGradingCandidates.mock.calls.length).toBeGreaterThan(loads));
    expect(screen.queryByTestId("pdf-refusal")).toBeNull();
  });

  it("tries the same PDF again when it could not be made", async () => {
    mockPrintGradingSheets
      .mockRejectedValueOnce(new ApiError("Server error.", 500))
      .mockResolvedValueOnce(pdf("Grading sheets.pdf"));
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByLabelText("Select Ben Hall"));
    await user.click(screen.getByRole("button", { name: "Print grading sheets (PDF)" }));
    await user.click(await screen.findByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Saved as Grading sheets.pdf");
    expect(mockPrintGradingSheets).toHaveBeenCalledTimes(2);
    expect(mockPrintGradingSheets).toHaveBeenLastCalledWith(7, [32]);
  });

  it("downloads the summary from the session's actions once the server offers it", async () => {
    mockGetGradingSession.mockResolvedValue({ ...lockedSession(), can_download_summary: true });
    roster();
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole("button", { name: /Session actions/i }));
    await user.click(screen.getByRole("menuitem", { name: "Download summary (PDF)" }));

    await waitFor(() => expect(mockDownloadSessionSummary).toHaveBeenCalledWith(7));
    expect(await screen.findByRole("status")).toHaveTextContent("Saved as 2027-03-20 March – Summary.pdf");
  });

  it("does not offer the summary before the server does", async () => {
    mockGetGradingSession.mockResolvedValue(lockedSession());
    roster();
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole("button", { name: /Session actions/i }));

    expect(screen.queryByRole("menuitem", { name: "Download summary (PDF)" })).toBeNull();
  });
});
