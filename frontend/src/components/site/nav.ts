import {
  ArrowLeftRight,
  ChartColumn,
  ClipboardCheck,
  CloudUpload,
  FileStack,
  LayoutDashboard,
  Search,
  type LucideIcon,
} from "lucide-react";

export type NavItem = { href: string; label: string; icon: LucideIcon };

export const NAV_ITEMS: readonly NavItem[] = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/upload", label: "Upload", icon: CloudUpload },
  { href: "/documents", label: "Documents", icon: FileStack },
  { href: "/review", label: "Review", icon: ClipboardCheck },
  { href: "/search", label: "Search", icon: Search },
  { href: "/compare", label: "Compare", icon: ArrowLeftRight },
  { href: "/dashboard", label: "Dashboard", icon: ChartColumn },
];

export function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}
