import { NextRequest, NextResponse } from "next/server";
import { getLatestWorkspaceTeardownOperation, getWorkspaceTeardownOperation, requestWorkspaceTeardown } from "@/lib/gandalf";
import { findKeyForSlug } from "@/lib/litellm-join";
import { listLiteLlmKeys } from "@/lib/litellm";
import { getWorkspaceMembers, getWorkspaceMetadata, getWorkspaceTeardownCounts } from "@/lib/queries";
import type { WorkspaceTeardownPreview, WorkspaceTeardownResource } from "@/lib/types";

const BOT_EMAIL = (process.env.AGENTFARM_BOT_EMAIL || "agentfarm-bot@g2.com").toLowerCase();
const RUNNER_REGISTRY_PREFIX = process.env.AGENTRUNNER_REGISTRY_PREFIX || "/agentfarm/tools/agentrunner";
const RUNNER_SECRET_PREFIX = process.env.AGENTRUNNER_SECRET_PREFIX || "/agentfarm/development/agentrunner";
const RUNNER_APPLICATION_PREFIX = process.env.AGENTRUNNER_APPLICATION_PREFIX || "agentrunner";

function eligibility(members: Awaited<ReturnType<typeof getWorkspaceMembers>>): { deletable: boolean; reason: string | null } {
  if (!process.env.GANDALF_TEARDOWN_URL || !process.env.BOT_PAT) {
    return { deletable: false, reason: "Workspace teardown control-plane is not configured" };
  }
  const bot = members.find((member) => member.email.toLowerCase() === BOT_EMAIL);
  if (bot?.role !== "owner") {
    return { deletable: false, reason: `${BOT_EMAIL} must be an owner to delete this workspace` };
  }
  return { deletable: true, reason: null };
}

async function preview(id: string): Promise<WorkspaceTeardownPreview | null> {
  const metadata = await getWorkspaceMetadata(id);
  if (!metadata) return null;
  const [members, counts, keys] = await Promise.all([
    getWorkspaceMembers(id),
    getWorkspaceTeardownCounts(id),
    listLiteLlmKeys(),
  ]);
  const key = findKeyForSlug(keys, metadata.slug);
  const runnerName = `${RUNNER_APPLICATION_PREFIX}-${metadata.slug}`;
  const deletionResources: WorkspaceTeardownResource[] = [
    ...counts,
    { label: "Runner registry", detail: `${RUNNER_REGISTRY_PREFIX}/${metadata.slug}` },
    { label: "Runner credentials", detail: `${RUNNER_SECRET_PREFIX}/${metadata.slug}/*` },
    { label: "Generated runner", detail: `Argo application, namespace, workload, and home PVC for ${runnerName}` },
    { label: "LiteLLM key", detail: key?.key_alias ?? `agentfarm-${metadata.slug}` },
  ];
  return {
    workspaceId: metadata.id,
    workspaceName: metadata.name,
    slug: metadata.slug,
    generatedAt: new Date().toISOString(),
    ...eligibility(members),
    deleteResources: deletionResources,
    retainedResources: [
      { label: "S3 scratchpad objects", detail: `Not deleted: agent-scratchpad/${metadata.slug}/` },
    ],
    latestOperation: null,
  };
}

export async function GET(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const operationId = request.nextUrl.searchParams.get("operationId");
  try {
    if (operationId) {
      const operation = await getWorkspaceTeardownOperation(operationId);
      if (operation.workspaceId !== id) return NextResponse.json({ error: "Workspace teardown operation not found" }, { status: 404 });
      return NextResponse.json(operation);
    }
    const [result, latestOperation] = await Promise.all([
      preview(id),
      getLatestWorkspaceTeardownOperation(id),
    ]);
    if (!result) return NextResponse.json({ error: "Workspace not found" }, { status: 404 });
    return NextResponse.json({ ...result, latestOperation });
  } catch (error) {
    console.error("[admin] GET workspace teardown preview failed", error);
    return NextResponse.json({ error: "Failed to build workspace teardown preview" }, { status: 500 });
  }
}

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const body: unknown = await request.json().catch(() => null);
  const confirmation = body && typeof body === "object" && "confirmation" in body && typeof body.confirmation === "string"
    ? body.confirmation
    : "";
  const retryOperationId = body && typeof body === "object" && "retryOperationId" in body && typeof body.retryOperationId === "string"
    ? body.retryOperationId
    : "";
  try {
    if (retryOperationId) {
      const existing = await getWorkspaceTeardownOperation(retryOperationId);
      if (existing.workspaceId !== id) return NextResponse.json({ error: "Workspace teardown operation not found" }, { status: 404 });
      return NextResponse.json(await getWorkspaceTeardownOperation(retryOperationId, true), { status: 202 });
    }
    const result = await preview(id);
    if (!result) return NextResponse.json({ error: "Workspace not found" }, { status: 404 });
    if (!result.deletable) return NextResponse.json({ error: result.reason }, { status: 403 });
    if (confirmation !== result.slug) {
      return NextResponse.json({ error: `Type ${result.slug} to confirm workspace teardown` }, { status: 400 });
    }
    const teardown = await requestWorkspaceTeardown(id, result.slug);
    return NextResponse.json(teardown);
  } catch (error) {
    console.error("[admin] POST workspace teardown failed", error);
    return NextResponse.json({ error: error instanceof Error ? error.message : "Workspace teardown failed" }, { status: 500 });
  }
}
