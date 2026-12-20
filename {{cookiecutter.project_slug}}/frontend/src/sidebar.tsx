// The conversation list: title search, date groups, and pin / rename / archive / delete.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, type Conversation } from "./api";
import { keys, useConversations } from "./queries";

const SEARCH_DELAY_MS = 250;
const DAY_MS = 86_400_000;

export const conversationTitle = (c: Pick<Conversation, "title">) => c.title ?? "New conversation";

// "Pinned", then by the day of the last message, newest first (the API's order is kept).
function groupOf(c: Conversation, today: number): string {
  if (c.pinned) return "Pinned";
  const day = new Date(c.last_message_at).setHours(0, 0, 0, 0);
  const age = Math.round((today - day) / DAY_MS);
  if (age <= 0) return "Today";
  if (age === 1) return "Yesterday";
  if (age < 7) return "Previous 7 days";
  if (age < 30) return "Previous 30 days";
  return "Older";
}

function grouped(conversations: Conversation[]): [string, Conversation[]][] {
  const today = new Date().setHours(0, 0, 0, 0);
  const groups = new Map<string, Conversation[]>();
  for (const c of conversations) {
    const name = groupOf(c, today);
    groups.set(name, [...(groups.get(name) ?? []), c]);
  }
  return [...groups];
}

export function Sidebar(props: {
  activeId: string | null;
  busy: boolean; // a reply is streaming: don't leave it by accident
  onError: (message: string) => void;
}) {
  const { activeId, busy, onError } = props;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [archived, setArchived] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const list = useConversations(query, archived);

  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (list.error) onError(list.error.message);
  }, [list.error, onError]);

  async function update(c: Conversation, change: Partial<Conversation> & { archived?: boolean }) {
    try {
      await api(`/conversations/${c.id}`, { method: "PATCH", json: change });
    } catch (e) {
      onError((e as Error).message);
    }
    await queryClient.invalidateQueries({ queryKey: keys.conversations });
  }

  async function remove(c: Conversation) {
    if (!window.confirm(`Delete "${conversationTitle(c)}"?`)) return;
    try {
      await api(`/conversations/${c.id}`, { method: "DELETE" });
    } catch (e) {
      onError((e as Error).message);
    }
    await queryClient.invalidateQueries({ queryKey: keys.conversations });
    if (c.id === activeId) navigate("/");
  }

  async function archive(c: Conversation) {
    await update(c, { archived: !archived });
    if (c.id === activeId && !archived) navigate("/");
  }

  const items = list.data?.items ?? [];
  return (
    <aside className="sidebar">
      <button className="new-chat" onClick={() => navigate("/")} disabled={busy}>
        New chat
      </button>
      <input
        type="search"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="Search titles"
        aria-label="Search conversations"
      />
      <label className="toggle">
        <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} />
        Show archived
      </label>
      <nav aria-label="Conversations">
        {items.length === 0 && !list.isPending && (
          <p className="muted small">{query ? "No conversation matches." : "No conversations yet."}</p>
        )}
        {grouped(items).map(([name, conversations]) => (
          <section key={name} className="group">
            <h3>{name}</h3>
            {conversations.map((c) =>
              renaming === c.id ? (
                <RenameForm
                  key={c.id}
                  conversation={c}
                  onDone={async (title) => {
                    setRenaming(null);
                    if (title !== null && title !== c.title) await update(c, { title });
                  }}
                />
              ) : (
                <div key={c.id} className={c.id === activeId ? "conversation active" : "conversation"}>
                  <Link to={`/c/${c.id}`} title={conversationTitle(c)}>
                    {conversationTitle(c)}
                  </Link>
                  <span className="actions">
                    <IconButton
                      label={c.pinned ? "Unpin" : "Pin"}
                      icon={c.pinned ? "unpin" : "pin"}
                      onClick={() => update(c, { pinned: !c.pinned })}
                    />
                    <IconButton label="Rename" icon="rename" onClick={() => setRenaming(c.id)} />
                    <IconButton
                      label={archived ? "Unarchive" : "Archive"}
                      icon={archived ? "unarchive" : "archive"}
                      onClick={() => archive(c)}
                    />
                    <IconButton label="Delete" icon="delete" danger onClick={() => remove(c)} />
                  </span>
                </div>
              ),
            )}
          </section>
        ))}
      </nav>
    </aside>
  );
}

function RenameForm(props: { conversation: Conversation; onDone: (title: string | null) => void }) {
  const { conversation, onDone } = props;
  const [title, setTitle] = useState(conversation.title ?? "");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onDone(title.trim() || null);
  };
  return (
    <form className="rename" onSubmit={submit}>
      <input
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        onBlur={() => onDone(title.trim() || null)}
        onKeyDown={(e) => e.key === "Escape" && onDone(null)}
        maxLength={255}
        aria-label="Conversation title"
        autoFocus
      />
    </form>
  );
}

// 16px stroke icons for the row actions; the label is the tooltip and the accessible name.
const ICONS = {
  pin: "M9 3h6l-1 6 4 4H6l4-4-1-6zM12 13v8",
  unpin: "M9 3h6l-1 6 4 4H6l4-4-1-6zM12 13v8M4 4l16 16",
  rename: "M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4",
  archive: "M3 4h18v4H3zM5 8v12h14V8M10 12h4",
  unarchive: "M3 4h18v4H3zM5 8v12h14V8M12 18v-6M9.5 14.5 12 12l2.5 2.5",
  delete: "M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3",
} as const;

function IconButton(props: { label: string; icon: keyof typeof ICONS; danger?: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      className={props.danger ? "icon danger" : "icon"}
      title={props.label}
      aria-label={props.label}
      onClick={props.onClick}
    >
      <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
        <path d={ICONS[props.icon]} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  );
}
