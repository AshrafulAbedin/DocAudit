import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";
import { clearSession } from "@/lib/auth";
import * as firebase from "@/lib/firebase";

import { SignInPanel } from "./sign-in-panel";

const replace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams("next=%2Freview"),
}));
vi.mock("@/lib/firebase", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/firebase")>()),
  idTokenWithGoogle: vi.fn(),
  idTokenWithPassword: vi.fn(),
  createPasswordAccount: vi.fn(),
  resendVerification: vi.fn(),
  sendPasswordReset: vi.fn(),
}));

const CONFIG: firebase.FirebaseWebConfig = {
  api_key: "AIza-test",
  auth_domain: "docaudit-test.firebaseapp.com",
  project_id: "docaudit-test",
  app_id: null,
};
const USER = { id: "u1", email: "rev@example.com", role: "reviewer" as const };

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrap = (ui: ReactNode) => <QueryClientProvider client={client}>{ui}</QueryClientProvider>;
  return render(wrap(<SignInPanel />));
}

function firebaseOn() {
  vi.spyOn(api, "getAuthConfig").mockResolvedValue({ firebase: CONFIG });
}

beforeEach(() => vi.clearAllMocks());
afterEach(() => {
  vi.restoreAllMocks();
  clearSession();
});

describe("SignInPanel", () => {
  it("falls back to DocAudit passwords when Firebase is off", async () => {
    vi.spyOn(api, "getAuthConfig").mockResolvedValue({ firebase: null });
    renderPanel();
    expect(await screen.findByLabelText("Password")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Continue with Google/ })).not.toBeInTheDocument();
  });

  it("signs in with Google and trades the token for a session", async () => {
    firebaseOn();
    vi.mocked(firebase.idTokenWithGoogle).mockResolvedValue("google-id-token");
    const exchange = vi.spyOn(api, "firebaseLogin").mockResolvedValue(USER);
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole("button", { name: /Continue with Google/ }));

    expect(firebase.idTokenWithGoogle).toHaveBeenCalledWith(CONFIG);
    await waitFor(() => expect(exchange).toHaveBeenCalledWith("google-id-token"));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/review"));
  });

  it("signs in with email and password", async () => {
    firebaseOn();
    vi.mocked(firebase.idTokenWithPassword).mockResolvedValue("password-id-token");
    const exchange = vi.spyOn(api, "firebaseLogin").mockResolvedValue(USER);
    const user = userEvent.setup();

    renderPanel();
    await user.type(await screen.findByLabelText("Email"), "rev@example.com");
    await user.type(screen.getByLabelText("Password"), "a long password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(firebase.idTokenWithPassword).toHaveBeenCalledWith(CONFIG, "rev@example.com", "a long password");
    await waitFor(() => expect(exchange).toHaveBeenCalledWith("password-id-token"));
  });

  it("asks to confirm the email, and can send the link again", async () => {
    firebaseOn();
    vi.mocked(firebase.idTokenWithPassword).mockResolvedValue("unverified-token");
    vi.spyOn(api, "firebaseLogin").mockRejectedValue(
      new api.ApiError(403, "EMAIL_NOT_VERIFIED", "Confirm your email address first."),
    );
    const user = userEvent.setup();

    renderPanel();
    await user.type(await screen.findByLabelText("Email"), "new@example.com");
    await user.type(screen.getByLabelText("Password"), "a long password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Confirm your email address first.");
    await user.click(screen.getByRole("button", { name: "Resend email" }));
    expect(firebase.resendVerification).toHaveBeenCalledWith(CONFIG);
    expect(replace).not.toHaveBeenCalled();
  });

  it("creates an account and says to confirm it", async () => {
    firebaseOn();
    vi.mocked(firebase.createPasswordAccount).mockResolvedValue();
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole("button", { name: "Create an account" }));
    await user.type(screen.getByLabelText("Email"), "new@example.com");
    await user.type(screen.getByLabelText("Password"), "a long password");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    expect(firebase.createPasswordAccount).toHaveBeenCalledWith(CONFIG, "new@example.com", "a long password");
    expect(await screen.findByRole("status")).toHaveTextContent("confirmation link");
  });

  it("sends a password reset link", async () => {
    firebaseOn();
    vi.mocked(firebase.sendPasswordReset).mockResolvedValue();
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole("button", { name: "Forgot password?" }));
    await user.type(screen.getByLabelText("Email"), "rev@example.com");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(firebase.sendPasswordReset).toHaveBeenCalledWith(CONFIG, "rev@example.com");
    expect(await screen.findByRole("status")).toHaveTextContent("reset link");
  });

  it("explains Firebase errors in words, and stays quiet when the popup is closed", async () => {
    firebaseOn();
    vi.mocked(firebase.idTokenWithPassword).mockRejectedValue({ code: "auth/invalid-credential" });
    const user = userEvent.setup();

    renderPanel();
    await user.type(await screen.findByLabelText("Email"), "rev@example.com");
    await user.type(screen.getByLabelText("Password"), "wrong one");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong email or password.");

    expect(firebase.firebaseMessage({ code: "auth/popup-closed-by-user" })).toBeNull();
    expect(firebase.firebaseMessage({ code: "auth/unauthorized-domain" })).toMatch(/Authorized domains/);
  });
});
