// Tiny API client: bearer auth + transparent refresh-token rotation.
// Tokens live in localStorage for simplicity; for stricter XSS protection,
// move the refresh token to an HttpOnly cookie.

const BASE = "/api/v1";
const STORAGE_KEY = "auth";

export type Tokens = { access_token: string; refresh_token: string };
export type Page<T> = { items: T[]; total: number; limit: number; offset: number };
export type User = {
  id: string;
  username: string;
  email: string;
  full_name: string | null;
  is_superuser: boolean;
  is_verified: boolean;
};

export type ModelList = { default: string; models: string[] };

export type Conversation = {
  id: string;
  workspace_id: string | null;
  title: string | null;
  model: string;
  system_prompt: string | null;
  temperature: number | null;
  pinned: boolean;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  last_message_at: string;
};

export type MessageStatus = "streaming" | "complete" | "error" | "cancelled";

// A passage a reply was given from the knowledge base; the reply cites it as [n].
export type Citation = {
  n: number;
  chunk_id: string;
  document_id: string;
  filename: string;
  page: number | null;
  score: number;
};

// Your rating of a reply.
export type Feedback = { message_id: string; rating: 1 | -1; comment: string | null; updated_at: string };

export type ChatMessage = {
  id: string;
  // The message it follows (a reply's question, a question's previous reply); null: the first.
  parent_id: string | null;
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  status: MessageStatus;
  model: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  cost_usd: number | null;
  latency_ms: number | null;
  error: string | null;
  citations: Citation[] | null; // null: the knowledge base wasn't searched for this reply
  retrieval_error: string | null; // why the knowledge base couldn't be searched, if it couldn't
  created_at: string;
  feedback: Feedback | null;
};

export type ConversationDetail = Conversation & { messages: ChatMessage[] };

// The events of POST /conversations/{id}/messages (and .../regenerate), in order (see the
// backend route).
export type ChatEvent =
  | {
      event: "message.created";
      data: { user_message_id: string; assistant_message_id: string; parent_id: string | null };
    }
  | {
      event: "retrieval";
      data: { status: "ok" | "unavailable"; citations: Citation[]; query: string; message?: string };
    }
  | { event: "delta"; data: { text: string } }
  | {
      event: "usage";
      data: { prompt_tokens: number; completion_tokens: number; cost_usd: number | null };
    }
  | { event: "done"; data: { status: "complete" | "cancelled" } }
  | { event: "error"; data: { message: string; code: string } };

export type Role = "owner" | "admin" | "editor" | "viewer";
const ROLE_RANK: Record<Role, number> = { viewer: 0, editor: 1, admin: 2, owner: 3 };
export const atLeast = (role: string | undefined, min: Role) =>
  role !== undefined && ROLE_RANK[role as Role] >= ROLE_RANK[min];

export type Workspace = {
  id: string;
  name: string;
  slug: string;
  description: string | null;
  owner_id: string;
  is_personal: boolean;
  default_model: string | null;
  system_prompt: string | null;
  role: Role; // yours
  created_at: string;
  updated_at: string;
};

export type Member = {
  user_id: string;
  username: string;
  email: string;
  full_name: string | null;
  role: Role;
  created_at: string;
};

// GET /workspaces/{id}/invite-candidates?q=: registered users who match, best first.
export type InviteCandidate = {
  user_id: string;
  username: string;
  email: string;
  full_name: string | null;
  is_member: boolean;
};

export type Invite = {
  id: string;
  email: string;
  role: Role;
  invited_by: string | null;
  expires_at: string;
  created_at: string;
};

export type DocumentStatus = "pending_upload" | "queued" | "processing" | "ready" | "failed";

export type KbDocument = {
  id: string;
  workspace_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  status: DocumentStatus;
  error: string | null;
  page_count: number | null;
  token_count: number | null;
  chunk_count: number;
  embedding_model: string | null;
  created_at: string;
  updated_at: string;
  progress: { stage: string; done: number; total: number } | null;
};

// POST /workspaces/{id}/search: one retrieved passage, best first.
export type SearchHit = {
  chunk_id: string;
  document_id: string;
  filename: string;
  page: number | null;
  page_end: number | null;
  headings: string[];
  content: string;
  score: number;
};

