import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";
import type { Rank, StudentDetail, StudentListItem, StudentRankHistory } from "./api";
import { ADMINISTRATOR_CAPABILITIES, authUser, jsonResponse, CHOICES, page, serve, stubFetch } from "./appTestSupport";

describe("Students registry screen (/students)", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/students");
    document.cookie = "csrftoken=test-csrf-token";
    window.localStorage.setItem("kukgrade-has-signed-in", "true");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
  });

  it("renders authentic empty state when no students exist in database", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 0, next: null, previous: null, results: [] });
      }
      if (url.includes("/api/students/")) {
        return jsonResponse(200, { count: 0, next: null, previous: null, results: [] });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Students" })).toBeVisible();
    expect(screen.getByText("Manage student records and grading history")).toBeVisible();
    expect(await screen.findByText("No students registered yet")).toBeVisible();
    expect(screen.getByText("Add your first student to get started.")).toBeVisible();
    expect(screen.getByRole("button", { name: /Add student/i })).toBeVisible();
  });

  it("shows only one import's students when an import's results link here", async () => {
    window.history.replaceState({}, "", "/students?source_import=7");
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
      if (url.includes("/api/ranks/") || url.includes("/api/students/")) {
        return jsonResponse(200, { count: 0, next: null, previous: null, results: [] });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByText("Only the students one import added")).toBeVisible();
    expect(await screen.findByText("No students from this import")).toBeVisible();
    expect(screen.queryByText("No students registered yet")).not.toBeInTheDocument();
    const listed = () =>
      fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => url.includes("/api/students/?"));
    await waitFor(() => expect(listed().some((url) => url.includes("source_import=7"))).toBe(true));
    await user.click(screen.getByRole("button", { name: "Show every student" }));
    expect(screen.queryByText("Only the students one import added")).not.toBeInTheDocument();
  });

  it("keeps its filters and page in the address, so a reload shows the same list", async () => {
    window.history.replaceState({}, "", "/students?search=Ava&status=LEFT&page=2");
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
      if (url.includes("/api/ranks/") || url.includes("/api/students/")) {
        return jsonResponse(200, { count: 0, next: null, previous: null, results: [] });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByPlaceholderText("Search name or WKSA ID")).toHaveValue("Ava");
    expect(screen.getByLabelText("Status")).toHaveValue("LEFT");
    const listed = () =>
      fetchMock.mock.calls
        .map(([url]) => new URL(String(url), "http://localhost"))
        .filter((url) => url.pathname === "/api/students/");
    await waitFor(() =>
      expect(
        listed().some(
          (url) =>
            url.searchParams.get("search") === "Ava" &&
            url.searchParams.get("status") === "LEFT" &&
            url.searchParams.get("page") === "2",
        ),
      ).toBe(true),
    );
    // Changing a filter goes back to the first page.
    await user.selectOptions(screen.getByLabelText("Status"), "");
    expect(window.location.search).toBe("?search=Ava");
  });

  it("renders populated student rows with ranks, status badges, and privacy compliance", async () => {
    const testRanks = [
      {
        id: 1,
        code: "W",
        name: "White Belt",
        order: 1,
        belt_colour: "WHITE",
        stripe_colour: "",
        stripe_count: 0,
        next_rank: 2,
        has_syllabus: true,
        earns_stripes: false,
      },
      {
        id: 2,
        code: "YS",
        name: "Yellow Stripe",
        order: 2,
        belt_colour: "WHITE",
        stripe_colour: "YELLOW",
        stripe_count: 1,
        next_rank: 5,
        has_syllabus: true,
        earns_stripes: false,
      },
      {
        id: 5,
        code: "B",
        name: "Blue Belt",
        order: 5,
        belt_colour: "BLUE",
        stripe_colour: "",
        stripe_count: 0,
        next_rank: null,
        has_syllabus: true,
        earns_stripes: false,
      },
    ] satisfies Rank[];

    const testStudents = [
      {
        id: 1,
        wksa_id: "UK-1001",
        first_name: "Bruce",
        last_name: "Wayne",
        full_name: "Bruce Wayne",
        current_rank: 1,
        current_rank_code: "W",
        current_rank_name: "White Belt",
        status: "ACTIVE",
        status_display: "Active",
        can_be_graded: true,
        next_rank: 2,
        next_rank_name: "Yellow Stripe",
        stripes: null,
        stripes_label: null,
        readiness_percent: null,
        short_of_readiness: false,
        age_band: "AGE_18_AND_OVER",
        age_band_display: "18+",
        current_grading: {
          session: 42,
          session_title: "Spring Grading 2027",
          stage: "AWAITING_DECISION",
          stage_display: "Awaiting final decision",
        },
      },
      {
        id: 2,
        wksa_id: "UK-1002",
        first_name: "Clark",
        last_name: "Kent",
        full_name: "Clark Kent",
        current_rank: 2,
        current_rank_code: "YS",
        current_rank_name: "Yellow Stripe",
        status: "INACTIVE",
        status_display: "Inactive",
        can_be_graded: true,
        next_rank: 5,
        next_rank_name: "Blue Belt",
        stripes: null,
        stripes_label: null,
        readiness_percent: null,
        short_of_readiness: false,
        age_band: "AGE_18_AND_OVER",
        age_band_display: "18+",
        current_grading: null,
      },
      {
        id: 3,
        wksa_id: "UK-1003",
        first_name: "Diana",
        last_name: "Prince",
        full_name: "Diana Prince",
        current_rank: 5,
        current_rank_code: "B",
        current_rank_name: "Blue Belt",
        status: "LEFT",
        status_display: "Left",
        can_be_graded: false,
        next_rank: null,
        next_rank_name: null,
        stripes: null,
        stripes_label: null,
        readiness_percent: null,
        short_of_readiness: false,
        age_band: "AGE_18_AND_OVER",
        age_band_display: "18+",
        current_grading: null,
      },
    ] satisfies StudentListItem[];

    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.match(/\/api\/students\/\d+\/rank-history\//)) {
        return jsonResponse(200, {
          student: 1,
          student_display_name: "Bruce Wayne (UK-1001)",
          student_wksa_id: "UK-1001",
          current_rank: 1,
          current_rank_code: "W",
          current_rank_name: "White Belt",
          promotions: [],
        });
      }
      if (url.match(/\/api\/students\/\d+\//)) {
        return jsonResponse(200, {
          ...testStudents[0],
          wksa_id_can_change: true,
          rank_can_change: false,
          previous_wksa_ids: [],
          extra_information: [],
        });
      }
      if (url.includes("/api/students/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testStudents });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    // Header & counters
    expect(await screen.findByRole("heading", { name: "Students" })).toBeVisible();
    expect(await screen.findByText("3 students")).toBeVisible();

    // Table rows
    const table = await screen.findByRole("table", { name: "Students directory" });
    const tableScope = within(table);

    expect(tableScope.getByText("Bruce Wayne")).toBeVisible();
    expect(tableScope.getByText("UK-1001")).toBeVisible();
    expect(tableScope.getByText("White Belt")).toBeVisible();
    expect(tableScope.getByText("Active")).toBeVisible();
    // Current grading is the served registration and its stage, linked to
    // the session; a student with none says so.
    expect(tableScope.getByRole("link", { name: "Spring Grading 2027" })).toHaveAttribute("href", "/gradings/42");
    expect(tableScope.getByText("Awaiting final decision")).toBeVisible();
    expect(tableScope.getAllByText("Not registered")).toHaveLength(2);
    expect(screen.queryByRole("columnheader", { name: "Next action" })).not.toBeInTheDocument();

    expect(tableScope.getByText("Clark Kent")).toBeVisible();
    expect(tableScope.getByText("UK-1002")).toBeVisible();
    expect(tableScope.getByText("Yellow Stripe")).toBeVisible();
    expect(tableScope.getByText("Inactive")).toBeVisible();
    expect(tableScope.queryByText("Follow up required")).not.toBeInTheDocument();

    expect(tableScope.getByText("Diana Prince")).toBeVisible();
    expect(tableScope.getByText("UK-1003")).toBeVisible();
    expect(tableScope.getByText("Blue Belt")).toBeVisible();
    expect(tableScope.getByText("Left")).toBeVisible();

    // Privacy verification: Date of birth must NOT be rendered in table
    expect(screen.queryByText(/199[0-9]|200[0-9]/)).not.toBeInTheDocument();

    // Navigate to student profile via "View student"
    const viewBruceButton = tableScope.getByRole("button", { name: /View record for Bruce Wayne/i });
    await user.click(viewBruceButton);
    expect(window.location.pathname).toBe("/students/1");
  });

  it("handles filter changes and clears filters back to initial state", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, {
          count: 1,
          next: null,
          previous: null,
          results: [
            {
              id: 1,
              code: "W",
              name: "White Belt",
              order: 1,
              belt_colour: "WHITE",
              stripe_colour: "",
              stripe_count: 0,
              next_rank: null,
              has_syllabus: true,
              earns_stripes: false,
            } satisfies Rank,
          ],
        });
      }
      if (url.includes("/api/students/")) {
        // Return empty when filtered
        if (url.includes("search=Nonexistent")) {
          return jsonResponse(200, { count: 0, next: null, previous: null, results: [] });
        }
        return jsonResponse(200, {
          count: 1,
          next: null,
          previous: null,
          results: [
            {
              id: 1,
              wksa_id: "UK-1001",
              first_name: "Bruce",
              last_name: "Wayne",
              full_name: "Bruce Wayne",
              current_rank: 1,
              current_rank_code: "W",
              current_rank_name: "White Belt",
              status: "ACTIVE",
              status_display: "Active",
              can_be_graded: true,
              next_rank: null,
              next_rank_name: null,
              stripes: null,
              stripes_label: null,
              readiness_percent: null,
              short_of_readiness: false,
              age_band: "AGE_18_AND_OVER",
              age_band_display: "18+",
            },
          ],
        });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByText("Bruce Wayne")).toBeVisible();

    // Search input
    const searchInput = screen.getByPlaceholderText("Search name or WKSA ID");
    await user.type(searchInput, "Nonexistent");

    // Filter empty state renders
    expect(await screen.findByText("No matching students found")).toBeVisible();
    // One request for the typed name, not one per keystroke.
    const searched = fetchMock.mock.calls
      .map(([url]) => new URL(String(url), "http://localhost").searchParams.get("search"))
      .filter((value): value is string => value !== null);
    expect(searched).toEqual(["Nonexistent"]);
    // With no status chosen, the list is current students, so it says where those who left are.
    expect(
      screen.getByText(
        "No records match your active search and filter criteria. Students who have left are under the Left status.",
      ),
    ).toBeVisible();

    // Click "Clear all filters"
    const clearButton = screen.getByRole("button", { name: /Clear all filters/i });
    await user.click(clearButton);

    expect(searchInput).toHaveValue("");
    expect(await screen.findByText("Bruce Wayne")).toBeVisible();
  });
});

