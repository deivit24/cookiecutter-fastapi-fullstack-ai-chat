import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useNavigate } from "react-router";
import {
  api,
  ApiError,
  download,
  openDocument,
  stream,
  type ChatEvent,
  type ChatMessage,
  type Citation,
  type Conversation,
  type ConversationDetail,
  type Feedback,
  type Workspace,
} from "../api";
import {
  childrenByParent,
  currentPath,
  forkKey,
  renameChoice,
  renameMessage,
  siblingPosition,
  type Choices,
} from "../branches";
import { citationLabel, Markdown } from "../markdown";
import { keys, useModels, useWorkspaces } from "../queries";
import { conversationTitle, Sidebar } from "../sidebar";

const TITLE_RETRY_MS = 3000; // titles are written by a background task after the first reply

type Streaming = { conversationId: string; assistantId: string | null; abort: AbortController };
// What a stream adds before the server names it: a question (not when regenerating) and a reply.
type Drafts = { user: ChatMessage | null; assistant: ChatMessage };

let draftCount = 0;
const isDraft = (id: string) => id.startsWith("local-");

export function Chat({ conversationId }: { conversationId: string | null }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const workspaces = useWorkspaces().data ?? [];
  const models = useModels();
  // New chats: the workspace picked in the composer ("" = none). Existing ones: theirs.
  const [workspaceId, setWorkspaceId] = useState("");
  // Search the workspace's documents for each message (sent as `use_kb`).
  const [useKb, setUseKb] = useState(true);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]); // every branch
  const [choices, setChoices] = useState<Choices>({}); // which sibling each fork shows
  const [model, setModel] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [streaming, setStreamingState] = useState<Streaming | null>(null);
  const streamingRef = useRef<Streaming | null>(null); // the same, for effects and callbacks
  // A conversation created by the first send: its messages are already on screen.
  const justCreated = useRef<string | null>(null);

  // Narrow screens: the conversation list opens over the thread.
  const [listOpen, setListOpen] = useState(false);
  useEffect(() => setListOpen(false), [conversationId]);

  const tree = useMemo(() => childrenByParent(messages), [messages]);
  const path = useMemo(() => currentPath(messages, choices), [messages, choices]);

  const setStreaming = (next: Streaming | null) => {
    streamingRef.current = next;
    setStreamingState(next);
  };
  const showError = useCallback((message: string) => setError(message), []);

  useEffect(() => {
    if (models.data) setModel((current) => current || models.data.default);
    if (models.error) setError(`Could not load models: ${models.error.message}`);
  }, [models.data, models.error]);

  // Closing the stream (leaving the page, opening another conversation) cancels the reply on
  // the server, which keeps the text written so far.
  useEffect(() => () => streamingRef.current?.abort.abort(), []);

  useEffect(() => {
    setError(null);
    const current = streamingRef.current;
    if (current && current.conversationId !== conversationId) current.abort.abort();
    if (conversationId === null) {
      setMessages([]);
      setChoices({});
      setConversation(null);
      return;
    }
    if (justCreated.current === conversationId) return;
    let stale = false;
    api<ConversationDetail>(`/conversations/${conversationId}`).then(
      ({ messages: loaded, ...detail }) => {
        if (stale) return;
        setMessages(loaded);
        setChoices({});
        setModel(detail.model);
        setConversation(detail);
      },
      (e: Error) => {
        if (stale) return;
        setError(e instanceof ApiError && e.status === 404 ? "Conversation not found" : e.message);
      },
    );
    return () => {
      stale = true;
    };
  }, [conversationId]);

  const patchMessage = (id: string, change: (m: ChatMessage) => Partial<ChatMessage>) =>
    setMessages((list) => list.map((m) => (m.id === id ? { ...m, ...change(m) } : m)));

  const renameDraft = (from: string, to: string) => {
    setMessages((list) => renameMessage(list, from, to));
    setChoices((current) => renameChoice(current, from, to));
  };

  async function refreshTitle(id: string) {
    await queryClient.invalidateQueries({ queryKey: keys.conversations });
    if (conversation?.title) return;
    setTimeout(async () => {
      await queryClient.invalidateQueries({ queryKey: keys.conversations });
      const fresh = await api<ConversationDetail>(`/conversations/${id}`).catch(() => null);
      if (fresh) setConversation((c) => (c?.id === id ? { ...c, title: fresh.title } : c));
    }, TITLE_RETRY_MS);
  }

  // Run one reply's stream: drafts show at once and get their real ids from `message.created`.
  async function run(id: string, url: string, body: object, drafts: Drafts) {
    let userId = drafts.user?.id ?? null;
    let assistantId = drafts.assistant.id;
    setMessages((list) => [...list, ...(drafts.user ? [drafts.user] : []), drafts.assistant]);
    setChoices((current) => ({
      ...current,
      ...(drafts.user ? { [forkKey(drafts.user)]: drafts.user.id } : {}),
      [forkKey(drafts.assistant)]: drafts.assistant.id,
    }));
    const abort = new AbortController();
    setStreaming({ conversationId: id, assistantId: null, abort });
    let finished = false;
    try {
      for await (const { event, data } of stream<ChatEvent>(url, { json: body, signal: abort.signal })) {
        if (event === "message.created") {
          if (userId) renameDraft(userId, data.user_message_id);
          renameDraft(assistantId, data.assistant_message_id);
          [userId, assistantId] = [data.user_message_id, data.assistant_message_id];
          setStreaming({ conversationId: id, assistantId, abort });
        } else if (event === "retrieval") {
          patchMessage(assistantId, () =>
            data.status === "ok"
              ? { citations: data.citations }
              : { retrieval_error: data.message ?? "The knowledge base could not be searched" },
          );
        } else if (event === "delta") {
          patchMessage(assistantId, (m) => ({ content: m.content + data.text }));
        } else if (event === "usage") {
          patchMessage(assistantId, () => data);
        } else if (event === "done") {
          finished = true;
          patchMessage(assistantId, () => ({ status: data.status }));
        } else if (event === "error") {
          finished = true;
          patchMessage(assistantId, () => ({ status: "error", error: data.message }));
        }
      }
      if (!finished) patchMessage(assistantId, () => ({ status: "cancelled" }));
    } catch (e) {
      if (abort.signal.aborted) {
        patchMessage(assistantId, () => ({ status: "cancelled" }));
      } else {
        // Refused before streaming (404, 413, 429...): nothing was saved, so drop the drafts.
        const drop = new Set([userId, assistantId]);
        setMessages((list) => list.filter((m) => !drop.has(m.id)));
        setError((e as Error).message);
        throw e;
      }
    } finally {
      setStreaming(null);
      justCreated.current = null;
      await refreshTitle(id);
    }
  }

  // `parent`: the reply the question follows (null: a new first message). Leaving it out
  // continues the branch on screen.
  async function send(content: string, parent?: string | null) {
    setError(null);
    let id = conversationId;
    if (id === null) {
      const created = await api<Conversation>("/conversations", {
        method: "POST",
        json: { model, workspace_id: workspaceId || null },
      });
      id = created.id;
      setConversation(created);
      justCreated.current = id;
      navigate(`/c/${id}`);
    }
    const last = path.at(-1);
    const parentId = parent !== undefined ? parent : last?.role === "assistant" ? last.id : null;
    const user = draft("user", content, "complete", parentId);
    const assistant = draft("assistant", "", "streaming", user.id);
    await run(
      id,
      `/conversations/${id}/messages`,
      { content, model, use_kb: useKb, parent_id: parentId },
      { user, assistant },
    );
  }

  // A new reply to the question of `reply`: a sibling, shown in its place.
  async function regenerate(reply: ChatMessage) {
    if (!conversationId || !reply.parent_id) return;
    setError(null);
    const assistant = draft("assistant", "", "streaming", reply.parent_id);
    await run(
      conversationId,
      `/conversations/${conversationId}/messages/${reply.id}/regenerate`,
      { model, use_kb: useKb },
      { user: null, assistant },
    ).catch(() => undefined); // the error is shown already
  }

  async function rate(reply: ChatMessage, rating: 1 | -1) {
    const url = `/messages/${reply.id}/feedback`;
    try {
      if (reply.feedback?.rating === rating) {
        await api(url, { method: "DELETE" });
        patchMessage(reply.id, () => ({ feedback: null }));
        return;
      }
      const comment = rating === -1 ? window.prompt("What was wrong with this reply? (optional)") : "";
      if (comment === null) return; // cancelled
      const feedback = await api<Feedback>(url, { method: "POST", json: { rating, comment: comment || null } });
      patchMessage(reply.id, () => ({ feedback }));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  // The branch on screen, as Markdown or JSON.
  function exportAs(format: "md" | "json") {
    if (!conversationId) return;
    const leaf = path.at(-1);
    const params = new URLSearchParams({ format });
    if (leaf && !isDraft(leaf.id)) params.set("leaf_id", leaf.id);
    download(`/conversations/${conversationId}/export?${params}`, `conversation.${format}`).catch(
      (e: Error) => setError(e.message),
    );
  }

  // A workspace's default model becomes the pick for a new chat in it.
  function pickWorkspace(id: string) {
    setWorkspaceId(id);
    const chosen = workspaces.find((w) => w.id === id);
    if (chosen?.default_model) setModel(chosen.default_model);
    else if (models.data) setModel(models.data.default);
  }

  async function stop() {
    const current = streamingRef.current;
    if (!current) return;
    if (!current.assistantId) {
      current.abort.abort(); // not started yet: hanging up is enough
      return;
    }
    // Ask the server (works with several API replicas); the stream then ends with `done`.
    const { conversationId: cid, assistantId } = current;
    await api(`/conversations/${cid}/messages/${assistantId}/stop`, { method: "POST" }).catch(
      () => current.abort.abort(),
    );
  }

  const cite = (citation: Citation) =>
    openDocument(citation.document_id, citation.page).catch((e: Error) => setError(e.message));

  const switchBranch = (m: ChatMessage, step: number) => {
    const siblings = tree.get(forkKey(m)) ?? [];
    const next = siblings[siblings.findIndex((s) => s.id === m.id) + step];
    if (next) setChoices((current) => ({ ...current, [forkKey(m)]: next.id }));
  };

  const busy = streaming !== null;
  const title = conversationId ? (conversation ? conversationTitle(conversation) : "") : "New chat";
  return (
    <div className={listOpen ? "chat list-open" : "chat"}>
      <Sidebar activeId={conversationId} busy={busy} onError={showError} />
      <section className="thread">
        <header className="thread-header">
          <button
            type="button"
            className="ghost list-toggle"
            onClick={() => setListOpen((open) => !open)}
            aria-expanded={listOpen}
          >
            {listOpen ? "Hide chats" : "Chats"}
          </button>
          <h1 title={title}>{title}</h1>
          {conversationId && (
            <span className="actions">
              <span className="muted">Export as</span>
              <button className="ghost" onClick={() => exportAs("md")} disabled={busy}>
                Markdown
              </button>
              <button className="ghost" onClick={() => exportAs("json")} disabled={busy}>
                JSON
              </button>
            </span>
          )}
        </header>
        <Messages
          path={path}
          tree={tree}
          busy={busy}
          onCite={cite}
          onSwitch={switchBranch}
          onEdit={(m, content) => send(content, m.parent_id).catch(() => undefined)}
          onRegenerate={regenerate}
          onRate={rate}
        />
        <div className="dock">
          {error && (
            <p className="error banner" role="alert">
              {error}
            </p>
          )}
          <Composer
          models={models.data?.models ?? []}
          model={model}
          onModel={setModel}
          workspaces={workspaces}
          workspaceId={conversationId === null ? workspaceId : (conversation?.workspace_id ?? "")}
          onWorkspace={conversationId === null ? (id) => pickWorkspace(id) : null}
          useKb={useKb}
          onUseKb={setUseKb}
          streaming={busy}
          onSend={(content) => send(content)}
          onStop={stop}
        />
        </div>
      </section>
    </div>
  );
}

function draft(
  role: "user" | "assistant",
  content: string,
  status: ChatMessage["status"],
  parent_id: string | null,
): ChatMessage {
  return {
    id: `local-${role}-${Date.now()}-${draftCount++}`,
    parent_id,
    role,
    content,
    status,
    created_at: new Date().toISOString(),
    model: null,
    prompt_tokens: null,
    completion_tokens: null,
    cost_usd: null,
    latency_ms: null,
    error: null,
    citations: null,
    retrieval_error: null,
    feedback: null,
  };
}

type MessagesProps = {
  path: ChatMessage[];
  tree: Map<string, ChatMessage[]>; // children by parent id
  busy: boolean;
  onCite: (citation: Citation) => void;
  onSwitch: (m: ChatMessage, step: number) => void;
  onEdit: (m: ChatMessage, content: string) => void;
  onRegenerate: (m: ChatMessage) => void;
  onRate: (m: ChatMessage, rating: 1 | -1) => void;
};

function Messages(props: MessagesProps) {
  const { path, busy } = props;
  const end = useRef<HTMLDivElement>(null);
  const last = path.at(-1);
  // Braces matter: an effect may only return a cleanup function, and Chrome's scrollIntoView
  // returns a Promise, which React would later try to call (a blank page).
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [path.length, last?.content]);

  if (path.length === 0) {
    return (
      <div className="messages empty">
        <div className="column intro">
          <h2>What do you want to know?</h2>
          <p className="muted">
            Pick a workspace below to answer from its documents. Enter sends, Shift+Enter adds a
            line.
          </p>
        </div>
      </div>
    );
  }
  return (
    <div className="messages">
      <div className="column">
        {path.map((m) => (
          <MessageView key={m.id} message={m} {...props} position={siblingPosition(props.tree, m)} busy={busy} />
        ))}
        <div ref={end} />
      </div>
    </div>
  );
}

