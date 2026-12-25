import type { LucideIcon } from "lucide-react";
import {
  Archive,
  Bell,
  BookOpen,
  CalendarDays,
  ClipboardCheck,
  ClipboardList,
  FileBarChart,
  FolderKanban,
  Hammer,
  LayoutDashboard,
  Package,
  ShieldCheck,
  Settings2,
  Sparkles,
  UserCircle,
  Users,
} from "lucide-react";

export type NavigationStatus = "current" | "skeleton" | "planned";

export type NavigationItem = {
  label: string;
  pageTitle: string;
  description: string;
  icon: LucideIcon;
  href: string;
  group: string;
  status: NavigationStatus;
  backendSupported: boolean;
};

export type NavigationGroup = {
  label: string;
  items: NavigationItem[];
};

const navigationItems: NavigationItem[] = [
  {
    label: "Overview",
    pageTitle: "Overview",
    description: "A focused view of resources, requests, projects, and bookings.",
    icon: LayoutDashboard,
    href: "/",
    group: "Workspace",
    status: "current",
    backendSupported: true,
  },
  {
    label: "Inventory",
    pageTitle: "Inventory",
    description: "Browse resource availability, quantities, and inventory movements.",
    icon: Package,
    href: "/inventory",
    group: "Operations",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Projects",
    pageTitle: "Projects",
    description: "Coordinate project work, membership, and planned resources.",
    icon: FolderKanban,
    href: "/projects",
    group: "Operations",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Requests",
    pageTitle: "Requests",
    description: "Review and track requests for makerspace resources.",
    icon: ClipboardList,
    href: "/requests",
    group: "Operations",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Allocations & returns",
    pageTitle: "Allocations & returns",
    description: "Track checked-out resources and record their returns.",
    icon: ClipboardCheck,
    href: "/allocations",
    group: "Operations",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Bookings",
    pageTitle: "Bookings",
    description: "Manage machine bookings and inspect asset availability.",
    icon: CalendarDays,
    href: "/bookings",
    group: "Operations",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Maintenance",
    pageTitle: "Maintenance",
    description: "Coordinate maintenance records and inspection outcomes.",
    icon: Hammer,
    href: "/maintenance",
    group: "Stewardship",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Damage reports",
    pageTitle: "Damage reports",
    description: "Document, investigate, and resolve resource damage.",
    icon: ShieldCheck,
    href: "/damage-reports",
    group: "Stewardship",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Notifications",
    pageTitle: "Notifications",
    description: "Review notifications and keep track of unread activity.",
    icon: Bell,
    href: "/notifications",
    group: "Communication",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "People & access",
    pageTitle: "User management",
    description: "Manage user records and access-related administration.",
    icon: Users,
    href: "/admin/users",
    group: "Administration",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Roles & permissions",
    pageTitle: "Role management",
    description: "Review roles and their canonical permission assignments.",
    icon: Archive,
    href: "/admin/roles",
    group: "Administration",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Audit log",
    pageTitle: "Audit logs",
    description: "Inspect the append-only record of operational changes.",
    icon: BookOpen,
    href: "/admin/audit-logs",
    group: "Administration",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Reports",
    pageTitle: "Reports and analytics",
    description: "Review read-only operational summaries and low-stock reporting.",
    icon: FileBarChart,
    href: "/reports",
    group: "Administration",
    status: "skeleton",
    backendSupported: true,
  },
  {
    label: "Knowledge",
    pageTitle: "Knowledge assistant",
    description: "A future workspace for knowledge retrieval and assistance.",
    icon: Sparkles,
    href: "/knowledge",
    group: "Knowledge",
    status: "planned",
    backendSupported: false,
  },
  {
    label: "Profile",
    pageTitle: "User profile",
    description: "Review and update your personal Makerspace Studio profile.",
    icon: UserCircle,
    href: "/profile",
    group: "Personal",
    status: "skeleton",
    backendSupported: true,
  },
];

export const navigationGroups: NavigationGroup[] = [
  "Workspace",
  "Operations",
  "Stewardship",
  "Communication",
  "Administration",
  "Knowledge",
  "Personal",
].map((group) => ({
  label: group,
  items: navigationItems.filter((item) => item.group === group),
}));

export const settingsNavigationItem: NavigationItem = {
  label: "Settings",
  pageTitle: "Settings",
  description: "Settings will be introduced in a later product phase.",
  icon: Settings2,
  href: "/settings",
  group: "Personal",
  status: "planned",
  backendSupported: false,
};

export function getNavigationItem(href: string) {
  return navigationItems.find((item) => item.href === href);
}

export function getNavigationItemForPath(pathname: string) {
  return [...navigationItems]
    .sort((a, b) => b.href.length - a.href.length)
    .find((item) => {
      if (item.href === "/") return pathname === "/";
      return pathname === item.href || pathname.startsWith(`${item.href}/`);
    });
}

export function isNavigationItemActive(item: NavigationItem, pathname: string) {
  if (item.href === "/") return pathname === "/";
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}
