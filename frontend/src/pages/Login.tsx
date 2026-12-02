import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock, User } from "lucide-react";
import { api, post } from "../api/client";
import type { Me } from "../api/types";
import { Button, Input } from "../components/ui";

const LAST_USER = "boursy.username";

export default function Login() {
  const qc = useQueryClient();
  const [username, setUsername] = useState(() => {
    try {
      return localStorage.getItem(LAST_USER) ?? "";
    } catch {
      return "";
    }
  });
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  // New install: no account has a password yet, so this page creates the admin account.
  const setup = useQuery({ queryKey: ["setup"], queryFn: () => api<{ needed: boolean }>("/auth/setup") }).data?.needed ?? false;
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    if (setup && password !== confirm) {
      setError("The two passwords differ");
      setBusy(false);
      return;
    }
    try {
      const me = await post<Me>(setup ? "/auth/setup" : "/auth/login", { username, password });
      try {
        localStorage.setItem(LAST_USER, me.username);
      } catch {
        /* private mode */
      }
      qc.setQueryData(["me"], me);
      // Nothing cached from another account. Keep "me": App is subscribed to it.
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center px-4">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-5 p-7">
        <div className="flex items-center gap-3">
          <div className="grid h-11 w-11 place-items-center rounded-xl bg-gradient-to-br from-emerald-400 to-teal-600 shadow-lg shadow-emerald-500/20">
            <svg viewBox="0 0 32 32" className="h-6 w-6">
              <path d="M6 22l7-7 5 4 8-10" stroke="#022c22" strokeWidth="3.2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div>
            <h1 className="text-xl font-semibold text-white">Boursy</h1>
            <p className="text-xs text-slate-500">PEA and CTO trading assistant</p>
          </div>
        </div>
        {setup && (
          <p className="text-sm text-slate-400">First start: choose the name and password of the admin account (8 characters at least).</p>
        )}
        <label className="block">
          <span className="mb-1 flex items-center gap-1.5 text-xs font-medium text-slate-400">
            <User className="h-3.5 w-3.5" /> Username
          </span>
          <Input autoFocus={!username} autoComplete="username" autoCapitalize="none" value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label className="block">
          <span className="mb-1 flex items-center gap-1.5 text-xs font-medium text-slate-400">
            <Lock className="h-3.5 w-3.5" /> Password
          </span>
          <Input type="password" autoFocus={!!username} autoComplete={setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {setup && (
          <label className="block">
            <span className="mb-1 flex items-center gap-1.5 text-xs font-medium text-slate-400">
              <Lock className="h-3.5 w-3.5" /> Confirm password
            </span>
            <Input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          </label>
        )}
        {error && <p className="text-sm text-rose-400">{error}</p>}
        <Button type="submit" variant="primary" className="w-full" loading={busy} disabled={!password || !username}>
          {setup ? "Create the admin account" : "Sign in"}
        </Button>
      </form>
    </div>
  );
}
