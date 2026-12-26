let pendingAuthenticationWorkflow: Promise<void> | undefined;

export function getPendingAuthenticationWorkflow(): Promise<void> | undefined {
  return pendingAuthenticationWorkflow;
}

export async function waitForAuthenticationWorkflow(
  workflow: Promise<void> | undefined,
): Promise<void> {
  await workflow?.catch(() => undefined);
}

export function trackAuthenticationWorkflow(
  workflow: Promise<unknown>,
): void {
  const settled = workflow.then(
    () => undefined,
    () => undefined,
  );
  pendingAuthenticationWorkflow = settled;

  void settled.then(() => {
    if (pendingAuthenticationWorkflow === settled) {
      pendingAuthenticationWorkflow = undefined;
    }
  });
}
