import { useState, useEffect, useRef, useCallback } from "react";
import ApplicationPanel from "./ApplicationPanel";
import { applicationView, currentQuoteIndex } from "./applicationView";
import { ChatControlInput, RepaymentCard } from "./ChatControls";
import "./App.css";

const configuredApi = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
const hostedApi = "https://lendbotai-smartloanassistant.onrender.com";
const useProxy = import.meta.env.PROD && location.hostname.endsWith(".vercel.app") &&
  (!configuredApi || configuredApi === hostedApi);
const defaultApi = useProxy ? "" : configuredApi;
const params = new URLSearchParams(location.search);
const campaignName = (params.get("campaign") || params.get("utm_campaign") || "").toLowerCase();
const channelName = (params.get("source") || params.get("utm_medium") || "").toLowerCase();
const campaign = ["education", "travel", "personal loan"].includes(campaignName) ? campaignName : null;
const channel = ["email", "newsletter"].includes(channelName) ? "email"
  : ["ad", "ads", "cpc", "paid", "display"].includes(channelName) ? "ad" : null;
const unavailable = "This browser can no longer open the saved chat. Select New Chat to continue.";

// Older transcripts retain redaction receipts. Never render those as user messages.
const privateReceipt = /\[(?:applicant details supplied|contact detail supplied|detail hidden|phone hidden)\]/i;
const inr = value => "₹" + value.toLocaleString("en-IN", {maximumFractionDigits: 2});
const percent = value => value.toLocaleString("en-IN", {style: "percent", maximumFractionDigits: 1});

