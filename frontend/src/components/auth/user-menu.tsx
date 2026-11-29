"use client";

import { LogOut } from "lucide-react";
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

/** The user's initial, with their email and a log-out item. Browser-only (sessionStorage). */
export function UserMenu() {
  use(browser("The login session is stored in sessionStorage."));
  const session = useSession();
  const router = useRouter();

  // Logged out: nothing here. Every page that needs an account sends you to /login, and the
  // overview's workspace card has the one "Log in" button.
  if (session === null) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="icon-sm"
          aria-label={`Account: ${session.user.email}`}
          className="font-mono text-xs uppercase"
        >
          <span aria-hidden>{session.user.email.slice(0, 1)}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56">
        <DropdownMenuLabel className="font-normal">
          <span className="block truncate font-medium text-foreground">{session.user.email}</span>
          <span className="eyebrow">{session.user.role}</span>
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
