# LendBot AI

LendBot simulates a personal loan application for an Indian NBFC. In one chat, a customer can compare monthly instalments (EMIs), confirm loan terms, complete simulated KYC and download a PDF sanction letter if approved.

[Try the live chatbot](https://loan-chatbot-nine.vercel.app/) · [Watch the demo](docs/LendBot-demo.mp4)

## Try an application

Open a new chat from an [education ad](https://loan-chatbot-nine.vercel.app/?campaign=education&source=ad) or a [travel email](https://loan-chatbot-nine.vercel.app/?utm_campaign=travel&utm_medium=email). The greeting reflects the campaign and **Agent trace** records the source. Try “What is the interest rate?” followed by “I need 1 lakh for education. Can I keep the EMI under 5000?” The shortest matching term is 23 months at ₹4,982.38 per month. Ask for a lower rate to compare total interest at different tenures. The demo rate is fixed at 14% p.a.

Type “Can I afford a loan with a 30k salary?” and then “1 lakh for education”. Compare monthly repayments, select a tenure and say “apply” when ready. Use fictional details throughout. You can supply several details together, pause for a question or correct a field before confirming. After confirmation the existing underwriting graph handles simulated KYC, credit checks, document requests and the demo letter.

**Preset customers.** Select “Use a sample customer” and type a customer ID, or supply a preset demo PAN. The ten fictional records remain available in [the fixture directory](backend/app/services/customers.csv). For the salary-slip scenario use C001, request ₹3,00,000 over 24 months, then confirm the fixture’s registered phone and address.

**New fictional applicants.** The simulator uses a versioned hash of the fictional PAN to generate a repeatable bureau score, offer limit and separate payroll fixture. Reported income drives affordability estimates. A payroll amount becomes verified evidence only when the document step accepts the sample slip. Contact matching for new applicants uses their session-scoped simulated CRM record. All figures and identity checks are fictional.

**Developer scenarios.** For controlled test cases, set a private server-side `LENDBOT_SCENARIO_KEY` and send it in the `X-Demo-Key` header with the first `POST /api/chat` request containing a `profile`. The existing profile contract accepts synthetic score, limit and payroll values. The override is disabled by default. Keep the key out of frontend builds. See [scenario tests](backend/tests/test_custom_profile.py) for examples.

## Four-minute live walkthrough

[Watch the counter-offer-to-sanction recording](docs/techathon-counter-offer.webm). Both scenarios use public test fixtures. Start a new chat for each.

| Path | Conversation | Expected result |
| --- | --- | --- |
| Instant | Choose C001, give ₹60,000 monthly income, request ₹1 lakh over 24 months and confirm the Pune contact record. | The ₹2 lakh pre-approved limit covers the request. Open the sanction PDF. |
| Counter-offer and evidence | Type “I need 12 lakh for education”, “36 months”, then “apply”. Give ₹1.3 lakh income and the C001 sample PAN from the fixture directory. Confirm the terms and registered contact record. | Sales offers ₹4 lakh over 36 months. Ask “what should I do now?”, review revised terms, then confirm. Download and upload the sample salary slip. Open the PDF and expand **Agent trace**. |

For a short presentation, spend 45 seconds on the instant path, two minutes on the counter-offer and salary verification, then show the PDF and trace. Each trace entry records a completed worker step. The UI receives results at chat and upload boundaries.

## Architecture and stack

```mermaid
flowchart TD
    Chat["React chat on Vercel · preset or custom profile"] --> API["FastAPI on Render"]
    API -->|Confirmed application| Master["Master Agent · deterministic LangGraph orchestrator"]
    Master --> Sales["Sales · validate amount and tenure"]
    Sales -->|Valid terms| KYC["KYC · match phone and address"]
    Sales -->|Invalid terms| Stop["Return reason to chat"]
    KYC -->|Verification failed| Stop
    KYC -->|Verified| Credit{"Credit · evaluate score and offer"}
    Credit -->|Score below 700| Stop
    Credit -->|Above cap or EMI exceeds salary rule| Revise["Sales · propose smaller application"]
    Revise -->|Customer reviews and confirms| Master
    Credit -->|Salary evidence needed| Hold["Persist HOLD decision"]
    Hold -->|Customer uploads sample payslip| Resume["Resume application service with verified salary"]
    Resume --> Credit
    Credit -->|Approve| Sanction["Sanction agent · generate PDF"]
    Sanction --> Download["Customer downloads letter in chat"]
```

The graph routes workers deterministically. The conversation planner asks Gemini for a structured `plan_lending_turn` function call, then validates the proposed action and resolves financial values with the existing local entity extractor. The consultation service produces repayment quotes and budget guidance. Dialogue memory preserves the pending question, comparisons and previous choices in the existing SQL chat row. If Gemini is unavailable, the same local dialogue and financial services handle the turn. Application submission requires explicit review and confirmation, and the graph owns all credit decisions. Salary-slip handling is a persisted `HOLD` decision resumed by the upload API. The progress panel shows the current handoff. Expand **Agent trace** for the ordered checks, reasons, prior decisions and the final PDF handoff. It updates after each chat or upload response. The verification and underwriting workers call the same FastAPI mock CRM, bureau and offer routes exposed under `/api/mock` via an in-process HTTPX ASGI transport. This keeps generated profiles private to their application and avoids an external network dependency. The planner can use Gemini for intent, but completed quotes, product answers and decisions use verified wording.

Vite builds the frontend. ReportLab generates sanction letters. SQLAlchemy stores chat history, decisions and PDFs in SQLite locally, with PostgreSQL supported for shared deployments.

The SQL chat row holds the current stage, editable terms, pending edit, previous field values and submission key. Each turn acquires a lease and checks the supplied revision. The progress panel and transcript restore from the server. The API also derives a typed `state.ui` descriptor for current quote selection, suggested actions and affordability inputs. The React chat renders selectable quote cards and targeted inputs from this descriptor, while older estimates remain in the transcript for reference. “No”, “tenure”, then “24” changes only the tenure and returns to review. A question or comparison leaves the draft available. Before submitting, applicants can edit multiple terms together. A submitted application awaiting documents must be cancelled before replacing it.

Scikit-learn classifies intent locally. Gemini can also propose comparisons, recommendations, clarifications, corrections and quote selection. The repayment planner searches valid product terms, includes the shortest affordable term and alternatives, and reports when no term fits. It uses the lower of an explicit monthly EMI budget and half the stated income remaining after reported obligations when both are available. These advisory inputs remain distinct from verified payroll and formal underwriting. Python supplies all financial figures using monthly reducing-balance interest, rounded instalments and the demo processing-fee range. Verification uses the simulated CRM and payroll evidence.

### Demo access and recovery

For a live presentation, open the chatbot in advance and check that the composer is enabled. A sleeping Render service can take time to start. The browser retries the session read twice after timeouts, transient errors or a temporary HTML loading page. If the service is still unavailable, use **Reconnect** to retry the same session. A missing ownership cookie requires **New Chat**. The browser never automatically resubmits an application or salary slip.

The API issues an HttpOnly browser cookie and binds chats, applications and PDFs to its digest. API clients must retain their cookie jar. Serve UI and API on the same site where possible. The hosted Vercel frontend proxies new chats and document requests through its own /api path to Render so the owner cookie is first-party. Existing chats can still use a valid cookie on the original API host. Other split-origin deployments require credentialed CORS and browser support for cross-site cookies. A chat can resume after refresh or a server restart while its database, browser credential and session ID remain available. Clearing the cookie or opening pre-upgrade records without an owner digest requires starting a new demo. The API cannot authenticate ownership of those legacy records.

Transcripts mask PAN and contact details. Private database inputs still contain the values needed for simulated verification. Use fictional profiles. The demo write limit is 120 POST requests per peer address per minute per worker. Shared hosting needs an appropriately configured proxy and persistent database.

| After KYC, apply the first matching rule | Outcome |
| --- | --- |
| Score below 700/900 | Decline; do not propose another amount |
| Amount above 2× the limit | Decline the submitted terms and offer up to twice the verified limit, subject to product bounds |
| Amount within the pre-approved limit | Approve and flag any EMI that meets or exceeds declared income. |
| Amount above the limit and up to 2× the limit | Request a sample payslip. Approve if EMI is at most 50% of verified salary. Otherwise decline these terms and offer revised terms within the pre-approved limit and verified EMI ceiling if supported. |

### Database retention and checks

The backend runs hourly cleanup, including once at startup. By default it expires demo chats and applications after 30 days of inactivity and removes the associated sanction PDFs. An active chat keeps its current application available. Upgrade migrations preserve existing records and give them a full retention window. Set `LENDBOT_RETENTION_DAYS=0` to disable cleanup or choose a different number of days.

GitHub Actions checks the backend on SQLite and PostgreSQL and runs the frontend build, lint and browser tests on Linux and Windows. The live Gemini smoke test needs a configured `GEMINI_API_KEY`. Local and CI browser tests use the deterministic reply path.

### Direct API retries

Keep the browser ownership cookie across calls. Establish it first with `GET /api/chat/{session_id}` using a new session ID if the client has no cookie. For `POST /api/apply-loan`, generate one UUID per intended application and reuse it across retries as the `Idempotency-Key` header or the JSON `request_id`. A fresh UUID submits a separate application. For older clients without a key, the API reuses an identical submission from the same browser for five minutes.

## Run locally

Use Python 3.11 and Node.js 22. Run these commands in **two PowerShell terminals**, starting at the repository root.

**Backend**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

**Frontend**

```powershell
cd frontend
npm ci
npm run dev
```

Open the [local chatbot](http://localhost:5173) or [interactive API docs](http://localhost:8000/docs). For hosting, set `VITE_API_URL` to the API origin, `ALLOWED_ORIGIN` to the frontend origin and `DATABASE_URL` to the shared database URL.

**Checks:** From `backend`, run `.\.venv\Scripts\python -m pytest -q`. From `frontend`, run `npm run lint` and `npm run build`. For Playwright browser tests, install Chrome, set `LENDBOT_PYTHON` to the backend virtual environment’s Python executable and run `npm run test:e2e`.
