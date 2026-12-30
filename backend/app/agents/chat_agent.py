from app.nlp.applicant_slots import applicant_slots, ApplicantSlots, PROMPTS
from app.services.customer_directory import customers_by_pan, simulated_profile, use_profile
from app.services.applications import load_application
import re
from uuid import uuid4
from typing import Dict, Any, List, Literal
from pydantic import BaseModel, Field

from app.nlp.intent_classifier import IntentClassifier, Intent
from app.nlp.entity_extractor import EntityExtractor
from app.core.logger import StructuredLogger
from app.services.privacy import redact
from app.services.repayment_planner import recommend_terms
from app.services.conversation_planner import ConversationPlanner, product_question
from app.services.dialogue_memory import DialogueMemory
from app.services.consultation_dialogue import ConsultationDialogue
from app.nlp.financial_preferences import extract_advisory_inputs

logger = StructuredLogger("ChatAgent")

ChatStage = Literal[
    "CONSULTATION", "COLLECT_PAN", "COLLECT_INCOME", "COLLECT_LOAN", "COLLECT_TENURE",
    "COLLECT_NAME", "COLLECT_PURPOSE", "DRAFT_NAME", "DRAFT_PURPOSE", "DRAFT_PHONE", "DRAFT_ADDRESS", "COLLECT_PHONE",
    "COLLECT_ADDRESS", "PROCESSING", "HUMAN_REVIEW", "AWAITING_SALARY_SLIP",
    "COUNTER_OFFER", "REJECTED_LOW_SCORE", "DONE", "CANCELLED", "CRM_CONFIRM",
]
CHAT_STAGES = set(ChatStage.__args__)


def validate_chat_state(state):
    stage = state.get("stage", "CONSULTATION")
    if stage not in CHAT_STAGES:
        raise ValueError(f"Unknown chat stage: {stage}")
    return state

FIELDS = {
    "pan": ("COLLECT_PAN", "What is your PAN?"),
    "monthly_income": ("COLLECT_INCOME", "What is your monthly income?"),
    "loan_amount": ("COLLECT_LOAN", "How much would you like to borrow?"),
    "tenure_months": ("COLLECT_TENURE", "Which tenure would you like, in months?"),
}
ALIASES = {"pan": "pan", "income": "monthly_income", "salary": "monthly_income",
           "loan amount": "loan_amount", "amount": "loan_amount", "tenure": "tenure_months",
           "duration": "tenure_months", "tenur": "tenure_months"}
ALIASES.update({key: key for key in PROMPTS})
DRAFT_FIELDS = {key: FIELDS[key] for key in ("loan_amount", "monthly_income", "tenure_months", "pan")}
DRAFT_FIELDS.update(PROMPTS)
REQUIRED_PERSONAL_FIELDS = {key: spec for key, spec in DRAFT_FIELDS.items() if key != "purpose"}
EDIT_PROMPT = "What would you like to change — PAN, income, loan amount, or tenure?"
CONFIRM = re.compile(r"(yes|yep|yeah|haan|ok|okay|sure|confirm(?: application)?|proceed)( please)?[.!]?", re.I)
APPLY = re.compile(
    r"(?:please |i (?:want|would like|am ready) to |i[’']d like to |let[’']s )?"
    r"(?:apply(?: for (?:a |the |this )?(?:personal )?loan)?|start (?:my |an? |the |this )?application)"
    r"(?: now)?(?: please)?",
)


CANCEL = re.compile(
    r"(?:please )?(?:cancel(?: (?:my |this |the )?application)?|stop|no(?:,)? thanks|"
    r"i(?:’|')?ve changed my mind)(?: please)?[.!]?", re.I,
)


class ChatState(ApplicantSlots, total=False):
    stage: ChatStage
    journey: Literal["preset", "personal"]
    editing: str
    pan: str
    monthly_income: float
    loan_amount: float
    tenure_months: int
    annual_rate: float
    estimated_emi: float
    comparison_months: list[int]
    comparison_amount: float
    dialogue: dict
    human_confirmed: bool
    submission_key: str
    application_id: str
    profile: dict
    decision: dict


class QuestionTopic(BaseModel):
    topic: Literal["rate", "fees", "emi", "prepayment"]
    confidence: float = Field(strict=True, ge=0, le=1)


