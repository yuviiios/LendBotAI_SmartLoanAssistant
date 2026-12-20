import { useId, useState } from "react";

const rupees = value => "₹" + Number(value).toLocaleString("en-IN", {
  maximumFractionDigits: 2, minimumFractionDigits: 2,
});

export function RepaymentCard({ card, selectable, disabled, onSelect }) {
  const descriptionId = useId();
  const details = <>
    <span className="quote-title">{card.months} months <span>· {card.rate}% p.a.</span></span>
    <span className="quote-amount" id={descriptionId + "-amount"}>Loan amount {rupees(card.amount)}</span>
    <span className="quote-emi" id={descriptionId}>Monthly EMI <strong>{rupees(card.emi)}</strong></span>
    <span className="quote-cost">Total instalments {rupees(card.total)} · Interest {rupees(card.interest)} before fees</span>
    {selectable && <span className="quote-select">Select this term <span aria-hidden="true">→</span></span>}
  </>;

  return (
    <section className={"repayment-option panel" + (selectable ? " selectable" : "")} aria-label="Repayment estimate">
      {selectable
        ? <button type="button" className="repayment-choice" aria-label={String(card.months) + " months"}
            aria-describedby={descriptionId + "-amount " + descriptionId} disabled={disabled} onClick={() => onSelect(card.months + " months")}>{details}</button>
        : <div className="repayment-details">{details}</div>}
    </section>
  );
}

export function ChatControlInput({ kind, onSubmit, onCancel, disabled }) {
  const [income, setIncome] = useState(false);
  const [value, setValue] = useState("");
  const tenure = kind === "tenure";
  const label = tenure ? "Preferred tenure in months" : income ? "Monthly take-home income" : "Comfortable monthly EMI";

  function selectIncome(next) {
    setIncome(next);
    setValue("");
  }

  function submit(event) {
    event.preventDefault();
    if (!value.trim() || disabled) return;
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0 || (tenure && !Number.isInteger(number))) return;
    onSubmit(tenure ? number + " months" : income ? "My monthly income is " + number : "EMI budget " + number);
  }

  return (
    <form className="dialogue-input panel" aria-label={tenure ? "Custom repayment tenure" : "Affordability input"} onSubmit={submit}>
      {!tenure && <div className="input-mode" role="group" aria-label="How to calculate affordability">
        <button type="button" aria-pressed={!income} disabled={disabled} onClick={() => selectIncome(false)}>EMI budget</button>
        <button type="button" aria-pressed={income} disabled={disabled} onClick={() => selectIncome(true)}>Monthly income</button>
      </div>}
      <label>{label}
        <span className="dialogue-input-row">
          {!tenure && <span className="currency-prefix" aria-hidden="true">₹</span>}
          <input type="number" inputMode={tenure ? "numeric" : "decimal"} min={tenure ? "1" : "0.01"} step={tenure ? "1" : "0.01"}
            max={tenure ? undefined : 1e10}
            value={value} placeholder={tenure ? "42" : income ? "60000" : "12000"}
            onChange={event => setValue(event.target.value)} required disabled={disabled} />
          {tenure && <span className="currency-prefix" aria-hidden="true">months</span>}
        </span>
      </label>
      <div className="dialogue-input-actions">
        {onCancel && <button type="button" className="outline" onClick={onCancel}>Close</button>}
        <button type="submit" disabled={!value.trim() || disabled}>{tenure ? "Use tenure" : "Find repayment options"}</button>
      </div>
    </form>
  );
}
