"use client";

import { useEffect, useMemo, useState } from "react";
import { ClipboardCopy, LoaderCircle, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@multica/ui/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@multica/ui/components/ui/dialog";
import { Field, FieldError, FieldLabel } from "@multica/ui/components/ui/field";
import { Input } from "@multica/ui/components/ui/input";
import { useWorkspaceTeardown, useWorkspaceTeardownOperation, useWorkspaceTeardownPreview, useWorkspaceTeardownRetry } from "@/lib/hooks";
import type { GandalfTeardownResult } from "@/lib/gandalf";
import type { WorkspaceTeardownPreview, WorkspaceTeardownResource } from "@/lib/types";

function resourceLine(resource: WorkspaceTeardownResource): string {
  const count = resource.count === undefined ? "" : ` (${resource.count})`;
  return `- ${resource.label}${count}: ${resource.detail}`;
}

export function teardownPlanText(plan: WorkspaceTeardownPreview): string {
  return [
    "Workspace teardown plan",
    `Generated: ${plan.generatedAt}`,
    `Workspace: ${plan.workspaceName}`,
    `ID: ${plan.workspaceId}`,
    `Slug: ${plan.slug}`,
    "",
    "Will delete",
    ...plan.deleteResources.map(resourceLine),
    "",
    "Retained",
    ...plan.retainedResources.map(resourceLine),
    "",
    `Confirmation required: type ${plan.slug}`,
  ].join("\n");
}

export function TeardownSection({ workspaceId }: { workspaceId: string }) {
  const preview = useWorkspaceTeardownPreview(workspaceId);
  const teardown = useWorkspaceTeardown(workspaceId);
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [operation, setOperation] = useState<GandalfTeardownResult | null>(null);
  const planText = useMemo(() => (preview.data ? teardownPlanText(preview.data) : ""), [preview.data]);
  const operationStatus = useWorkspaceTeardownOperation(
    workspaceId,
    operation?.operationId ?? preview.data?.latestOperation?.operationId ?? null,
  );
  const retry = useWorkspaceTeardownRetry(workspaceId);

  useEffect(() => {
    if (!open) {
      setConfirmation("");
      teardown.reset();
    }
  }, [open, teardown]);

  if (preview.isLoading) return null;
  if (preview.isError || !preview.data) {
    return (
      <section className="border-t border-border pt-6">
        <h3 className="text-label font-medium uppercase tracking-wide text-muted-foreground">Danger zone</h3>
        <p className="mt-2 text-body text-destructive">Unable to load the workspace teardown plan.</p>
      </section>
    );
  }

  const plan = preview.data;
  const canConfirm = confirmation === plan.slug && !teardown.isPending;
  const currentOperation = operationStatus.data ?? operation ?? plan.latestOperation;

  async function copyPlan() {
    try {
      await navigator.clipboard.writeText(planText);
      toast.success("Teardown plan copied");
    } catch {
      toast.error("Unable to copy the teardown plan");
    }
  }

  function submit() {
    teardown.mutate(confirmation, {
      onSuccess: (result) => {
        setOperation(result);
        toast.success("Workspace teardown queued");
        setOpen(false);
      },
      onError: (error) => toast.error(error.message),
    });
  }

  return (
    <section className="border-t border-border pt-6">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h3 className="text-label font-medium uppercase tracking-wide text-destructive">Danger zone</h3>
          <p className="mt-1 text-body text-muted-foreground">Delete this workspace, its runner, and its LiteLLM key.</p>
        </div>
        <Button variant="destructive" size="sm" disabled={!plan.deletable} onClick={() => setOpen(true)}>
          <Trash2 className="size-4" aria-hidden />
          Delete workspace
        </Button>
      </div>
      {!plan.deletable && <p className="mt-2 text-caption text-muted-foreground">{plan.reason}</p>}
      {currentOperation && (
        <div className="mt-3 rounded-md border border-border p-3 text-caption">
          <p>Teardown status: <span className="font-medium">{currentOperation.status}</span></p>
          <p className="mt-1">Completed steps: {currentOperation.completedSteps.length}</p>
          {currentOperation.status === "succeeded" && <p className="mt-1">Workspace, runner namespace, and runner home storage deleted.</p>}
          {currentOperation.status === "failed" && (
            <div className="mt-1">
              <p className="text-destructive">{currentOperation.lastError || "Workspace teardown failed."}</p>
              <Button variant="outline" size="sm" className="mt-2" disabled={retry.isPending} onClick={() => retry.mutate(currentOperation.operationId, { onSuccess: setOperation, onError: (error) => toast.error(error.message) })}>
                Retry teardown
              </Button>
            </div>
          )}
        </div>
      )}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>Delete {plan.slug}?</DialogTitle>
          </DialogHeader>
          <p className="text-body text-destructive">This operation deletes the workspace database data, runner credentials, generated runner, and LiteLLM key.</p>
          <pre className="max-h-80 overflow-auto rounded-md border border-border bg-muted p-3 text-caption whitespace-pre-wrap">{planText}</pre>
          <Button variant="outline" size="sm" className="w-fit" onClick={copyPlan}>
            <ClipboardCopy className="size-4" aria-hidden />
            Copy teardown plan
          </Button>
          <Field data-invalid={confirmation.length > 0 && confirmation !== plan.slug}>
            <FieldLabel htmlFor="teardown-confirmation">Type {plan.slug} to confirm</FieldLabel>
            <Input id="teardown-confirmation" value={confirmation} onChange={(event) => setConfirmation(event.target.value)} autoComplete="off" />
            <FieldError>{confirmation.length > 0 && confirmation !== plan.slug ? "Workspace slug does not match." : null}</FieldError>
          </Field>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="destructive" disabled={!canConfirm} onClick={submit}>
              {teardown.isPending && <LoaderCircle className="size-4 animate-spin" aria-hidden />}
              {teardown.isPending ? "Deleting…" : "Delete workspace"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  );
}
