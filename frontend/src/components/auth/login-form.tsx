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

  return (
    <form onSubmit={submit} className="space-y-6" noValidate>
      <div className="space-y-2">
        <label htmlFor="email" className="block text-sm font-medium">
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
          className="field"
        />
      </div>
      <div className="space-y-2">
        <label htmlFor="password" className="block text-sm font-medium">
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
            className="field pe-12"
          />
          <button
            type="button"
            onClick={() => setShowPassword((shown) => !shown)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            aria-pressed={showPassword}
            aria-controls="password"
            className="absolute inset-y-0 end-0 flex w-12 items-center justify-center rounded-e-[0.875rem] text-muted-foreground transition-colors hover:text-foreground focus-visible:text-foreground"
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
        <p role="alert" className="animate-rise rounded-2xl bg-danger-soft px-4 py-3 text-sm text-danger">
          {message(loginMutation.error)}
        </p>
      )}

      <Button
        type="submit"
        className="w-full"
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