describe("Add student screen (/students/new)", () => {
  const testRanks = [
    {
      id: 1,
      code: "W",
      name: "White Belt",
      order: 1,
      belt_colour: "WHITE",
      stripe_colour: "",
      stripe_count: 0,
      next_rank: 2,
      has_syllabus: true,
      earns_stripes: false,
    },
    {
      id: 2,
      code: "YS",
      name: "Yellow Stripe",
      order: 2,
      belt_colour: "WHITE",
      stripe_colour: "YELLOW",
      stripe_count: 1,
      next_rank: 5,
      has_syllabus: true,
      earns_stripes: false,
    },
    {
      id: 5,
      code: "B",
      name: "Blue Belt",
      order: 5,
      belt_colour: "BLUE",
      stripe_colour: "",
      stripe_count: 0,
      next_rank: null,
      has_syllabus: true,
      earns_stripes: false,
    },
  ] satisfies Rank[];

  beforeEach(() => {
    window.history.replaceState({}, "", "/students/new");
    document.cookie = "csrftoken=test-csrf-token";
    window.localStorage.setItem("kukgrade-has-signed-in", "true");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
  });

  it("renders the add student form with the way back, inputs, ranks, and privacy notice", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);

    render(<App />);

    // Header and the way back
    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();
    expect(screen.getByText("Create a staff-only student record")).toBeVisible();
    expect(within(screen.getByRole("main")).getByRole("link", { name: "Students" })).toBeVisible();

    // Section 1: Identity
    expect(screen.getByRole("heading", { name: "Identity" })).toBeVisible();
    expect(screen.getByLabelText(/First name/i)).toBeVisible();
    expect(screen.getByLabelText(/Last name/i)).toBeVisible();
    expect(screen.getByLabelText(/WKSA ID/i)).toBeVisible();
    expect(screen.getByText(/A student ID changes only once, to the black belt ID/)).toBeVisible();

    // Section 2: Grading details
    expect(screen.getByRole("heading", { name: "Grading details" })).toBeVisible();
    expect(screen.getByLabelText(/Date of birth/i)).toBeVisible();
    expect(screen.getByText("Date of birth is visible only on the individual student record.")).toBeVisible();
    expect(screen.getByLabelText(/Current rank/i)).toBeVisible();

    // Ranks populated
    await waitFor(() => {
      expect(screen.getByRole("option", { name: "White Belt" })).toBeInTheDocument();
      expect(screen.getByRole("option", { name: "Yellow Stripe" })).toBeInTheDocument();
      expect(screen.getByRole("option", { name: "Blue Belt" })).toBeInTheDocument();
    });

    // Status defaults to Active
    const statusSelect = screen.getByRole("combobox", { name: /^Status/i }) as HTMLSelectElement;
    expect(statusSelect.value).toBe("ACTIVE");

    // Action buttons
    expect(screen.getByRole("button", { name: "Cancel" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Create student" })).toBeVisible();
  });

  it("blocks submission and shows client-side validation errors when required fields are empty", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();

    // Submit empty form
    const submitBtn = screen.getByRole("button", { name: "Create student" });
    await user.click(submitBtn);

    // Validation messages
    expect(await screen.findByText("First name is required.")).toBeVisible();
    expect(screen.getByText("Last name is required.")).toBeVisible();
    expect(screen.getByText("WKSA ID is required.")).toBeVisible();
    expect(screen.getByText("Date of birth is required.")).toBeVisible();

    // Errors are announced to assistive tech and associated with their field
    const firstNameError = screen.getByText("First name is required.");
    expect(firstNameError).toHaveAttribute("role", "alert");
    const firstNameInput = screen.getByLabelText(/First name/i);
    expect(firstNameInput).toHaveAttribute("aria-describedby", firstNameError.id);
    expect(firstNameInput).toHaveAttribute("aria-invalid", "true");

    // Ensure no POST request was dispatched
    const postCalls = fetchMock.mock.calls.filter(
      ([url, options]) => url.includes("/api/students/") && (options as RequestInit)?.method === "POST",
    );
    expect(postCalls.length).toBe(0);
  });

  it("successfully creates a student and navigates to the student detail page", async () => {
    let createdPayload: unknown = null;
    const fetchMock = vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/site/")) {
        return jsonResponse(200, {
          club_name: "Test Club",
          time_zone: "Europe/London",
          password_policy: { min_length: 16, max_length: 64, character_rules: [], checked_on_save: [] },
          wksa_id: {
            hint: "Use a student ID such as 123-4-150 or a black belt ID such as A-20819.",
            forms: [
              { code: "student", label: "Student ID", pattern: "x", example: "123-4-150" },
              { code: "black_belt", label: "Black belt ID", pattern: "x", example: "A-20819" },
            ],
          },
        });
      }
      if (url.includes("/api/students/") && options?.method === "POST") {
        createdPayload = JSON.parse(options.body as string);
        return jsonResponse(201, {
          id: 42,
          wksa_id: "UK-9999",
          first_name: "Alex",
          last_name: "Carter",
          date_of_birth: "2005-04-12",
          current_rank: 2,
          current_rank_code: "YS",
          current_rank_name: "Yellow Stripe",
          status: "ACTIVE",
          status_display: "Active",
          can_be_graded: true,
          next_rank: null,
          next_rank_name: null,
          stripes: null,
          stripes_label: null,
          readiness_percent: null,
          short_of_readiness: false,
          age_band: "AGE_18_AND_OVER",
          age_band_display: "18+",
          created_at: "2026-09-17T12:00:00Z",
          updated_at: "2026-09-17T12:00:00Z",
        });
      }
      if (url.includes("/api/students/42")) {
        return jsonResponse(200, {
          id: 42,
          wksa_id_can_change: true,
          rank_can_change: false,
          previous_wksa_ids: [],
          extra_information: [],
          wksa_id: "UK-9999",
          first_name: "Alex",
          last_name: "Carter",
          date_of_birth: "2005-04-12",
          current_rank: 2,
          current_rank_code: "YS",
          current_rank_name: "Yellow Stripe",
          status: "ACTIVE",
          status_display: "Active",
          can_be_graded: true,
          next_rank: null,
          next_rank_name: null,
          stripes: null,
          stripes_label: null,
          readiness_percent: null,
          short_of_readiness: false,
          can_be_deleted: false,
          can_be_edited: true,
          can_be_reinstated: false,
          age_band: "AGE_18_AND_OVER",
          age_band_display: "18+",
          created_at: "2026-09-17T12:00:00Z",
          updated_at: "2026-09-17T12:00:00Z",
        });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();

    // Fill form
    await user.type(screen.getByLabelText(/First name/i), "Alex");
    await user.type(screen.getByLabelText(/Last name/i), "Carter");
    // The forms come from the server; the ID goes as typed, for it to tidy.
    expect(
      await screen.findByText(/Use a student ID such as 123-4-150 or a black belt ID such as A-20819\./),
    ).toBeVisible();
    await user.type(screen.getByLabelText(/WKSA ID/i), " a-20819");
    await user.type(screen.getByLabelText(/Date of birth/i), "2005-04-12");

    // Select Yellow Stripe (id 2)
    await user.selectOptions(screen.getByLabelText(/Current rank/i), "2");

    // Submit
    await user.click(screen.getByRole("button", { name: "Create student" }));

    await waitFor(() => {
      expect(window.location.pathname).toBe("/students/42");
    });

    // Check payload passed to backend
    expect(createdPayload).toEqual({
      first_name: "Alex",
      last_name: "Carter",
      wksa_id: " a-20819",
      date_of_birth: "2005-04-12",
      current_rank: 2,
      status: "ACTIVE",
    });
  });

  it("surfaces server validation errors (e.g. duplicate WKSA ID)", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/") && options?.method === "POST") {
        return jsonResponse(400, {
          error: {
            code: "validation_error",
            message: "Invalid input.",
            fields: {
              wksa_id: ["A student with this WKSA ID already exists."],
            },
          },
        });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();

    await user.type(screen.getByLabelText(/First name/i), "Alex");
    await user.type(screen.getByLabelText(/Last name/i), "Carter");
    await user.type(screen.getByLabelText(/WKSA ID/i), "DUPLICATE-ID");
    await user.type(screen.getByLabelText(/Date of birth/i), "2005-04-12");

    await user.click(screen.getByRole("button", { name: "Create student" }));

    expect(await screen.findByText("A student with this WKSA ID already exists.")).toBeVisible();
    expect(window.location.pathname).toBe("/students/new");
  });

  function fillAddStudentForm(user: ReturnType<typeof userEvent.setup>) {
    return (async () => {
      await user.type(screen.getByLabelText(/First name/i), "Alex");
      await user.type(screen.getByLabelText(/Last name/i), "Carter");
      await user.type(screen.getByLabelText(/WKSA ID/i), "UK-1001");
      await user.type(screen.getByLabelText(/Date of birth/i), "2005-04-12");
      await user.click(screen.getByRole("button", { name: "Create student" }));
    })();
  }

  it("says what the server said when it has no field to put it against", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/") && options?.method === "POST") {
        return jsonResponse(400, {
          error: {
            code: "validation_error",
            message: "Some details need correcting.",
            fields: { non_field_errors: ["This school has reached its student limit."] },
          },
        });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);

    render(<App />);
    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();
    await fillAddStudentForm(userEvent.setup());

    expect(await screen.findByText("This school has reached its student limit.")).toBeVisible();
    expect(window.location.pathname).toBe("/students/new");
  });

  it("returns to sign-in when the session ends while the student is being saved", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/") && options?.method === "POST") {
        return jsonResponse(403, {
          error: { code: "authentication_required", message: "Authentication credentials were not provided." },
        });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);

    render(<App />);
    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();
    await fillAddStudentForm(userEvent.setup());

    expect(await screen.findByRole("heading", { name: "Welcome back" })).toBeVisible();
  });

  it("navigates back to /students when Cancel or the back link is clicked", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/")) {
        return jsonResponse(200, { count: 0, next: null, previous: null, results: [] });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();

    // Click Cancel button
    const cancelBtn = screen.getByRole("button", { name: "Cancel" });
    await user.click(cancelBtn);

    expect(window.location.pathname).toBe("/students");

    // And the back link, from the form again
    window.history.pushState({}, "", "/students/new");
    window.dispatchEvent(new PopStateEvent("popstate"));
    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();
    await user.click(within(screen.getByRole("main")).getByRole("link", { name: "Students" }));
    expect(window.location.pathname).toBe("/students");
  });
});

