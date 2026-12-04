import { afterEach, describe, expect, it, vi } from "vitest"
import { api } from "./api"

const channel = "https://www.youtube.com/@Najis_edits353"

afterEach(() => vi.unstubAllGlobals())

describe("competitor research errors", () => {
  it("shows FastAPI validation messages when the requested depth exceeds the server limit", async () => {
    const detail = [{ loc: ["body", "limit"], msg: "Input should be less than or equal to 150", type: "less_than_equal" }]
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ detail }, { status: 422 })))

    await expect(api.addCompetitor(channel, 300)).rejects.toMatchObject({
      message: "limit: Input should be less than or equal to 150",
      status: 422,
      body: { detail },
    })
  })

  it("preserves server messages for invalid channel links", async () => {
    const detail = "Paste a channel link, @handle or channel ID."
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ detail }, { status: 422 })))

    await expect(api.addCompetitor("invalid")).rejects.toThrow(detail)
  })
})
