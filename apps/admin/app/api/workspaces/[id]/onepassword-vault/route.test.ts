import { beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

vi.mock("@/lib/gandalf", () => ({ setWorkspaceOnePasswordVault: vi.fn() }));
vi.mock("@/lib/queries", () => ({ getWorkspaceMetadata: vi.fn(), getWorkspaceMembers: vi.fn() }));

const { setWorkspaceOnePasswordVault } = await import("@/lib/gandalf");
const { getWorkspaceMetadata, getWorkspaceMembers } = await import("@/lib/queries");
const { GET, POST } = await import("./route");

const params = { params: Promise.resolve({ id: "workspace-1" }) };

function post(body: unknown) {
  return new NextRequest("http://localhost/api/workspaces/workspace-1/onepassword-vault", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

describe("workspace 1Password vault route", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("BOT_PAT", "bot-pat");
    vi.stubEnv("ONEPASSWORD_VAULT", '["AI Platform Engineering", "Activation"]');
    vi.mocked(getWorkspaceMetadata).mockResolvedValue({
      id: "workspace-1", name: "Acme", slug: "acme", createdAt: "2026-09-01T00:00:00.000Z",
      owner: null, model: null, root: null, repoCount: 0,
    });
    vi.mocked(getWorkspaceMembers).mockResolvedValue([
      { id: "bot", name: "AgentFarm bot", email: "agentfarm-bot@g2.com", role: "admin" },
    ]);
  });

  it("requires a configured deployment vault without calling Gandalf", async () => {
    vi.stubEnv("ONEPASSWORD_VAULT", "not-json");
    const response = await POST(post({ vault: "AI Platform Engineering" }), params);
    expect(response.status).toBe(503);
    expect(setWorkspaceOnePasswordVault).not.toHaveBeenCalled();
  });

  it("uses the workspace's canonical slug and exact vault name", async () => {
    vi.mocked(setWorkspaceOnePasswordVault).mockResolvedValue({
      slug: "acme", vault: "AI Platform Engineering", parameterName: "/agentfarm/tools/agentrunner/acme",
    });
    const response = await POST(post({ vault: "AI Platform Engineering" }), params);
    expect(response.status).toBe(200);
    expect(setWorkspaceOnePasswordVault).toHaveBeenCalledWith("acme", "AI Platform Engineering");
  });

  it("requires the bot to be an admin or owner of the workspace", async () => {
    vi.mocked(getWorkspaceMembers).mockResolvedValue([
      { id: "bot", name: "AgentFarm bot", email: "agentfarm-bot@g2.com", role: "member" },
    ]);
    const response = await POST(post({ vault: "AI Platform Engineering" }), params);
    expect(response.status).toBe(409);
    expect(setWorkspaceOnePasswordVault).not.toHaveBeenCalled();
  });

  it("returns the configured JSON-array choices for the dropdown", async () => {
    const response = await GET();
    await expect(response.json()).resolves.toEqual({ vaults: ["AI Platform Engineering", "Activation"] });
  });

  it("rejects a vault that is not configured", async () => {
    const response = await POST(post({ vault: "Other vault" }), params);
    expect(response.status).toBe(400);
    expect(setWorkspaceOnePasswordVault).not.toHaveBeenCalled();
  });
});
