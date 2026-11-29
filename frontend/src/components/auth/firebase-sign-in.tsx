"use client";

import { Eye, EyeOff, LoaderCircle, MailCheck } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { safeNext } from "@/lib/auth";
import {
  createPasswordAccount,
  firebaseMessage,
  idTokenWithGoogle,
  idTokenWithPassword,
  resendVerification,
  sendPasswordReset,
  type FirebaseWebConfig,
} from "@/lib/firebase";
import { useFirebaseLogin } from "@/lib/queries";

type Mode = "signin" | "signup" | "reset";
type Notice = { tone: "info" | "danger"; text: string; resend?: boolean } | null;

function apiMessage(error: ApiError): Notice {
  if (error.code === "EMAIL_NOT_VERIFIED") return { tone: "info", text: error.message, resend: true };
  if (error.code === "RATE_LIMITED")
    return { tone: "danger", text: "Too many attempts. Wait a minute and try again." };
  if (error.status === 0 || error.status >= 500)
    return { tone: "danger", text: "The server can't be reached right now." };
  return { tone: "danger", text: error.message };
}

/**
 * Sign in through Firebase: Google, or email and password (with sign-up, a confirmation
 * email, and password reset). The Firebase ID token is then traded for a DocAudit session,
 * which carries the role; an unconfirmed email is refused by the API.
 */
export function FirebaseSignIn({ config }: { config: FirebaseWebConfig }) {
  const router = useRouter();
  const next = safeNext(useSearchParams().get("next"));
  const exchange = useFirebaseLogin();
  const [mode, setMode] = useState<Mode>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState<"google" | "form" | null>(null);
  const [notice, setNotice] = useState<Notice>(null);

  async function finish(idToken: string) {
    await exchange.mutateAsync(idToken);
    router.replace(next);
  }

  function fail(error: unknown) {
    if (error instanceof ApiError) return setNotice(apiMessage(error));
    const text = firebaseMessage(error);
    if (text) setNotice({ tone: "danger", text });
  }

  async function google() {
    setNotice(null);
    setBusy("google");
    try {
      await finish(await idTokenWithGoogle(config));
    } catch (error) {
      fail(error);
    } finally {
      setBusy(null);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setNotice(null);
    setBusy("form");
    const address = email.trim();
    try {
      if (mode === "reset") {
        await sendPasswordReset(config, address);
        setNotice({ tone: "info", text: `If ${address} has an account, a reset link is on its way.` });
        setMode("signin");
      } else if (mode === "signup") {
        await createPasswordAccount(config, address, password);
        setNotice({
          tone: "info",
          text: `Almost there: open the confirmation link we sent to ${address}, then sign in.`,
        });
        setMode("signin");
        setPassword("");
      } else {
        await finish(await idTokenWithPassword(config, address, password));
      }
    } catch (error) {
      fail(error);
    } finally {
      setBusy(null);
    }
  }

  async function resend() {
    try {
      await resendVerification(config);
      setNotice({ tone: "info", text: "Sent again. Check your inbox (and the spam folder)." });
    } catch (error) {
      fail(error);
    }
  }

  const submitLabel =
    mode === "signup" ? "Create account" : mode === "reset" ? "Send reset link" : "Sign in";

  return (
    <div className="space-y-6">
      {mode !== "reset" && (
        <>
          <Button
            type="button"
            variant="outline"
            size="lg"
            className="w-full"
            onClick={() => void google()}
            disabled={busy !== null}
          >
            {busy === "google" ? (
              <LoaderCircle className="animate-spin" strokeWidth={1.75} aria-hidden />
            ) : (
              <GoogleMark />
            )}
            Continue with Google
          </Button>
          <p className="flex items-center gap-3 text-xs text-muted-foreground" aria-hidden>
            <span className="h-px flex-1 bg-border" />
            or with email
            <span className="h-px flex-1 bg-border" />
          </p>
        </>
      )}

      <form onSubmit={(event) => void submit(event)} className="space-y-5" noValidate>
        <div className="space-y-2">
          <label htmlFor="fb-email" className="block text-sm font-medium">
            Email
          </label>
          <input
            id="fb-email"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="field"
          />
        </div>

        {mode !== "reset" && (
          <div className="space-y-2">
            <div className="flex items-baseline justify-between gap-3">
              <label htmlFor="fb-password" className="block text-sm font-medium">
                Password
              </label>
              {mode === "signin" && (
                <button
                  type="button"
                  onClick={() => {
                    setMode("reset");
                    setNotice(null);
                  }}
                  className="text-xs text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
                >
                  Forgot password?
                </button>
              )}
            </div>
            <div className="relative">
              <input
                id="fb-password"
                type={showPassword ? "text" : "password"}
                autoComplete={mode === "signup" ? "new-password" : "current-password"}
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
                className="absolute inset-y-0 end-0 flex w-12 items-center justify-center rounded-e-[0.875rem] text-muted-foreground transition-colors hover:text-foreground"
              >
                {showPassword ? (
                  <EyeOff className="size-[1.1rem]" strokeWidth={1.75} aria-hidden />
                ) : (
                  <Eye className="size-[1.1rem]" strokeWidth={1.75} aria-hidden />
                )}
              </button>
            </div>
          </div>
        )}

        {notice && (
          <div
            role={notice.tone === "danger" ? "alert" : "status"}
            className={
              notice.tone === "danger"
                ? "animate-rise rounded-2xl bg-danger-soft px-4 py-3 text-sm text-danger"
                : "animate-rise flex items-start gap-2.5 rounded-2xl bg-marker-soft px-4 py-3 text-sm"
            }
          >
            {notice.tone === "info" && (
              <MailCheck className="mt-0.5 size-4 shrink-0" strokeWidth={1.75} aria-hidden />
            )}
            <span>
              {notice.text}
              {notice.resend && (
                <>
                  {" "}
                  <button
                    type="button"
                    onClick={() => void resend()}
                    className="font-medium underline underline-offset-4"
                  >
                    Resend email
                  </button>
                </>
              )}
            </span>
          </div>
        )}

        <Button
          type="submit"
          className="w-full"
          disabled={
            busy !== null || !email.trim() || (mode !== "reset" && password.length === 0)
          }
        >
          {busy === "form" && <LoaderCircle className="animate-spin" strokeWidth={1.75} aria-hidden />}
          {submitLabel}
        </Button>
      </form>

      <p className="text-center text-sm text-muted-foreground">
        {mode === "signin" ? (
          <>
            New here?{" "}
            <ModeLink onClick={() => setMode("signup")}>Create an account</ModeLink>
          </>
        ) : (
          <>
            {mode === "signup" ? "Have an account? " : "Remembered it? "}
            <ModeLink onClick={() => setMode("signin")}>Sign in</ModeLink>
          </>
        )}
      </p>
    </div>
  );
}

function ModeLink({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="font-medium text-foreground underline decoration-line-strong underline-offset-4 hover:decoration-foreground"
    >
      {children}
    </button>
  );
}

/** Google's "G" (the mark Google asks for on its sign-in buttons). */
function GoogleMark() {
  return (
    <svg viewBox="0 0 48 48" className="size-[1.15rem]" aria-hidden>
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.1 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.1 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}
