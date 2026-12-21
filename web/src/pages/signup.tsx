import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router";
import { AuthHeading } from "../components/auth-layout";
import { Button } from "../components/ui/button";
import { TextField } from "../components/ui/field";
import { FormError } from "../components/ui/notice";
import { ApiError, api } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { Me } from "../lib/types";

const MIN_PASSWORD = 8;

export function SignupPage() {
  const { refresh } = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (password.length < MIN_PASSWORD) {
      setPasswordError(`Use at least ${MIN_PASSWORD} characters.`);
      return;
    }
    setPasswordError(null);
    setBusy(true);
    try {
      await api<Me>("/api/auth/signup", { method: "POST", body: { name, email, password } });
      await refresh();
      navigate("/onboarding", { replace: true });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't create your account. Try again.");
      setBusy(false);
    }
  }

  return (
    <>
      <AuthHeading title="Create your account" lede="Two minutes: an account, then how you eat. Genie does the rest." />
      <form onSubmit={onSubmit} className="flex flex-col gap-5" noValidate>
        <TextField
          label="Your name"
          autoComplete="name"
          required
          maxLength={80}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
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
          autoComplete="new-password"
          required
          minLength={MIN_PASSWORD}
          maxLength={128}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          hint={`At least ${MIN_PASSWORD} characters.`}
          error={passwordError}
        />
        <FormError>{error}</FormError>
        <Button type="submit" busy={busy} className="mt-1 w-full">
          Create account
        </Button>
      </form>
      <p className="mt-8 text-sm text-muted">
        Already have an account?{" "}
        <Link to="/login" className="font-semibold text-primary underline decoration-primary/30 underline-offset-4 hover:decoration-primary">
          Log in
        </Link>
      </p>
    </>
  );
}