function MessageView(props: MessagesProps & { message: ChatMessage; position: [number, number] }) {
  const { message: m, position, busy, onCite, onSwitch, onEdit, onRegenerate, onRate } = props;
  const [editing, setEditing] = useState(false);
  const saved = !isDraft(m.id) && m.status !== "streaming";
  return (
    <article className={`message ${m.role}`}>
      {m.retrieval_error && (
        <div className="note muted">{m.retrieval_error}. Answered without your documents.</div>
      )}
      {editing ? (
        <EditForm
          initial={m.content}
          onCancel={() => setEditing(false)}
          onSave={(content) => {
            setEditing(false);
            onEdit(m, content);
          }}
        />
      ) : (
        <div className="content">
          {m.role === "assistant" && m.content ? (
            <Markdown text={m.content} citations={m.citations} onCite={onCite} />
          ) : (
            m.content || (m.status === "streaming" ? <span className="typing" aria-label="Writing a reply" /> : null)
          )}
        </div>
      )}
      {m.role === "assistant" && <Sources citations={m.citations} onCite={onCite} />}
      {m.status === "cancelled" && <div className="note muted">Stopped</div>}
      {m.status === "error" && <div className="note error">{m.error ?? "The reply failed"}</div>}
      {!editing && (
        <footer className="tools">
          <Branches position={position} disabled={busy} onStep={(step) => onSwitch(m, step)} />
          {saved && m.role === "user" && (
            <button className="link" onClick={() => setEditing(true)} disabled={busy}>
              Edit
            </button>
          )}
          {saved && m.role === "assistant" && (
            <>
              <button className="link" onClick={() => onRegenerate(m)} disabled={busy}>
                Regenerate
              </button>
              {m.status !== "error" && (
                <>
                  <RateButton rating={1} current={m.feedback} onRate={(r) => onRate(m, r)} />
                  <RateButton rating={-1} current={m.feedback} onRate={(r) => onRate(m, r)} />
                </>
              )}
              <span className="meta">{usage(m)}</span>
            </>
          )}
        </footer>
      )}
    </article>
  );
}

