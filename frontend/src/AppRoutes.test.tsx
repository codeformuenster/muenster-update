import React from "react";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";

import AppRoutes from "./AppRoutes";
import { apiInfoRoute, infoRootRoute } from "./utils/routes";

vi.mock("./hooks/useGetEvents", () => ({
  default: () => ({ loading: false, error: null, events: [] }),
}));

const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  );

describe("AppRoutes", () => {
  it("renders nested info pages without descendant route warnings", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const { unmount } = renderAt(infoRootRoute);
      expect(screen.getByRole("link", { name: "Zur App" })).toBeInTheDocument();
      unmount();

      renderAt(apiInfoRoute);
      expect(
        screen.getByRole("heading", {
          name: "Eine API für Veranstaltungsdaten",
        }),
      ).toBeInTheDocument();

      expect(
        warn.mock.calls.some((args) =>
          String(args[0]).includes("descendant <Routes>"),
        ),
      ).toBe(false);
    } finally {
      warn.mockRestore();
    }
  });
});
