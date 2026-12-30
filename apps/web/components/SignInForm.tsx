"use client";
// Sign in with a Click account (docs/decisions/0028-click-sign-in.md): Google or Apple through
// Click's Supabase Auth, or the email and password of an existing Click account. The OAuth round
// trip ends at /auth/callback, which sets the session cookies.
import { useState } from "react";
import { createBrowserClient } from "@/lib/supabaseBrowser";
import { NEXT_COOKIE } from "@/lib/supabase";

type Props = {
  signUp?: boolean;
  url: string;
  publishableKey: string;
  cookieDomain?: string;
  next: string;
  clickSignUpUrl: string;
};

export function SignInForm({ signUp = false, url, publishableKey, cookieDomain, next, clickSignUpUrl }: Props) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const supabase = () =>
    createBrowserClient(url, publishableKey, cookieDomain ? { cookieOptions: { domain: cookieDomain } } : undefined);

  async function withProvider(provider: "google" | "apple") {
    setBusy(provider);
    setError(null);
    // The callback URL has no query string, so Click's redirect allow list can name it exactly.
    // The return path rides in a short-lived cookie that only the callback reads.
    document.cookie = `${NEXT_COOKIE}=${encodeURIComponent(next)}; Path=/auth/callback; Max-Age=600; SameSite=Lax${
      window.location.protocol === "https:" ? "; Secure" : ""
    }`;
    // The buttons come back whenever the browser stays on this page: an error, or a request that
    // threw (decision 0396). Only a redirect on its way keeps them off.
    let leaving = false;
    try {
      const { error: err } = await supabase().auth.signInWithOAuth({
        provider,
        options: {
          redirectTo: `${window.location.origin}/auth/callback`,
          scopes: provider === "google" ? "openid profile email" : "name email",
        },
      });
      if (err) setError(err.message);
      else leaving = true;
    } catch (thrown) {
      setError(thrown instanceof Error ? thrown.message : String(thrown));
    } finally {
      if (!leaving) setBusy(null);
    }
  }

  async function withPassword(e: React.FormEvent) {
    e.preventDefault();
    setBusy("email");
    setError(null);
    let leaving = false;
    try {
      const { error: err } = await supabase().auth.signInWithPassword({ email, password });
      if (err) {
        setError(err.message === "Invalid login credentials" ? "That email and password do not match a Click account." : err.message);
        return;
      }
      leaving = true;
      window.location.assign(next);
    } catch (thrown) {
      setError(thrown instanceof Error ? thrown.message : String(thrown));
    } finally {
      if (!leaving) setBusy(null);
    }
  }

  return (
    <div className="signin">
      <div className="grid-2">
        <button className="btn" type="button" disabled={!url || busy !== null} onClick={() => withProvider("google")}>
          {signUp ? "Sign up with Google" : "Continue with Google"}
        </button>
        <button className="btn" type="button" disabled={!url || busy !== null} onClick={() => withProvider("apple")}>
          {signUp ? "Sign up with Apple" : "Continue with Apple"}
        </button>
      </div>
      {signUp ? (
        <div className="grid-2 mt-5">
          {!url ? <p className="note">Google and Apple are unavailable right now.</p> : null}
          <a className="btn primary" href={clickSignUpUrl} target="_blank" rel="noopener noreferrer">Sign up with email</a>
        </div>
      ) : (
        <form onSubmit={withPassword} className="grid-2 mt-5" onInvalid={(event) => {
          if (!(event.target as HTMLInputElement).validity.valueMissing) return;
          event.preventDefault();
          setError(!email && !password ? "Enter your email and password." : !email ? "Enter your email." : "Enter your password.");
        }} onInput={() => setError(null)}>
          <label className="grid-1">
            Email
            <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label className="grid-1">
            Password
            <input
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          <button className="btn primary" type="submit" disabled={busy !== null}>
            Sign in
          </button>
          <a href="https://joinclick.co/forgot-password">Forgot password?</a>
        </form>
      )}
      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}
      {!signUp && <p className="note mt-4">
        No account? Google and Apple create one on first use, or{" "}
        <a href={clickSignUpUrl} target="_blank" rel="noopener noreferrer">
          sign up with email
        </a>{" "}
        and return here.
      </p>}
    </div>
  );
}