// `< 2/3 >` between the versions of a message (edits of a question, regenerated replies).
function Branches(props: { position: [number, number]; disabled: boolean; onStep: (step: number) => void }) {
  const [index, count] = props.position;
  if (count < 2) return null;
  return (
    <span className="branches" aria-label="Versions">
      <button className="link" onClick={() => props.onStep(-1)} disabled={props.disabled || index <= 0} aria-label="Previous version">
        ‹
      </button>
      {index + 1}/{count}
      <button className="link" onClick={() => props.onStep(1)} disabled={props.disabled || index >= count - 1} aria-label="Next version">
        ›
      </button>
    </span>
  );
}

function RateButton(props: { rating: 1 | -1; current: Feedback | null; onRate: (rating: 1 | -1) => void }) {
  const { rating, current, onRate } = props;
  const active = current?.rating === rating;
  const label = rating === 1 ? "Good reply" : "Bad reply";
  return (
    <button
      className={active ? "link rate active" : "link rate"}
      onClick={() => onRate(rating)}
      title={active && current?.comment ? `${label}: ${current.comment}` : label}
      aria-pressed={active}
    >
      {rating === 1 ? "👍" : "👎"}
    </button>
  );
}

function EditForm(props: { initial: string; onSave: (content: string) => void; onCancel: () => void }) {
  const [text, setText] = useState(props.initial);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const content = text.trim();
    if (content && content !== props.initial) props.onSave(content);
    else props.onCancel();
  };
  return (
    <form className="edit" onSubmit={submit}>
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} autoFocus />
      <div className="edit-bar">
        <button type="button" className="ghost" onClick={props.onCancel}>
          Cancel
        </button>
        <button type="submit" disabled={!text.trim()}>
          Send
        </button>
      </div>
    </form>
  );
}

