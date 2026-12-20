import { useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, Route, Routes, useMatch, useNavigate } from "react-router";
import { isLoggedIn, logout, onAuthChange } from "./api";
import { ForgotPassword, Login, Register, ResetPassword, VerifyEmail } from "./pages/auth";
import { Home } from "./pages/home";
import { useMe } from "./queries";

// Route-level code splitting: the welcome and sign-in pages come with the first download; the
// chat (Markdown rendering) and the workspace pages are fetched the first time they are opened.
const Chat = lazy(() => import("./pages/chat").then((m) => ({ default: m.Chat })));
const DocumentsTab = lazy(() => import("./pages/documents").then((m) => ({ default: m.DocumentsTab })));
const AcceptInvite = lazy(() => import("./pages/invite").then((m) => ({ default: m.AcceptInvite })));
const workspaces = () => import("./pages/workspaces");
const WorkspaceList = lazy(() => workspaces().then((m) => ({ default: m.WorkspaceList })));
const WorkspaceLayout = lazy(() => workspaces().then((m) => ({ default: m.WorkspaceLayout })));
const MembersTab = lazy(() => workspaces().then((m) => ({ default: m.MembersTab })));
const SettingsTab = lazy(() => workspaces().then((m) => ({ default: m.SettingsTab })));

const loading = <p className="muted page-loading">Loading…</p>;

export function App() {
  const loggedIn = useLoggedIn();
  const me = useMe(loggedIn);
  const navigate = useNavigate();
  const user = loggedIn ? me.data : undefined;
  const inConversation = useMatch("/c/:id") !== null;

  // Signed-in pages fall back to the welcome page for visitors.
  const signedIn = (page: React.JSX.Element) => (loggedIn ? page : <Home />);
  return (
    <>
      <header className="topbar">
        <nav className="primary">
          <Link to="/" className="brand">
            <span className="brand-mark" aria-hidden="true" />
            AI Chat
          </Link>
          {user && (
            <>
              <NavLink to="/" end className={({ isActive }) => (isActive || inConversation ? "active" : "")}>
                Chat
              </NavLink>
              <NavLink to="/w">Workspaces</NavLink>
            </>
          )}
        </nav>
        <nav className="account">
          {user ? (
            <>
              <span className="user" title={user.username}>
                <span className="avatar" aria-hidden="true">
                  {user.username.slice(0, 1).toUpperCase()}
                </span>
                <span className="user-name">{user.username}</span>
              </span>
              <button className="link" onClick={() => logout().then(() => navigate("/"))}>
                Log out
              </button>
            </>
          ) : (
            <>
              <Link to="/login">Log in</Link>
              <Link to="/register" className="button">
                Sign up
              </Link>
            </>
          )}
        </nav>
      </header>
      <Suspense fallback={loading}>
        <Routes>
          {/* One layout for "/" (a new chat) and "/c/:id", so the first message's redirect to
              /c/<id> keeps the same Chat (and its open stream) mounted. */}
          <Route element={loggedIn ? <ChatRoute /> : <main><Home /></main>}>
            <Route index element={null} />
            <Route path="c/:id" element={null} />
          </Route>
          <Route element={<Page />}>
            <Route path="/w" element={signedIn(<WorkspaceList />)} />
            <Route path="/w/:id" element={signedIn(<WorkspaceLayout />)}>
              <Route index element={<DocumentsTab />} />
              <Route path="members" element={<MembersTab />} />
              <Route path="settings" element={<SettingsTab />} />
            </Route>
            <Route path="/invite" element={<AcceptInvite />} />
            <Route path="/login" element={<Login />} />
            <Route path="/register" element={<Register />} />
            <Route path="/verify-email" element={<VerifyEmail />} />
            <Route path="/forgot-password" element={<ForgotPassword />} />
            <Route path="/reset-password" element={<ResetPassword />} />
            <Route
              path="*"
              element={
                <section className="narrow">
                  <h1>Page not found</h1>
                  <p className="muted">
                    Check the address, or <Link to="/">go back to your chats</Link>.
                  </p>
                </section>
              }
            />
          </Route>
        </Routes>
      </Suspense>
    </>
  );
}

function ChatRoute() {
  const match = useMatch("/c/:id");
  return (
    <main className="full">
      <Chat conversationId={match?.params.id ?? null} />
    </main>
  );
}

function Page() {
  return (
    <main>
      {/* Its own boundary: while a lazy page loads, the top bar stays and only this changes. */}
      <Suspense fallback={loading}>
        <Outlet />
      </Suspense>
    </main>
  );
}

// Tracks login and logout (not token refreshes), and drops the old user's cached data.
function useLoggedIn(): boolean {
  const queryClient = useQueryClient();
  const [loggedIn, setLoggedIn] = useState(isLoggedIn());
  const previous = useRef(loggedIn);
  useEffect(
    () =>
      onAuthChange(() => {
        const now = isLoggedIn();
        if (now !== previous.current) {
          previous.current = now;
          queryClient.removeQueries();
          setLoggedIn(now);
        }
      }),
    [queryClient],
  );
  return loggedIn;
}
