# LendBot AI

LendBot simulates a personal loan application for an Indian NBFC. In one chat, a customer can compare monthly instalments (EMIs), confirm loan terms, complete simulated KYC and download a PDF sanction letter if approved.

[Try the live chatbot](https://loan-chatbot-nine.vercel.app/) · [Watch the demo](docs/LendBot-demo.mp4)

## Try an application

- **Use a demo customer** to try one of [10 preset profiles](backend/app/services/customers.csv). For a salary-slip example, request ₹3,00,000 with PAN `ABCDE1234F`, monthly income ₹60,000 and a 24-month tenure. Confirm phone `0000000001` and address `11 Demo Lane`, then download and upload the sample payslip.
- **Use my own profile** to enter a fictional name, phone, address, salary, credit score and pre-approved limit. Use those contact details again when prompted for KYC. Both paths use the same lending rules.

## Architecture and stack

```mermaid
flowchart TD
    Chat["React chat on Vercel · preset or custom profile"] --> API["FastAPI on Render"]
    API -->|Confirmed application| Master["Master Agent · LangGraph"]
    Master --> Sales["Sales · validate amount and tenure"]
    Sales -->|Valid terms| KYC["KYC · match phone and address"]
    Sales -->|Invalid terms| Stop["Return reason to chat"]
    KYC -->|Verification failed| Stop
    KYC -->|Verified| Credit{"Credit · evaluate score and offer"}
    Credit -->|Reject| Stop
    Credit -->|Salary evidence needed| Slip["Customer uploads sample payslip"]
    Slip -->|Resume with verified salary| Credit
    Credit -->|Approve| Sanction["Sanction agent · generate PDF"]
    Sanction --> Download["Customer downloads letter in chat"]
```

Vite builds the frontend. ReportLab generates sanction letters. SQLAlchemy stores chat history, decisions and PDFs in SQLite locally, with PostgreSQL supported for shared deployments.

The SQL chat row holds the current stage, editable terms, pending edit, previous field values and submission key. Each turn acquires a lease and checks the supplied revision. The progress panel and transcript restore from the server. “No”, “tenure”, then “24” changes only the tenure and returns to review. A question or comparison leaves the draft available. Before submitting, applicants can edit multiple terms together. A submitted application awaiting documents must be cancelled before replacing it.

Scikit-learn classifies intent. The optional Gemini call selects a product explanation from a validated list using lending keywords. Python supplies all financial figures and underwriting decisions. Estimates use monthly reducing-balance interest, rounded instalments, and the demo processing-fee range. The affordability percentage uses stated income. Verification uses the simulated CRM and payroll evidence.

### Demo access and recovery

The API issues an HttpOnly browser cookie and binds chats, applications and PDFs to its digest. API clients must retain their cookie jar. Serve UI and API on the same site where possible. The hosted Vercel frontend proxies new chats and document requests through its own /api path to Render so the owner cookie is first-party. Existing chats can still use a valid cookie on the original API host. Other split-origin deployments require credentialed CORS and browser support for cross-site cookies. A chat can resume after refresh or a server restart while its database, browser credential and session ID remain available. Clearing the cookie or opening pre-upgrade records without an owner digest requires starting a new demo. The API cannot authenticate ownership of those legacy records.

Transcripts mask PAN and contact details. Private database inputs still contain the values needed for simulated verification. Use fictional profiles. The demo write limit is 120 POST requests per peer address per minute per worker. Shared hosting needs an appropriately configured proxy and persistent database.

| After KYC, apply the first matching rule | Outcome |
| --- | --- |
| Score below 700/900 or amount above 2× the limit | Reject |
| Amount within the pre-approved limit | Approve |
| Amount above the limit and up to 2× the limit | Request a sample payslip. Approve if EMI is at most 50% of verified salary. Otherwise reject. |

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
