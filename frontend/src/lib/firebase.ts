/**
 * Firebase Authentication in the browser, loaded only where someone signs in.
 *
 * Firebase proves who the person is (Google, or email and password); DocAudit then trades
 * the Firebase ID token for its own session (`POST /auth/firebase`), which holds the role.
 * Firebase keeps its session in memory only, so the DocAudit session is the one that
 * counts and logging out of DocAudit leaves nothing behind.
 */
import type { Auth } from "firebase/auth";

export type FirebaseWebConfig = {
  api_key: string;
  auth_domain: string;
  project_id: string;
  app_id: string | null;
};

type Loaded = { auth: Auth; sdk: typeof import("firebase/auth") };

let loaded: Promise<Loaded> | null = null;
let loadedFor = "";

function load(config: FirebaseWebConfig): Promise<Loaded> {
  const key = `${config.project_id}/${config.api_key}`;
  if (!loaded || loadedFor !== key) {
    loadedFor = key;
    loaded = (async () => {
      const [{ getApp, getApps, initializeApp }, sdk] = await Promise.all([
        import("firebase/app"),
        import("firebase/auth"),
      ]);
      const app = getApps().length
        ? getApp()
        : initializeApp({
            apiKey: config.api_key,
            authDomain: config.auth_domain,
            projectId: config.project_id,
            ...(config.app_id ? { appId: config.app_id } : {}),
          });
      const auth = sdk.getAuth(app);
      await sdk.setPersistence(auth, sdk.inMemoryPersistence);
      return { auth, sdk };
    })().catch((error: unknown) => {
      loaded = null; // let the next attempt load again
      throw error;
    });
  }
  return loaded;
}

/** Google account picker (popup); the Firebase ID token for that account. */
export async function idTokenWithGoogle(config: FirebaseWebConfig): Promise<string> {
  const { auth, sdk } = await load(config);
  const provider = new sdk.GoogleAuthProvider();
  provider.setCustomParameters({ prompt: "select_account" });
  const { user } = await sdk.signInWithPopup(auth, provider);
  return user.getIdToken();
}

/** Email + password sign-in; the Firebase ID token (verified or not: the API decides). */
export async function idTokenWithPassword(
  config: FirebaseWebConfig,
  email: string,
  password: string,
): Promise<string> {
  const { auth, sdk } = await load(config);
  const { user } = await sdk.signInWithEmailAndPassword(auth, email, password);
  return user.getIdToken();
}

/** New email + password account; sends the confirmation email. Signs nobody in. */
export async function createPasswordAccount(
  config: FirebaseWebConfig,
  email: string,
  password: string,
): Promise<void> {
  const { auth, sdk } = await load(config);
  const { user } = await sdk.createUserWithEmailAndPassword(auth, email, password);
  await sdk.sendEmailVerification(user);
  await sdk.signOut(auth);
}

/** Sends the confirmation email again to whoever just tried to sign in. */
export async function resendVerification(config: FirebaseWebConfig): Promise<void> {
  const { auth, sdk } = await load(config);
  if (auth.currentUser) await sdk.sendEmailVerification(auth.currentUser);
}

export async function sendPasswordReset(config: FirebaseWebConfig, email: string): Promise<void> {
  const { auth, sdk } = await load(config);
  await sdk.sendPasswordResetEmail(auth, email);
}

/** Firebase's error codes, in words. `null`: say nothing (the person closed the popup). */
export function firebaseMessage(error: unknown): string | null {
  const code = (error as { code?: string } | null)?.code ?? "";
  switch (code) {
    case "auth/popup-closed-by-user":
    case "auth/cancelled-popup-request":
      return null;
    case "auth/popup-blocked":
      return "The browser blocked the Google window. Allow pop-ups for this site and try again.";
    case "auth/invalid-credential":
    case "auth/wrong-password":
    case "auth/user-not-found":
    case "auth/invalid-login-credentials":
      return "Wrong email or password.";
    case "auth/invalid-email":
      return "That doesn't look like an email address.";
    case "auth/email-already-in-use":
      return "There is already an account with this email. Sign in instead.";
    case "auth/weak-password":
      return "Use a longer password (at least 6 characters; 12 or more is better).";
    case "auth/too-many-requests":
      return "Too many attempts. Wait a few minutes and try again.";
    case "auth/network-request-failed":
      return "No connection to the sign-in service. Check your network.";
    case "auth/unauthorized-domain":
      return "This address isn't allowed to sign in yet: add it in Firebase (Authentication › Settings › Authorized domains).";
    case "auth/operation-not-allowed":
      return "This sign-in method is switched off in Firebase (Authentication › Sign-in method).";
    default:
      return "Sign-in didn't work. Try again.";
  }
}
