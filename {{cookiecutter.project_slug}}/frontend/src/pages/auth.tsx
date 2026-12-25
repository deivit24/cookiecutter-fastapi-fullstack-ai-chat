import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, login } from "../api";
import { Link, useNavigate, useSearchParams } from "react-router";

// Where to go after logging in: a local path only (no open redirect to another site).
export function nextPath(params: URLSearchParams): string {
  const next = params.get("next");
  return next?.startsWith("/") && !next.startsWith("//") ? next : "/";
}

/** Form shell: handles submit, busy state and error/success messages. */
function AuthForm(props: {
  title: string;
  submit: string;
  onSubmit: (data: FormData) => Promise<string | void>;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const handle = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const message = await props.onSubmit(new FormData(event.currentTarget));
      if (message) setNotice(message);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card narrow" onSubmit={handle}>
      <h1>{props.title}</h1>
      {notice ? <p className="notice">{notice}</p> : props.children}
      {error && <p className="error">{error}</p>}
      {!notice && (
        <button type="submit" disabled={busy}>
          {busy ? "Please wait..." : props.submit}
        </button>
      )}
      {props.footer && <div className="footer">{props.footer}</div>}
    </form>
  );
}

const field = (data: FormData, name: string) => String(data.get(name) ?? "");

export function Login() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  return (
    <AuthForm
      title="Log in"
      submit="Log in"
      onSubmit={async (data) => {
        await login(field(data, "username"), field(data, "password"));
        navigate(nextPath(params));
      }}
      footer={
        <>
          <Link to="/forgot-password">Forgot your password?</Link> ·{" "}
          <Link to="/register">Create an account</Link>
        </>
      }
    >
      <label>
        Username or email
        <input name="username" autoComplete="username" required />
      </label>
      <label>
        Password
        <input name="password" type="password" autoComplete="current-password" required />
      </label>
    </AuthForm>
  );
}

export function Register() {
  return (
    <AuthForm
      title="Create an account"
      submit="Sign up"
      onSubmit={async (data) => {
        await api("/auth/register", {
          method: "POST",
          json: {
            username: field(data, "username"),
            email: field(data, "email"),
            password: field(data, "password"),
            full_name: field(data, "full_name") || null,
          },
        });
        return "Almost done! We sent you a link to confirm your email address.";
      }}
      footer={<Link to="/login">Already have an account?</Link>}
    >
      <label>
        Username
        <input name="username" autoComplete="username" minLength={3} required />
      </label>
      <label>
        Email
        <input name="email" type="email" autoComplete="email" required />
      </label>
      <label>
        Full name <span className="muted">(optional)</span>
        <input name="full_name" autoComplete="name" />
      </label>
      <label>
        Password
        <input name="password" type="password" autoComplete="new-password" minLength={8} required />
      </label>
    </AuthForm>
  );
}

export function VerifyEmail() {
  const [state, setState] = useState<"working" | "done" | string>("working");
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  useEffect(() => {
    api("/auth/verify-email", { method: "POST", json: { token } }).then(
      () => setState("done"),
      (err: Error) => setState(err.message),
    );
  }, [token]);
  return (
    <div className="card narrow">
      <h1>Email verification</h1>
      {state === "working" && <p>Checking your link...</p>}
      {state === "done" && (
        <p className="notice">
          Your email is confirmed. <Link to="/login">Log in</Link>
        </p>
      )}
      {state !== "working" && state !== "done" && <p className="error">{state}</p>}
    </div>
  );
}

export function ForgotPassword() {
  return (
    <AuthForm
      title="Reset your password"
      submit="Send reset link"
      onSubmit={async (data) => {
        await api("/auth/forgot-password", { method: "POST", json: { email: field(data, "email") } });
        return "If that account exists, a reset link is on its way.";
      }}
    >
      <label>
        Email
        <input name="email" type="email" autoComplete="email" required />
      </label>
    </AuthForm>
  );
}

export function ResetPassword() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  return (
    <AuthForm
      title="Choose a new password"
      submit="Update password"
      onSubmit={async (data) => {
        await api("/auth/reset-password", {
          method: "POST",
          json: { token: params.get("token") ?? "", new_password: field(data, "password") },
        });
        navigate("/login");
      }}
    >
      <label>
        New password
        <input name="password" type="password" autoComplete="new-password" minLength={8} required />
      </label>
    </AuthForm>
  );
}
