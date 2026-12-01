import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, CheckCircle2, Mail, Save, Trash2, UserPlus, Users } from "lucide-react";
import { api, patch, post } from "../api/client";
import type { AIParams, AIStatus, Me, SecretField, ServerSettings, ServerSettingsResponse, SettingsResponse } from "../api/types";
import { EnvBadge, Section } from "../components/settings";
import { Badge, Button, Callout, cx, ErrorBox, Field, Input, Loading, Modal, PageHeader, Select, Toggle } from "../components/ui";
import { useMe } from "../lib/me";

/** Secrets are write-only: null keeps the saved value, "" clears it, text replaces it. */
const SECRETS: SecretField[] = ["ntfy_token", "smtp_password", "anthropic_api_key", "claude_code_oauth_token"];

function withSecretsKept(server: ServerSettings): ServerSettings {
  const out = { ...server };
  for (const k of SECRETS) out[k] = null;
  return out;
}

export default function Admin() {
  return (
    <div className="space-y-5">
      <PageHeader title="Admin" subtitle="Settings shared by every user, and the user accounts." />
      <ServerSection />
      <UsersSection />
    </div>
  );
}

// ---------------------------------------------------------------- server settings

function ServerSection() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["server-settings"], queryFn: () => api<ServerSettingsResponse>("/server-settings") });
  const [draft, setDraft] = useState<ServerSettings | null>(null);
  useEffect(() => {
    if (q.data && !draft) setDraft(withSecretsKept(q.data.server));
  }, [q.data, draft]);
  const save = useMutation({
    mutationFn: () => api<ServerSettingsResponse>("/server-settings", { method: "PUT", body: JSON.stringify(draft) }),
    onSuccess: (data) => {
      qc.setQueryData(["server-settings"], data);
      setDraft(withSecretsKept(data.server));
      for (const k of ["settings", "ai-status"]) qc.invalidateQueries({ queryKey: [k] });
    },
  });

  if (q.error) return <ErrorBox error={q.error} />;
  if (!q.data || !draft) return <Loading />;
  const { env, secrets } = q.data;
  const dirty = JSON.stringify(draft) !== JSON.stringify(withSecretsKept(q.data.server));
  const set = (v: Partial<ServerSettings>) => setDraft({ ...draft, ...v });

  const text = (key: "public_url" | "ntfy_url" | "smtp_host" | "smtp_user" | "smtp_from", label: string, hint?: string) => (
    <Field label={label} hint={hint ?? (env[key] ? `Default from .env: ${env[key]}` : undefined)}>
      <Input value={draft[key]} placeholder={String(env[key] || "")} onChange={(e) => set({ [key]: e.target.value.trim() })} />
    </Field>
  );
  const secret = (key: SecretField, label: string) => {
    const state = secrets[key];
    const value = draft[key];
    const status = value === "" ? "will be cleared" : state.saved ? "saved" : state.env ? "from .env" : "not set";
    return (
      <Field label={label} hint={value ? "will be replaced" : `Current: ${status}`}>
        <div className="flex gap-2">
          <Input type="password" autoComplete="new-password" value={value ?? ""} placeholder={state.saved ? "••••••••" : ""} onChange={(e) => set({ [key]: e.target.value || null })} />
          {state.saved && value === null && (
            <Button type="button" variant="ghost" size="sm" onClick={() => set({ [key]: "" })}>
              Clear
            </Button>
          )}
        </div>
      </Field>
    );
  };

  return (
    <>
      <div className="flex flex-wrap items-center justify-end gap-2">
        {save.isSuccess && !dirty && <span className="flex items-center gap-1 text-xs text-emerald-300"><CheckCircle2 className="h-3.5 w-3.5" /> Saved.</span>}
        {dirty && <Button variant="ghost" onClick={() => setDraft(withSecretsKept(q.data.server))}>Discard</Button>}
        <Button variant="primary" disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
          <Save className="h-4 w-4" /> Save server settings
        </Button>
      </div>
      {save.error && <ErrorBox error={save.error} />}

      <Section icon={<Mail className="h-4 w-4" />} title="Notification servers" subtitle="Each user sets their own ntfy topic and email address in Settings. Empty fields use the .env value.">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {text("public_url", "Public URL", "Link to Boursy in the notifications, e.g. https://boursy.example.org")}
          {text("ntfy_url", "ntfy server")}
          {secret("ntfy_token", "ntfy access token")}
          {text("smtp_host", "SMTP server")}
          <Field label="SMTP port" hint={`465 = SSL, other = STARTTLS. Default from .env: ${env.smtp_port}`}>
            <Input type="number" value={draft.smtp_port ?? ""} placeholder={String(env.smtp_port)} onChange={(e) => set({ smtp_port: e.target.value ? Number(e.target.value) : null })} />
          </Field>
          {text("smtp_user", "SMTP user")}
          {secret("smtp_password", "SMTP password")}
          {text("smtp_from", "Sender address", "Defaults to the SMTP user")}
        </div>
      </Section>

      <AISection draft={draft} set={set} secret={secret} />
    </>
  );
}

