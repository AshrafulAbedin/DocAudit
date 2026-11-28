"use client";

import { LogIn, LogOut, UserRound } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { use } from "react";
import { browser } from "react-dom";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { clearSession } from "@/lib/auth";
import { useSession } from "@/lib/queries";

/** "Log in", or the user's email with a log-out item. Browser-only (sessionStorage). */
export function UserMenu() {
  use(browser("The login session is stored in sessionStorage."));
  const session = useSession();
  const router = useRouter();

  if (session === null) {
    return (
      <Button asChild variant="ghost" className="h-10 rounded-[10px]">
        <Link href="/login">
          <LogIn strokeWidth={1.75} aria-hidden />
          Log in
        </Link>
      </Button>
    );
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={`Account: ${session.user.email}`}>
          <UserRound strokeWidth={1.75} aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56">
        <DropdownMenuLabel className="font-normal">
          <span className="block truncate font-semibold">{session.user.email}</span>
          <span className="text-xs text-muted-foreground capitalize">{session.user.role}</span>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={() => {
            clearSession();
            router.push("/login");
          }}
        >
          <LogOut strokeWidth={1.75} aria-hidden />
          Log out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
