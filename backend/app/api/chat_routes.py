from app.nlp.applicant_slots import LABEL
from app.services.reply_facts import reply_facts
from app.services.llm_service import turn_deadline
from app.services.access import principal
from app.services.privacy import indian_currency_text, redact, safe_history, public_state, application_progress
from time import perf_counter
import asyncio
import re
import os
from secrets import compare_digest
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.core.logger import StructuredLogger
from app.dependencies import get_chat_agent, get_master_agent, get_session_store
from app.services.applications import load_application
from app.services.customer_directory import SimulationProfile, use_profile
from app.services.session_store import TurnConflict

router = APIRouter()
logger = StructuredLogger("ChatTurns")


class ChatRequest(BaseModel):
    profile: SimulationProfile | None = None
    campaign: Literal["education", "travel", "personal loan"] | None = None
    channel: Literal["ad", "email"] | None = None
    session_id: str = Field(min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=0)
    message: str = Field(min_length=1, max_length=2000)


def resume_chat(row):
    state, history = row["state"], row["history"]
    if application_id := state.get("application_id"):
        application = load_application(application_id)
        latest = application["decision"] if application else None
        if latest and latest.get("slip_digest"):
            latest = get_master_agent().salary_outcome(latest)
            state["decision"] = latest
            state["agents_consulted"] = latest.get("trace", [])
            state["stage"] = ("COUNTER_OFFER" if latest.get("counter_offer") and not state.get("offer_declined")
                              else "DONE")
            if state.get("salary_outcome_application_id") != application_id:
                history.append({"role": "assistant", "content": latest["salary_outcome_message"]})
                state["salary_outcome_application_id"] = application_id
        elif latest and latest["result"]["status"] == "CANCELLED":
            state.update(stage="CANCELLED", decision=latest)
    if state.get("stage") == "COLLECT_PURPOSE":
        prompt = get_chat_agent().resume_optional_purpose(state)
        if prompt and history and history[-1]["role"] == "assistant":
            if (len(history) >= 3 and state.get("name") and
                    history[-3]["content"] in ("What name should we put on your application?",
                                               "What fictional applicant name should appear on the application?") and
                    history[-2]["content"] == "[applicant details supplied]"):
                history[-2] = {"role": "user", "content": state["name"]}
            history[-1] = {"role": "assistant", "content": prompt}
    return row


