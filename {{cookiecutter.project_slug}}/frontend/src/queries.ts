// Server state shared by several pages, cached by react-query.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, type Conversation, type ModelList, type Page, type User, type Workspace } from "./api";

export const keys = {
  me: ["me"] as const,
  models: ["models"] as const,
  workspaces: ["workspaces"] as const,
  workspace: (id: string) => ["workspaces", id] as const,
  members: (id: string) => ["workspaces", id, "members"] as const,
  invites: (id: string) => ["workspaces", id, "invites"] as const,
  inviteCandidates: (id: string, q: string) => ["workspaces", id, "invite-candidates", q] as const,
  documents: (id: string) => ["workspaces", id, "documents"] as const,
  conversations: ["conversations"] as const,
  conversationList: (q: string, archived: boolean) => ["conversations", { q, archived }] as const,
};

export const useMe = (enabled = true) =>
  useQuery({ queryKey: keys.me, queryFn: () => api<User>("/users/me"), enabled });

export const useModels = () =>
  useQuery({ queryKey: keys.models, queryFn: () => api<ModelList>("/models"), staleTime: 300_000 });

export const useWorkspaces = () =>
  useQuery({ queryKey: keys.workspaces, queryFn: () => api<Workspace[]>("/workspaces") });

export const useWorkspace = (id: string) =>
  useQuery({ queryKey: keys.workspace(id), queryFn: () => api<Workspace>(`/workspaces/${id}`) });

// The sidebar: your conversations, pinned first, then the most recent. `q` searches titles.
export const useConversations = (q: string, archived: boolean) =>
  useQuery({
    queryKey: keys.conversationList(q, archived),
    queryFn: () => {
      const params = new URLSearchParams({ limit: "100", archived: String(archived) });
      if (q) params.set("q", q);
      return api<Page<Conversation>>(`/conversations?${params}`);
    },
    placeholderData: keepPreviousData, // no flicker while typing a search
  });
