import { describe, expect, it } from "vitest";
import {
  apiInfoChildRoute,
  apiInfoRoute,
  appDayRoute,
  appRootRoute,
  infoIndexChildRoute,
  infoParentRoute,
  infoRootRoute,
  isValidDateParam,
  makeAppRouteLink,
} from "./routes";

describe("routes", () => {
  it("builds a link for a given day", () => {
    expect(makeAppRouteLink("2024-02-29")).toBe("/2024-02-29/");
  });

  it("falls back to the app root without a date", () => {
    expect(makeAppRouteLink()).toBe(appRootRoute);
    expect(appDayRoute).toBe("/:date/");
  });

  it("validates day route parameters", () => {
    expect(isValidDateParam("2024-02-29")).toBe(true);
    expect(isValidDateParam("info")).toBe(false);
    expect(isValidDateParam()).toBe(false);
  });

  it("exposes the info routes", () => {
    expect(infoRootRoute).toBe("/info/");
    expect(infoParentRoute).toBe("/info//*");
    expect(infoIndexChildRoute).toBe("/");
    expect(apiInfoRoute).toBe("/info/api/");
    expect(apiInfoChildRoute).toBe("api/");
  });
});