@router.post("/chat")
def chat(req: ChatRequest, x_demo_key: str = Header(default="")):
    if req.profile:
        key = os.getenv("LENDBOT_SCENARIO_KEY", "")
        if not key or not compare_digest(key.encode(), x_demo_key.encode()):
            raise HTTPException(403, "Developer scenarios are disabled for this request.")
    started = perf_counter()
    sessions = get_session_store()
    owner = None
    deadline_token = turn_deadline.set(started + 24)
    try:
        row, owner = sessions.begin(req.session_id, req.revision)
        with sessions.keep_alive(req.session_id, owner):
            resume_chat(row)
            state = row["state"]
            before_terms = tuple(state.get(key) for key in ("loan_amount", "tenure_months", "monthly_income"))
            previous_application_id = state.get("application_id")
            if row["revision"] == 0:
                if req.campaign:
                    state["campaign"] = req.campaign
                if req.channel:
                    state["channel"] = req.channel
            # Replaying a confirmed turn after a crash reopens the same application.
            state.setdefault("submission_key", str(uuid5(NAMESPACE_URL, f"{req.session_id}/{row['revision']}")))
            private_reply = state.get("stage") in ("COLLECT_PHONE", "COLLECT_ADDRESS", "COLLECT_NAME",
                                                   "DRAFT_PHONE", "DRAFT_ADDRESS")
            private_label = any(match.lastgroup in ("name", "address", "phone") for match in LABEL.finditer(req.message))
            content = ("[applicant details supplied]" if (private_reply and not state.get("confirm_crm")) or private_label or
                       state.get("editing") in ("name", "phone", "address") else redact(req.message, state, show_pan=True))
            history = safe_history(row["history"], state) + [{"role": "user", "content": content}]
            if req.profile:
                if row["revision"] != 0:
                    raise HTTPException(409, "Start a new chat to use a different customer profile.")
                state.update(profile=req.profile.model_dump(), pan=req.profile.pan, stage="COLLECT_LOAN",
                             monthly_income=req.profile.monthly_salary)
                result = {"reply": "Your custom simulation is ready. How much would you like to borrow?", "state": state}
            else:
                with use_profile(state.get("profile")):
                    result = asyncio.run(get_chat_agent().handle_message(req.message, state, history))
            decision = result.get("decision") or result["state"].get("decision") or {}
            checks_announcement = ""
            if "KYC" in decision.get("trace", []) and decision.get("stage") in ("CREDIT", "SANCTION"):
                checks = decision.get("checks") or []
                score = checks[-1].get("score") if checks else decision.get("result", {}).get("score")
                check_signature = [result["state"].get(key) for key in ("pan", "phone", "address")] + [score]
                if (score is not None and result["state"].get("application_id") != previous_application_id
                        and state.get("announced_checks") != check_signature):
                    source = ("Fictional applicant details checked against the generated demo profile."
                              if result["state"].get("profile") else "KYC verified against the registered demo CRM record.")
                    checks_announcement = f"{source} Mock credit bureau score: {score}/900."
            result["reply"] = indian_currency_text(result["reply"])
            result["state"]["owner_digest"] = row["state"].get("owner_digest") or principal.get()
            draft = result["state"]
            if content == "[applicant details supplied]":
                # Echo only accepted identity fields included in this turn, even for mixed messages.
                parts = []
                if draft.get("pan") and draft["pan"] in req.message.upper():
                    parts.append(draft["pan"])
                if draft.get("name") and re.search(r"\b" + re.escape(draft["name"]) + r"\b", req.message, re.I):
                    parts.append(draft["name"])
                if parts:
                    content = " · ".join(parts)
            content = redact(content, draft, show_name=True, show_pan=True)
            history[-1]["content"] = content
            history.append({"role": "assistant", "content": result["reply"]})
            cards = result.get("repayment_cards")
            cards = cards or []
            result["repayment_cards"] = cards
            fields = result.pop("next_required_fields", [])
            # Quotes, identity prompts and worker outcomes already contain their
            # approved wording and next step. Let Gemini plan the conversation,
            # but never ask it to compose a second answer around those blocks.
            if (result.pop("structured_reply", False) or cards or decision or fields
                    or draft.get("stage") != "CONSULTATION"
                    or draft.get("dialogue", {}).get("last_plan", {}).get("source") == "gemini"):
                draft["llm_status"] = "structured_summary"
            else:
                facts = reply_facts(draft, decision, cards, fields, result["reply"])
                prior = [{"role": turn["role"], "content": redact(turn["content"], draft)}
                         for turn in history[:-2][-6:]]
                result["reply"], draft["llm_status"] = get_chat_agent().llm_service.generate_natural_reply(
                    user_message=redact(content, draft), recent_history=prior,
                    verified_facts=facts, fallback_reply=result["reply"])
            if checks_announcement:
                result["reply"] = checks_announcement + "\n\n" + result["reply"]
                draft["announced_checks"] = check_signature
            current_terms = tuple(draft.get(key) for key in ("loan_amount", "tenure_months", "monthly_income"))
            amount, months, income = current_terms
            if (current_terms != before_terms and amount and months and income
                    and draft.get("stage", "").startswith(("COLLECT_", "DRAFT_"))
                    and draft.get("estimated_emi", 0) >= income):
                emi = draft["estimated_emi"]
                advisory = indian_currency_text(
                    f"An EMI of ₹{emi:,.2f} uses your entire stated monthly income of ₹{income:,.2f} or more. "
                    "You can compare a smaller amount or longer term before confirming."
                )
                result["reply"] = advisory + "\n\n" + result["reply"]
            history[-1]["content"] = result["reply"]
            if cards:
                history[-1]["repayment_cards"] = cards
            revision = row["revision"] + 1
            sessions.finish(req.session_id, owner, state=result["state"], history=history[-50:], revision=revision)
        owner = None
        logger.info("chat_turn", stage=state.get("stage", "COLLECT_PAN"), campaign=state.get("campaign"),
                    channel=state.get("channel"), first_turn=revision == 1, quote_shown=bool(cards),
                    tenure_changed=before_terms[1] != draft.get("tenure_months"),
                    application_submitted=bool(draft.get("application_id") and draft["application_id"] != previous_application_id),
                    decision_status=(decision.get("result") or {}).get("status"),
                    elapsed_ms=round((perf_counter() - started) * 1000), revision=revision)
        return dict(result, state=public_state(result["state"]),
                    llm={"provider": "google_gemini",
                         "model": get_chat_agent().llm_service.model,
                         "status": result["state"].get("llm_status", "not_called")},
                    progress=application_progress(result["state"], result.get("decision")),
                    user_message=content, revision=revision)
    except TurnConflict:
        raise HTTPException(409, "Another turn updated this chat. Refresh to see the latest reply.")
    except (HTTPException, SQLAlchemyError):
        raise
    except Exception:
        logger.logger.exception("Chat turn failed")
        raise HTTPException(500, "We couldn’t process that message. Please try again.")
    finally:
        turn_deadline.reset(deadline_token)
        if owner:
            try:
                sessions.finish(req.session_id, owner)
            except Exception:
                pass


@router.get("/chat/history/{session_id}")
def get_chat_history(session_id: str):
    row = resume_chat(get_session_store().snapshot(session_id))
    return {"session_id": session_id, "messages": safe_history(row["history"], row["state"])}


@router.get("/chat/{session_id}")
def restore_chat(session_id: str):
    row = resume_chat(get_session_store().snapshot(session_id))
    state, history = row["state"], row["history"]
    decision = state.get("decision", {})
    view = public_state(state)
    return {"history": safe_history(history, state), "state": view, "decision": decision,
            "progress": application_progress(state, decision), "revision": row["revision"]}


@router.get("/chat/{session_id}/pan")
def reveal_current_pan(session_id: str):
    pan = get_session_store().snapshot(session_id)["state"].get("pan")
    if not pan:
        raise HTTPException(404, "PAN unavailable")
    return {"pan": pan}
