import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CohortRecordBar } from "./CohortRecordBar";

const bar = (outcomesReady: boolean) =>
  render(
    <CohortRecordBar
      stagedIds={[1]}
      failedIds={[]}
      incomplete={[]}
      keepFailures={{}}
      lastResult={null}
      resultRef={null}
      recording={false}
      outcomesReady={outcomesReady}
      onRecord={() => {}}
    />,
  );

describe("CohortRecordBar", () => {
  it("waits for the outcomes before recording, and says so", () => {
    bar(false);
    expect(screen.getByRole("button", { name: "Record 1 staged decision" })).toBeDisabled();
    expect(screen.getByText("Decisions can be recorded once the list of outcomes has loaded.")).toBeInTheDocument();
  });

  it("records once the outcomes have loaded", () => {
    bar(true);
    expect(screen.getByRole("button", { name: "Record 1 staged decision" })).toBeEnabled();
    expect(screen.queryByText(/once the list of outcomes/)).toBeNull();
  });
});
