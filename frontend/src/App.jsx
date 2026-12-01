import { useState, useEffect, useRef } from "react";
import ApplicationPanel from "./ApplicationPanel";
import { applicationView } from "./applicationView";
import "./App.css";

const configuredApi = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
const hostedApi = "https://loan-chatbot-0kt2.onrender.com";
const useProxy = import.meta.env.PROD && location.hostname.endsWith(".vercel.app") &&
  (!configuredApi || configuredApi === hostedApi);
const defaultApi = useProxy ? "" : configuredApi;
const unavailable = "This browser can no longer open the saved chat. Select New Chat to continue.";

// Older transcripts retain redaction receipts. Never render those as user messages.
const privateReceipt = /\[(?:applicant details supplied|contact detail supplied|detail hidden|phone hidden)\]/i;

function PanReply({ text, masked, url }) {
  const [pan, setPan] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function toggle() {
    if (pan) { setPan(""); return; }
    setBusy(true);
    setError("");
    try {
      const response = await fetch(url, { credentials: "include", cache: "no-store" });
      if (!response.ok) throw new Error();
      setPan((await response.json()).pan);
    } catch {
      setError("Couldn’t show your PAN. Try again.");
    } finally {
      setBusy(false);
    }
  }
  return <>
    <div>{pan ? text.replace(masked, pan) : text}</div>
    <button type="button" onClick={toggle} disabled={busy}>{pan ? "Hide PAN" : "Show PAN"}</button>
    {error && <small role="alert">{error}</small>}
  </>;
}

