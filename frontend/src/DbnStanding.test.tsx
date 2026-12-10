import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DbnStanding } from "./DbnStanding";

describe("DbnStanding", () => {
  it("shows the stripes and readiness the server worked out", () => {
    const { container } = render(
      <DbnStanding student={{ stripes_label: "5+ stripes", readiness_percent: 82, short_of_readiness: false }} />,
    );
    expect(container).toHaveTextContent("· 5+ stripes · 82% ready");
    expect(screen.getByText("82% ready")).not.toHaveClass("meta--warning");
  });

  it("warns when short of readiness", () => {
    render(<DbnStanding student={{ stripes_label: "1 stripe", readiness_percent: 60, short_of_readiness: true }} />);
    expect(screen.getByText("60% ready · below what a national testing needs")).toHaveClass("meta--warning");
  });

  it("says so when a DBN has no grading yet", () => {
    render(
      <DbnStanding student={{ stripes_label: "No stripes yet", readiness_percent: null, short_of_readiness: false }} />,
    );
    expect(screen.getByText(/No stripes yet · No grading yet/)).toBeVisible();
  });

  it("shows nothing below DBN", () => {
    const { container } = render(
      <DbnStanding student={{ stripes_label: null, readiness_percent: null, short_of_readiness: false }} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
