"""Customer-facing consultation actions and repayment presentation."""
from app.services.dialogue_memory import DialogueMemory
from app.services.repayment_planner import recommend_terms


class ConsultationDialogue:
    def __init__(self, master_agent, llm_service):
        self.master_agent = master_agent
        self.llm_service = llm_service

    def repayment_card(self, amount, months):
        rules = self.master_agent.sales_agent.supported_products["personal_loan"]
        rate = rules["interest_rate"]
        emi = self.master_agent.credit_agent.calculate_emi(amount, rate, months)
        total = round(emi * months, 2)
        return dict(amount=amount, months=months, rate=rate, emi=emi, total=total, interest=round(total - amount, 2))

    def _quote(self, amount, months, income=None):
        return self._describe_quote(self.repayment_card(amount, months), income)

    @staticmethod
    def _describe_quote(card, income):
        emi = card["emi"]
        line = (f"{card['months']} months at {card['rate']}% p.a.: estimated EMI ₹{emi:,.2f}, "
                f"total instalments ₹{card['total']:,.2f}, including ₹{card['interest']:,.2f} interest before fees.")
        if income:
            ratio = emi / income
            line += f" EMI uses {ratio:.1%} of your stated income."
            if ratio >= 1:
                line += (" This EMI exceeds your stated monthly income." if ratio > 1
                         else " This EMI uses your entire stated monthly income.")
                line += " Consider a smaller amount or a longer term before confirming."
            elif ratio > 0.5:
                line += " This may leave too little for other expenses."
        return line

    def _update_estimate(self, state):
        amount, months = state["loan_amount"], state["tenure_months"]
        rate = self.master_agent.sales_agent.supported_products["personal_loan"]["interest_rate"]
        state["estimated_emi"] = self.master_agent.credit_agent.calculate_emi(amount, rate, months)
        state["annual_rate"] = rate

    def check_budget(self, state, *, keep=False):
        """Require a deliberate choice when an EMI exceeds the customer's own target."""
        target = state.get("target_emi")
        if not target or not state.get("loan_amount") or not state.get("tenure_months"):
            state.pop("budget_conflict", None)
            state.pop("budget_override", None)
            return None
        self._update_estimate(state)
        emi = state["estimated_emi"]
        selection = [state["loan_amount"], state["tenure_months"], state["annual_rate"], target]
        if emi <= target or keep or state.get("budget_override") == selection:
            state.pop("budget_conflict", None)
            if emi > target:
                state["budget_override"] = selection
            else:
                state.pop("budget_override", None)
            return None
        state.pop("budget_override", None)
        state["budget_conflict"] = True
        state["stage"] = "CONSULTATION"
        memory = DialogueMemory(state)
        memory.clear_confirmation()
        memory.ask(None)
        amount = state["loan_amount"]
        rules = self.master_agent.sales_agent.supported_products["personal_loan"]
        plan = recommend_terms(amount=amount, rules=rules, calculate_emi=self.master_agent.credit_agent.calculate_emi,
                               target_emi=target, income=state.get("monthly_income"),
                               existing_obligations=state.get("existing_obligations", 0))
        choices = plan.months if plan.shortest_affordable is not None else ()
        memory.clear_quotes()
        if choices:
            memory.remember_quotes(amount, choices)
        advice = (f"Your {state['tenure_months']}-month EMI of ₹{emi:,.2f} exceeds your ₹{target:,.2f} budget. "
                  + (f"Choose a term from {choices[0]} months onward to stay within budget. " if choices
                     else "Even the longest term exceeds your budget. Try a smaller amount. ")
                  + "To proceed with the current terms, select ‘Keep this EMI above budget’.")
        return {"reply": advice, "state": state, "structured_reply": True,
                "repayment_cards": [self.repayment_card(amount, n) for n in choices]}

    def _fees(self, amount):
        rules = self.master_agent.sales_agent.supported_products["personal_loan"]
        return (f"Estimated processing fee {rules['processing_fee']} "
                f"(₹{amount*rules['fee_min_pct']/100:,.2f}–₹{amount*rules['fee_max_pct']/100:,.2f}).")

    @staticmethod
    def compare_costs(cards):
        """Explain the actual tradeoff between the shortest and longest displayed terms."""
        if len(cards) < 2:
            return ""
        short, long = min(cards, key=lambda card: card["months"]), max(cards, key=lambda card: card["months"])
        return (f"The {long['months']}-month term lowers monthly EMI by ₹{short['emi'] - long['emi']:,.2f} "
                f"and increases total interest by ₹{long['interest'] - short['interest']:,.2f} before fees "
                f"compared with {short['months']} months.")

    def respond(self, state, updates, applying, wants_help, budget, obligations, words,
                *, selected_existing_quote=False):
        memory = DialogueMemory(state)

        def respond(reply):
            return {"reply": reply, "state": state}

        amount = state.get("loan_amount")
        if not amount:
            if state.get("purpose") == "car":
                if state["dialogue"].get("purpose_acknowledged") != "car":
                    state["dialogue"]["purpose_acknowledged"] = "car"
                    return respond("I can explore a personal loan for your car purchase. Are you financing the full price or part of it? How much would you like to borrow?")
            focus = self.master_agent.sales_agent.discovery_focus(state.get("purpose", ""), self.llm_service)
            if focus == "wedding":
                return respond("Congratulations on the upcoming wedding! How much would you like to borrow? We can find a comfortable monthly repayment together.")
            return respond("How much would you like to borrow? I can compare monthly repayments.")
        months = state.get("tenure_months")
        rules = self.master_agent.sales_agent.supported_products["personal_loan"]
        recommendation = recommend_terms(
            amount=amount, rules=rules, calculate_emi=self.master_agent.credit_agent.calculate_emi,
            target_emi=state.get("target_emi"), income=state.get("monthly_income"),
            existing_obligations=state.get("existing_obligations", 0), preferred_months=months)
        choices = [months] if months else list(recommendation.months)
        if not applying and (wants_help or (memory.pending == "budget" and not updates.get("tenure_months")) or
                             ((budget is not None or obligations is not None) and not updates.get("tenure_months"))):
            if recommendation.budget is None:
                memory.ask("budget")
                return respond("What monthly EMI would you be comfortable paying, or what is your approximate monthly income?")
            memory.ask(None)
            shortest = recommendation.shortest_affordable
            ceiling = recommendation.budget
            already_shown = (state.get("comparison_amount") == amount and
                             state.get("comparison_months") == list(recommendation.months))
            if shortest is None:
                memory.clear_quotes()
            else:
                memory.remember_quotes(amount, recommendation.months)
            if state.get("target_emi") is not None and state.get("monthly_income") is not None:
                basis = "the lower of your EMI budget and half your stated income after existing obligations"
            else:
                basis = "your EMI budget" if state.get("target_emi") is not None else "half your stated income after existing obligations"
            if shortest is None:
                advice = f"Even the longest available term exceeds {basis} of ₹{ceiling:,.2f}."
                question = "Would you like to compare a smaller amount?"
            else:
                advice = f"A term of {shortest} months is the shortest available within {basis} of ₹{ceiling:,.2f}."
                question = ("Would you prefer that term or a lower monthly payment?"
                            if shortest < rules["max_tenure"] else "Would you like to use this term?")
            cards = [] if already_shown or shortest is None else [self.repayment_card(amount, n) for n in recommendation.months]
            if cards and "loan_amount" in updates:
                advice += " " + self._fees(amount)
            return dict(respond(f"{advice} {question}"), structured_reply=True, repayment_cards=cards)
        if months:
            memory.ask(None)
            self._update_estimate(state)
            if "tenure_months" in updates:
                if state.get("monthly_income") and state["estimated_emi"] >= state["monthly_income"]:
                    return respond(self._quote(amount, months, state["monthly_income"]) +
                                   " Would you like to compare a smaller amount or a longer term?")
                memory.ask("application")
                return dict(respond(f"I’ve selected {months} months at ₹{state['estimated_emi']:,.2f} per month. "
                                    "Shall I check which offer you qualify for?"),
                            repayment_cards=[] if selected_existing_quote else [self.repayment_card(amount, months)],
                            structured_reply=True)
        if not updates and not applying and budget is None and obligations is None and (months or state.get("comparison_months")):
            return respond("Your repayment options are saved. You can select a term, ask a question or compare different terms.")
        if not months and recommendation.budget is not None and recommendation.shortest_affordable is None:
            memory.clear_quotes()
            return dict(respond(f"Even the longest term exceeds your estimated monthly budget of ₹{recommendation.budget:,.2f}. "
                                "Would you like to compare a smaller amount?"), structured_reply=True)
        memory.remember_quotes(amount, choices)
        pitch = self.master_agent.sales_agent.comparison_intro(state.get("purpose") or state.get("sales_focus"))
        guidance = ("Compare each estimated EMI against your stated income. " if state.get("monthly_income")
                    else "Compare the estimated EMI for each repayment term. ")
        cards = [self.repayment_card(amount, n) for n in choices]
        return dict(respond(pitch + guidance + self._fees(amount) +
                            " Which option would you like to use?"),
                    repayment_cards=cards, structured_reply=True)