function ReviewCard({ details: d }) {
  const rows = [
    ["Loan amount", inr(d.amount)], ["Monthly EMI", inr(d.emi)],
    ["EMI budget", d.target_emi && inr(d.target_emi)],
    ["Tenure", `${d.months} months`], ["Annual rate", `${d.rate}%`],
    ["Stated monthly income", inr(d.income)], ["Income used by EMI", percent(d.emi_ratio)],
    ["Total interest", inr(d.interest)], ["Total instalments", inr(d.total)],
    ["Estimated processing fee", `${inr(d.fee_min)}–${inr(d.fee_max)}`],
    ["Name", d.name], ["PAN", d.masked_pan], ["Phone", d.phone_ending && `••••••${d.phone_ending}`],
    ["Registered city", d.location],
  ];
  return <section className="action-card" aria-label="Application review">
    <h3>Application Summary</h3>
    <p>Personal loan{d.purpose && ` · ${d.purpose}`}</p>
    <dl className="review-details">
      {rows.filter(([, value]) => value).map(([label, value]) =>
        <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
    {d.target_emi && d.emi > d.target_emi && (
      <p role="status">This EMI exceeds your budget by {inr(d.emi - d.target_emi)}. You chose to keep these terms.</p>
    )}
    {d.emi_ratio >= 1 && <p role="status">The EMI {d.emi_ratio > 1 ? "exceeds" : "uses"} your entire stated monthly income. Consider a smaller amount or longer term before confirming.</p>}
    {d.emi_ratio > 0.5 && d.emi_ratio < 1 && <p>The EMI uses more than half your stated income. Check what you can comfortably repay before confirming.</p>}
    <p>Confirm these demo terms or edit your application.</p>
  </section>;
}

function fetchWithTimeout(url, options = {}) {
  const timeout = AbortSignal.timeout(45000);
  const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
  return fetch(url, { ...options, signal });
}

async function loadSession(url, signal, onRetry) {
  // Only retry the read. A timed-out submission may already have been committed.
  for (const delay of [1000, 3000, 0]) {
    try {
      const response = await fetchWithTimeout(url, { signal, credentials: "include" });
      if (response.status === 404) return null;
      if (response.ok && response.headers.get("content-type")?.includes("application/json")) {
        const data = await readJson(response);
        if (Array.isArray(data.history) && Number.isInteger(data.revision) && data.state) return data;
      }
      // Render can return a temporary HTML loading page with a successful status.
      if (!response.ok && response.status < 500 && ![408, 429].includes(response.status)) {
        throw new Error("Session unavailable");
      }
    } catch (error) {
      if (signal.aborted || !(error instanceof TypeError || error.name === "TimeoutError")) throw error;
    }
    if (!delay) break;
    onRetry();
    await new Promise(resolve => {
      const timer = setTimeout(resolve, delay);
      signal.addEventListener("abort", () => {
        clearTimeout(timer);
        resolve();
      }, { once: true });
    });
    signal.throwIfAborted();
  }
  throw new Error("Connection unavailable");
}

async function readJson(response) {
  const fallback = "We couldn’t process that request. Please try again.";
  if (!response.headers.get("content-type")?.includes("application/json")) throw new Error(fallback);
  let data;
  try {
    data = await response.json();
  } catch (error) {
    if (error.name === "TimeoutError" || error.name === "AbortError") throw error;
    throw new Error(fallback);
  }
  if (data?.error === true) throw new Error(fallback);
  return data;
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
  const [connecting, setConnecting] = useState("Connecting to your chat…");
  const [retry, setRetry] = useState(0);
  const [theme, setTheme] = useState(() => {
    return localStorage.getItem("lendbot-theme") || "light";
  });
  const revision = useRef(0);
  const sending = useRef(false);
  const messagesEndRef = useRef(null);
  const activeQuoteRef = useRef(null);
  const [customInput, setCustomInput] = useState(null);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("lendbot-theme", theme);
  }, [theme]);

  useEffect(() => {
    const feed = messagesEndRef.current?.parentElement;
    if (feed) feed.scrollTop = feed.scrollHeight;
  }, [messages, isLoading, customInput]);

  const restore = useCallback((data) => {
    revision.current = data.revision;
    setView(previous => applicationView(data.state, data.decision, previous, data.progress));
    setMessages(data.history.map(({ role, content, repayment_cards }) => ({
      role: role === "user" ? "user" : "bot", text: content, cards: repayment_cards,
    })));
    setPending(data.decision?.result?.status === "HOLD" ? data.decision : null);
    setSanctionUrl(data.decision?.result?.document?.download_url || null);
  }, []);

  useEffect(() => {
    const savedId = sessionStorage.getItem("lendbot-session");
    const savedEndpoint = sessionStorage.getItem("lendbot-endpoint");
    const controller = new AbortController();
    const { signal } = controller;
    setAccessError("");
    setIsLoading(true);
    setConnecting("Connecting to your chat…");
    const reconnect = () => setConnecting("The lending service is starting up. Reconnecting automatically…");
    async function load() {
      // React may discard the initial effect before the first request in development.
      await Promise.resolve();
      if (signal.aborted) return;
      const endpoint = defaultApi;
      // Existing hosted chats may still have an owner cookie on the original API host.
      if (useProxy && savedId === sessionId && savedEndpoint !== "proxy") {
        const original = await loadSession(hostedApi + "/api/chat/" + sessionId, signal, reconnect);
        if (signal.aborted) return;
        if (original?.revision > 0) {
          setApiUrl(hostedApi);
          sessionStorage.setItem("lendbot-endpoint", "direct");
          restore(original);
          return;
        }
      }
      const data = await loadSession(endpoint + "/api/chat/" + sessionId, signal, reconnect);
      if (signal.aborted) return;
      if (!data) {
        setAccessError(unavailable);
        return;
      }
      sessionStorage.setItem("lendbot-session", sessionId);
      sessionStorage.setItem("lendbot-endpoint", useProxy ? "proxy" : "direct");
      setApiUrl(endpoint);
      restore(data);
    }
    load().catch(() => {
      if (!signal.aborted) setAccessError("We couldn’t connect to your chat. Try reconnecting.");
    }).finally(() => {
      if (!signal.aborted) {
        setConnecting("");
        setIsLoading(false);
      }
    });
    return () => controller.abort();
  }, [sessionId, restore, retry]);

  async function uploadSlip(file) {
    if (!file || !pending || isLoading) return;
    setIsLoading(true);
    try {
      const body = new FormData();
      body.append("file", file);
      const response = await fetchWithTimeout(
        apiUrl +
          "/api/applications/" +
          pending.application_id +
          "/salary-slip",
        { method: "POST", credentials: "include", body },
      );
      const decision = await readJson(response);
      if (response.ok || response.status === 409) {
        const latest = await fetchWithTimeout(apiUrl + "/api/chat/" + sessionId, { credentials: "include" });
        if (latest.ok) {
          const snapshot = await readJson(latest);
          restore(snapshot);
          if (snapshot.decision?.result?.status !== "HOLD") return;
        }
        if (response.ok) throw new Error("The slip was received. Refresh to see the saved decision.");
      }
      throw new Error(decision.detail || "Upload failed. Please try again.");
    } catch (error) {
      setMessages((previous) => [
        ...previous,
        { role: "bot", text: error.name === "TimeoutError"
          ? "The upload took too long. Refresh to check the decision before trying again."
          : error instanceof TypeError ? "Upload failed. Please try again." : error.message },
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
    setCustomInput(null);

    const sentRevision = revision.current;
    const userMessage = { role: "user", text: message };

    setMessages(prev => [...prev, userMessage]);
    setInput("");
    setIsLoading(true);

    try {
      const response = await fetchWithTimeout(`${apiUrl}/api/chat`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          revision: revision.current,
          message,
          campaign,
          channel,
        }),
      });

      const data = await readJson(response);
      if (response.status === 404) {
        setAccessError(unavailable);
        throw new Error(unavailable);
      }
      if (response.status === 409) {
        const latest = await fetchWithTimeout(apiUrl + "/api/chat/" + sessionId, { credentials: "include" });
        if (latest.ok) {
          restore(await readJson(latest));
          throw new Error("This chat changed in another tab. Review the latest reply, then send your message again.");
        }
        if (latest.status === 404) setAccessError(unavailable);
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
        { role: "bot", text: data.reply || "Something went wrong.", cards: data.repayment_cards || [] },
      ]);

      const next = applicationView(data.state, data.state?.decision, view, data.progress);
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
      if (error.name === "TimeoutError" || error instanceof TypeError) {
        try {
          const response = await fetchWithTimeout(apiUrl + "/api/chat/" + sessionId, {
            credentials: "include", signal: AbortSignal.timeout(5000),
          });
          if (response.ok) {
            const snapshot = await readJson(response);
            if (snapshot.revision > sentRevision) {
              restore(snapshot);
              const lastUser = snapshot.history.filter(turn => turn.role === "user").at(-1);
              if (snapshot.revision === sentRevision + 1 && lastUser?.content === message) return;
              setInput(current => current || message);
              setMessages(previous => [...previous, { role: "bot", text: "The saved chat changed. Review the latest reply before sending your draft again." }]);
              return;
            }
          }
        } catch { /* Keep the draft available when the saved chat is unreachable. */ }
      }
      setInput(current => current || message);
      setMessages(previous => [
        ...previous.filter(turn => turn !== userMessage),
        { role: "bot", text: error.name === "TimeoutError"
          ? "The reply took too long. Your draft is saved. Refresh to check the chat before sending again."
          : error instanceof TypeError ? "We couldn’t process that request. Please try again." : error.message },
      ]);
    } finally {
      sending.current = false;
      setIsLoading(false);
    }
  }

  function resetChat() {
    setAccessError("");
    setInput("");
    setApiUrl(defaultApi);
    setCustomInput(null);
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
  const repaymentChoices = view.ui?.repayment_choices;
  const activeQuoteIndex = currentQuoteIndex(visibleMessages, repaymentChoices);
  const dialogueActions = view.ui?.actions ?? view.options.map(label => ({ kind: "message", label, message: label }));
  const unmatchedChoices = activeQuoteIndex === -1 ? repaymentChoices?.months || [] : [];
  const inputKind = customInput || view.ui?.input;
  const topic = view.campaign || (messages.length ? null : campaign);
  const source = view.channel || (messages.length ? null : channel);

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
            aria-label={view.approved ? "Application approved" : "Loan consultation"}
          >
            <div className="chat-heading">
              <div className="heading-group">
                <span className="consult-icon" aria-hidden="true">
                  ≡
                </span>
                <h2>{view.approved ? "Application approved" : "Loan consultation"}</h2>
              </div>
              <span className={"status " + (view.approved ? "approved" : "")}>
                {accessError ? "Chat unavailable" : connecting ? "Connecting" : !messages.length ? "New application" : view.status}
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
                <h3>{topic === "education" ? "Planning for course fees?"
                  : topic === "travel" ? "Planning a trip?" : "How can I help you today?"}</h3>
                <p>
                  Tell me how much you’d like to borrow, or ask what you could afford.
                  You can compare repayments before you apply.
                </p>
              </div>
              {accessError && <p role="alert">{accessError}</p>}
              {accessError && accessError !== unavailable && (
                <button className="outline" onClick={() => setRetry(n => n + 1)}>Reconnect</button>
              )}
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
                <div key={i} className={"message " + msg.role} ref={i === activeQuoteIndex ? activeQuoteRef : undefined}>
                  <span className="sender">
                    {msg.role === "user" ? "You" : "Lending assistant"}
                  </span>
                  {msg.role === "bot" && i === visibleMessages.length - 1 &&
                   view.reviewDetails && msg.text.startsWith("Application Summary") ? (
                    <ReviewCard details={view.reviewDetails} />
                  ) : <div>{(msg.cards?.length ? msg.text.replace(/,\s*total instalments ₹[\d,.]+, including ₹[\d,.]+ interest before fees\./g, ".") : msg.text).replace(/\*\*(.*?)\*\*/g, "$1")}</div>}
                  {msg.cards?.map(card => <RepaymentCard key={card.months} card={card}
                    selectable={!accessError && !view.approved && !view.closed && i === activeQuoteIndex}
                    disabled={isLoading} onSelect={sendMessage} />)}
                </div>
              ))}
              {!accessError && !view.approved && !view.closed && !isLoading && (
                <>
                  {inputKind && <ChatControlInput key={inputKind} kind={inputKind} onSubmit={sendMessage}
                    onCancel={customInput ? () => setCustomInput(null) : undefined} disabled={isLoading} />}
                  {(dialogueActions.length > 0 || unmatchedChoices.length > 0 ||
                    (activeQuoteIndex >= 0 && activeQuoteIndex !== visibleMessages.length - 1)) &&
                    <div className="starters" aria-label="Repayment options">
                      {activeQuoteIndex >= 0 && activeQuoteIndex !== visibleMessages.length - 1 &&
                        <button onClick={() => {
                          activeQuoteRef.current?.scrollIntoView({block: "nearest", behavior: "smooth"});
                          activeQuoteRef.current?.querySelector("button")?.focus({preventScroll: true});
                        }}>View repayment options</button>}
                      {unmatchedChoices.map(months =>
                        <button key={months} onClick={() => sendMessage(months + " months")}>{months} months</button>)}
                      {dialogueActions.filter(action => !(action.kind === "input" && action.input === customInput))
                        .map(action => <button key={action.label}
                          onClick={() => action.kind === "input" ? setCustomInput(action.input) : sendMessage(action.message)}
                        >{action.label}</button>)}
                    </div>}
                </>
              )}
              {!accessError && view.offer && !isLoading && (
                <>
                {view.offerOptions.map(option => (
                  <section className="action-card" key={option.loan_amount}>
                    <h3>{option.requires_slip ? "Conditional loan" : "Within your pre-approved limit"} · {inr(option.loan_amount)}</h3>
                    <p>{option.tenure_months} months · {option.annual_rate}% p.a. · {inr(option.emi)} monthly EMI</p>
                    {view.monthlyIncome > 0 && <p>{percent(option.emi / view.monthlyIncome)} of stated monthly income</p>}
                    <small>{option.requires_slip ? "Requires a salary slip and an EMI within half your verified salary." : "No salary slip required under demo policy."}</small>
                  </section>
                ))}
                <div className="starters" aria-label="Revised loan options">
                  <button onClick={() => sendMessage("Review revised terms")}>Review revised terms</button>
                  {(view.offerOptions.length !== 1 || view.offerOptions[0]?.requires_slip) &&
                    <button onClick={() => sendMessage("Use pre-approved limit")}>Use pre-approved limit</button>}
                  <button onClick={() => sendMessage("Decline")}>Decline</button>
                </div>
                </>
              )}
              {!accessError && view.review && !isLoading && (
                <div className="starters" aria-label="Application actions">
                  {(view.editing ? ["Keep current terms"] : ["Change tenure", "Edit details", "Compare options", "Confirm application"]).map(action =>
                    <button key={action} onClick={() => sendMessage(action)}>{action}</button>)}
                </div>
              )}
              {isLoading && (
                <p className="working" role="status">
                  {connecting || (pending ? "Checking your salary slip…" : "Preparing your reply…")}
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
              {view.affordabilityWarning && <p role="status">{view.affordabilityWarning}</p>}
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
                  <p>Review the terms in your demo letter. No funds will be disbursed.</p>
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
          <ApplicationPanel view={view} topic={topic} source={source} />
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
