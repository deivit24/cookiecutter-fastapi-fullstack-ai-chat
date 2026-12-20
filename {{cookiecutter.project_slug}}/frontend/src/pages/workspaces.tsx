import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Suspense, useEffect, useId, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, NavLink, Outlet, useNavigate, useOutletContext, useParams } from "react-router";
import {
  api,
  ApiError,
  atLeast,
  type Invite,
  type InviteCandidate,
  type Member,
  type Role,
  type Workspace,
} from "../api";
import { keys, useMe, useModels, useWorkspace, useWorkspaces } from "../queries";

const ASSIGNABLE: Role[] = ["viewer", "editor", "admin"];
const SEARCH_DELAY_MS = 250;
const SEARCH_MIN_LENGTH = 2; // the API returns nothing for shorter queries
const looksLikeEmail = (text: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text);

// /w: your workspaces, and a form to create one ----------------------------------------

export function WorkspaceList() {
  const workspaces = useWorkspaces();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: (workspaceName: string) =>
      api<Workspace>("/workspaces", { method: "POST", json: { name: workspaceName } }),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: keys.workspaces });
      navigate(`/w/${created.id}`);
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim()) create.mutate(name.trim());
  };

  return (
    <section>
      <h1>Workspaces</h1>
      <p className="muted">
        A workspace is a shared knowledge base: upload documents, invite people, and chat in it.
      </p>
      {workspaces.error && <p className="error">{workspaces.error.message}</p>}
      <div className="list">
        {workspaces.data?.map((w) => (
          <Link key={w.id} to={`/w/${w.id}`} className="card row">
            <span>
              <strong>{w.name}</strong>
              {w.is_personal && <span className="muted"> · personal</span>}
              {w.description && <span className="muted"> · {w.description}</span>}
            </span>
            <span className="badge">{w.role}</span>
          </Link>
        ))}
      </div>
      <form className="row inline-form" onSubmit={submit}>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="New workspace name"
          maxLength={100}
        />
        <button type="submit" disabled={!name.trim() || create.isPending}>
          Create
        </button>
      </form>
      {create.error && <p className="error">{create.error.message}</p>}
    </section>
  );
}

// /w/:id: the header and its three tabs ----------------------------------------------------

export function WorkspaceLayout() {
  const { id = "" } = useParams();
  const workspace = useWorkspace(id);
  if (workspace.error) {
    const missing = workspace.error instanceof ApiError && workspace.error.status === 404;
    return <p className="error">{missing ? "Workspace not found" : workspace.error.message}</p>;
  }
  if (!workspace.data) return <p className="muted">Loading…</p>;
  const w = workspace.data;
  return (
    <section>
      <div className="row">
        <h1>{w.name}</h1>
        <span className="badge">{w.role}</span>
      </div>
      {w.description && <p className="muted">{w.description}</p>}
      <nav className="tabs">
        <NavLink to="" end>
          Documents
        </NavLink>
        <NavLink to="members">Members</NavLink>
        {atLeast(w.role, "admin") && <NavLink to="settings">Settings</NavLink>}
      </nav>
      <Suspense fallback={<p className="muted page-loading">Loading…</p>}>
        <Outlet context={w} />
      </Suspense>
    </section>
  );
}

export const useCurrentWorkspace = () => useOutletContext<Workspace>();

// Members: roles, removal, invites ------------------------------------------------------