// The passages the reply was given, numbered as it cites them.
function Sources(props: { citations: Citation[] | null; onCite: (citation: Citation) => void }) {
  const { citations, onCite } = props;
  if (!citations || citations.length === 0) return null;
  return (
    <ol className="sources">
      {citations.map((c) => (
        <li key={c.n}>
          <button type="button" className="link" onClick={() => onCite(c)}>
            <span className="cite">{c.n}</span> {citationLabel(c)}
          </button>
        </li>
      ))}
    </ol>
  );
}

// "model · 1,204 in / 310 out · $0.0042 · 2.1 s", shown on hover.
function usage(m: ChatMessage): string | undefined {
  if (m.role !== "assistant" || m.completion_tokens === null) return undefined;
  const parts = [
    m.model ?? "",
    `${(m.prompt_tokens ?? 0).toLocaleString()} in / ${m.completion_tokens.toLocaleString()} out`,
  ];
  if (m.cost_usd !== null) parts.push(`$${m.cost_usd.toFixed(m.cost_usd < 0.01 ? 4 : 2)}`);
  if (m.latency_ms !== null) parts.push(`${(m.latency_ms / 1000).toFixed(1)} s`);
  return parts.filter(Boolean).join(" · ");
}

type ComposerProps = {
  models: string[];
  model: string;
  onModel: (model: string) => void;
  workspaces: Workspace[];
  workspaceId: string;
  // Only a new chat picks its workspace; an existing one just shows it.
  onWorkspace: ((id: string) => void) | null;
  useKb: boolean;
  onUseKb: (on: boolean) => void;
  streaming: boolean;
  onSend: (content: string) => Promise<void>;
  onStop: () => void;
};

