import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { setWorkspaceOnePasswordVault } from "@/lib/gandalf";
import { computeInviteEligibility } from "@/lib/invite-eligibility";
import { getWorkspaceMembers, getWorkspaceMetadata } from "@/lib/queries";

// The dashboard resolves the workspace ID to its canonical slug before asking
// Gandalf to write SSM. This prevents a browser caller from selecting a key.
const BodySchema = z.object({ vault: z.string() });

function configuredVaults(): string[] | null {
  const raw = process.env.ONEPASSWORD_VAULT;
  if (!raw) return null;
  try {
    const value: unknown = JSON.parse(raw);
    if (!Array.isArray(value) || value.length === 0 || !value.every((vault) => typeof vault === "string" && vault.length > 0 && vault === vault.trim())) return null;
    const vaults = value as string[];
    return new Set(vaults).size === vaults.length ? vaults : null;
  } catch {
    return null;
  }
}

function unavailable() {
  return NextResponse.json({ error: "ONEPASSWORD_VAULT must be a non-empty JSON array of unique vault names" }, { status: 503 });
}

export async function GET() {
  const vaults = configuredVaults();
  return vaults ? NextResponse.json({ vaults }) : unavailable();
}

export async function POST(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const vaults = configuredVaults();
  if (!vaults) return unavailable();
  const parsed = BodySchema.safeParse(await request.json().catch(() => null));
  if (!parsed.success || !vaults.includes(parsed.data.vault)) return NextResponse.json({ error: "Select a vault configured in ONEPASSWORD_VAULT" }, { status: 400 });
  const { id } = await params;
  const vault = parsed.data.vault;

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
