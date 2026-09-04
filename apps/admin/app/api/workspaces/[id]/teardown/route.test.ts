import { beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

vi.mock("@/lib/queries", () => ({
  getWorkspaceMetadata: vi.fn(),
  getWorkspaceMembers: vi.fn(),
  getWorkspaceTeardownCounts: vi.fn(),
}));
vi.mock("@/lib/litellm", () => ({ listLiteLlmKeys: vi.fn() }));
vi.mock("@/lib/litellm-join", () => ({ findKeyForSlug: vi.fn() }));
vi.mock("@/lib/gandalf", () => ({ requestWorkspaceTeardown: vi.fn(), getLatestWorkspaceTeardownOperation: vi.fn() }));

const { getWorkspaceMetadata, getWorkspaceMembers, getWorkspaceTeardownCounts } = await import("@/lib/queries");
const { listLiteLlmKeys } = await import("@/lib/litellm");
const { findKeyForSlug } = await import("@/lib/litellm-join");
const { requestWorkspaceTeardown, getLatestWorkspaceTeardownOperation } = await import("@/lib/gandalf");
const { GET, POST } = await import("./route");

const params = { params: Promise.resolve({ id: "workspace-1" }) };

function post(body: unknown) {
  return new NextRequest("http://localhost/api/workspaces/workspace-1/teardown", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

describe("workspace teardown route", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("BOT_PAT", "bot-pat");
    vi.stubEnv("GANDALF_TEARDOWN_URL", "http://gandalf.internal:3001");
    vi.mocked(getWorkspaceMetadata).mockResolvedValue({
      id: "workspace-1",
      name: "Acme Engineering",
      slug: "acme",
      createdAt: "2026-08-26T00:00:00.000Z",
      owner: null,
      model: null,
      root: null,
      repoCount: 0,
    });
    vi.mocked(getWorkspaceMembers).mockResolvedValue([
      { id: "bot", name: "AgentFarm bot", email: "agentfarm-bot@g2.com", role: "owner" },
    ]);
    vi.mocked(getWorkspaceTeardownCounts).mockResolvedValue([]);
    vi.mocked(listLiteLlmKeys).mockResolvedValue([]);
    vi.mocked(findKeyForSlug).mockReturnValue(null);
    vi.mocked(getLatestWorkspaceTeardownOperation).mockResolvedValue(null);
  });

  it("shows a non-owner workspace as non-deletable", async () => {
    vi.mocked(getWorkspaceMembers).mockResolvedValue([
      { id: "bot", name: "AgentFarm bot", email: "agentfarm-bot@g2.com", role: "member" },
    ]);

    const response = await GET(new NextRequest("http://localhost"), params);
    const body = await response.json();

    expect(response.status).toBe(200);
    expect(body).toMatchObject({ deletable: false, reason: expect.stringMatching(/must be an owner/i) });
  });

  it("requires the exact slug before calling Gandalf", async () => {
    const response = await POST(post({ confirmation: "ACME" }), params);

    expect(response.status).toBe(400);
    expect(requestWorkspaceTeardown).not.toHaveBeenCalled();
  });

  it("renders the configured runner resource paths in the preview", async () => {
    const response = await GET(new NextRequest("http://localhost"), params);
    const body = await response.json();

    expect(body.deleteResources).toEqual(expect.arrayContaining([
      expect.objectContaining({ label: "Runner registry", detail: "/agentfarm/tools/agentrunner/acme" }),
      expect.objectContaining({ label: "Runner credentials", detail: "/agentfarm/development/agentrunner/acme/*" }),
      expect.objectContaining({ label: "Generated runner", detail: expect.stringMatching(/namespace.*home PVC/i) }),
    ]));
    expect(body.retainedResources).not.toEqual(expect.arrayContaining([
      expect.objectContaining({ label: "Runner home PVC / EFS data" }),
    ]));
    expect(body.latestOperation).toBeNull();
  });

  it("includes the latest teardown operation so the UI can recover after remount", async () => {
    vi.mocked(getLatestWorkspaceTeardownOperation).mockResolvedValue({
      operationId: "teardown-1",
      workspaceId: "workspace-1",
      slug: "acme",
      status: "failed",
      retainedUntil: "2026-09-04T00:00:00.000Z",
      completedSteps: [],
      retryCount: 1,
      lastError: "failed",
    });

    const response = await GET(new NextRequest("http://localhost"), params);
    const body = await response.json();

    expect(body.latestOperation).toMatchObject({ operationId: "teardown-1", status: "failed" });
    expect(getLatestWorkspaceTeardownOperation).toHaveBeenCalledWith("workspace-1");
  });
});
