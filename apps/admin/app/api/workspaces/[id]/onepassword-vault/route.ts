import { NextRequest, NextResponse } from "next/server";
import { setWorkspaceOnePasswordVault } from "@/lib/gandalf";
import { computeInviteEligibility } from "@/lib/invite-eligibility";
import { getWorkspaceMembers, getWorkspaceMetadata } from "@/lib/queries";

// The dashboard resolves the workspace ID to its canonical slug before asking
// Gandalf to write SSM. This prevents a browser caller from selecting a key.
export async function POST(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const vault = process.env.ONEPASSWORD_VAULT;
  if (!vault || vault !== vault.trim()) {
    return NextResponse.json({ error: "ONEPASSWORD_VAULT is not configured" }, { status: 503 });
  }

  try {
    const metadata = await getWorkspaceMetadata(id);
    if (!metadata) return NextResponse.json({ error: "Workspace not found" }, { status: 404 });

    const eligibility = computeInviteEligibility(await getWorkspaceMembers(metadata.id));
    if (!eligibility.eligible) {
      return NextResponse.json({
        error: eligibility.reason === "pat-missing"
          ? "The admin dashboard's BOT_PAT isn't configured — vault assignment is unavailable."
          : `${eligibility.botEmail} isn't an owner/admin of this workspace — ask an existing owner to add it before assigning a vault.`,
      }, { status: 409 });
    }
    return NextResponse.json(await setWorkspaceOnePasswordVault(metadata.slug, vault));
  } catch (error) {
    console.error("[admin] POST workspace 1Password vault failed", error);
    return NextResponse.json({ error: error instanceof Error ? error.message : "Failed to update the workspace vault" }, { status: 500 });
  }
}
