const currency = (value) =>
  "₹" + Number(value).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const stages = [
  "Sales · Loan consultation",
  "Verification · KYC",
  "Underwriting",
  "Sanction · Letter",
];
const descriptions = [
  "Compare loan amounts, rates and EMIs",
  "Match phone and address with the demo CRM",
  "Check the bureau score and offer limit",
  "Generate the approved PDF",
];

const workerLabels = {
  REVISED_TERMS: "Customer reopened review with revised terms",
  SALES: "Sales checked the requested amount and tenure",
  KYC: "Verification checked the demo CRM",
  CREDIT: "Underwriting evaluated the request",
  SALES_REVIEW: "Sales proposed revised terms for your review",
  SALARY_VERIFIED: "Verification matched the salary slip",
  SANCTION: "Sanction letter generated",
};

function UnderwritingCheck({ check }) {
  return (
    <section aria-label="Underwriting calculation">
      {check.sources?.includes("bureau") && <p>Mock credit bureau and offer mart checked.</p>}
      {check.score != null && <p>Score {check.score} / 900 · Minimum 700</p>}
      {check.preapproved_limit != null && <p>Requested {currency(check.loan_amount)} · Limit {currency(check.preapproved_limit)} · Maximum {currency(check.preapproved_limit * 2)}</p>}
      {check.emi != null && <p>EMI {currency(check.emi)} over {check.tenure} months at {check.annual_rate}% p.a.</p>}
      {check.salary_ceiling != null && <p>Half of verified salary is {currency(check.salary_ceiling)}. The EMI must be at or below this amount.</p>}
      <p><strong>{check.reason}</strong></p>
    </section>
  );
}

function AgentTrace({ view, source, topic }) {
  const steps = [...view.previousTrace, ...view.trace];
  let creditIndex = 0;
  return (
    <details className="panel agent-trace">
      <summary>Agent trace</summary>
      <p className="trace-origin">
        {source === "email" ? "Marketing email" : source === "ad" ? "Digital ad" : "Web chat"}
        {topic && ` · ${topic}`}
      </p>
      <ol>
        <li>Master Agent opened the conversation with Sales.</li>
        {steps.map((step, index) => {
          const event = view.events?.length === steps.length ? view.events[index] : null;
          const check = event ? event.check : step === "CREDIT" ? view.checks[creditIndex++] : null;
          const failedKyc = step === "KYC" && view.declined && index === steps.length - 1;
          return (
            <li key={index}>
              {failedKyc ? `Verification stopped. ${view.reason || "Details could not be verified."}` : workerLabels[step] || step}
              {check && <UnderwritingCheck check={check} />}
            </li>
          );
        })}
        {view.approved && <li>Master Agent closed the application and shared your PDF.</li>}
      </ol>
    </details>
  );
}

export default function ApplicationPanel({ view, source, topic }) {
  const {
    stage,
    approved,
    closed,
    declined,
    limit,
    score,
    emi,
    amount,
    tenure,
    rate,
  } = view;
  return (
    <aside aria-label="Application overview">
      <section
        className="progress panel"
        id="application-progress"
        tabIndex="-1"
      >
        <div className="section-heading">
          <h2>Application progress</h2>
          <span className="counter">{Math.min(stage + 1, 4)} / 4</span>
        </div>
        <p className="handoff" aria-live="polite">
          <strong>Master Agent</strong> <span aria-hidden="true">→</span> {view.agent}
        </p>
        <ol>
          {stages.map((label, i) => {
            const complete = approved || i < stage,
              current = !complete && i === stage;
            return (
              <li
                key={label}
                className={complete ? "complete" : current ? "current" : ""}
                aria-current={current ? "step" : undefined}
              >
                <span className="step-mark" aria-hidden="true">
                  {complete ? "✓" : String(i + 1).padStart(2, "0")}
                </span>
                <div>
                  <strong>{label}</strong>
                  <small>
                    {current && (closed || declined || view.status === "Salary slip required")
                      ? view.status
                      : descriptions[i]}
                  </small>
                </div>
              </li>
            );
          })}
        </ol>
      </section>
      <AgentTrace view={view} source={source} topic={topic} />
      <section className="terms" aria-label="Loan terms">
        <div className="terms-title">
          <span className="small-label">
            {approved
              ? "APPROVED AMOUNT"
              : limit
                ? "YOUR PRE-APPROVED LIMIT"
                : amount
                  ? "REQUESTED AMOUNT"
                  : "PERSONAL LOAN"}
          </span>
          <strong>
            {approved
              ? currency(amount)
              : limit
                ? currency(limit)
                : amount
                  ? currency(amount)
                  : "₹50,000 – ₹20 lakh"}
          </strong>
          {!limit && !amount && <small>Product amount range</small>}
        </div>
        <div className="terms-grid">
          <div>
            <span>Annual rate</span>
            <b>{rate}%</b>
          </div>
          <div>
            <span>Tenure</span>
            <b>
              {tenure || "6–60"} <small>months</small>
            </b>
          </div>
        </div>
      </section>
      {(emi != null || score != null || approved) && (
        <section className="financial panel">
          <h2>{(view.review || view.options.length > 0) ? "Repayment estimate" : "Decision summary"}</h2>
          <dl>
            {approved && (
              <>
                <dt>Status</dt>
                <dd className="success">Approved</dd>
              </>
            )}
            {approved && limit != null && (
              <>
                <dt>Pre-approved limit</dt>
                <dd>{currency(limit)}</dd>
              </>
            )}
            {score != null && (
              <>
                <dt>Simulated credit score</dt>
                <dd>{score} / 900</dd>
              </>
            )}
            {amount != null && (
              <>
                <dt>Principal</dt>
                <dd>{currency(amount)}</dd>
              </>
            )}
            {emi != null && (
              <>
                <dt>Monthly EMI</dt>
                <dd>{currency(emi)}</dd>
              </>
            )}
            {emi != null && tenure && (
              <>
                <dt>Total instalments¹</dt>
                <dd>{currency(emi * tenure)}</dd>
              </>
            )}
          </dl>
          {emi != null && tenure && (
            <small>¹ Based on rounded EMI, before fees.</small>
          )}
        </section>
      )}
    </aside>
  );
}
