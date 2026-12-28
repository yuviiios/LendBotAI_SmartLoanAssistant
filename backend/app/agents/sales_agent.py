from typing import Dict, Any, Literal
import re
from math import floor
from pydantic import BaseModel, Field
from app.core.logger import StructuredLogger

logger = StructuredLogger("SalesAgent")


class SalesFocus(BaseModel):
    topic: Literal["wedding", "medical expenses", "home renovation", "debt consolidation", "education", "general"]
    confidence: float = Field(strict=True, ge=0, le=1)


class SalesAgent:
    def __init__(self, supported_products: Dict[str, Dict[str, Any]] | None = None):
        self.supported_products = supported_products or {
            "personal_loan": {
                "min_amount": 50000,
                "max_amount": 2000000,
                "min_tenure": 6,
                "max_tenure": 60,
                "interest_rate": 14,
                "processing_fee": "1-2%",
                "fee_min_pct": 1, "fee_max_pct": 2,
                "prepayment": "Allowed after 6 EMIs",
            }
        }

    def discovery_focus(self, message, llm):
        words = message.lower()
        for term, focus in (("wedding", "wedding"), ("marriage", "wedding"), ("medical", "medical expenses"),
                            ("renovation", "home renovation"), ("consolidat", "debt consolidation"), ("education", "education")):
            if term in words:
                return focus
        # Only non-identifying sales vocabulary can leave the application.
        hints = [w for w in re.findall(r"[a-z]+", words) if w in {
            "venue", "ceremony", "repairs", "contractor", "tiles", "tuition", "college",
            "hospital", "treatment", "balances", "cards", "debts"}]
        if hints:
            try:
                focus = llm.chat_json(workflow="sales_focus", system_prompt=
                    "Classify these keywords for a repayment comparison. Return JSON with topic "
                    "(wedding, medical expenses, home renovation, debt consolidation, education, general) "
                    "and confidence from 0 to 1.", user_message=" ".join(hints), schema=SalesFocus)
                if focus.confidence >= 0.8:
                    return focus.topic
            except Exception as exc:
                logger.info("llm_fallback", workflow="sales_focus", error_type=type(exc).__name__)
        return "general"

    def comparison_intro(self, purpose):
        return {"wedding": "For a wedding budget, leave room for costs beyond the EMI. ",
                "medical expenses": "For medical expenses, compare the payment with your ongoing care costs. ",
                "home renovation": "For renovation work, leave room for unexpected costs. ",
                "debt consolidation": "For consolidation, compare total interest and fees with the debts you would repay. ",
                "education": "For course fees, consider which monthly payment fits alongside your other expenses. "}.get(purpose, "")

    def discuss_rate(self, amount, calculate_emi):
        rules = self.supported_products["personal_loan"]
        rate = rules["interest_rate"]
        reply = f"The annual rate is fixed at {rate}% for this offer."
        if not amount:
            return reply + " How much would you like to borrow? I can compare ways to reduce total interest."
        short, long = rules["min_tenure"], rules["max_tenure"]
        short_emi = calculate_emi(amount, rate, short)
        long_emi = calculate_emi(amount, rate, long)
        saved = long_emi * long - short_emi * short
        return (f"{reply} Over {short} months, the EMI would be ₹{short_emi:,.2f}. "
                f"That saves ₹{saved:,.2f} in interest compared with {long} months at ₹{long_emi:,.2f} per month. "
                "Would you prefer lower total interest or a smaller monthly payment?")

    def counter_offer(self, credit, calculate_emi):
        """Offer revised terms only after an eligible bureau result."""
        reason = credit.get("reason_code")
        if reason not in ("ABOVE_MAXIMUM", "EMI_TOO_HIGH") or credit.get("score", 0) < 700:
            return None
        limit = credit["preapproved_limit"]
        ceiling = limit * 2 if reason == "ABOVE_MAXIMUM" else limit
        amount = min(ceiling, self.supported_products["personal_loan"]["max_amount"])
        months = credit["tenure"]
        if not self.match_product(amount, months):
            return None
        rate = credit["annual_rate"]
        if reason == "EMI_TOO_HIGH":
            salary_ceiling = credit.get("salary_ceiling")
            if salary_ceiling is None:
                return None
            rules = self.supported_products["personal_loan"]
            while months < rules["max_tenure"] and calculate_emi(amount, rate, months) > salary_ceiling:
                months += 1
            if calculate_emi(amount, rate, months) > salary_ceiling:
                low, high = rules["min_amount"], floor(amount)
                while low <= high:
                    middle = (low + high) // 2
                    if calculate_emi(middle, rate, months) <= salary_ceiling:
                        low = middle + 1
                    else:
                        high = middle - 1
                amount = high
                if not self.match_product(amount, months):
                    return None
        emi = calculate_emi(amount, rate, months)
        condition = ("A salary slip is required, and the EMI must fit within half your verified monthly salary."
                     if amount > limit else "This amount is within your pre-approved limit.")
        summary = (f"Your pre-approved limit is ₹{limit:,.0f}. We can review ₹{amount:,.0f} over {months} months "
                   f"at {rate}% p.a., with an estimated EMI of ₹{emi:,.2f}. {condition}")
        options = []
        if amount > limit and self.match_product(limit, months):
            options.append(dict(loan_amount=limit, tenure_months=months, annual_rate=rate,
                                emi=calculate_emi(limit, rate, months), requires_slip=False))
        options.append(dict(loan_amount=amount, tenure_months=months, annual_rate=rate,
                            emi=emi, requires_slip=amount > limit))
        return dict(**options[-1], summary=summary, options=options)

    def explain_products(self) -> Dict[str, Any]:
        products = []
        for name, rules in self.supported_products.items():
            products.append({
                "name": name.replace("_", " ").title(),
                "amount_range": f"₹{rules['min_amount']:,.0f} – ₹{rules['max_amount']:,.0f}",
                "tenure_range": f"{rules['min_tenure']} – {rules['max_tenure']} months",
                "interest_rate": f"{rules.get('interest_rate', 14)}% p.a.",
                "processing_fee": rules.get("processing_fee", "1-2%"),
                "prepayment": rules.get("prepayment", "Allowed after 6 EMIs"),
            })
        logger.info("Product info requested", products_count=len(products))
        return {"status": "OK", "products": products}

    def validate_loan_parameters(self, loan_amount: float, tenure_months: int) -> Dict[str, Any]:
        product = self.match_product(loan_amount, tenure_months)
        if product is None:
            reasons = []
            for _, rules in self.supported_products.items():
                if loan_amount < rules["min_amount"]:
                    reasons.append(f"Minimum loan amount is ₹{rules['min_amount']:,.0f}")
                elif loan_amount > rules["max_amount"]:
                    reasons.append(f"Maximum loan amount is ₹{rules['max_amount']:,.0f}")
                if tenure_months < rules["min_tenure"]:
                    reasons.append(f"Minimum tenure is {rules['min_tenure']} months")
                elif tenure_months > rules["max_tenure"]:
                    reasons.append(f"Maximum tenure is {rules['max_tenure']} months")
            return {"status": "INVALID", "reasons": reasons}
        return {"status": "VALID", "product": product}

    def validate_input(self, loan_amount: float, tenure_months: int, monthly_income: float):
        if loan_amount <= 0:
            raise ValueError("Loan amount must be positive")
        if tenure_months <= 0:
            raise ValueError("Tenure must be positive")
        if monthly_income <= 0:
            raise ValueError("Monthly income must be positive")

    def match_product(self, loan_amount: float, tenure_months: int) -> str | None:
        for product_name, rules in self.supported_products.items():
            if (
                rules["min_amount"] <= loan_amount <= rules["max_amount"]
                and rules["min_tenure"] <= tenure_months <= rules["max_tenure"]
            ):
                return product_name
        return None

    def build_loan_request(
        self,
        loan_amount: float,
        tenure_months: int,
        monthly_income: float,
    ) -> Dict[str, Any]:
        self.validate_input(loan_amount, tenure_months, monthly_income)

        product = self.match_product(loan_amount, tenure_months)

        if product is None:
            logger.info(
                message="No suitable loan product found",
                loan_amount=loan_amount,
                tenure_months=tenure_months
            )

            return {
                "status": "REJECT",
                "reason": "No suitable loan product available"
            }

        return {
            "loan_amount": loan_amount,
            "tenure_months": tenure_months,
            "monthly_income": monthly_income,
            "loan_type": product,
        }

    def process_request(self, loan_amount: float, tenure_months: int, monthly_income: float):
        return self.build_loan_request(loan_amount, tenure_months, monthly_income)

    def pitch_terms(self, loan_amount: float, tenure_months: int, purpose: str | None = None) -> str:
        """Generate a conversational pitch for the given loan terms."""
        product = self.match_product(loan_amount, tenure_months)
        if product is None:
            return "I'm sorry, we don't have a product that fits those parameters."
        rules = self.supported_products[product]
        purpose_text = f" for {purpose}" if purpose else ""
        return (
            f"Great news! We can help with your ₹{loan_amount:,.0f} loan{purpose_text}. "
            f"At {rules['interest_rate']}% p.a. over {tenure_months} months, "
            f"with a processing fee of {rules['processing_fee']}. "
            f"Prepayment is {rules['prepayment'].lower()}."
        )