function AISection({
  draft,
  set,
  secret,
}: {
  draft: ServerSettings;
  set: (v: Partial<ServerSettings>) => void;
  secret: (key: SecretField, label: string) => ReactNode;
}) {
  const status = useQuery({ queryKey: ["ai-status"], queryFn: () => api<AIStatus>("/ai/status") });
  const meta = useQuery({ queryKey: ["settings"], queryFn: () => api<SettingsResponse>("/settings") });
  const ai = draft.ai;
  const setAi = (v: Partial<AIParams>) => set({ ai: { ...ai, ...v } });
  const tasks = [
    { key: "screening", label: "Weekly screening" },
    { key: "signal_review", label: "Signal review" },
    { key: "news_check", label: "Pre-open news check" },
  ] as const;
  const models = meta.data?.models ?? [ai.screening.model];
  const prices = meta.data?.prices ?? {};
  return (
    <Section icon={<Bot className="h-4 w-4" />} title="AI analyst" subtitle="Shared by every user: one review per stock serves everyone. Claude never places orders; risk rules have the last word.">
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Backend">
          <Select value={ai.backend} onChange={(e) => setAi({ backend: e.target.value as AIParams["backend"] })}>
            <option value="none">Off (technical signals only)</option>
            <option value="api">Anthropic API (pay per use)</option>
            <option value="subscription">Claude subscription (Claude Code)</option>
          </Select>
        </Field>
        {secret("anthropic_api_key", "Anthropic API key")}
        {secret("claude_code_oauth_token", "Claude Code token (claude setup-token)")}
        <Field label="Monthly budget, API (USD)">
          <Input type="number" step="any" value={ai.monthly_budget_usd} onChange={(e) => setAi({ monthly_budget_usd: Number(e.target.value) })} />
        </Field>
        <Field label="Daily calls, subscription">
          <Input type="number" value={ai.daily_call_cap} onChange={(e) => setAi({ daily_call_cap: Number(e.target.value) })} />
        </Field>
        <Field label="Web searches per call">
          <Input type="number" value={ai.web_search_max_uses} onChange={(e) => setAi({ web_search_max_uses: Number(e.target.value) })} />
        </Field>
        <Field label="Stocks screened per week">
          <Input type="number" value={ai.screening_max_stocks} onChange={(e) => setAi({ screening_max_stocks: Number(e.target.value) })} />
        </Field>
        <div className="flex items-end pb-2">
          <Toggle label="Fall back to the API" hint="When the subscription fails" checked={ai.fallback_to_api} onChange={(v) => setAi({ fallback_to_api: v })} />
        </div>
      </div>
      <div className="mt-5 grid gap-3 sm:grid-cols-3">
        {tasks.map((t) => (
          <div key={t.key} className="space-y-2 rounded-xl bg-slate-950/40 p-3 ring-1 ring-inset ring-slate-800">
            <div className="text-sm font-medium text-slate-200">{t.label}</div>
            <Select value={ai[t.key].model} onChange={(e) => setAi({ [t.key]: { ...ai[t.key], model: e.target.value } })}>
              {models.map((m) => (
                <option key={m} value={m}>
                  {m}
                  {prices[m] ? ` (${prices[m].input}/${prices[m].output} $)` : ""}
                </option>
              ))}
            </Select>
            <Select value={ai[t.key].effort} onChange={(e) => setAi({ [t.key]: { ...ai[t.key], effort: e.target.value as "medium" } })}>
              {["low", "medium", "high", "xhigh", "max"].map((x) => (
                <option key={x} value={x}>effort {x}</option>
              ))}
            </Select>
          </div>
        ))}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        {status.data && (
          <>
            <EnvBadge ok={status.data.api_key_set} label="API key" />
            <EnvBadge ok={status.data.subscription_token_set} label="Claude Code token" />
            <span className={cx("text-xs", status.data.available ? "text-emerald-300" : "text-slate-500")}>
              {status.data.available ? "AI available" : status.data.reason}
            </span>
          </>
        )}
      </div>
      {ai.backend === "subscription" && (
        <div className="mt-3">
          <Callout tone="sky">
            For the subscription backend, run <code className="rounded bg-slate-800 px-1">claude setup-token</code> on your PC and paste the token above. Personal use only.
          </Callout>
        </div>
      )}
    </Section>
  );
}