function App() {
  const [apiUrl, setApiUrl] = useState(defaultApi);
  const [accessError, setAccessError] = useState("");
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [sessionId, setSessionId] = useState(
    () => sessionStorage.getItem("lendbot-session") || crypto.randomUUID(),
  );
  const [view, setView] = useState(() => applicationView());
  const [pending, setPending] = useState(null);
  const [sanctionUrl, setSanctionUrl] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [theme, setTheme] = useState(() => {
    return localStorage.getItem("lendbot-theme") || "light";
  });
  const revision = useRef(0);
  const sending = useRef(false);
  const messagesEndRef = useRef(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("lendbot-theme", theme);
  }, [theme]);

  useEffect(() => {
    const feed = messagesEndRef.current?.parentElement;
    if (feed) feed.scrollTop = feed.scrollHeight;
  }, [messages, isLoading]);

  function restore(data) {
    revision.current = data.revision;
    setView(applicationView(data.state, data.decision));
    setMessages(data.history.map(({ role, content }) => ({
      role: role === "user" ? "user" : "bot", text: content,
    })));
    setPending(data.decision?.result?.status === "HOLD" ? data.decision : null);
    setSanctionUrl(data.decision?.result?.document?.download_url || null);
  }

  useEffect(() => {
    const savedId = sessionStorage.getItem("lendbot-session");
    const savedEndpoint = sessionStorage.getItem("lendbot-endpoint");
    const controller = new AbortController();
    async function load() {
      const options = { signal: controller.signal, credentials: "include" };
      const endpoint = defaultApi;
      // Existing hosted chats may still have an owner cookie on the original API host.
      if (useProxy && savedId === sessionId && savedEndpoint !== "proxy") {
        const original = await fetch(hostedApi + "/api/chat/" + sessionId, options);
        if (original.ok) {
          const data = await original.json();
          if (data.revision > 0 && !controller.signal.aborted) {
            setApiUrl(hostedApi);
            sessionStorage.setItem("lendbot-endpoint", "direct");
            restore(data);
            return;
          }
        } else if (original.status !== 404) throw new Error("Could not restore this chat. Refresh to retry.");
      }
      const response = await fetch(endpoint + "/api/chat/" + sessionId, options);
      if (!response.ok) throw new Error(response.status === 404 ? unavailable : "Could not restore this chat. Refresh to retry.");
      const data = await response.json();
      if (controller.signal.aborted) return;
      sessionStorage.setItem("lendbot-session", sessionId);
      sessionStorage.setItem("lendbot-endpoint", useProxy ? "proxy" : "direct");
      setApiUrl(endpoint);
      restore(data);
    }
    load().catch((error) => {
      if (!controller.signal.aborted) setAccessError(error.message || "Could not restore this chat. Refresh to retry.");
    }).finally(() => {
      if (!controller.signal.aborted) setIsLoading(false);
    });
    return () => controller.abort();
  }, [sessionId]);

  async function uploadSlip(file) {
    if (!file || !pending || isLoading) return;
    setIsLoading(true);
    try {
      const body = new FormData();
      body.append("file", file);
      const response = await fetch(
        apiUrl +
          "/api/applications/" +
          pending.application_id +
          "/salary-slip",
        { method: "POST", credentials: "include", body },
      );
      const decision = await response.json();
      if (!response.ok)
        throw new Error(decision.detail || "Upload failed. Please try again.");
      const result = decision.result;
      setView(applicationView({}, decision, view));
      setMessages((previous) => [
        ...previous,
        {
          role: "bot",
          text:
            result.status === "SANCTIONED"
              ? "Salary verified. This simulation approved ₹" +
                result.terms.loan_amount.toLocaleString("en-IN") +
                " over " +
                result.terms.tenure_months +
                " months. Monthly EMI: ₹" +
                result.approved_emi.toLocaleString("en-IN") +
                "."
              : [result.reason, decision.counter_offer?.summary].filter(Boolean).join(" "),
        },
      ]);
      setSanctionUrl(result.document?.download_url || null);
      setPending(null);
    } catch (error) {
      setMessages((previous) => [
        ...previous,
        { role: "bot", text: error.message },
      ]);
    } finally {
      sending.current = false;
      setIsLoading(false);
    }
  }

  function toggleTheme() {
    setTheme((prev) => (prev === "light" ? "dark" : "light"));
  }

  async function sendMessage(message = input) {
    if (!message.trim() || isLoading || sending.current) return;
    sending.current = true;

    const userMessage = { role: "user", text: message };

    setInput("");
    setIsLoading(true);

    try {
      const response = await fetch(`${apiUrl}/api/chat`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          revision: revision.current,
          message,
          campaign: ["education", "travel"].includes(
            new URLSearchParams(location.search).get("campaign"),
          )
            ? new URLSearchParams(location.search).get("campaign")
            : null,
        }),
      });

      const data = await response.json();
      if (response.status === 404) {
        setAccessError(unavailable);
        return;
      }
      if (response.status === 409) {
        const latest = await fetch(apiUrl + "/api/chat/" + sessionId, { credentials: "include" });
        if (latest.ok) restore(await latest.json());
      }
      if (!response.ok)
        throw new Error(
          typeof data.detail === "string"
            ? data.detail
            : "Chat request failed.",
        );
      revision.current = data.revision;

      setMessages((prev) => [
        ...prev,
        { ...userMessage, text: data.user_message || "Message received" },
        { role: "bot", text: data.reply || "Something went wrong." },
      ]);

      const next = applicationView(data.state, data.state?.decision, view);
      setView(next);
      setPending(
        data.state?.stage === "AWAITING_SALARY_SLIP"
          ? data.state.decision
          : null,
      );
      if (data.sanction_letter_url) {
        setSanctionUrl(data.sanction_letter_url);
      }
    } catch (error) {
      setMessages((prev) => [...prev, { role: "bot", text: error.message }]);
    } finally {
      sending.current = false;
      setIsLoading(false);
    }
  }

  function resetChat() {
    setAccessError("");
    setApiUrl(defaultApi);
    sessionStorage.removeItem("lendbot-view-" + sessionId);
    setView(applicationView());
    setMessages([]);
    setPending(null);
    setSanctionUrl(null);
    revision.current = 0;
    setIsLoading(true);
    setSessionId(crypto.randomUUID());
  }

  const visibleMessages = messages.filter(msg => msg.role !== "user" || !privateReceipt.test(msg.text));
  const panIndex = view.maskedPan ? visibleMessages.findLastIndex(msg =>
    msg.role === "user" && msg.text.toUpperCase().includes(view.maskedPan)) : -1;

  return (
    <>
      <header className="masthead">
        <div className="wrap header-row">
          <div className="wordmark">
            <span className="brand-mark" aria-hidden="true" />
            <b>LendBot</b>
            <span className="brand-divider" />
            Personal lending
          </div>
          <button
            className="theme"
            onClick={toggleTheme}
            aria-label="Toggle theme"
            title="Toggle theme"
          >
            {theme === "light" ? "◐" : "◑"}
          </button>
        </div>
      </header>
      <main className="wrap">
        <div className="breadcrumb">
          Personal lending <span>/</span> Application workspace
        </div>
        <div className="page-title">
          <div>
            <h1>Personal loan application</h1>
            <p>
              Explore your options and complete your application in one
              conversation.
            </p>
          </div>
          <button className="outline" onClick={resetChat} disabled={isLoading}>
            <span aria-hidden="true">＋</span> New Chat
          </button>
        </div>
        <a className="progress-link" href="#application-progress">
          View application progress ↓
        </a>
        <div className="workspace">
          <section
            className="consultation panel"
            aria-label="Loan consultation"
          >
            <div className="chat-heading">
              <div className="heading-group">
                <span className="consult-icon" aria-hidden="true">
                  ≡
                </span>
                <h2>Loan consultation</h2>
              </div>
              <span className={"status " + (view.approved ? "approved" : "")}>
                {accessError ? "Chat unavailable" : !messages.length ? "New application" : view.status}
              </span>
            </div>
            <div
              className="feed"
              role="log"
              aria-label="Conversation"
              aria-live="polite"
              tabIndex="0"
            >
              <div className="intro">
                <span className="small-label">LENDING ASSISTANT</span>
                <h3>How can I help you today?</h3>
                <p>
                  Tell me how much you’d like to borrow, or ask what you could afford.
                  You can compare repayments before you apply.
                </p>
              </div>
              {accessError && <p role="alert">{accessError}</p>}
              {!accessError && !messages.length && (
                <div className="starters">
                  {[
                    ["Use a sample customer", "sample customers"],
                    ["Check interest rates", "What is the interest rate?"],
                    [
                      "Compare repayments",
                      "I need ₹3 lakh and want to compare monthly repayments",
                    ],
                  ].map(([label, prompt]) => (
                    <button
                      key={label}
                      onClick={() => sendMessage(prompt)}
                      disabled={isLoading}
                    >
                      {label}
                      <span aria-hidden="true">↗</span>
                    </button>
                  ))}
                </div>
              )}
              {visibleMessages.map((msg, i) => (
                <div key={i} className={"message " + msg.role}>
                  <span className="sender">
                    {msg.role === "user" ? "You" : "Lending assistant"}
                  </span>
                  {i === panIndex ? <PanReply key={sessionId + revision.current} text={msg.text}
                    masked={msg.text.match(/[a-z]{2}\*{7}[a-z]/i)?.[0] || view.maskedPan}
                    url={apiUrl + "/api/chat/" + sessionId + "/pan"} /> : <div>{msg.text.replace(/\*\*(.*?)\*\*/g, "$1")}</div>}
                </div>
              ))}
              {!accessError && !isLoading && view.options.length > 0 && (
                <div className="starters" aria-label="Repayment options">
                  {view.options.map(months =>
                    <button key={months} onClick={() => sendMessage(months + " months")}>{months} months</button>)}
                  <button onClick={() => sendMessage("apply")}>Start application</button>
                </div>
              )}
              {!accessError && view.offer && !isLoading && (
                <div className="starters" aria-label="Revised loan options">
                  <button onClick={() => sendMessage("Review revised terms")}>Review revised terms</button>
                  <button onClick={() => sendMessage("Use pre-approved limit")}>Use pre-approved limit</button>
                  <button onClick={() => sendMessage("Decline")}>Decline</button>
                </div>
              )}
              {!accessError && view.review && !isLoading && (
                <div className="starters" aria-label="Application actions">
                  {(view.editing ? ["Keep current terms"] : ["Change tenure", "Edit details", "Compare options", "Confirm application"]).map(action =>
                    <button key={action} onClick={() => sendMessage(action)}>{action}</button>)}
                </div>
              )}
              {isLoading && (
                <p className="working" role="status">
                  Please wait…
                </p>
              )}
              {pending && (
                <section className="action-card">
                  <span className="small-label">INCOME VERIFICATION</span>
                  <h3>Salary slip required</h3>
                  <a href={apiUrl + pending.sample_slip_url}>
                    Download sample salary slip
                  </a>
                  <label>
                    Upload salary slip (PDF)
                    <input
                      type="file"
                      accept="application/pdf"
                      disabled={isLoading}
                      onChange={(event) => {
                        uploadSlip(event.target.files[0]);
                        event.target.value = "";
                      }}
                    />
                  </label>
                </section>
              )}
              {sanctionUrl && (
                <section className="action-card approval">
                  <span className="small-label">APPROVED</span>
                  <h3>Your sanction letter is ready</h3>
                  <a
                    href={apiUrl + sanctionUrl}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Download Letter
                  </a>
                </section>
              )}
              <div ref={messagesEndRef} />
            </div>
            <form
              className="composer"
              onSubmit={(e) => {
                e.preventDefault();
                sendMessage();
              }}
            >
              <input
                aria-label="Your message"
                placeholder="Type your message..."
                value={input}
                onChange={(e) => setInput(e.target.value)}
                disabled={Boolean(accessError) || isLoading}
              />
              <button type="submit" disabled={Boolean(accessError) || isLoading || !input.trim()}>
                Send <span aria-hidden="true">↑</span>
              </button>
            </form>
          </section>
          <ApplicationPanel view={view} />
        </div>
        <footer>
          <span>LendBot AI</span>
          <span>Lending simulation · No real loans are issued</span>
        </footer>
      </main>
    </>
  );
}

export default App;