function Composer(props: ComposerProps) {
  const { models, model, onModel, workspaces, workspaceId, onWorkspace, useKb, onUseKb } = props;
  const { streaming, onSend, onStop } = props;
  const [text, setText] = useState("");

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    const content = text.trim();
    if (!content || streaming) return;
    setText("");
    onSend(content).catch(() => setText(content));
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) submit(event); // Shift+Enter: new line
  };

  // The conversation's model may not be listed (e.g. removed from the proxy): keep it selectable.
  const options = model && !models.includes(model) ? [model, ...models] : models;
  return (
    <form className="composer column" onSubmit={submit}>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKeyDown}
        placeholder="Ask a question"
        aria-label="Message"
        rows={2}
        autoFocus
      />
      <div className="composer-bar">
        <div className="pickers">
          <select value={model} onChange={(e) => onModel(e.target.value)} disabled={streaming} title="Model" aria-label="Model">
            {options.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
          <WorkspacePicker
            workspaces={workspaces}
            value={workspaceId}
            onChange={onWorkspace}
            disabled={streaming}
          />
          {workspaceId && (
            <label className="toggle" title="Search this workspace's documents for each message">
              <input
                type="checkbox"
                checked={useKb}
                onChange={(e) => onUseKb(e.target.checked)}
                disabled={streaming}
              />
              Knowledge base
            </label>
          )}
        </div>
        {streaming ? (
          <button type="button" className="secondary" onClick={onStop}>
            Stop
          </button>
        ) : (
          <button type="submit" disabled={!text.trim()}>
            Send
          </button>
        )}
      </div>
    </form>
  );
}

// Which workspace a chat belongs to: its system prompt and default model apply, and its
// documents are searched for each message while the knowledge-base toggle is on.
function WorkspacePicker(props: {
  workspaces: Workspace[];
  value: string;
  onChange: ((id: string) => void) | null;
  disabled: boolean;
}) {
  const { workspaces, value, onChange, disabled } = props;
  if (onChange === null) {
    const name = workspaces.find((w) => w.id === value)?.name;
    return name ? <span className="chip">{name}</span> : null;
  }
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      title="Workspace"
      aria-label="Workspace"
    >
      <option value="">No workspace</option>
      {workspaces.map((w) => (
        <option key={w.id} value={w.id}>
          {w.name}
        </option>
      ))}
    </select>
  );
}