class ChatAgent:
    def __init__(self, master_agent, llm_service):
        self.master_agent = master_agent
        self.llm_service = llm_service
        self.intent_classifier = IntentClassifier()
        self.entity_extractor = EntityExtractor()
        self.planner = ConversationPlanner(llm_service)
        self.consultation = ConsultationDialogue(master_agent, llm_service)

    def _answer_question(self, message, history, topic=None, state=None):
        product = self.master_agent.get_product_info()["products"][0]
        answers = {"rate": f"The annual interest rate is {product['interest_rate']}",
                   "fees": f"The processing fee is {product['processing_fee']} of principal.",
                   "emi": "EMI is the monthly payment covering interest and principal.",
                   "prepayment": product["prepayment"]}
        if state and state.get("loan_amount"):
            answers["fees"] = self.consultation._fees(state["loan_amount"])
        if topic == "rate" and re.search(r"\b(?:lower|reduce|discount|negotiate|better|cheaper|less)\b", message, re.I):
            return self.master_agent.sales_agent.discuss_rate(state.get("loan_amount") if state else None,
                                                              self.master_agent.credit_agent.calculate_emi)
        if state and state.get("loan_amount") and state.get("tenure_months"):
            card = self.consultation.repayment_card(state["loan_amount"], state["tenure_months"])
            answers["emi"] = f"Your monthly EMI is ₹{card['emi']:,.2f} over {card['months']} months."
        if topic == "fees" and re.search(r"\b(?:interest rate|annual rate|rate of interest|roi)\b", message, re.I):
            return f"{answers['rate']} {answers['fees']}"
        if topic in answers:
            return answers[topic]
        for topic, pattern in {"rate": "interest|rate", "fees": "fee|charge",
                               "emi": "emi|instalment", "prepayment": "prepay"}.items():
            if re.search(pattern, message, re.I):
                return answers[topic]
        # Model may select an explanation, never supply financial facts or change state.
        try:
            answer = self.llm_service.chat_json(
                workflow="question_topic",
                system_prompt='Return JSON with topic (rate, fees, emi, prepayment) and confidence from 0 to 1.',
                user_message=" ".join(word for word in re.findall(r"[a-z]+", message.lower())
                                      if word in {"payment", "monthly", "cost", "borrow", "early", "repay",
                                                  "interest", "fee", "emi", "charges", "installment", "penalty"}),
                schema=QuestionTopic)
            if answer.confidence >= 0.8:
                return answers[answer.topic]
        except Exception as exc:
            logger.info("llm_fallback", workflow="question_topic", error_type=type(exc).__name__)
        return "I can help with personal-loan options, including interest rates, fees, EMI and prepayment. Which would help?"

    async def handle_message(
        self, message: str, state: ChatState, history: List[Dict] = None
    ) -> Dict[str, Any]:
        state = state if state is not None else {}
        state.setdefault("stage", "CONSULTATION")
        validate_chat_state(state)
        for old, field in (("requested_amount", "loan_amount"), ("requested_tenure", "tenure_months")):
            if old in state:
                state.setdefault(field, state.pop(old))
        history = history or []
        stage = state.get("stage", "COLLECT_PAN")

        required = REQUIRED_PERSONAL_FIELDS if state.get("journey") == "personal" else FIELDS
        if stage in ("COLLECT_PHONE", "COLLECT_ADDRESS", "PROCESSING", "HUMAN_REVIEW"):
            missing = next((step for key, (step, _) in required.items() if not state.get(key)), None)
            if missing:
                DialogueMemory(state).clear_confirmation()
                state["stage"] = stage = missing
        if stage == "COLLECT_ADDRESS" and not state.get("phone"):
            state["stage"] = stage = "COLLECT_PHONE"

        if stage == "AWAITING_SALARY_SLIP" and state.get("application_id"):
            record = load_application(state["application_id"])
            if not record or not record.get("decision"):
                return {"reply": "The saved decision is unavailable. Please retry.", "state": state}
            state["decision"] = record["decision"]
            if record["decision"]["result"]["status"] != "HOLD":
                state["decision"] = record["decision"]
                state["stage"] = stage = "DONE"
                if record["decision"]["stage"] == "SANCTION":
                    state["agents_consulted"] = list(dict.fromkeys(state.get("agents_consulted", []) + ["SANCTION"]))

        # Customer actions are interpreted from their original words.
        state["llm_status"] = "not_called"
        intent, confidence = self.intent_classifier.predict(message)
        state["last_intent"] = {"intent": intent.value, "confidence": round(confidence, 3)}

        logger.info(
            message="NLP analysis",
            stage=stage,
            intent=intent.value,
            confidence=round(confidence, 3),
        )


        # =====================================================
        # GLOBAL INTENTS (handle regardless of stage)
        # =====================================================

        if CANCEL.fullmatch(message.strip()) and stage not in ("DONE", "COUNTER_OFFER"):
            from app.services.applications import cancel_pending
            if state.get("application_id"):
                outcome = cancel_pending(state["application_id"])
                if outcome and outcome["result"]["status"] != "CANCELLED":
                    state.update(stage="DONE", decision=outcome)
                    return self._render_decision("", state, Intent.OUT_OF_SCOPE, history)
            state.clear()
            state["stage"] = "CANCELLED"
            return {"reply": "Your application is closed. You can start a new chat whenever you wish.", "state": state}
        if stage == "CANCELLED" and message.strip().lower() in ("apply", "new application", "start again", "start new application"):
            state.clear()
            state["submission_key"] = str(uuid4())
            state["stage"] = "CONSULTATION"
            return await self._draft("hello", state, Intent.GREETING, [])
        if stage == "CANCELLED":
            return {"reply": "This application is closed. Select New Chat to start again.", "state": state}

        # Resume sessions created while the previous CRM confirmation flow was deployed.
        if stage == "CRM_CONFIRM":
            crm = state.pop("crm_profile", {}) if message.strip().lower() in ("yes", "no") else None
            if crm is None:
                return {"reply": "Are those registered details current? Please answer yes or no.", "state": state}
            if message.strip().lower() == "yes":
                state.update(phone=crm.get("phone"), address=crm.get("address"))
            else:
                for key in ("pan", "phone", "address"):
                    state.pop(key, None)
            state["stage"] = "COLLECT_PAN"
            return await self._draft("", state, Intent.OUT_OF_SCOPE, history)
        if stage == "REJECTED_LOW_SCORE" and state.get("decision"):
            state["stage"] = stage = "DONE"
        topic = product_question(message.lower())
        if stage in ("AWAITING_SALARY_SLIP", "DONE") and state.get("decision"):
            result = state["decision"]["result"]
            if re.search(r"\b(?:my (?:monthly )?emi|monthly (?:instalment|payment)|pay (?:each month|monthly|per month))\b", message, re.I):
                emi = result.get("approved_emi", result.get("emi"))
                if emi is not None:
                    reply = f"Your monthly EMI is ₹{emi:,.2f}."
                    if stage == "AWAITING_SALARY_SLIP":
                        reply += " Please upload the sample salary slip to continue."
                    return {"reply": reply, "state": state, "decision": state["decision"]}
            if topic and stage == "DONE":
                return {"reply": self._answer_question(message, history, topic, state), "state": state}
        if topic and stage in ("COLLECT_PHONE", "COLLECT_ADDRESS", "AWAITING_SALARY_SLIP"):
            reply = self._answer_question(message, history, topic, state)
            if stage == "AWAITING_SALARY_SLIP":
                reply += " Your application is still waiting for the sample salary slip."
            elif state.get("confirm_crm"):
                reply += " Are your registered contact details still current?"
            else:
                reply += " " + ("What is the registered address?" if stage == "COLLECT_ADDRESS" else "What is the registered phone?")
            return {"reply": reply, "state": state, "structured_reply": True}
        if stage == "COLLECT_PHONE" and state.get("confirm_crm"):
            words = message.strip().lower().rstrip(".!")
            if words in ("yes", "correct", "still current", "confirm details", "yes, both are current", "both are current"):
                record = self.master_agent.kyc_agent.lookup_customer(state.get("pan", ""))
                if record["status"] == "FOUND" and DialogueMemory(state).confirmed():
                    state.pop("confirm_crm", None)
                    state.update(phone=record["phone"], address=record["address"], stage="PROCESSING")
                    return await self._process_application(state, history)
            if words in ("no", "incorrect", "changed"):
                state.pop("confirm_crm", None)
                return {"reply": "Please enter the phone number registered to your profile.", "state": state}
        if stage in ("COLLECT_PHONE", "COLLECT_ADDRESS") and re.match(r"^(change|edit|update)\b", message.strip(), re.I):
            DialogueMemory(state).clear_confirmation()
            state["stage"] = "HUMAN_REVIEW"
            return await self._draft(message, state, intent, history)

        if stage == "COLLECT_PHONE" and intent != Intent.ASK_QUESTION and "?" not in message:
            digits = re.sub(r"[\s()-]", "", message).removeprefix("+91")
            if not (digits.isdigit() and len(digits) == 10):
                return {"reply": "Please enter the 10-digit phone number registered to your profile.", "state": state}
            state.pop("confirm_crm", None)
            state.update(phone=digits, stage="COLLECT_ADDRESS")
            return {"reply": "What street address is registered on that profile?", "state": state}

        if stage == "COLLECT_ADDRESS" and intent != Intent.ASK_QUESTION and "?" not in message:
            if not await self.master_agent.kyc_agent.verify_contact(state["pan"], state["phone"], message):
                state.update(stage="COLLECT_PHONE")
                return {"reply": "Those details don’t match your profile. Let's try your registered phone again.", "state": state}
            state.update(address=message.strip(), stage="PROCESSING")
            return await self._process_application(state, history)

        if stage in {value[0] for value in DRAFT_FIELDS.values()} | {"CONSULTATION", "HUMAN_REVIEW"}:
            words = message.strip().lower().rstrip(".!")
            control = (APPLY.fullmatch(words) or CONFIRM.fullmatch(words)
                       or re.fullmatch(r"\d+\s*months?", words)
                       or re.fullmatch(r"(?:emi budget|my monthly income is)\s+\d+(?:\.\d+)?", words)
                       or words in ("resume", "sample customers", "demo customers", "help me decide", "compare options",
                                    "loan amount", "monthly income", "emi budget") or not words)
            plan = None
            if (stage in ("CONSULTATION", "HUMAN_REVIEW", "COLLECT_LOAN", "COLLECT_INCOME", "COLLECT_TENURE")
                    and not control and not product_question(words) and state.get("editing") not in ("pan", "phone", "address", "name", "purpose")):
                plan = self.planner.plan(message, state, history)
                state.setdefault("dialogue", {})["last_plan"] = (
                    {"source": "gemini", "intent": plan.intent, "confidence": plan.confidence}
                    if plan else {"source": "local", "intent": intent.value})
            return await self._draft(message, state, intent, history, plan)

        if stage == "AWAITING_SALARY_SLIP":
            if re.match(r"^(?:change|edit|update|revise)\b", message.strip(), re.I):
                return {"reply": "Your application is waiting for a salary slip. To change the terms, say ‘cancel’ and start a new application.",
                        "state": state, "decision": state["decision"]}
            if not state.get("decision"):
                return {"reply": "The saved decision is unavailable. Please retry.", "state": state}
            decision = state["decision"]
            return {"reply": decision["result"]["reason"] + " Download the sample salary slip below, then upload it here. I’ll check whether the monthly EMI fits within half your verified salary. You can also cancel to change your terms.",
                    "state": state, "decision": decision}

        if stage in ("COLLECT_ADDRESS", "COLLECT_PHONE"):
            return {"reply": self._answer_question(message, history, state=state) + " " +
                    ("What is the registered address?" if stage == "COLLECT_ADDRESS" else "What is the registered phone?"),
                    "state": state}

        # =====================================================
        # DONE — render final decision
        # =====================================================
        if stage in ("DONE", "COUNTER_OFFER") and "decision" in state:
            return self._render_decision(message, state, intent, history)

        if stage == "PROCESSING":
            return await self._process_application(state, history)

        # =====================================================
        # FALLBACK
        # =====================================================
        return {"reply": "I could not restore that step. Your details are saved.", "state": state}

    def _render_decision(self, message, state, intent, history):
        decision = state["decision"]
        result = decision.get("result", {})
        followup = message.lower().strip().rstrip(".!?")
        if (result.get("reason_code") == "LOW_SCORE" and
                re.search(r"\b(?:what|how|next|options|do|try|help)\b", followup)):
            return {"reply": ("This offer requires a simulated credit score of at least 700, so changing the amount "
                              "or uploading a salary slip won’t change this decision. You can still compare a "
                              "different loan plan, or start a fresh application with another eligible profile."),
                    "state": state, "decision": decision}

        offer = decision.get("counter_offer") or self.master_agent.sales_agent.counter_offer(
            result, self.master_agent.credit_agent.calculate_emi)
        if offer and not state.get("offer_declined"):
            decision["counter_offer"] = offer
            state["stage"] = "COUNTER_OFFER"
            return self._discuss_offer(message, state, offer, history)
        if message.strip():
            words = message.lower().strip().rstrip(".!")
            if words in ("ok", "okay", "thanks", "thank you"):
                reply = "You're welcome. Your application outcome is saved here."
            elif intent == Intent.ASK_QUESTION and re.search(r"interest|fees?|prepay|instalment", words):
                reply = self._answer_question(message, history, state=state)
            elif result.get("reason_code") == "LOW_SCORE":
                reply = ("This offer requires a simulated credit score of at least 700. A smaller amount or salary "
                         "slip won’t change the score check. I can still explain the requirement or help compare "
                         "repayments for another plan.")
            elif result.get("status") == "SANCTIONED":
                reply = ("Select New Chat to explore a new loan." if re.search(r"\b(?:new|another) loan\b", words)
                         else "Your sanction letter and confirmed repayment terms are available below.")
            else:
                reply = result.get("reason", "This application is closed.") + " You can start a new chat to explore different terms."
            return {"reply": reply, "state": state, "decision": decision}

        if decision.get("stage") == "SANCTION" and result.get("status") == "SANCTIONED":
            terms = result["terms"]
            reply = (
                f"Your application is approved for ₹{terms['loan_amount']:,.0f} over {terms['tenure_months']} months. "
                f"Your monthly EMI is ₹{result['approved_emi']:,.2f} at {terms['interest_rate']}% p.a."
            )
            return {
                "reply": reply,
                "state": state,
                "decision": decision,
                "sanction_letter_url": result.get("document", {}).get("download_url"),
            }

        reply = "We couldn’t approve these terms. " + result.get("reason", "The application did not meet this product’s requirements.")
        return {"reply": reply, "state": state, "decision": decision}


    async def _process_application(self, state, history):
        if not DialogueMemory(state).confirmed():
            state["stage"] = "HUMAN_REVIEW"
            return self._show_review_summary(state, history)

        try:
            decision = await self.master_agent.process_loan_application(
                request_key=state.setdefault("submission_key", str(uuid4())),
                phone=state.get("phone", ""), address=state.get("address", ""), purpose=state.get("purpose"),
                pan=state["pan"], loan_amount=state["loan_amount"],
                monthly_income=state["monthly_income"], tenure_months=state["tenure_months"],
            )
            state["application_id"] = decision["application_id"]
            state["decision"] = decision
            state["agents_consulted"] = decision.get("trace", [])
            if decision["result"].get("status") == "HOLD":
                state["stage"] = "AWAITING_SALARY_SLIP"
                return {"reply": decision["result"]["reason"], "state": state, "decision": decision}
            state["stage"] = "DONE"
        except Exception:
            state["stage"] = "HUMAN_REVIEW"
            DialogueMemory(state).clear_confirmation()
            return {"reply": "Processing was interrupted. Your terms are saved. Confirm again to retry.", "state": state}

        return self._render_decision("", state, Intent.OUT_OF_SCOPE, history)


    def _discuss_offer(self, message, state, offer, history):
        decision = state["decision"]
        credit = decision["result"]
        limit = credit["preapproved_limit"]
        amount, months = offer["loan_amount"], offer["tenure_months"]
        words = message.strip().lower().rstrip(".!")
        if words in ("no", "decline") or CANCEL.fullmatch(message.strip()):
            state.update(stage="DONE", offer_declined=True)
            return {"reply": "Understood. I’ll leave the original application closed.", "state": state}
        terms = self.entity_extractor.extract(message)
        if topic := product_question(words):
            reply = self._answer_question(message, history, topic, offer)
            return {"reply": reply + " Would you like to review the revised terms?", "state": state, "decision": decision}
        if ("?" in words or words.startswith(("what if", "how much", "can i"))) and (terms.amount or terms.tenure_months):
            principal = terms.amount or amount
            duration = terms.tenure_months or months
            check = self.master_agent.validate_loan_params(principal, duration)
            if check["status"] != "VALID":
                reply = " ".join(check["reasons"])
            elif principal > offer["loan_amount"]:
                reply = f"The maximum revised amount is ₹{offer['loan_amount']:,.0f}."
            else:
                reply = self.consultation._quote(principal, duration) + " Your current offer is unchanged."
            return {"reply": reply, "state": state, "decision": decision}
        requested = terms.amount is not None and not ("?" in words or words.startswith(("what", "how", "why", "can")))
        if requested or words in ("yes", "accept", "accept offer", "review revised terms", "use pre-approved limit"):
            if requested:
                amount = terms.amount
                months = terms.tenure_months or months
                check = self.master_agent.validate_loan_params(amount, months)
                if terms.raw_matches.get("ambiguous") or terms.raw_matches.get("fractional_months"):
                    return {"reply": "Please specify one amount and one whole-month tenure.", "state": state}
                if check["status"] != "VALID" or amount > offer["loan_amount"]:
                    return {"reply": f"Please choose a supported amount up to ₹{offer['loan_amount']:,.0f} and a tenure from 6 to 60 months.", "state": state}
                salary_ceiling = credit.get("salary_ceiling")
                if salary_ceiling is not None:
                    emi = self.master_agent.credit_agent.calculate_emi(amount, credit["annual_rate"], months)
                    if emi > salary_ceiling:
                        return {"reply": "The EMI is still above half your verified salary. Try a smaller amount or longer term.", "state": state}
            if words == "use pre-approved limit":
                amount = min(limit, amount)
                if self.master_agent.validate_loan_params(amount, months)["status"] != "VALID":
                    return {"reply": "That amount is outside the available product range.", "state": state}
            if decision.get("events") and len(state.get("previous_events", [])) == len(state.get("previous_trace", [])):
                state["previous_events"] = [*state.get("previous_events", []), *decision["events"],
                                            {"step": "REVISED_TERMS", "status": "REOPENED"}]
            state["previous_trace"] = [*state.get("previous_trace", []), *decision.get("trace", []), "REVISED_TERMS"]
            state["previous_checks"] = [*state.get("previous_checks", []), *decision.get("checks", [])]
            for key in ("decision", "application_id", "human_confirmed", "submission_key", "offer_declined"):
                state.pop(key, None)
            state.update(loan_amount=amount, tenure_months=months, stage="HUMAN_REVIEW")
            return self._show_review_summary(state, history)
        if words and any(term in words for term in ("what should", "what now", "next", "how", "approved", "why")):
            if offer["requires_slip"]:
                reply = (f"You can request up to ₹{limit:,.0f} within your existing offer, or review "
                         f"₹{amount:,.0f} with a salary slip. For the larger option the EMI must fit within half "
                         "your verified salary. Which option would you like to review?")
            else:
                reply = f"A smaller request of ₹{amount:,.0f} is within your existing offer. Shall we review those terms?"
        elif words in ("ok", "okay", "thanks", "thank you"):
            reply = "Take your time. Say ‘review revised terms’ to see the smaller loan before deciding."
        else:
            prefix = ("The requested amount is above twice your pre-approved limit." if credit["reason_code"] == "ABOVE_MAXIMUM"
                      else "The EMI on the original terms exceeds half your verified salary.")
            summary = offer.get("summary") or self.master_agent.sales_agent.counter_offer(
                credit, self.master_agent.credit_agent.calculate_emi)["summary"]
            question = ("Would either amount cover what you need, or would you like to explore different terms?"
                        if offer["requires_slip"] else "Would the smaller amount cover what you need?")
            reply = f"{prefix} {summary} {question}"
        return {"reply": reply, "state": state, "decision": decision}

    def repayment_card(self, amount, months):
        return self.consultation.repayment_card(amount, months)

    def resume_optional_purpose(self, state):
        if state.get("stage") != "COLLECT_PURPOSE" or state.get("editing") == "purpose":
            return None
        for key, (stage, prompt) in REQUIRED_PERSONAL_FIELDS.items():
            if not state.get(key):
                state["stage"] = stage
                return prompt
        state["stage"] = "HUMAN_REVIEW"
        return self._show_review_summary(state, [])["reply"]

    def _show_review_summary(self, state, history):
        if conflict := self.consultation.check_budget(state):
            return conflict
        self.consultation._update_estimate(state)
        amount, months = state["loan_amount"], state["tenure_months"]
        pan = state["pan"]
        rules = self.master_agent.sales_agent.supported_products["personal_loan"]
        emi = state["estimated_emi"]
        total = round(emi * months, 2)
        customer = customers_by_pan().get(pan)
        state["application_review"] = {
            "amount": amount, "months": months, "emi": emi, "rate": state["annual_rate"],
            "target_emi": state.get("target_emi"),
            "income": state["monthly_income"], "emi_ratio": emi / state["monthly_income"],
            "total": total, "interest": round(total - amount, 2),
            "fee_min": round(amount * rules["fee_min_pct"] / 100, 2),
            "fee_max": round(amount * rules["fee_max_pct"] / 100, 2),
            "purpose": state.get("purpose"), "name": state.get("name"),
            "masked_pan": f"{pan[:2]}•••••••{pan[-1]}",
            "phone_ending": state["phone"][-4:] if state.get("phone") else None,
            "location": customer.city if customer else None,
        }
        DialogueMemory(state).review_shown()
        return {"reply": (
            f"Application Summary — Please Review\nPAN: {pan[:2]}*******{pan[-1]}\n"
            f"Monthly income: ₹{state['monthly_income']:,.0f}\nLoan amount: ₹{amount:,.0f}\n"
            + (f"EMI budget: ₹{state['target_emi']:,.2f}\n" if state.get("target_emi") else "")
            + ("You chose to keep an EMI above your budget.\n" if state.get("budget_override") else "")
            + (f"Name: {state['name']}\n" if state.get("name") else "")
            + (f"Phone ending: {state['phone'][-4:]}\n" if state.get("phone") else "")
            + (f"Address: {state['address']}\n" if state.get("address") else "")
            + (f"Purpose: {state['purpose']}\n" if state.get("purpose") else "")
            + self.consultation._quote(amount, months, state["monthly_income"]) + "\n" + self.consultation._fees(amount)
            + "\nConfirm these terms with ‘yes’, or say what you would like to change."), "state": state}

    async def _draft(self, message, state, intent, history, plan=None):
        """Execute a bounded sequence of a volunteered detail and a question."""
        split = re.split(r"(?:[.;,]\s*|\s+and\s+)(?=(?:what|how|can i|is there|do you|tell me|show me|explain)\b)",
                         message.strip(), maxsplit=1, flags=re.I)
        # A budget question qualifies the amount in the same turn. Plan once so
        # the customer sees only affordable quotes and a single next question.
        if len(split) == 2 and state["stage"] == "CONSULTATION":
            advisory = extract_advisory_inputs(split[1])
            if advisory.target_emi is not None or advisory.existing_obligations is not None:
                return await self._draft_turn(message, state, intent, history, plan)
        if (len(split) == 2 and re.search(r"\b(?:income|salary|earn|loan|borrow|need|name|address|phone|purpose|amount|tenure|make|increase|reduce|change|set)\b", split[0], re.I)
                and not re.search(r"\b(?:confirm|apply|yes|cancel)\b", split[0], re.I)):
            statement_intent, _ = self.intent_classifier.predict(split[0])
            collected = await self._draft_turn(split[0], state, statement_intent, history)
            if state.get("stage") in {step for step, _ in DRAFT_FIELDS.values()} | {"CONSULTATION", "HUMAN_REVIEW"}:
                answer = await self._draft_turn(split[1], state, Intent.ASK_QUESTION, history)
                if answer.get("repayment_cards"):
                    return answer
                if answer["reply"] in collected["reply"]:
                    return collected
                return dict(answer, reply=answer["reply"] + "\n\n" + collected["reply"],
                            repayment_cards=answer.get("repayment_cards") or collected.get("repayment_cards", []),
                            structured_reply=True)
            return collected
        return await self._draft_turn(message, state, intent, history, plan)

    async def _draft_turn(self, message, state, intent, history, plan=None):
        def respond(reply):
            return {"reply": reply, "state": state}

        stage = state["stage"]
        memory = DialogueMemory(state)
        pending_action = memory.pending
        pending = state.get("editing")
        context = DRAFT_FIELDS[pending][0] if pending in DRAFT_FIELDS else stage
        words = message.strip().lower().rstrip(".!")
        if (stage == "CONSULTATION" and not words.startswith(("what if", "suppose", "imagine"))
                and "?" not in words and re.search(r"\bcar\b", words)):
            state["purpose"] = "car"
        if (stage == "CONSULTATION" and not pending and pending_action != "budget" and not state.get("loan_amount")
                and re.fullmatch(r"(?:₹|rs\.?\s*)?\s*\d+(?:k|l)?", words)):
            possible = self.entity_extractor.extract(message).amount
            minimum = self.master_agent.sales_agent.supported_products["personal_loan"]["min_amount"]
            if possible is not None and possible < minimum:
                memory.remember_amount(possible)
                return respond(f"Do you mean a loan amount of ₹{possible:,.0f}, your monthly income, or your EMI budget? "
                               f"Our minimum loan amount is ₹{minimum:,.0f}.")
        field = ALIASES.get(re.sub(r"^(?:change|edit|update) (?:my |the )?", "", words))
        if stage == "CONSULTATION" and words in ("use a demo customer", "demo customers", "sample customers"):
            return respond("Choose a sample customer by typing their ID. " +
                           ", ".join(f"{r.customer_id} ({r.name})" for r in customers_by_pan().values()))
        if stage == "CONSULTATION" and re.fullmatch(r"(?:use demo )?c\d{3}", words):
            record = next((r for r in customers_by_pan().values() if r.customer_id.lower() == words[-4:]), None)
            if not record:
                return respond("Type ‘sample customers’ to see the available profiles.")
            state.update(pan=record.pan, journey="preset", stage="COLLECT_INCOME")
            stage = state["stage"]
            message = words = ""
        if stage == "CONSULTATION" and not state.get("purpose"):
            purpose_only = state.get("discovery_asked") and not any(ch.isdigit() for ch in words) and "?" not in words
            if purpose_only or re.search(r"\bfor (?:my |a |an )?(?:education|wedding|marriage|renovation|medical|debt consolidation|course fees)\b", words):
                focus = self.master_agent.sales_agent.discovery_focus(words, self.llm_service)
                if focus != "general":
                    state["sales_focus"] = focus
                    state["purpose"] = focus
                state["discovery_completed"] = True
        topic = product_question(words) or (plan.topic if plan and plan.intent == "question" else None)
        question = "?" in words or "compare" in words or words.startswith(("what if", "what about", "suppose", "can i afford"))
        question = question or bool(plan and plan.intent in ("compare", "question"))
        hypothetical = words.startswith(("what if", "suppose", "imagine")) or bool(plan and plan.hypothetical)
        advisory = extract_advisory_inputs(message, pending_action if stage == "CONSULTATION" else None)
        budget = advisory.target_emi
        obligations = advisory.existing_obligations
        detail_slot = next((k for k, (step, _) in PROMPTS.items() if step == stage), None)
        try:
            details, terms = applicant_slots(advisory.terms, None if question or field else pending or detail_slot)
        except ValueError as error:
            return respond(str(error))
        comparison_tenures = []
        if question:
            pair = re.search(r"\b(\d+)\s*(?:months?\s*)?(?:or|and|vs\.?|versus)\s*(\d+)\s*months?\b", terms, re.I)
            if pair:
                comparison_tenures = [int(pair[1]), int(pair[2])]
                terms = terms[:pair.start()] + terms[pair.end():]
        selected_quote_amount = None
        if stage == "CONSULTATION" and state.get("comparison_months") and not pending:
            if words in ("the cheaper one", "go with the cheaper one", "cheaper one"):
                return respond("Do you mean the lowest monthly EMI or the lowest total interest?")
            preference = {"first one": "first", "the first one": "first", "second one": "second",
                          "the second one": "second", "the latter": "last", "last one": "last",
                          "lowest emi": "lowest_emi", "lowest interest": "lowest_interest"}.get(words)
            if not preference and plan and plan.intent == "select" and not question:
                preference = plan.quote_preference
            if preference or (pending_action == "quote" and CONFIRM.fullmatch(words)):
                choices = state["comparison_months"]
                options = {"first": choices[0], "second": choices[1] if len(choices) > 1 else None,
                           "last": choices[-1], "lowest_emi": max(choices), "lowest_interest": min(choices)}
                chosen = options.get(preference or "first")
                if chosen is not None:
                    terms = f"{chosen} months"
                    selected_quote_amount = state.get("comparison_amount")
                    question = False
                    memory.ask(None)
                else:
                    return respond("Which of the displayed repayment options would you like to select?")
            elif words.isdigit() and int(words) <= 120:
                context = "COLLECT_TENURE"
                if int(words) in state["comparison_months"]:
                    selected_quote_amount = state.get("comparison_amount")
            elif (match := re.fullmatch(r"(\d+)\s*months?", words)) and int(match[1]) in state["comparison_months"]:
                selected_quote_amount = state.get("comparison_amount")
        e = self.entity_extractor.extract(terms, context.lower())
        updates = {k: v for k, v in dict(pan=e.pan, monthly_income=e.income, loan_amount=e.amount,
                                         tenure_months=e.tenure_months).items() if v is not None}
        if selected_quote_amount is not None:
            updates["loan_amount"] = selected_quote_amount
        updates.update(details)
        if plan and stage == "CONSULTATION" and plan.purpose and not hypothetical:
            updates.setdefault("purpose", plan.purpose)
        if pending_action == "clarify_amount" and memory.ambiguous_amount is not None:
            role = {"salary": "monthly_income", "income": "monthly_income", "monthly income": "monthly_income",
                    "loan amount": "loan_amount", "amount": "loan_amount", "emi budget": "target_emi",
                    "budget": "target_emi", "emi": "target_emi"}.get(words)
            if role:
                if role == "target_emi":
                    budget = memory.ambiguous_amount
                else:
                    updates[role] = memory.ambiguous_amount
                memory.ask(None)
                field = None
        if (stage == "CONSULTATION" and plan and plan.money_role and (e.amount is None) != (e.income is None)
                and not re.search(r"\b(?:loan|amount|borrow|need|salary|income|earn)\b", terms, re.I)):
            role = plan.money_role
            value = updates.pop("loan_amount", None) if e.amount is not None else updates.pop("monthly_income", None)
            if role == "target_emi":
                budget = value
            elif role == "existing_obligations":
                obligations = value
            else:
                updates[role] = value
        previous_field = (plan.restore_field if plan and plan.intent == "restore" else None)
        if re.search(r"\b(?:previous|original|undo|go back|restore)\b", words):
            previous_field = next((key for label, key in (("amount", "loan_amount"), ("tenure", "tenure_months"),
                                   ("income", "monthly_income"), ("salary", "monthly_income")) if label in words),
                                  previous_field)
        undo_revision = False
        if previous_field and not hypothetical:
            previous = state.get("previous", {}).get(previous_field)
            if previous is None:
                return respond("I do not have a previous value for that field yet.")
            updates = {previous_field: previous}
            question = False
        elif not hypothetical and (re.fullmatch(r"(?:undo|revert)(?: (?:my |the )?(?:last change|last edit|that))?", words)
                                   or (plan and plan.intent == "restore")):
            updates = memory.last_revision()
            if not updates:
                return respond("There is no previous set of loan terms to restore yet.")
            undo_revision = True
            question = False
        if budget is not None and not 0 < budget <= 1e10:
            return respond("Please provide a positive monthly payment budget up to ₹10 billion.")
        if obligations is not None and not 0 <= obligations <= 1e10:
            return respond("Please provide monthly obligations from zero to ₹10 billion.")
        if stage == "COLLECT_PAN" and not e.pan:
            digits = details.get("phone") or message.strip()
            crm = self.master_agent.kyc_agent.lookup_customer(digits) if re.fullmatch(r"(?:\+91)?[\d -]{10,14}", digits) else None
            if crm and crm["status"] == "FOUND":
                updates = {**details, "pan": crm["pan"]}
                updates.pop("phone", None)
        if e.raw_matches.get("fractional_months"):
            return respond(f"That comes to {e.raw_matches['fractional_months']} months. Please choose a whole number of months between 6 and 60.")
        if e.raw_matches.get("ambiguous"):
            return respond("I heard two values for the same field. Which one should I use?")
        if "monthly_income" in updates and not 0 < updates["monthly_income"] <= 1e10:
            return respond("Please supply a positive monthly income up to ₹10 billion.")
        applying = bool(APPLY.fullmatch(words))
        wants_help = (words in ("help me decide", "lower monthly emi", "shorter repayment period")
                      or bool(plan and plan.intent == "recommend"))
        if words in ("yes", "proceed") and stage == "CONSULTATION" and pending_action == "application":
            applying = True
        if plan and plan.intent == "clarify" and not (updates or applying or pending or field or budget):
            return respond("Could you clarify what you would like to change or compare?")
        if plan and not (updates or applying or pending or field or wants_help or budget):
            if plan.intent == "greeting":
                intent = Intent.GREETING
        if topic and not (updates.keys() - {"purpose"}) and budget is None and obligations is None and not hypothetical:
            answer = self._answer_question(message, history, topic, state)
            if pending_action == "application":
                answer += " Would you like to apply with the selected terms?"
            return dict(respond(answer), structured_reply=True)
        if pending_action == "application" and not applying:
            memory.ask(None)
        if stage == "CONSULTATION" and not hypothetical and not comparison_tenures and budget is not None:
            question = False
            wants_help = not e.tenure_months
        if (stage == "CONSULTATION" and not hypothetical and not comparison_tenures
                and not e.tenure_months and not topic and obligations is not None):
            question = False
            wants_help = True
        if (question and not (wants_help and not hypothetical and not comparison_tenures
                               and not e.tenure_months and not topic)) or (intent == Intent.ASK_QUESTION and not (field or updates or wants_help or budget)):
            amount = updates.get("loan_amount", state.get("loan_amount") or state.get("consultation", {}).get("loan_amount"))
            income = updates.get("monthly_income", state.get("monthly_income") or state.get("consultation", {}).get("monthly_income"))
            if amount and (comparison_tenures or e.tenure_months is not None or hypothetical
                           or (plan and plan.intent == "compare") or re.search(r"afford|repay|compare|what if|emi", words)):
                rules = self.master_agent.sales_agent.supported_products["personal_loan"]
                recommendation = recommend_terms(
                    amount=amount, rules=rules, calculate_emi=self.master_agent.credit_agent.calculate_emi,
                    target_emi=budget if budget is not None else state.get("target_emi"),
                    income=income, existing_obligations=obligations if obligations is not None else state.get("existing_obligations", 0),
                    preferred_months=state.get("tenure_months"))
                baseline = [state["tenure_months"]] if state.get("tenure_months") and not hypothetical else []
                choices = comparison_tenures or ([e.tenure_months] if e.tenure_months is not None
                                                 else sorted(set([*baseline, *recommendation.months])))
                cost_comparison = bool(re.search(r"\b(?:extra interest|interest difference|difference in interest|how much.*interest.*compar|save.*interest|total interest.*versus)\b", words))
                if cost_comparison and len(choices) == 1:
                    previous = state.get("comparison_months", [])
                    candidates = [previous[0]] if len(previous) == 1 else []
                    candidates.append(state.get("tenure_months"))
                    reference = next((n for n in candidates if n and n != choices[0]), None)
                    if reference and reference != choices[0]:
                        choices = sorted({reference, choices[0]})
                    else:
                        return respond("Which other repayment term would you like to compare the interest with?")
                for n in choices:
                    check = self.master_agent.validate_loan_params(amount, n)
                    if check["status"] == "INVALID":
                        return respond(" ".join(check["reasons"]))
                intro = self.master_agent.sales_agent.comparison_intro(
                    state.get("purpose") or state.get("sales_focus"))
                cards = [self.consultation.repayment_card(amount, n) for n in choices]
                comparison = intro + "\n".join(self.consultation._describe_quote(card, income) for card in cards)
                if cost_comparison:
                    comparison += "\n" + self.consultation.compare_costs(cards)
                if stage == "CONSULTATION":
                    if not hypothetical:
                        state.setdefault("loan_amount", amount)
                        if income:
                            state.setdefault("monthly_income", income)
                        if budget is not None:
                            state["target_emi"] = budget
                        if obligations is not None:
                            state["existing_obligations"] = obligations
                    memory.remember_quotes(amount, choices)
                    memory.ask("quote" if len(choices) == 1 else None)
                    prompt = (" Say ‘first one’ to use this quote, or give the amount and tenure you prefer."
                              if len(choices) == 1 else " Which terms would you like to use?")
                    return dict(respond(comparison + "\n" + self.consultation._fees(amount) + prompt),
                                repayment_cards=cards, structured_reply=cost_comparison)
                return dict(respond(comparison + " Your application terms are unchanged."),
                            repayment_cards=cards, structured_reply=cost_comparison)
            if stage == "CONSULTATION" and "afford" in words and income and not hypothetical:
                state.setdefault("monthly_income", income)
                return respond("I can compare repayments against your stated income. How much would you like to borrow?")
            answer = self._answer_question(message, history, topic, state)
            return dict(respond(answer + (" " + DRAFT_FIELDS[pending][1] if pending in DRAFT_FIELDS else "")),
                        structured_reply=True)
        if words == "apply" and state.get("consultation"):
            updates.update({k: v for k, v in state.pop("consultation").items() if v is not None})
        if stage == "HUMAN_REVIEW" and not pending and words.isdigit():
            return respond("Which field is that number for — tenure, income, or loan amount?")
        if re.search(r"\bpan\s+(?:is|to)\b", words) and not e.pan:
            return respond("Please enter your PAN as five letters, four digits and one letter.")
        if field:
            state["editing"] = field
            old = state.get(field)
            if field in ("phone", "name", "address"):
                old = None
            if field == "pan" and old:
                old = old[:2] + "*******" + old[-1]
            if field == "tenure_months" and old:
                old = f"{old} months"
            return respond((f"Your current {field.replace('_months', '').replace('_', ' ')} is {old}. " if old else "") +
                           "What would you like to change it to?")
        if words in ("resume", "keep current terms", "never mind"):
            state.pop("editing", None)
            pending = None
        if words in ("change it", "edit", "edit details") or (stage == "HUMAN_REVIEW" and words in ("no", "nope", "nah")):
            state["editing"] = "choose"
            return respond(EDIT_PROMPT + (" You can also edit name, purpose, phone or address." if state.get("journey") == "personal" else ""))
        if words == "the previous one":
            if pending in DRAFT_FIELDS and pending in state.get("previous", {}):
                updates = {pending: state["previous"][pending]}
            else:
                return respond("Which previous value do you mean — income, loan amount or tenure?")
        if (stage == "COLLECT_PAN" or pending == "pan") and not updates:
            return respond("PAN must be five letters, four digits, then one letter. For example, ABCDE1234F.")
        if pending in DRAFT_FIELDS and len(updates) == 1 and pending not in updates:
            return respond(DRAFT_FIELDS[pending][1])
        if pending in DRAFT_FIELDS and not updates:
            return respond(DRAFT_FIELDS[pending][1])
        if pending == "pan" and not e.pan:
            return respond("Please enter your PAN with five letters, four digits and one letter.")
        if stage == "HUMAN_REVIEW" and not pending and CONFIRM.fullmatch(words):
            if conflict := self.consultation.check_budget(state):
                return conflict
            if not memory.confirm_review():
                return self._show_review_summary(state, history)
            state["stage"] = "COLLECT_PHONE"
            if state.get("journey") == "personal":
                if state["pan"] in customers_by_pan():
                    state.update(journey="preset", stage="PROCESSING")
                    return await self._process_application(state, history)
                profile = simulated_profile(**{key: state[key] for key in ("pan", "name", "phone", "address")})
                state.update(profile=profile.model_dump(), stage="PROCESSING")
                with use_profile(state["profile"]):
                    return await self._process_application(state, history)
            if state.get("phone") and state.get("address"):
                state["stage"] = "PROCESSING"
                return await self._process_application(state, history)
            crm = self.master_agent.kyc_agent.lookup_customer(state["pan"])
            if crm["status"] == "FOUND" and crm["city"]:
                state["confirm_crm"] = True
                return respond(f"{crm['name'].split()[0]}, your registered phone ends in {crm['phone'][-4:]} "
                               f"and your address is in {crm['city']}. Are both still current?")
            return respond("What phone number is registered to your profile?")
        if intent == Intent.FRUSTRATED and not updates:
            return respond("I understand this is frustrating. Your details are saved. How can I help?")
        if not updates and stage == "CONSULTATION" and intent == Intent.GREETING:
            campaign = state.get("campaign")
            context = f" for {campaign}" if campaign else ""
            if state.get("loan_amount"):
                return dict(respond("Welcome back! Your repayment options are saved. Would you like to compare terms or apply?"),
                            structured_reply=True)
            state["discovery_asked"] = True
            if campaign and campaign != "personal loan":
                return dict(respond(f"Welcome! I can help compare personal loan repayments{context}. How much would you like to borrow?"),
                            structured_reply=True)
            return dict(respond("Welcome! Tell me what you’d like to borrow for. How much do you have in mind?"),
                        structured_reply=True)
        if updates.keys() & {"loan_amount", "tenure_months"}:
            rules = self.master_agent.sales_agent.supported_products["personal_loan"]
            check = self.master_agent.validate_loan_params(
                updates.get("loan_amount", state.get("loan_amount", rules.get("min_amount", 50000))),
                updates.get("tenure_months", state.get("tenure_months", rules.get("min_tenure", 6))))
            if check["status"] == "INVALID":
                rules = self.master_agent.sales_agent.supported_products["personal_loan"]
                months = updates.get("tenure_months")
                if months is not None and not rules["min_tenure"] <= months <= rules["max_tenure"]:
                    nearest = min(max(months, rules["min_tenure"]), rules["max_tenure"])
                    return respond(" ".join(check["reasons"]) + f". Would you like to try {nearest} months?")
                return respond(" ".join(check["reasons"]))
        if "pan" in updates and updates["pan"] != state.get("pan"):
            if state.get("profile") and state.get("journey") != "personal":
                return respond("The PAN is linked to this profile. Start a new chat to change profiles.")
            if updates["pan"] in customers_by_pan():
                state["journey"] = "preset"
                state.pop("phone", None)
                state.pop("address", None)
            else:
                state["journey"] = "personal"
            state.pop("profile", None)
        if budget is not None and not hypothetical:
            state["target_emi"] = budget
        if obligations is not None and not hypothetical:
            state["existing_obligations"] = obligations
        selected_existing_quote = (
            stage == "CONSULTATION"
            and selected_quote_amount is not None
            and updates.get("tenure_months") in state.get("comparison_months", [])
            and updates.get("loan_amount") == selected_quote_amount
        )
        financial_change = any(state.get(key) != value for key, value in updates.items()
                               if key in ("loan_amount", "tenure_months", "monthly_income"))
        if updates:
            if undo_revision:
                memory.consume_revision()
            else:
                memory.record_revision(updates)
            if any(state.get(key) != value for key, value in updates.items()):
                state.pop("submission_key", None)
            for key, value in updates.items():
                if key in ("monthly_income", "loan_amount", "tenure_months") and key in state and value != state[key]:
                    state.setdefault("previous", {})[key] = state[key]
            state.update(updates)
            state.pop("editing", None)
            memory.clear_confirmation()
        keep = words == "keep this emi above budget" and state.get("budget_conflict") and not updates
        if conflict := self.consultation.check_budget(state, keep=keep):
            return conflict
        if keep:
            memory.clear_quotes()
            memory.ask("application")
            return dict(respond(f"Keeping {state['tenure_months']} months at ₹{state['estimated_emi']:,.2f} per month, "
                                "above your budget. Would you like to apply?"), structured_reply=True)
        if financial_change or applying or selected_existing_quote:
            memory.clear_quotes()
            if memory.pending == "clarify_amount":
                memory.ask(None)
        if stage == "CONSULTATION" and state.get("journey") != "preset" and not applying:
            return self.consultation.respond(state, updates, applying, wants_help, budget, obligations, words,
                                             selected_existing_quote=selected_existing_quote)
        if state.get("loan_amount") and state.get("tenure_months"):
            self.consultation._update_estimate(state)
        if applying and stage == "CONSULTATION":
            state.setdefault("journey", "personal")
        memory.clear_quotes()
        memory.ask(None)
        required = REQUIRED_PERSONAL_FIELDS if state.get("journey") == "personal" else FIELDS
        for key, (next_stage, prompt) in required.items():
            if not state.get(key):
                state["stage"] = next_stage
                cards = []
                if next_stage == "COLLECT_TENURE":
                    amount = state["loan_amount"]
                    rules = self.master_agent.sales_agent.supported_products["personal_loan"]
                    recommendation = recommend_terms(
                        amount=amount, rules=rules, calculate_emi=self.master_agent.credit_agent.calculate_emi,
                        target_emi=state.get("target_emi"), income=state.get("monthly_income"),
                        existing_obligations=state.get("existing_obligations", 0))
                    cards = [self.consultation.repayment_card(amount, n) for n in recommendation.months]
                    memory.remember_quotes(amount, recommendation.months)
                    if recommendation.budget is not None and recommendation.shortest_affordable is None:
                        memory.clear_quotes()
                        cards = []
                        prompt = "Even the longest term exceeds your budget. Try a smaller amount or enter a tenure to review the cost."
                    else:
                        prompt = "\n".join(self.consultation._describe_quote(card, state.get("monthly_income")) for card in cards) + "\n" + prompt
                fields = [key]
                if key == "monthly_income" and not state.get("pan"):
                    fields.append("pan")
                    prompt = "We use your PAN to match your demo profile and your income to assess affordability. What is your monthly income and PAN?"
                if key == "name" and not state.get("phone"):
                    fields.append("phone")
                    prompt = "What full name and phone number should we use for your application?"
                return dict(respond(prompt), next_required_fields=fields, repayment_cards=cards)
        state["stage"] = "HUMAN_REVIEW"
        if state.get("editing"):
            return respond(EDIT_PROMPT)
        return self._show_review_summary(state, history)
