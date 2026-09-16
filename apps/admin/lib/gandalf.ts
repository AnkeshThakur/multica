import "server-only";

export interface GandalfTeardownResult {
  operationId: string;
  workspaceId: string;
  slug: string;
  status: "queued" | "running" | "failed" | "succeeded";
  retainedUntil: string;
  completedSteps: string[];
  retryCount: number;
  lastError: string | null;
}

export interface GandalfOnePasswordVaultResult {
  slug: string;
  vault: string;
  parameterName: string;
}

/** Writes the runner registry through Gandalf; AWS credentials remain server-side. */
export async function setWorkspaceOnePasswordVault(
  slug: string,
  vault: string,
): Promise<GandalfOnePasswordVaultResult> {
  const base = process.env.GANDALF_TEARDOWN_URL?.replace(/\/$/, "");
  const botPat = process.env.BOT_PAT;
  if (!base || !botPat) throw new Error("Workspace vault control-plane is not configured");
  const res = await fetch(`${base}/internal/workspace-onepassword-vaults`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${botPat}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ slug, vault }),
    cache: "no-store",
  });
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const message = body && typeof body === "object" && "error" in body && typeof body.error === "string"
      ? body.error
      : `Workspace vault update failed: ${res.status}`;
    throw new Error(message);
  }
  if (!body || typeof body !== "object") throw new Error("Workspace vault update returned an invalid response");
  const result = body as Record<string, unknown>;
  if (typeof result.slug !== "string" || typeof result.vault !== "string" || typeof result.parameterName !== "string") {
    throw new Error("Workspace vault update returned an invalid response");
  }
  return { slug: result.slug, vault: result.vault, parameterName: result.parameterName };
}

/** Calls Gandalf's internal control-plane; the existing bot PAT never reaches the browser. */
export async function requestWorkspaceTeardown(
  workspaceId: string,
  slug: string,
): Promise<GandalfTeardownResult> {
  const base = process.env.GANDALF_TEARDOWN_URL?.replace(/\/$/, "");
  const botPat = process.env.BOT_PAT;
  if (!base || !botPat) {
    throw new Error("Workspace teardown is not configured");
  }
  const res = await fetch(`${base}/internal/workspace-teardowns`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${botPat}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ workspaceId, slug }),
    cache: "no-store",
  });
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const message =
      body && typeof body === "object" && "error" in body && typeof body.error === "string"
        ? body.error
        : `Workspace teardown failed: ${res.status}`;
    throw new Error(message);
  }
  if (!body || typeof body !== "object") {
    throw new Error("Workspace teardown returned an invalid response");
  }
  return parseTeardownResult(body);
}

export async function getWorkspaceTeardownOperation(operationId: string, retry = false): Promise<GandalfTeardownResult> {
  const base = process.env.GANDALF_TEARDOWN_URL?.replace(/\/$/, "");
  const botPat = process.env.BOT_PAT;
  if (!base || !botPat) throw new Error("Workspace teardown is not configured");
  const res = await fetch(`${base}/internal/workspace-teardowns/${operationId}${retry ? "/retry" : ""}`, {
    method: retry ? "POST" : "GET",
    headers: { Authorization: `Bearer ${botPat}` },
    cache: "no-store",
  });
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const message = body && typeof body === "object" && "error" in body && typeof body.error === "string"
      ? body.error
      : `Workspace teardown operation failed: ${res.status}`;
    throw new Error(message);
  }
  return parseTeardownResult(body);
}

/** Returns the workspace's latest durable operation so the UI can recover after remounting. */
export async function getLatestWorkspaceTeardownOperation(workspaceId: string): Promise<GandalfTeardownResult | null> {
  const base = process.env.GANDALF_TEARDOWN_URL?.replace(/\/$/, "");
  const botPat = process.env.BOT_PAT;
  if (!base || !botPat) return null;
  const res = await fetch(`${base}/internal/workspace-teardowns?workspaceId=${encodeURIComponent(workspaceId)}`, {
    headers: { Authorization: `Bearer ${botPat}` },
    cache: "no-store",
  });
  if (res.status === 404) return null;
  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const message = body && typeof body === "object" && "error" in body && typeof body.error === "string"
      ? body.error
      : `Workspace teardown operation failed: ${res.status}`;
    throw new Error(message);
  }
  return parseTeardownResult(body);
}

function parseTeardownResult(body: unknown): GandalfTeardownResult {
  if (!body || typeof body !== "object") throw new Error("Workspace teardown returned an invalid response");
  const parsed = body as Record<string, unknown>;
  if (
    typeof parsed.operationId !== "string" ||
    typeof parsed.workspaceId !== "string" ||
    typeof parsed.slug !== "string" ||
    (parsed.status !== "queued" && parsed.status !== "running" && parsed.status !== "failed" && parsed.status !== "succeeded") ||
    typeof parsed.retainedUntil !== "string" ||
    !Array.isArray(parsed.completedSteps) ||
    !parsed.completedSteps.every((step) => typeof step === "string") ||
    typeof parsed.retryCount !== "number" ||
    (parsed.lastError !== null && typeof parsed.lastError !== "string")
  ) throw new Error("Workspace teardown returned an invalid response");
  return {
    operationId: parsed.operationId,
    workspaceId: parsed.workspaceId,
    slug: parsed.slug,
    status: parsed.status,
    retainedUntil: parsed.retainedUntil,
    completedSteps: parsed.completedSteps,
    retryCount: parsed.retryCount,
    lastError: parsed.lastError,
  };
}
