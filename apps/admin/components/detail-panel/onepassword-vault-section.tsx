"use client";

import { useState } from "react";
import { KeyRound, LoaderCircle } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@multica/ui/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@multica/ui/components/ui/select";
import { useWorkspaceOnePasswordVault, useWorkspaceOnePasswordVaultOptions } from "@/lib/hooks";

export function OnePasswordVaultSection({ workspaceId }: { workspaceId: string }) {
  const [vault, setVault] = useState("");
  const update = useWorkspaceOnePasswordVault(workspaceId);
  const options = useWorkspaceOnePasswordVaultOptions(workspaceId);
  const items = Object.fromEntries((options.data?.vaults ?? []).map((name) => [name, name]));

  function submit() {
    update.mutate(vault, {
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
        Assign this workspace to one of the squad-owned vaults configured for this Admin deployment.
      </p>
      <div className="mt-3 flex gap-2">
        <Select items={items} value={vault} onValueChange={(value) => setVault(value ?? "")}>
          <SelectTrigger aria-label="1Password vault name" className="w-full"><SelectValue placeholder={options.isLoading ? "Loading vaults…" : "Select squad vault"} /></SelectTrigger>
          <SelectContent>{Object.entries(items).map(([value, label]) => <SelectItem key={value} value={value}>{label}</SelectItem>)}</SelectContent>
        </Select>
        <Button onClick={submit} disabled={!vault || update.isPending || options.isLoading || options.isError} className="gap-1.5 shrink-0">
          {update.isPending ? <LoaderCircle className="size-4 animate-spin" aria-hidden /> : <KeyRound className="size-4" aria-hidden />}
          {update.isPending ? "Saving…" : "Assign vault"}
        </Button>
      </div>
      <p className="mt-2 text-caption text-muted-foreground">Vault choices come from ONEPASSWORD_VAULT. ArgoCD may take about 10 minutes to sync it.</p>
    </section>
  );
}
