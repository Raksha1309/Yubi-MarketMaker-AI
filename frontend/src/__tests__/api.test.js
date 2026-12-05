import { describe, expect, it, vi } from "vitest";
import { apiClient, formatApiError, isAbortError, marketMakerApi } from "../services/api";

describe("marketMakerApi client", () => {
  it("passes AbortSignal to health, ready, and system metrics endpoints", async () => {
    const getSpy = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { status: "ok" } });
    const controller = new AbortController();

    await marketMakerApi.getHealth({ signal: controller.signal });
    await marketMakerApi.getReady({ signal: controller.signal });
    await marketMakerApi.getSystemMetrics({ signal: controller.signal });

    expect(getSpy).toHaveBeenCalledWith("/health", { signal: controller.signal });
    expect(getSpy).toHaveBeenCalledWith("/ready", { signal: controller.signal });
    expect(getSpy).toHaveBeenCalledWith("/api/system/metrics", { signal: controller.signal });

    getSpy.mockRestore();
  });

  it("identifies abort errors and formats API errors cleanly", () => {
    expect(isAbortError({ code: "ERR_CANCELED" })).toBe(true);
    expect(isAbortError({ name: "AbortError" })).toBe(true);
    expect(formatApiError({ code: "ERR_CANCELED" })).toBe("");
    expect(formatApiError({ response: { data: { detail: "Invalid seed" } } })).toBe("Invalid seed");
    expect(formatApiError({ message: "Network Error" })).toBe("Network Error");
  });
});

