import { describe, expect, it } from "vitest";
import { teardownPlanText } from "./teardown-section";
import type { WorkspaceTeardownPreview } from "@/lib/types";

const plan: WorkspaceTeardownPreview = {
  workspaceId: "workspace-1",
  workspaceName: "Acme Engineering",
  slug: "acme",
  generatedAt: "2026-08-26T00:00:00.000Z",
  deletable: true,
  reason: null,
  deleteResources: [
    { label: "Runner credentials", detail: "/agentfarm/development/agentrunner-dev/acme/*" },
    { label: "LiteLLM key", detail: "agentfarm-acme" },
  ],
  retainedResources: [{ label: "S3 scratchpad objects", detail: "Not deleted: agent-scratchpad/acme/" }],
  latestOperation: null,
};

describe("teardownPlanText", () => {
  it("produces a copyable plan that discloses retained data without exposing credentials", () => {
    const text = teardownPlanText(plan);

    expect(text).toContain("Workspace: Acme Engineering");
    expect(text).toContain("Confirmation required: type acme");
    expect(text).toContain("Not deleted: agent-scratchpad/acme/");
    expect(text).not.toContain("Runner home PVC / EFS data");
    expect(text).not.toContain("sk-");
  });
});