// ---------------------------------------------------------------- users

function UsersSection() {
  const qc = useQueryClient();
  const me = useMe().data;
  const q = useQuery({ queryKey: ["users"], queryFn: () => api<Me[]>("/users") });
  const [adding, setAdding] = useState(false);
  const [resetFor, setResetFor] = useState<Me | null>(null);
  const [deleting, setDeleting] = useState<Me | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["users"] });
  const toggleAdmin = useMutation({ mutationFn: (u: Me) => patch(`/users/${u.id}`, { is_admin: !u.is_admin }), onSuccess: refresh });
  const remove = useMutation({
    mutationFn: (u: Me) => api(`/users/${u.id}`, { method: "DELETE" }),
    onSuccess: () => {
      setDeleting(null);
      refresh();
    },
  });

  return (
    <Section icon={<Users className="h-4 w-4" />} title="Users" subtitle="Each user has their own portfolios, settings, proposals and notifications. The watchlist and prices are shared.">
      {q.error && <ErrorBox error={q.error} />}
      {toggleAdmin.error && <ErrorBox error={toggleAdmin.error} />}
      <div className="divide-y divide-slate-800">
        {(q.data ?? []).map((u) => (
          <div key={u.id} className="flex flex-wrap items-center gap-3 py-2.5">
            <span className="font-medium text-white">{u.username}</span>
            {u.is_admin && <Badge tone="emerald">admin</Badge>}
            {u.id === me?.id && <Badge>you</Badge>}
            <span className="ml-auto flex flex-wrap gap-2">
              <Button size="sm" variant="ghost" onClick={() => setResetFor(u)}>Set password</Button>
              {u.id !== me?.id && (
                <>
                  <Button size="sm" variant="ghost" loading={toggleAdmin.isPending && toggleAdmin.variables?.id === u.id} onClick={() => toggleAdmin.mutate(u)}>
                    {u.is_admin ? "Remove admin" : "Make admin"}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setDeleting(u)}>
                    <Trash2 className="h-3.5 w-3.5" /> Delete
                  </Button>
                </>
              )}
            </span>
          </div>
        ))}
      </div>
      <div className="mt-4">
        <Button onClick={() => setAdding(true)}>
          <UserPlus className="h-4 w-4" /> Add a user
        </Button>
      </div>
      <AddUserModal open={adding} onClose={() => setAdding(false)} onDone={refresh} />
      <PasswordModal user={resetFor} onClose={() => setResetFor(null)} />
      <Modal open={deleting != null} onClose={() => setDeleting(null)} title={`Delete ${deleting?.username}?`}>
        <div className="space-y-4">
          <Callout tone="rose">This deletes the account with all its portfolios, trades, proposals, settings and notifications. It cannot be undone.</Callout>
          {remove.error && <ErrorBox error={remove.error} />}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setDeleting(null)}>Cancel</Button>
            <Button variant="danger" loading={remove.isPending} onClick={() => deleting && remove.mutate(deleting)}>Delete</Button>
          </div>
        </div>
      </Modal>
    </Section>
  );
}

function AddUserModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const [form, setForm] = useState({ username: "", password: "", is_admin: false });
  const m = useMutation({
    mutationFn: () => post("/users", form),
    onSuccess: () => {
      setForm({ username: "", password: "", is_admin: false });
      onDone();
      onClose();
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    m.mutate();
  };
  return (
    <Modal open={open} onClose={onClose} title="Add a user">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Username" hint="Letters, digits, dot, dash, underscore">
          <Input autoCapitalize="none" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} required />
        </Field>
        <Field label="Password" hint="8 characters or more. The user can change it in Settings.">
          <Input type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required />
        </Field>
        <Toggle label="Admin" hint="Can change the shared settings and manage users" checked={form.is_admin} onChange={(v) => setForm({ ...form, is_admin: v })} />
        {m.error && <ErrorBox error={m.error} />}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={m.isPending} disabled={!form.username || form.password.length < 8}>Add</Button>
        </div>
      </form>
    </Modal>
  );
}

function PasswordModal({ user, onClose }: { user: Me | null; onClose: () => void }) {
  const [password, setPassword] = useState("");
  const m = useMutation({
    mutationFn: () => patch(`/users/${user?.id}`, { password }),
    onSuccess: () => {
      setPassword("");
      onClose();
    },
  });
  return (
    <Modal open={user != null} onClose={onClose} title={`New password for ${user?.username}`}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          m.mutate();
        }}
      >
        <Field label="Password" hint="8 characters or more">
          <Input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        {m.error && <ErrorBox error={m.error} />}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={m.isPending} disabled={password.length < 8}>Save</Button>
        </div>
      </form>
    </Modal>
  );
}
