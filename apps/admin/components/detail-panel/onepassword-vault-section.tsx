"use client";

import { KeyRound, LoaderCircle } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@multica/ui/components/ui/button";
import { useWorkspaceOnePasswordVault } from "@/lib/hooks";

export function OnePasswordVaultSection({ workspaceId }: { workspaceId: string }) {
  const update = useWorkspaceOnePasswordVault(workspaceId);

  function submit() {
    update.mutate(undefined, {
      onSuccess: (result) => {
        toast.success(`1Password vault set to ${result.vault}`);
      },
      onError: (error) => toast.error(error.message),
    });
  }

  return (
    <section className="border-t border-border pt-6">
      <h3 className="text-label font-medium uppercase tracking-wide text-muted-foreground">1Password vault</h3>
      <p className="mt-1 text-body text-muted-foreground">
        Assign this workspace to the squad-owned vault configured for this Admin deployment.
      </p>
      <div className="mt-3">
        <Button onClick={submit} disabled={update.isPending} className="gap-1.5">
          {update.isPending ? <LoaderCircle className="size-4 animate-spin" aria-hidden /> : <KeyRound className="size-4" aria-hidden />}
          {update.isPending ? "Saving…" : "Assign vault"}
        </Button>
      </div>
      <p className="mt-2 text-caption text-muted-foreground">The vault name comes from ONEPASSWORD_VAULT. ArgoCD may take about 10 minutes to sync it.</p>
    </section>
  );
}
