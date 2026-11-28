"use client";

import { Eye, EyeOff, LoaderCircle, LogIn } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { safeNext } from "@/lib/auth";
import { useLogin } from "@/lib/queries";

function message(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "RATE_LIMITED") return "Too many attempts. Wait a minute and try again.";
    if (error.status === 0 || error.status >= 500) return "The server can't be reached right now.";
    return error.message;
  }
  return "Something went wrong. Try again.";
}

export function LoginForm() {
  const router = useRouter();
  const next = safeNext(useSearchParams().get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const loginMutation = useLogin();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    loginMutation.mutate(
      { email: email.trim(), password },
      { onSuccess: () => router.replace(next) },
    );
  }

  const inputClass =
    "h-11 w-full rounded-[10px] border bg-background px-3 text-[15px] shadow-xs outline-none transition-[border-color,box-shadow] focus-visible:border-brand focus-visible:ring-3 focus-visible:ring-brand/20";

  return (
    <form onSubmit={submit} className="space-y-5" noValidate>
      <div className="space-y-2">
        <label htmlFor="email" className="text-sm font-semibold">
          Email
        </label>
        <input
          id="email"
          type="email"
          autoComplete="username"
          required
          autoFocus
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className={inputClass}
        />
      </div>
      <div className="space-y-2">
        <label htmlFor="password" className="text-sm font-semibold">
          Password
        </label>
        <div className="relative">
          <input
            id="password"
            type={showPassword ? "text" : "password"}
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={`${inputClass} pe-11`}
          />
          <button
            type="button"
            onClick={() => setShowPassword((shown) => !shown)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            aria-pressed={showPassword}
            aria-controls="password"
            className="absolute inset-y-0 end-0 flex w-11 items-center justify-center rounded-e-[10px] text-muted-foreground transition-colors hover:text-brand-text focus-visible:text-brand-text focus-visible:outline-none"
          >
            {showPassword ? (
              <EyeOff className="size-[1.1rem]" strokeWidth={1.75} aria-hidden />
            ) : (
              <Eye className="size-[1.1rem]" strokeWidth={1.75} aria-hidden />
            )}
          </button>
        </div>
      </div>

      {loginMutation.isError && (
        <p role="alert" className="rounded-[10px] bg-danger-soft px-3 py-2 text-sm text-danger">
          {message(loginMutation.error)}
        </p>
      )}

      <Button
        type="submit"
        className="h-11 w-full rounded-[10px] text-[15px] font-semibold"
        disabled={loginMutation.isPending || !email.trim() || !password}
      >
        {loginMutation.isPending ? (
          <LoaderCircle className="animate-spin" strokeWidth={1.75} aria-hidden />
        ) : (
          <LogIn strokeWidth={1.75} aria-hidden />
        )}
        Log in
      </Button>
    </form>
  );
}
