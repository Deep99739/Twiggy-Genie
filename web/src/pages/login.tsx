import { type FormEvent, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { AuthHeading } from "../components/auth-layout";
import { Button } from "../components/ui/button";
import { TextField } from "../components/ui/field";
import { FormError } from "../components/ui/notice";
import { ApiError, api } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { Me } from "../lib/types";

/** Where to go after signing in: back to the page that sent you here, if it was ours. */
export function afterSignIn(me: Me, from: unknown): string {
  if (!me.onboarded) return "/onboarding";
  return typeof from === "string" && from.startsWith("/") && !from.startsWith("//") ? from : "/chat";
}

export function LoginPage() {
  const { refresh } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const me = await api<Me>("/api/auth/login", { method: "POST", body: { email, password } });
      await refresh();
      navigate(afterSignIn(me, (location.state as { from?: unknown } | null)?.from), { replace: true });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't log in. Try again.");
      setBusy(false);
    }
  }

  return (
    <>
      <AuthHeading title="Log in" lede="Pick up where you left off: your cart, your orders and Genie." />
      <form onSubmit={onSubmit} className="flex flex-col gap-5" noValidate>
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <TextField
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <FormError>{error}</FormError>
        <Button type="submit" busy={busy} className="mt-1 w-full">
          Log in
        </Button>
      </form>
      <p className="mt-8 text-sm text-muted">
        New to Twiggy?{" "}
        <Link to="/signup" className="font-semibold text-primary underline decoration-primary/30 underline-offset-4 hover:decoration-primary">
          Create an account
        </Link>
      </p>
    </>
  );
}