// POST /workspaces/{id}/documents: the row, and where the browser uploads the file itself.
export type DocumentUpload = {
  document: KbDocument;
  upload: { url: string; fields: Record<string, string> };
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

let tokens: Tokens | null = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null");
const listeners = new Set<() => void>();

export function setTokens(next: Tokens | null) {
  tokens = next;
  if (next) localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  else localStorage.removeItem(STORAGE_KEY);
  listeners.forEach((fn) => fn());
}

export const isLoggedIn = () => tokens !== null;
export function onAuthChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

async function errorMessage(res: Response): Promise<string> {
  const body = await res.json().catch(() => null);
  if (typeof body?.detail === "string") return body.detail;
  if (Array.isArray(body?.detail)) return body.detail.map((d: { msg: string }) => d.msg).join(", ");
  return res.statusText;
}

let refreshing: Promise<boolean> | null = null;

function refresh(): Promise<boolean> {
  // Share one refresh between concurrent requests (refresh tokens are single-use).
  refreshing ??= (async () => {
    const res = await fetch(`${BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: tokens?.refresh_token }),
    });
    setTokens(res.ok ? await res.json() : null);
    return res.ok;
  })().finally(() => (refreshing = null));
  return refreshing;
}

type Options = {
  method?: string;
  json?: unknown;
  form?: Record<string, string>;
  formData?: FormData; // multipart; the browser sets the boundary header
  signal?: AbortSignal;
};

// Sends the request with the access token; on a 401, refreshes the tokens once and retries.
async function request(
  path: string,
  { method = "GET", json, form, formData, signal }: Options,
): Promise<Response> {
  const send = () => {
    const headers: Record<string, string> = {};
    let body: BodyInit | undefined;
    if (json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(json);
    } else if (form) {
      body = new URLSearchParams(form);
    } else if (formData) {
      body = formData;
    }
    if (tokens) headers.Authorization = `Bearer ${tokens.access_token}`;
    return fetch(BASE + path, { method, headers, body, signal });
  };

  let res = await send();
  if (res.status === 401 && tokens && (await refresh())) res = await send();
  if (!res.ok) throw new ApiError(res.status, await errorMessage(res));
  return res;
}

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const res = await request(path, options);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

// Server-sent events over POST (EventSource only does GET and can't send the auth header).
// The token is refreshed on a 401 before the stream opens, because a 401 comes back before
// any event. Aborting `signal` closes the connection, which the server treats as a cancel.
export async function* stream<E extends { event: string; data: unknown }>(
  path: string,
  options: Options = {},
): AsyncGenerator<E> {
  const res = await request(path, { method: "POST", ...options });
  if (!res.body) throw new ApiError(res.status, "The response has no body");
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += value.replaceAll("\r\n", "\n");
      let end: number;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const event = parseEvent(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
        if (event) yield event as E;
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined); // stops the download if the caller quits early
  }
}

function parseEvent(block: string): { event: string; data: unknown } | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  return data.length ? { event, data: JSON.parse(data.join("\n")) } : null; // ":" lines are comments
}

// Save a response as a file (e.g. a conversation export): fetch has the auth header, a plain
// link wouldn't. The name comes from the server's Content-Disposition.
export async function download(path: string, fallbackName: string) {
  const res = await request(path, {});
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1];
  const url = URL.createObjectURL(await res.blob());
  const link = Object.assign(document.createElement("a"), { href: url, download: name ?? fallbackName });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function login(username: string, password: string) {
  setTokens(await api<Tokens>("/auth/login", { method: "POST", form: { username, password } }));
}

export async function logout() {
  if (tokens) {
    await api("/auth/logout", { method: "POST", json: { refresh_token: tokens.refresh_token } }).catch(
      () => undefined,
    );
  }
  setTokens(null);
}

// Hex SHA-256 of a file, for dedup. crypto.subtle only exists on https:// and localhost.
export async function sha256(file: File): Promise<string | null> {
  if (!globalThis.crypto?.subtle) return null;
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

// POST a file straight to S3/MinIO with a presigned policy. XMLHttpRequest, because fetch
// can't report upload progress. No auth header: the signed fields are the permission.
export function uploadToStorage(
  target: DocumentUpload["upload"],
  file: File,
  onProgress: (fraction: number) => void,
): Promise<void> {
  const body = new FormData();
  for (const [name, value] of Object.entries(target.fields)) body.append(name, value);
  body.append("file", file); // must come last
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", target.url);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () =>
      xhr.status < 300
        ? resolve()
        : reject(new ApiError(xhr.status, storageError(xhr.responseText) ?? "Upload failed"));
    xhr.onerror = () => reject(new ApiError(0, "Could not reach the file storage"));
    xhr.send(body);
  });
}

function storageError(xml: string): string | null {
  const message = /<Message>([^<]*)<\/Message>/.exec(xml)?.[1];
  return message ? `Upload refused: ${message}` : null;
}

// Open a document in a new tab through its short-lived presigned URL, at `page` for PDFs.
// The tab is opened before the request, so popup blockers see the click that caused it.
export async function openDocument(documentId: string, page: number | null = null) {
  const tab = window.open("about:blank", "_blank");
  if (tab) tab.opener = null; // the stored file must not reach back into this page
  try {
    const detail = await api<KbDocument & { download_url: string | null }>(
      `/documents/${documentId}`,
    );
    if (!detail.download_url) throw new ApiError(409, "The file isn't uploaded yet");
    const isPdf = detail.content_type === "application/pdf";
    const url = isPdf && page ? `${detail.download_url}#page=${page}` : detail.download_url;
    if (tab) tab.location.href = url;
    else window.open(url, "_blank", "noopener");
  } catch (e) {
    tab?.close();
    throw e;
  }
}