describe("Student detail screen (/students/:id)", () => {
  const testRanks = [
    {
      id: 1,
      code: "W",
      name: "White Belt",
      order: 1,
      belt_colour: "WHITE",
      stripe_colour: "",
      stripe_count: 0,
      next_rank: 2,
      has_syllabus: true,
      earns_stripes: false,
    },
    {
      id: 2,
      code: "YS",
      name: "Yellow Stripe",
      order: 2,
      belt_colour: "WHITE",
      stripe_colour: "YELLOW",
      stripe_count: 1,
      next_rank: 3,
      has_syllabus: true,
      earns_stripes: false,
    },
    {
      id: 3,
      code: "Y",
      name: "Yellow Belt",
      order: 3,
      belt_colour: "YELLOW",
      stripe_colour: "",
      stripe_count: 0,
      next_rank: null,
      has_syllabus: true,
      earns_stripes: false,
    },
  ] satisfies Rank[];

  const testStudent = {
    id: 10,
    wksa_id: "UK-5001",
    wksa_id_can_change: true,
    rank_can_change: false,
    previous_wksa_ids: [],
    extra_information: [],
    first_name: "Alex",
    last_name: "Carter",
    full_name: "Alex Carter",
    date_of_birth: "2012-04-24",
    current_rank: 2,
    current_rank_name: "Yellow Stripe",
    status: "ACTIVE",
    status_display: "Active",
    status_changed_at: "2021-01-08T10:00:00Z",
    can_be_graded: true,
    next_rank: 3,
    next_rank_name: "Yellow Belt",
    stripes: null,
    stripes_label: null,
    readiness_percent: null,
    short_of_readiness: false,
    can_be_deleted: false,
    can_be_edited: true,
    can_be_reinstated: false,
    stripes_before: 0,
    can_set_stripes_before: false,
    age_band_display: "13-17",
    created_at: "2021-01-08T10:00:00Z",
  } satisfies StudentDetail;

  beforeEach(() => {
    window.history.replaceState({}, "", "/students/10");
    document.cookie = "csrftoken=test-csrf-token";
    window.localStorage.setItem("kukgrade-has-signed-in", "true");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
  });

  it("renders student profile with personal details, age band, readiness, and empty history", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/10/rank-history/")) {
        return jsonResponse(200, {
          student: 10,
          student_display_name: "Alex Carter (UK-5001)",
          student_wksa_id: "UK-5001",
          current_rank: 2,
          current_rank_code: "YS",
          current_rank_name: "Yellow Stripe",
          promotions: [],
        });
      }
      if (url.includes("/api/students/10/")) {
        return jsonResponse(200, testStudent);
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);

    render(<App />);

    // Header & identity
    expect(await screen.findByRole("heading", { name: "Alex Carter" })).toBeVisible();
    expect(screen.getByText("UK-5001")).toBeVisible();
    expect(screen.getByRole("button", { name: "Edit student" })).toBeVisible();

    // The way back
    expect(within(screen.getByRole("main")).getByRole("link", { name: "Students" })).toBeVisible();

    // Student details card
    expect(screen.getByRole("heading", { name: "Student details" })).toBeVisible();
    expect(screen.getByText("24 April 2012")).toBeVisible();
    expect(screen.getByText("13-17")).toBeVisible();
    // `created_at` is a real timestamp and correctly renders in the reader's
    // own timezone - 10:00Z on the 8th is the 9th at UTC+14. Derived rather
    // than hard-coded so this asserts formatting, not the suite's timezone.
    const createdDay = new Intl.DateTimeFormat("en-GB", {
      day: "numeric",
      month: "long",
      year: "numeric",
    }).format(new Date("2021-01-08T10:00:00Z"));
    expect(screen.getByText(createdDay)).toBeVisible();
    // The record's creation date, never presented as when the student joined.
    expect(screen.getByText("Added to KukGrade")).toBeVisible();
    expect(screen.queryByText("Joined")).not.toBeInTheDocument();

    // Grading readiness card: states the status, and claims no requirement
    // KukGrade does not check.
    expect(screen.getByRole("heading", { name: "Grading readiness" })).toBeVisible();
    expect(screen.getByText("Yellow Belt")).toBeVisible();
    expect(screen.getByText("Can be registered")).toBeVisible();
    expect(screen.queryByText(/meets the standard requirements/)).not.toBeInTheDocument();

    // Record status card
    expect(screen.getByRole("heading", { name: "Record status" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Change status" })).toBeVisible();

    // Empty grading history
    expect(screen.getByText("No grading history recorded")).toBeVisible();
  });

  describe("the history link", () => {
    function studentMock(viewer: Record<string, unknown>) {
      return vi.fn().mockImplementation(async (url: string) => {
        if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
        if (url.includes("/api/auth/me/")) return jsonResponse(200, viewer);
        if (url.includes("/grading-history/")) {
          return jsonResponse(200, { count: 0, next: null, previous: null, results: [] });
        }
        if (url.includes("/rank-history/")) {
          return jsonResponse(200, {
            student: 10,
            current_rank: 2,
            current_rank_code: "YS",
            current_rank_name: "Yellow Stripe",
            promotions: [],
            student_display_name: "Alex Carter (UK-5001)",
            student_wksa_id: "UK-5001",
          });
        }
        if (url.includes("/api/students/10/")) return jsonResponse(200, testStudent);
        return jsonResponse(404, {});
      });
    }

    it("opens that student's own history for someone who may read the audit log", async () => {
      stubFetch(studentMock({ ...authUser, can_read_audit_log: true }));

      render(<App />);

      const link = await screen.findByTestId("student-history-link");
      expect(link).toHaveAttribute("href", "/audit?subject=student:10");
    });

    it("is not offered to someone who may not", async () => {
      stubFetch(studentMock({ ...authUser, can_read_audit_log: false }));

      render(<App />);

      await screen.findByRole("heading", { name: "Alex Carter" });
      expect(screen.queryByTestId("student-history-link")).toBeNull();
    });
  });

  it("shows no next rank when the server offers none", async () => {
    // The server withholds a next rank that has no syllabus recorded.
    stubFetch(
      vi.fn().mockImplementation(async (url: string) => {
        if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
        if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
        if (url.includes("/api/ranks/")) {
          return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
        }
        if (url.includes("/api/students/10/rank-history/")) {
          return jsonResponse(200, {
            student: 10,
            student_display_name: "Alex Carter (UK-5001)",
            student_wksa_id: "UK-5001",
            current_rank: 2,
            current_rank_code: "YS",
            current_rank_name: "Yellow Stripe",
            promotions: [],
          });
        }
        if (url.includes("/api/students/10/")) {
          return jsonResponse(200, { ...testStudent, next_rank: null, next_rank_name: null });
        }
        return jsonResponse(404, {});
      }),
    );

    render(<App />);

    await screen.findByRole("heading", { name: "Grading readiness" });
    expect(screen.getByText("Highest curriculum rank")).toBeVisible();
    expect(screen.queryByText("Yellow Belt")).not.toBeInTheDocument();
  });

  it("renders populated grading history table and timeline with past promotions", async () => {
    const testPromotions = [
      {
        id: 101,
        from_rank_name: "White Belt",
        to_rank_name: "Yellow Stripe",
        session_title: "Winter Grading",
        promoted_at: "2025-12-12T14:30:00Z",
        effective_date: "2025-12-12",
      },
    ] satisfies StudentRankHistory["promotions"];

    const answer = serve({
      "/api/choices/": CHOICES,
      "/api/auth/me/": { ...authUser, ...ADMINISTRATOR_CAPABILITIES },
      "/api/ranks/": page(testRanks),
      "/api/students/{id}/rank-history/": { promotions: testPromotions },
      "/api/students/{id}/grading-history/": {
        items: [
          {
            source: "KUKGRADE",
            record_id: 12,
            date: "2025-12-12",
            cycle_year: 2025,
            cycle_month: 12,
            date_precision: "DAY",
            testing_for_rank_name: "Yellow Stripe",
            source_testing_for_rank_text: "",
            outcome: "PASS",
            attendance_status: "ATTENDED",
            result_display: "Pass",
            comments: "Excellent forms and techniques.",
            note: "",
            conditional_requirements: "",
            from_rank_name: "White Belt",
            age_band: "AGE_13_TO_17",
            age_band_display: "13-17",
            session_id: 4,
            candidate_id: 12,
            syllabus_met_percent: null,
            short_of_readiness: false,
          },
          {
            source: "LEGACY",
            record_id: 7,
            date: null,
            cycle_year: 2025,
            cycle_month: 3,
            date_precision: "MONTH",
            testing_for_rank_name: "Yellow",
            source_testing_for_rank_text: "Yellow",
            outcome: "PASS",
            attendance_status: "ATTENDED",
            result_display: "Recommended: Pass",
            comments: "",
            note: "",
            conditional_requirements: "",
            from_rank_name: null,
            age_band: null,
            age_band_display: "",
            session_id: null,
            candidate_id: null,
            syllabus_met_percent: null,
            short_of_readiness: false,
          },
        ],
      },
      "/api/students/{id}/": testStudent,
    });
    stubFetch((url) => answer(url) ?? jsonResponse(404, {}));

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Alex Carter" })).toBeVisible();

    // Table rows
    const table = await screen.findByRole("table", { name: "Grading history" });
    const tableScope = within(table);

    expect(tableScope.getByText("12 Dec 2025")).toBeVisible();
    // A month-only record reads like every other month in the app.
    expect(tableScope.getByText("Mar 2025")).toBeVisible();
    // A KukGrade grading links to the assessment it was decided on.
    expect(tableScope.getByRole("link", { name: "KukGrade · view assessment" })).toHaveAttribute(
      "href",
      "/gradings/4/assessments/12/review",
    );
    expect(tableScope.getByText("Yellow Stripe")).toBeVisible();
    expect(tableScope.getByText("Pass")).toBeVisible();
    // An imported outcome reads as the recommendation it was, as the server says.
    expect(tableScope.getByText("Recommended: Pass")).toBeVisible();
    // Someone who reconciles imported history opens the record from it.
    expect(tableScope.getByRole("link", { name: "Historical · view record" })).toHaveAttribute(
      "href",
      "/imports/history/7",
    );
    expect(tableScope.getByText("Excellent forms and techniques.")).toBeVisible();

    // Rank history timeline
    expect(screen.getByText("Promoted at Winter Grading")).toBeVisible();
    expect(screen.getByText("Initial rank recorded in KukGrade")).toBeVisible();
  });

  it("changes student status via status modal and triggers PATCH request", async () => {
    let patchPayload: unknown = null;
    let currentStatus = "ACTIVE";

    const fetchMock = vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/10/rank-history/")) {
        return jsonResponse(200, {
          student: 10,
          student_display_name: "Alex Carter (UK-5001)",
          student_wksa_id: "UK-5001",
          current_rank: 2,
          current_rank_code: "YS",
          current_rank_name: "Yellow Stripe",
          promotions: [],
        });
      }
      if (url.includes("/api/students/10/") && options?.method === "PATCH") {
        patchPayload = JSON.parse(options.body as string);
        currentStatus = (patchPayload as { status: string }).status;
        return jsonResponse(200, {
          ...testStudent,
          status: currentStatus,
          status_display: currentStatus === "INACTIVE" ? "Inactive" : "Active",
        });
      }
      if (url.includes("/api/students/10/")) {
        return jsonResponse(200, {
          ...testStudent,
          status: currentStatus,
          status_display: currentStatus === "INACTIVE" ? "Inactive" : "Active",
        });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Alex Carter" })).toBeVisible();

    // Open change status modal
    const changeStatusBtn = screen.getByRole("button", { name: "Change status" });
    await user.click(changeStatusBtn);

    expect(await screen.findByRole("heading", { name: "Change student status" })).toBeVisible();
    expect(screen.getByRole("radio", { name: /^Active/i })).toHaveFocus();
    // Only what a person may set: the server marks Left as not settable.
    expect(screen.getAllByRole("radio").map((radio) => radio.getAttribute("value"))).toEqual(["ACTIVE", "INACTIVE"]);

    // Select Inactive option
    const inactiveRadio = screen.getByLabelText(/Inactive/i);
    await user.click(inactiveRadio);

    // Save status
    const updateBtn = screen.getByRole("button", { name: "Update status" });
    await user.click(updateBtn);

    // Check patch payload
    await waitFor(() => {
      expect(patchPayload).toEqual({ status: "INACTIVE" });
    });

    // Modal closed
    expect(screen.queryByRole("heading", { name: "Change student status" })).not.toBeInTheDocument();
    expect(changeStatusBtn).toHaveFocus();
  });

  it("edits student details via edit student modal", async () => {
    let patchPayload: unknown = null;

    const fetchMock = vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/10/rank-history/")) {
        return jsonResponse(200, {
          student: 10,
          student_display_name: "Alex Carter (UK-5001)",
          student_wksa_id: "UK-5001",
          current_rank: 2,
          current_rank_code: "YS",
          current_rank_name: "Yellow Stripe",
          promotions: [],
        });
      }
      if (url.includes("/api/students/10/") && options?.method === "PATCH") {
        patchPayload = JSON.parse(options.body as string);
        return jsonResponse(200, {
          ...testStudent,
          ...(patchPayload as object),
        });
      }
      if (url.includes("/api/students/10/")) {
        return jsonResponse(200, testStudent);
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Alex Carter" })).toBeVisible();

    // Open edit student modal
    const editBtn = screen.getByRole("button", { name: "Edit student" });
    await user.click(editBtn);

    expect(await screen.findByRole("heading", { name: "Edit student record" })).toBeVisible();
    expect(screen.getByLabelText(/First name/i)).toHaveFocus();

    // Still a student ID, so it may yet become the black belt ID; left as
    // it is, it is not sent.
    expect(screen.getByLabelText("WKSA ID")).toBeEnabled();

    // Change first name
    const firstNameInput = screen.getByLabelText(/First name/i);
    await user.clear(firstNameInput);
    await user.type(firstNameInput, "Alexander");

    // Submit edit
    const saveBtn = screen.getByRole("button", { name: "Save changes" });
    await user.click(saveBtn);

    await waitFor(() => {
      expect(patchPayload).toEqual({
        first_name: "Alexander",
        last_name: "Carter",
        date_of_birth: "2012-04-24",
      });
    });

    expect(screen.queryByRole("heading", { name: "Edit student record" })).not.toBeInTheDocument();
    expect(editBtn).toHaveFocus();
  });

  it("records the black belt ID, which can still be corrected after", async () => {
    let student: StudentDetail = { ...testStudent };
    const sent: unknown[] = [];
    stubFetch(
      vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
        if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
        if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
        if (url.includes("/api/ranks/")) {
          return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
        }
        if (url.includes("/rank-history/")) {
          return jsonResponse(200, { ...student, student: 10, promotions: [] });
        }
        if (url.includes("/api/students/10/") && options?.method === "PATCH") {
          sent.push(JSON.parse(options.body as string));
          student = {
            ...student,
            wksa_id: "A-20819",
            wksa_id_can_change: false,
            rank_can_change: false,
            previous_wksa_ids: [{ wksa_id: testStudent.wksa_id }],
          };
          return jsonResponse(200, student);
        }
        if (url.includes("/api/students/10/")) return jsonResponse(200, student);
        return jsonResponse(404, {});
      }),
    );
    const user = userEvent.setup();

    render(<App />);
    await screen.findByRole("heading", { name: "Alex Carter" });
    await user.click(screen.getByRole("button", { name: "Edit student" }));
    const wksaInput = screen.getByLabelText("WKSA ID");
    await user.clear(wksaInput);
    await user.type(wksaInput, "A-20819");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ wksa_id: "A-20819" });
    // The student ID it replaced stays on the page, with the new one.
    expect(await screen.findByText(/Previously/)).toHaveTextContent(`Previously ${testStudent.wksa_id}`);

    await user.click(await screen.findByRole("button", { name: "Edit student" }));
    // A mistyped ID of either form can be corrected.
    expect(await screen.findByLabelText("WKSA ID")).toBeEnabled();
    expect(screen.getByText("Correct a mistyped black belt ID. It never goes back to a student ID.")).toBeVisible();
  });

  it.each([true, false])("offers a rank correction only when the server allows it (%s)", async (allowed) => {
    const sent: unknown[] = [];
    stubFetch(
      vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
        if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
        if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
        if (url.includes("/api/ranks/")) {
          return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
        }
        if (url.includes("/rank-history/")) {
          return jsonResponse(200, { ...testStudent, student: 10, promotions: [] });
        }
        if (url.includes("/api/students/10/") && options?.method === "PATCH") {
          sent.push(JSON.parse(options.body as string));
          return jsonResponse(200, testStudent);
        }
        if (url.includes("/api/students/10/")) return jsonResponse(200, { ...testStudent, rank_can_change: allowed });
        return jsonResponse(404, {});
      }),
    );
    const user = userEvent.setup();

    render(<App />);
    await screen.findByRole("heading", { name: "Alex Carter" });
    await user.click(screen.getByRole("button", { name: "Edit student" }));
    await screen.findByRole("heading", { name: "Edit student record" });

    if (!allowed) {
      expect(screen.queryByLabelText("Current rank")).not.toBeInTheDocument();
      return;
    }
    const select = screen.getByLabelText("Current rank");
    await waitFor(() => expect(select).toHaveValue("2"));
    await user.selectOptions(select, "Yellow Belt");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ current_rank: 3 });
  });

  it("says so when the ranks cannot be loaded for a correction", async () => {
    stubFetch(
      vi.fn().mockImplementation(async (url: string) => {
        if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
        if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
        if (url.includes("/api/ranks/")) return jsonResponse(500, {});
        if (url.includes("/rank-history/")) {
          return jsonResponse(200, { ...testStudent, student: 10, promotions: [] });
        }
        if (url.includes("/api/students/10/")) return jsonResponse(200, { ...testStudent, rank_can_change: true });
        return jsonResponse(404, {});
      }),
    );
    const user = userEvent.setup();

    render(<App />);
    await screen.findByRole("heading", { name: "Alex Carter" });
    await user.click(screen.getByRole("button", { name: "Edit student" }));

    expect(await screen.findByText("The ranks could not be loaded. Reload the page to try again.")).toBeVisible();
    expect(screen.getByLabelText("Current rank")).toBeDisabled();
  });

  it("shows a rank no longer in use as the one held, and does not send it back", async () => {
    const sent: unknown[] = [];
    const retired = { ...testStudent, current_rank: 99, current_rank_name: "Retired Belt", rank_can_change: true };
    stubFetch(
      vi.fn().mockImplementation(async (url: string, options?: RequestInit) => {
        if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
        if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
        if (url.includes("/api/ranks/")) {
          return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
        }
        if (url.includes("/rank-history/")) {
          return jsonResponse(200, { ...retired, student: 10, promotions: [] });
        }
        if (url.includes("/api/students/10/") && options?.method === "PATCH") {
          sent.push(JSON.parse(options.body as string));
          return jsonResponse(200, retired);
        }
        if (url.includes("/api/students/10/")) return jsonResponse(200, retired);
        return jsonResponse(404, {});
      }),
    );
    const user = userEvent.setup();

    render(<App />);
    await screen.findByRole("heading", { name: "Alex Carter" });
    await user.click(screen.getByRole("button", { name: "Edit student" }));
    const select = await screen.findByLabelText("Current rank");
    await waitFor(() => expect(select).toHaveDisplayValue("Retired Belt"));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).not.toHaveProperty("current_rank");
  });

  it("announces edit-student field errors and associates them with their input", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/10/rank-history/")) {
        return jsonResponse(200, {
          student: 10,
          student_display_name: "Alex Carter (UK-5001)",
          student_wksa_id: "UK-5001",
          current_rank: 2,
          current_rank_code: "YS",
          current_rank_name: "Yellow Stripe",
          promotions: [],
        });
      }
      if (url.includes("/api/students/10/")) {
        return jsonResponse(200, testStudent);
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Alex Carter" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Edit student" }));
    expect(await screen.findByRole("heading", { name: "Edit student record" })).toBeVisible();

    const firstNameInput = screen.getByLabelText(/First name/i);
    await user.clear(firstNameInput);
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    const fieldError = await screen.findByText("First name is required.");
    expect(fieldError).toHaveAttribute("role", "alert");
    expect(firstNameInput).toHaveAttribute("aria-describedby", fieldError.id);
    expect(firstNameInput).toHaveAttribute("aria-invalid", "true");
  });

  it("navigates back to /students when clicking the back link", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) {
        return jsonResponse(200, authUser);
      }
      if (url.includes("/api/ranks/")) {
        return jsonResponse(200, { count: 3, next: null, previous: null, results: testRanks });
      }
      if (url.includes("/api/students/10/rank-history/")) {
        return jsonResponse(200, {
          student: 10,
          student_display_name: "Alex Carter (UK-5001)",
          student_wksa_id: "UK-5001",
          current_rank: 2,
          current_rank_code: "YS",
          current_rank_name: "Yellow Stripe",
          promotions: [],
        });
      }
      if (url.includes("/api/students/10/")) {
        return jsonResponse(200, testStudent);
      }
      if (url.includes("/api/students/")) {
        return jsonResponse(200, { count: 1, next: null, previous: null, results: [testStudent] });
      }
      return jsonResponse(404, {});
    });
    stubFetch(fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Alex Carter" })).toBeVisible();

    const backLink = within(screen.getByRole("main")).getByRole("link", { name: "Students" });
    await user.click(backLink);

    expect(window.location.pathname).toBe("/students");
  });
});

