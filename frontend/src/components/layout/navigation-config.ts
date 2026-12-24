import type { LucideIcon } from "lucide-react";
import {
  BookOpen,
  CalendarDays,
  ClipboardCheck,
  ClipboardList,
  FolderKanban,
  Hammer,
  LayoutDashboard,
  Package,
  Settings2,
  ShieldCheck,
  Users,
} from "lucide-react";

export type NavigationItem = {
  label: string;
  icon: LucideIcon;
  href?: string;
  active?: boolean;
  available: boolean;
};

export type NavigationGroup = {
  label: string;
  items: NavigationItem[];
};

export const navigationGroups: NavigationGroup[] = [
  {
    label: "Workspace",
    items: [
      {
        label: "Overview",
        icon: LayoutDashboard,
        href: "/",
        active: true,
        available: true,
      },
    ],
  },
  {
    label: "Operations",
    items: [
      { label: "Inventory", icon: Package, available: false },
      { label: "Projects", icon: FolderKanban, available: false },
      { label: "Requests", icon: ClipboardList, available: false },
      {
        label: "Allocations & returns",
        icon: ClipboardCheck,
        available: false,
      },
      { label: "Bookings", icon: CalendarDays, available: false },
    ],
  },
  {
    label: "Stewardship",
    items: [
      { label: "Maintenance", icon: Hammer, available: false },
      { label: "Damage reports", icon: ShieldCheck, available: false },
      { label: "People & access", icon: Users, available: false },
      { label: "Audit log", icon: BookOpen, available: false },
    ],
  },
];

export const settingsNavigationItem: NavigationItem = {
  label: "Settings",
  icon: Settings2,
  available: false,
};
