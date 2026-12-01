from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas


class SanctionAgent:
    def sanction_loan(self, credit_decision):
        status = credit_decision.get("status")
        if status not in ("AUTO_APPROVE", "CONDITIONAL_APPROVE"):
            return {"status": "NOT_SANCTIONED", "credit_status": status,
                    "reason": "Loan not eligible for sanction"}
        reference = credit_decision.get("application_id") or str(uuid4())
        return {
            "status": "SANCTIONED", "sanction_id": reference,
            "sanction_date": datetime.now(timezone.utc).isoformat(),
            "customer_name": credit_decision.get("customer_name", "Demo applicant"),
            "approved_score": credit_decision["score"], "approved_emi": credit_decision["emi"],
            "policy_version": credit_decision.get("policy_version"),
            "terms": {"loan_amount": credit_decision["loan_amount"], "tenure_months": credit_decision["tenure"],
                      "interest_rate": credit_decision.get("annual_rate", 14)},
            "document": {"type": "SANCTION_LETTER", "file_name": f"sanction_{reference}.pdf",
                         "download_url": f"/api/applications/{reference}/letter"},
        }

    @staticmethod
    def render_pdf(approval):
        out = BytesIO()
        pdf = Canvas(out, pagesize=A4, invariant=True)
        pdf.setTitle("Personal loan sanction letter")

        # Header
        pdf.setFillColor(HexColor("#134C43"))
        pdf.setFont("Helvetica-Bold", 22)
        pdf.drawString(48, 765, "Personal Loan Sanction Letter")

        # Reference and date
        pdf.setFillColor(HexColor("#263633"))
        pdf.setFont("Helvetica", 11)
        reference_id = approval.get("sanction_id", "N/A")
        pdf.drawString(48, 728, f"Reference ID:  {reference_id}")
        pdf.drawString(48, 706, f"Issued:  {approval['sanction_date'][:10]}")

        # Customer name
        customer_name = approval.get("customer_name", "Demo applicant")
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(48, 670, f"Dear {customer_name},")
        pdf.setFont("Helvetica", 11)
        pdf.drawString(48, 650, "We are pleased to inform you that your personal loan application has been approved.")
        pdf.drawString(48, 632, "Demo only. This simulated approval has no lending value.")

        # Loan terms table
        terms = approval["terms"]
        loan_amount = terms["loan_amount"]
        processing_fee_min = loan_amount * 0.01
        processing_fee_max = loan_amount * 0.02

        for y, label, value in [
            (580, "Approved Principal", f"INR {loan_amount:,.2f}"),
            (545, "Annual Interest Rate", f"{terms['interest_rate']}%"),
            (510, "Repayment Period", f"{terms['tenure_months']} months"),
            (475, "Monthly Instalment (EMI)", f"INR {approval['approved_emi']:,.2f}"),
            (440, "Processing Fee", f"1-2% (INR {processing_fee_min:,.2f} – INR {processing_fee_max:,.2f})"),
            (405, "Reference ID", reference_id),
        ]:
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(48, y, label)
            pdf.setFont("Helvetica", 10)
            pdf.drawRightString(540, y, value)
            pdf.setStrokeColor(HexColor("#D0D0D0"))
            pdf.line(48, y - 14, 540, y - 14)

        # Footer
        pdf.setFont("Helvetica", 9)
        pdf.setFillColor(HexColor("#666666"))
        pdf.drawString(48, 100, "Terms and conditions apply. This is a simulated sanction letter for demonstration purposes only.")
        pdf.drawString(48, 85, "LendBot AI | Synthetic demonstration letter | Techathon 6.0")
        pdf.save()
        return out.getvalue()
