"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Session, SupabaseClient } from "@supabase/supabase-js";
import {
  ArrowRight,
  BookOpen,
  Check,
  FileImage,
  Layers3,
  Loader2,
  ShieldCheck,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { browserAuth } from "@/lib/supabase/client";
import type { PublicConfig } from "@/lib/config";
import { Workspace } from "@/components/workspace";
import { Brand } from "@/components/brand";
import { rememberConversation } from "@/lib/conversation-location";
export function Application({
  settings,
}: {
  settings: { config: PublicConfig | null; missing: string[] };
}) {
  if (!settings.config)
    return (
      <main className="grid min-h-dvh place-items-center p-6">
        <section className="w-full max-w-xl rounded-2xl border bg-card p-8 shadow-sm">
          <Brand />
          <div className="mb-5 mt-10 inline-flex items-center gap-2 rounded-full bg-accent px-3 py-1 text-xs font-medium text-accent-foreground">
            <Layers3 className="size-3.5" />
            Workspace setup
          </div>
          <h1 className="text-2xl font-semibold tracking-tight">
            Connect your workspace
          </h1>
          <p className="mt-3 text-muted-foreground">
            PixelRAG needs its public Supabase and API configuration before you
            can sign in and work with documents.
          </p>
          <ul className="mt-6 space-y-2 rounded-lg bg-muted p-4 font-mono text-xs">
            {settings.missing.map((name) => (
              <li key={name}>{name}</li>
            ))}
          </ul>
          <p className="mt-5 text-sm text-muted-foreground">
            Set these variables in the web environment and rebuild. Use the
            repository setup instructions to connect your services.
          </p>
          <div className="mt-8 flex items-center gap-2 border-t pt-5 text-xs text-muted-foreground">
            <ShieldCheck className="size-4" />
            Your documents stay private to your account.
          </div>
        </section>
      </main>
    );
  return <ConnectedApplication config={settings.config} />;
}
function ConnectedApplication({ config }: { config: PublicConfig }) {
  const auth = useMemo(() => browserAuth(config), [config]);
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [recovery, setRecovery] = useState(false);
  const currentUser = useRef<string | null>(null);
  useEffect(() => {
    let mounted = true;
    let authVersion = 0;
    // Read browser callback state after the server's initial render has hydrated.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setRecovery(
      new URLSearchParams(window.location.search).get("recovery") === "1",
    );
    auth.auth
      .getSession()
      .then(({ data }) => {
        if (mounted && authVersion === 0) {
          currentUser.current = data.session?.user.id ?? null;
          setSession(data.session);
          setLoading(false);
        }
      })
      .catch(() => {
        if (mounted) setLoading(false);
      });
    const { data } = auth.auth.onAuthStateChange((event, next) => {
      if (mounted) {
        authVersion++;
        const nextUser = next?.user.id ?? null;
        if (event === "SIGNED_OUT" || (currentUser.current && currentUser.current !== nextUser))
          rememberConversation(null);
        currentUser.current = nextUser;
        setSession(next);
        setLoading(false);
        if (event === "PASSWORD_RECOVERY") setRecovery(true);
      }
    });
    return () => {
      mounted = false;
      data.subscription.unsubscribe();
    };
  }, [auth]);
  if (loading)
    return (
      <main className="grid min-h-dvh place-items-center">
        <p
          className="flex items-center gap-3 text-muted-foreground"
          role="status"
        >
          <Loader2 className="size-4 animate-spin" />
          Opening your workspace…
        </p>
      </main>
    );
  if (!session || recovery)
    return (
      <AuthScreen
        auth={auth}
        config={config}
        recovery={recovery && !!session}
        onRecovered={() => {
          setRecovery(false);
          window.history.replaceState(null, "", "/");
        }}
      />
    );
  return (
    <Workspace
      key={session.user.id}
      auth={auth}
      config={config}
      user={session.user}
      onSignedOut={() => {
        setSession(null);
        setRecovery(false);
      }}
    />
  );
}
function AuthScreen({
  auth,
  config,
  recovery,
  onRecovered,
}: {
  auth: SupabaseClient;
  config: PublicConfig;
  recovery: boolean;
  onRecovered: () => void;
}) {
  const [mode, setMode] = useState<"login" | "register" | "reset">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (new URLSearchParams(window.location.search).has("auth_error"))
      // Callback state is browser-only and must be read after hydration.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setError(
        "This sign-in link expired or could not be verified. Request a new link.",
      );
  }, []);
  function changeMode(next: typeof mode) {
    setMode(next);
    setError("");
    setNotice("");
    setPassword("");
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setPending(true);
    setError("");
    setNotice("");
    try {
      if (recovery) {
        const result = await auth.auth.updateUser({ password });
        if (result.error) throw result.error;
        onRecovered();
      } else if (mode === "login") {
        const result = await auth.auth.signInWithPassword({ email, password });
        if (result.error) throw result.error;
      } else if (mode === "register") {
        const result = await auth.auth.signUp({
          email,
          password,
          options: { emailRedirectTo: `${config.appUrl}/auth/callback` },
        });
        if (result.error) throw result.error;
        setNotice(
          "Check your email to confirm your account, then come back to sign in.",
        );
      } else {
        const redirect = new URL("/auth/callback", config.appUrl);
        redirect.searchParams.set("next", "/?recovery=1");
        const result = await auth.auth.resetPasswordForEmail(email, {
          redirectTo: redirect.toString(),
        });
        if (result.error) throw result.error;
        setNotice(
          "If an account exists for this email, a password reset link is on its way.",
        );
      }
    } catch {
      setError(
        recovery
          ? "Your password could not be updated. Try a new recovery link."
          : mode === "login"
            ? "We couldn't sign you in. Check your email, password, and email confirmation."
            : "The request could not be completed. Please try again in a moment.",
      );
    } finally {
      setPending(false);
    }
  }
  return (
    <main className="grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      <section className="relative hidden overflow-hidden border-r bg-slate-950 p-12 text-slate-100 lg:flex lg:flex-col">
        <Brand />
        <div className="relative z-10 my-auto max-w-md py-20">
          <span className="mb-6 inline-flex items-center gap-2 rounded-full border border-slate-700 bg-slate-900 px-3 py-1 text-xs text-indigo-200">
            <span className="size-1.5 rounded-full bg-indigo-300" />
            Read beyond the text
          </span>
          <h1 className="text-5xl font-semibold leading-[1.13] tracking-[-.04em]">
            Your documents.
            <br />
            <span className="text-indigo-300">A clearer picture.</span>
          </h1>
          <p className="mt-6 max-w-sm text-base leading-7 text-slate-300">
            Turn questions into understanding. Explore PDFs, diagrams, and
            handwritten notes with answers you can trace back to the page.
          </p>
          <div className="mt-10 space-y-4 text-sm text-slate-300">
            {[
              [FileImage, "Visual search that sees the whole page"],
              [BookOpen, "Original sources, one click away"],
              [ShieldCheck, "A private library, built around you"],
            ].map(([Icon, label], index) => {
              const Glyph = Icon as typeof FileImage;
              return (
                <div key={index} className="flex items-center gap-3">
                  <Glyph className="size-4 text-indigo-300" />
                  {label as string}
                </div>
              );
            })}
          </div>
        </div>
        <div className="absolute -bottom-24 -right-24 size-96 rounded-full border border-indigo-400/10 p-12">
          <div className="size-full rounded-full border border-indigo-400/10 p-12">
            <div className="size-full rounded-full border border-indigo-400/20" />
          </div>
        </div>
        <p className="relative z-10 text-xs text-slate-400">
          PixelRAG AI · Visual document intelligence
        </p>
      </section>
      <section className="flex items-center justify-center px-6 py-12">
        <div className="w-full max-w-[360px]">
          <div className="mb-12 lg:hidden">
            <Brand />
          </div>
          <div className="mb-7">
            <h2 className="text-2xl font-semibold tracking-tight">
              {recovery
                ? "Choose a new password"
                : mode === "register"
                  ? "Create your workspace"
                  : mode === "reset"
                    ? "Reset your password"
                    : "Welcome back"}
            </h2>
            <p className="mt-2 text-sm text-muted-foreground">
              {recovery
                ? "Use a strong password to secure your account."
                : mode === "register"
                  ? "A place for your documents and your next idea."
                  : mode === "reset"
                    ? "We'll send a secure link to your email."
                    : "Sign in to pick up where you left off."}
            </p>
          </div>
          <form onSubmit={submit} className="space-y-5">
            {!recovery && (
              <div>
                <label
                  htmlFor="email"
                  className="mb-2 block text-sm font-medium"
                >
                  Email address
                </label>
                <Input
                  id="email"
                  name="email"
                  type="email"
                  required
                  autoComplete="email"
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  disabled={pending}
                />
              </div>
            )}
            {(recovery || mode !== "reset") && (
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <label htmlFor="password" className="text-sm font-medium">
                    Password
                  </label>
                  {mode === "login" && !recovery && (
                    <button
                      type="button"
                      className="text-xs text-primary"
                      onClick={() => changeMode("reset")}
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <Input
                  id="password"
                  name="password"
                  type="password"
                  required
                  minLength={recovery || mode === "register" ? 8 : 1}
                  autoComplete={
                    recovery || mode === "register"
                      ? "new-password"
                      : "current-password"
                  }
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  disabled={pending}
                />
                {(recovery || mode === "register") && (
                  <p className="mt-2 text-xs text-muted-foreground">
                    At least 8 characters. Use a unique password.
                  </p>
                )}
              </div>
            )}
            {error && (
              <p
                role="alert"
                className="rounded-lg bg-destructive/10 p-3 text-sm text-destructive"
              >
                {error}
              </p>
            )}
            {notice && (
              <p
                role="status"
                className="flex gap-2 rounded-lg bg-accent p-3 text-sm text-accent-foreground"
              >
                <Check className="mt-0.5 size-4 shrink-0" />
                {notice}
              </p>
            )}
            <Button type="submit" className="w-full" disabled={pending}>
              {pending ? <Loader2 className="animate-spin" /> : null}
              {recovery
                ? "Update password"
                : mode === "register"
                  ? "Create account"
                  : mode === "reset"
                    ? "Send reset link"
                    : "Sign in"}
              {!pending && <ArrowRight />}
            </Button>
          </form>
          {!recovery && (
            <p className="mt-6 text-center text-sm text-muted-foreground">
              {mode === "login"
                ? "New to PixelRAG?"
                : "Already have an account?"}{" "}
              <button
                className="font-medium text-primary"
                onClick={() =>
                  changeMode(mode === "login" ? "register" : "login")
                }
              >
                {mode === "login" ? "Create an account" : "Sign in"}
              </button>
            </p>
          )}
          <p className="mt-12 flex items-center justify-center gap-1.5 text-xs text-muted-foreground">
            <ShieldCheck className="size-3.5" />
            Private documents. Grounded answers.
          </p>
        </div>
      </section>
    </main>
  );
}
