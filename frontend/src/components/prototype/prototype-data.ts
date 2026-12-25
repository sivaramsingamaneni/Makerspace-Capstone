export type DemoStatus = "pending" | "active" | "approved" | "reserved";

export type ResourceDemo = {
  name: string;
  category: string;
  onHand: number;
  reserved: number;
  allocated: number;
  unavailable: number;
  available: number;
  unit: string;
};

export type RequestDemo = {
  requester: string;
  resource: string;
  quantity: number;
  needed: string;
  status: DemoStatus;
};

export type ProjectDemo = {
  code: string;
  title: string;
  lead: string;
  due: string;
  status: "active" | "on_hold";
};

export type BookingDemo = {
  time: string;
  asset: string;
  project: string;
  status: "approved" | "reserved";
};

/**
 * Fictional, deterministic content for visual evaluation only.
 * These values are isolated from future API integration and are never persisted.
 */
export const demoResources: ResourceDemo[] = [
  {
    name: "PLA filament",
    category: "3D printing",
    onHand: 24,
    reserved: 6,
    allocated: 3,
    unavailable: 1,
    available: 17,
    unit: "spools",
  },
  {
    name: "M4 socket cap screws",
    category: "Fasteners",
    onHand: 840,
    reserved: 120,
    allocated: 80,
    unavailable: 0,
    available: 720,
    unit: "pieces",
  },
  {
    name: "Bench power supply",
    category: "Electronics",
    onHand: 8,
    reserved: 2,
    allocated: 1,
    unavailable: 1,
    available: 5,
    unit: "assets",
  },
];

export const demoRequests: RequestDemo[] = [
  {
    requester: "N. Patel",
    resource: "PLA filament",
    quantity: 2,
    needed: "Today · 14:00",
    status: "pending",
  },
  {
    requester: "J. Romero",
    resource: "Bench power supply",
    quantity: 1,
    needed: "Tomorrow · 09:30",
    status: "pending",
  },
  {
    requester: "A. Chen",
    resource: "M4 socket cap screws",
    quantity: 80,
    needed: "Thu · 16:00",
    status: "pending",
  },
];

export const demoProjects: ProjectDemo[] = [
  {
    code: "AER-042",
    title: "Desktop wind tunnel",
    lead: "N. Patel",
    due: "18 Jun",
    status: "active",
  },
  {
    code: "BIO-017",
    title: "Open-source microscope mount",
    lead: "J. Romero",
    due: "24 Jun",
    status: "active",
  },
  {
    code: "ROB-031",
    title: "Modular gripper study",
    lead: "A. Chen",
    due: "02 Jul",
    status: "on_hold",
  },
];

export const demoBookings: BookingDemo[] = [
  {
    time: "10:00–11:30",
    asset: "Formlabs Form 3",
    project: "Desktop wind tunnel",
    status: "approved",
  },
  {
    time: "13:00–15:00",
    asset: "Tormach mill",
    project: "Microscope mount",
    status: "reserved",
  },
  {
    time: "16:30–17:30",
    asset: "Laser cutter",
    project: "Gripper study",
    status: "approved",
  },
];
