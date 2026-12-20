import { Link } from "react-router";

// Shown at "/" to visitors who are not signed in. Signed-in users get the chat there.
export function Home() {
  return (
    <section className="welcome">
      <h1>Ask questions, get answers from your own documents.</h1>
      <p className="lede">
        Chat with the models your team runs. Put files in a shared workspace, and replies quote
        them with a <mark className="cite">1</mark> you can click to open the page they came from.
      </p>
      <div className="welcome-actions">
        <Link to="/register" className="button">
          Create an account
        </Link>
        <Link to="/login">Log in</Link>
      </div>
    </section>
  );
}
