export function currentQuoteIndex(messages, choice) {
  if (!choice?.months?.length) return -1;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const cards = messages[i].cards || [];
    if (cards.length === choice.months.length &&
        cards.every(card => card.amount === choice.amount && choice.months.includes(card.months))) return i;
  }
  return -1;
}

export function applicationView(state = {}, decision = {}, previous = {}, progress = null) {
  const result = decision?.result || {};
  const approved = result.status === "SANCTIONED";
  const declined = ["FAILED", "INCOMPLETE", "REJECT", "ESCALATE"].includes(
    result.status,
  );
  const closed = state.stage === "CANCELLED" || result.status === "CANCELLED";
  const backendStage = state.stage || decision?.stage;
  const stage = progress?.stage ?? (approved || backendStage === "SANCTION"
    ? 4
    : ["AWAITING_SALARY_SLIP", "HOLD"].includes(backendStage) || decision?.result?.status === "HOLD"
      ? 3
      : ["CREDIT", "SALES_REVIEW", "COUNTER_OFFER", "DONE", "REJECTED_LOW_SCORE"].includes(backendStage) || decision?.stage === "CREDIT"
        ? 2
        : ["KYC", "COLLECT_PHONE", "COLLECT_ADDRESS", "PROCESSING"].includes(backendStage)
          ? 1
          : backendStage ? 0 : previous.stage || 0);
  return {
    stage,
    agent: approved ? "Sanction · PDF ready"
      : closed ? "Application closed"
      : result.status === "HOLD" ? "Underwriting · awaiting salary slip"
      : state.stage === "COUNTER_OFFER" ? "Sales · revised terms available"
      : declined ? (decision.stage === "KYC" ? "Verification stopped" : "Underwriting · decision recorded")
      : ["COLLECT_PHONE", "COLLECT_ADDRESS", "KYC"].includes(backendStage)
        ? "Verification · awaiting registered details"
        : state.stage === "HUMAN_REVIEW" ? "Sales · awaiting your confirmation"
        : "Sales · comparing loan terms",
    campaign: state.campaign,
    channel: state.channel,
    checks: [...(state.previous_checks || []), ...(decision?.checks || [])],
    events: [...(state.previous_events || []), ...(decision?.events || [])],
    reason: result.reason,

    options: state.quick_replies || [],
    ui: state.ui || null,
    previousTrace: state.previous_trace || (!state.stage ? previous.previousTrace : []) || [],
    trace: decision?.trace || [],
    offer: state.stage === "COUNTER_OFFER" || (!state.stage && decision?.counter_offer),
    offerOptions: decision?.counter_offer?.options || [],
    monthlyIncome: state.monthly_income,
    review: state.stage === "HUMAN_REVIEW",
    reviewDetails: state.application_review,
    editing: state.editing,
    closed,
    declined,
    approved,
    affordabilityWarning: result.affordability_warning,
    status: progress?.status || (closed
      ? "Closed"
      : state.stage === "COUNTER_OFFER" ? "Revised offer available" : declined
        ? "Review outcome"
        : approved
          ? "Approved"
          : result.status === "HOLD"
            ? "Salary slip required"
          : "In progress"),
    limit: result.preapproved_limit ?? (approved ? decision?.checks?.at(-1)?.preapproved_limit ?? previous.limit : null),
    score: result.score ?? result.approved_score,
    emi: result.emi ?? result.approved_emi ?? state.estimated_emi,
    amount:
      result.terms?.loan_amount ?? result.loan_amount ?? state.loan_amount,
    tenure: result.terms?.tenure_months ?? result.tenure ?? state.tenure_months,
    rate: result.terms?.interest_rate ?? result.annual_rate ?? state.annual_rate ?? 14,
  };
}