describe("A student record that is not there", () => {
  beforeEach(() => {
    document.cookie = "csrftoken=test-csrf-token";
    window.localStorage.setItem("kukgrade-has-signed-in", "true");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function serveRecordPages() {
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) return jsonResponse(200, authUser);
      return jsonResponse(404, { detail: "Not found." });
    });
    stubFetch(fetchMock);
    return fetchMock;
  }

  it("says so for an address that names no record, without asking the server", async () => {
    window.history.replaceState({}, "", "/students/12abc");
    const fetchMock = serveRecordPages();

    render(<App />);

    expect(await screen.findByRole("heading", { level: 1, name: "Student record not found" })).toBeVisible();
    expect(within(screen.getByRole("main")).getByRole("link", { name: "Students" })).toHaveAttribute(
      "href",
      "/students",
    );
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/api/students/12"))).toBe(false);
  });

  it("says so for a record the server does not have", async () => {
    window.history.replaceState({}, "", "/students/99");
    serveRecordPages();

    render(<App />);

    expect(await screen.findByRole("heading", { level: 1, name: "Student record not found" })).toBeVisible();
  });
});

describe("Stripes before KukGrade", () => {
  const dbnRank = {
    id: 9,
    code: "DAHN_BO",
    name: "Dahn Bo",
    order: 11,
    belt_colour: "BROWN",
    stripe_colour: "BLACK",
    stripe_count: 2,
    next_rank: null,
    has_syllabus: true,
    earns_stripes: true,
  } satisfies Rank;
  const whiteRank = { ...dbnRank, id: 1, code: "W", name: "White Belt", order: 1, earns_stripes: false };
  const master = { ...authUser, can_promote_student: true, can_set_stripes_before: true };
  const dbn = {
    id: 10,
    wksa_id: "123-4-901",
    wksa_id_can_change: true,
    rank_can_change: false,
    previous_wksa_ids: [],
    extra_information: [],
    first_name: "Robin",
    last_name: "Hale",
    full_name: "Robin Hale",
    date_of_birth: "1990-01-01",
    current_rank: 9,
    current_rank_name: "Dahn Bo",
    status: "ACTIVE",
    status_display: "Active",
    status_changed_at: "2021-01-08T10:00:00Z",
    can_be_graded: true,
    next_rank: null,
    next_rank_name: null,
    stripes: 1,
    stripes_label: "1 stripe",
    readiness_percent: null,
    short_of_readiness: false,
    can_be_deleted: false,
    can_be_edited: true,
    can_be_reinstated: false,
    stripes_before: 1,
    can_set_stripes_before: true,
    age_band_display: "18+",
    created_at: "2021-01-08T10:00:00Z",
  } satisfies StudentDetail;

  beforeEach(() => {
    document.cookie = "csrftoken=test-csrf-token";
    window.localStorage.setItem("kukgrade-has-signed-in", "true");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
  });

  function serveFor(user: typeof master, sent: unknown[]) {
    stubFetch(async (url: string, options?: RequestInit) => {
      if (url.includes("/api/choices/")) return jsonResponse(200, CHOICES);
      if (url.includes("/api/auth/me/")) return jsonResponse(200, user);
      if (url.includes("/api/ranks/")) return jsonResponse(200, page([whiteRank, dbnRank]));
      if (url.includes("/rank-history/")) {
        return jsonResponse(200, { student: 10, current_rank: 9, promotions: [] });
      }
      if (url.includes("/api/students/") && (options?.method === "POST" || options?.method === "PATCH")) {
        sent.push(JSON.parse(String(options.body)));
        return jsonResponse(options.method === "POST" ? 201 : 200, { ...dbn, stripes_before: 3 });
      }
      if (url.includes("/api/students/10/")) return jsonResponse(200, dbn);
      return jsonResponse(404, {});
    });
  }

  it("asks for them when adding a DBN, and sends them", async () => {
    window.history.replaceState({}, "", "/students/new");
    const sent: unknown[] = [];
    serveFor(master, sent);
    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByRole("heading", { name: "Add student" })).toBeVisible();
    expect(screen.queryByLabelText("Stripes before KukGrade")).not.toBeInTheDocument();
    await user.selectOptions(await screen.findByLabelText(/Current rank/i), "9");
    await user.type(screen.getByLabelText("Stripes before KukGrade"), "3");
    await user.type(screen.getByLabelText(/First name/i), "Robin");
    await user.type(screen.getByLabelText(/Last name/i), "Hale");
    await user.type(screen.getByLabelText(/WKSA ID/i), "123-4-901");
    await user.type(screen.getByLabelText(/Date of birth/i), "1990-01-01");
    await user.click(screen.getByRole("button", { name: "Create student" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ current_rank: 9, stripes_before: 3 });
  });

  it("never asks an account that may not set them", async () => {
    window.history.replaceState({}, "", "/students/new");
    serveFor({ ...master, can_set_stripes_before: false }, []);
    const user = userEvent.setup();
    render(<App />);

    await screen.findByRole("option", { name: "Dahn Bo" });
    await user.selectOptions(await screen.findByLabelText(/Current rank/i), "9");
    expect(screen.queryByLabelText("Stripes before KukGrade")).not.toBeInTheDocument();
  });

  it("corrects them on the student record while the server allows it", async () => {
    window.history.replaceState({}, "", "/students/10");
    const sent: unknown[] = [];
    serveFor(master, sent);
    const user = userEvent.setup();
    render(<App />);

    await user.click(await screen.findByRole("button", { name: "Edit student" }));
    const field = await screen.findByLabelText("Stripes before KukGrade");
    expect(field).toHaveValue(1);
    await user.clear(field);
    await user.type(field, "3");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ stripes_before: 3 });
  });
});
