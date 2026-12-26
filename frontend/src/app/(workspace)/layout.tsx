import { WorkspaceRouteGuard } from "@/components/auth/workspace-route-guard";

export default function WorkspaceRouteLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <WorkspaceRouteGuard>{children}</WorkspaceRouteGuard>
  );
}