export function MembersTab() {
  const workspace = useCurrentWorkspace();
  const me = useMe().data;
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const canManage = atLeast(workspace.role, "admin");
  const members = useQuery({
    queryKey: keys.members(workspace.id),
    queryFn: () => api<Member[]>(`/workspaces/${workspace.id}/members`),
  });
  const [error, setError] = useState<string | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: keys.members(workspace.id) });

  async function act(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const setRole = (member: Member, role: Role) =>
    act(() =>
      api(`/workspaces/${workspace.id}/members/${member.user_id}`, {
        method: "PATCH",
        json: { role },
      }),
    );

  async function remove(member: Member) {
    const leaving = member.user_id === me?.id;
    const question = leaving ? `Leave ${workspace.name}?` : `Remove ${member.username}?`;
    if (!window.confirm(question)) return;
    await act(() =>
      api(`/workspaces/${workspace.id}/members/${member.user_id}`, { method: "DELETE" }),
    );
    if (leaving) {
      await queryClient.invalidateQueries({ queryKey: keys.workspaces });
      navigate("/w");
    }
  }

  // The owner is fixed, and only the owner manages admins (the API checks this too).
  const editable = (m: Member) =>
    canManage &&
    m.role !== "owner" &&
    m.user_id !== me?.id &&
    (workspace.role === "owner" || m.role !== "admin");

  return (
    <div className="tab">
      <table>
        <thead>
          <tr>
            <th>Member</th>
            <th>Email</th>
            <th>Role</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {members.data?.map((m) => (
            <tr key={m.user_id}>
              <td>
                {m.full_name ?? m.username}
                {m.user_id === me?.id && <span className="muted"> (you)</span>}
              </td>
              <td className="muted">{m.email}</td>
              <td>
                {editable(m) ? (
                  <select value={m.role} onChange={(e) => setRole(m, e.target.value as Role)}>
                    {roleOptions(workspace.role).map((r) => (
                      <option key={r}>{r}</option>
                    ))}
                  </select>
                ) : (
                  <span className="badge">{m.role}</span>
                )}
              </td>
              <td className="actions">
                {(editable(m) || (m.user_id === me?.id && m.role !== "owner")) && (
                  <button className="link danger" onClick={() => remove(m)}>
                    {m.user_id === me?.id ? "Leave" : "Remove"}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {error && <p className="error">{error}</p>}
      {canManage && <Invites workspace={workspace} />}
    </div>
  );
}

const roleOptions = (mine: Role): Role[] =>
  mine === "owner" ? ASSIGNABLE : ASSIGNABLE.filter((r) => r !== "admin");

function Invites({ workspace }: { workspace: Workspace }) {
  const queryClient = useQueryClient();
  const invites = useQuery({
    queryKey: keys.invites(workspace.id),
    queryFn: () => api<Invite[]>(`/workspaces/${workspace.id}/invites`),
  });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [notice, setNotice] = useState<string | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: keys.invites(workspace.id) });
  const invite = useMutation({
    mutationFn: () =>
      api<Invite>(`/workspaces/${workspace.id}/invites`, {
        method: "POST",
        json: { email: email.trim(), role },
      }),
    onSuccess: (sent) => {
      setNotice(`Invitation sent to ${sent.email}.`);
      setEmail("");
      refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) =>
      api(`/workspaces/${workspace.id}/invites/${id}`, { method: "DELETE" }),
    onSuccess: refresh,
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setNotice(null);
    invite.mutate();
  };

  return (
    <>
      <h2>Invitations</h2>
      <form className="row inline-form" onSubmit={submit}>
        <InviteeField
          workspaceId={workspace.id}
          value={email}
          onChange={(text) => {
            setEmail(text);
            setNotice(null);
          }}
        />
        <select value={role} onChange={(e) => setRole(e.target.value as Role)}>
          {roleOptions(workspace.role).map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
        <button type="submit" disabled={invite.isPending || !looksLikeEmail(email.trim())}>
          Invite
        </button>
      </form>
      {notice && <p className="notice">{notice}</p>}
      {invite.error && <p className="error">{invite.error.message}</p>}
      {invites.data && invites.data.length > 0 && (
        <table>
          <tbody>
            {invites.data.map((i) => (
              <tr key={i.id}>
                <td>{i.email}</td>
                <td>
                  <span className="badge">{i.role}</span>
                </td>
                <td className="muted">expires {new Date(i.expires_at).toLocaleDateString()}</td>
                <td className="actions">
                  <button className="link danger" onClick={() => revoke.mutate(i.id)}>
                    Revoke
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

// The invite form's address field: suggests registered users as you type a username,
// name or email, and says so when nobody matches (the address can still be invited).
function InviteeField(props: {
  workspaceId: string;
  value: string;
  onChange: (text: string) => void;
}) {
  const { workspaceId, value, onChange } = props;
  const listId = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);

  useEffect(() => {
    const timer = setTimeout(() => setQuery(value.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [value]);

  const searching = query.length >= SEARCH_MIN_LENGTH;
  const candidates = useQuery({
    queryKey: keys.inviteCandidates(workspaceId, query),
    queryFn: () =>
      api<InviteCandidate[]>(
        `/workspaces/${workspaceId}/invite-candidates?${new URLSearchParams({ q: query })}`,
      ),
    enabled: searching,
    placeholderData: keepPreviousData, // keep the list steady while typing
    staleTime: 30_000,
  });
  const found = candidates.data ?? [];
  const settled = searching && query === value.trim() && !candidates.isFetching;
  const choosable = (i: number) => found[i] && !found[i].is_member;

  function choose(candidate: InviteCandidate) {
    onChange(candidate.email);
    setOpen(false);
    setActive(-1);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (!open || found.length === 0) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + step + found.length) % found.length);
    } else if (event.key === "Enter" && choosable(active)) {
      event.preventDefault(); // pick the user; a second Enter sends the invite
      choose(found[active]);
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  }

  let status: string | null = null;
  if (candidates.error) status = candidates.error.message;
  else if (settled && found.length === 0)
    status = looksLikeEmail(query)
      ? `No account uses ${query} yet. You can still send the invitation: they'll be asked to sign up.`
      : `No users match "${query}". Type their full email address to invite them anyway.`;
  const showList = open && searching && (found.length > 0 || status !== null);

  return (
    <div className="combobox">
      <input
        type="text"
        inputMode="email"
        autoComplete="off"
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
        placeholder="Username or email address"
        maxLength={255}
        required
      />
      {showList && (
        <ul className="combobox-list" id={listId} role="listbox">
          {found.map((c, i) => (
            <li
              key={c.user_id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              aria-disabled={c.is_member}
              className={i === active ? "active" : undefined}
              // mousedown, not click: it lands before the input's blur closes the list
              onMouseDown={(e) => {
                e.preventDefault();
                if (!c.is_member) choose(c);
              }}
              onMouseEnter={() => setActive(i)}
            >
              <span>
                <strong>{c.full_name ?? c.username}</strong>
                <span className="muted"> @{c.username}</span>
              </span>
              <span className="muted small">
                {c.is_member ? "already a member" : c.email}
              </span>
            </li>
          ))}
          {status && (
            <li className={`combobox-status ${candidates.error ? "error" : "muted"}`}>{status}</li>
          )}
        </ul>
      )}
    </div>
  );
}

// Settings: name, system prompt, default model, delete ------------------------------------

export function SettingsTab() {
  const workspace = useCurrentWorkspace();
  const models = useModels().data;
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [form, setForm] = useState({
    name: workspace.name,
    description: workspace.description ?? "",
    system_prompt: workspace.system_prompt ?? "",
    default_model: workspace.default_model ?? "",
  });
  const [saved, setSaved] = useState(false);
  const save = useMutation({
    mutationFn: () =>
      api<Workspace>(`/workspaces/${workspace.id}`, {
        method: "PATCH",
        json: {
          name: form.name,
          description: form.description || null,
          system_prompt: form.system_prompt || null,
          default_model: form.default_model || null,
        },
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(keys.workspace(workspace.id), updated);
      queryClient.invalidateQueries({ queryKey: keys.workspaces, exact: true });
      setSaved(true);
    },
  });
  const remove = useMutation({
    mutationFn: () => api(`/workspaces/${workspace.id}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: keys.workspaces });
      navigate("/w");
    },
  });

  const change = (name: keyof typeof form) => (value: string) => {
    setSaved(false);
    setForm((f) => ({ ...f, [name]: value }));
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };
  const modelChoices = models?.models ?? [];
  const confirmDelete = () =>
    window.confirm(`Delete ${workspace.name} and all of its documents?`) && remove.mutate();

  return (
    <form className="tab card" onSubmit={submit}>
      <label>
        Name
        <input
          value={form.name}
          onChange={(e) => change("name")(e.target.value)}
          maxLength={100}
          required
        />
      </label>
      <label>
        Description
        <input
          value={form.description}
          onChange={(e) => change("description")(e.target.value)}
          maxLength={1000}
        />
      </label>
      <label>
        System prompt <span className="muted">(added to every chat in this workspace)</span>
        <textarea
          value={form.system_prompt}
          onChange={(e) => change("system_prompt")(e.target.value)}
          rows={6}
          maxLength={20000}
        />
      </label>
      <label>
        Default model <span className="muted">(for new chats in this workspace)</span>
        <select
          value={form.default_model}
          onChange={(e) => change("default_model")(e.target.value)}
        >
          <option value="">Server default{models ? ` (${models.default})` : ""}</option>
          {form.default_model && !modelChoices.includes(form.default_model) && (
            <option>{form.default_model}</option>
          )}
          {modelChoices.map((m) => (
            <option key={m}>{m}</option>
          ))}
        </select>
      </label>
      <div className="row">
        <button type="submit" disabled={save.isPending}>
          Save
        </button>
        {saved && <span className="notice">Saved</span>}
        {save.error && <span className="error">{save.error.message}</span>}
      </div>
      {workspace.role === "owner" && !workspace.is_personal && (
        <div className="danger-zone">
          <button type="button" className="secondary" onClick={confirmDelete}>
            Delete workspace
          </button>
          {remove.error && <p className="error">{remove.error.message}</p>}
        </div>
      )}
    </form>
  );
}
