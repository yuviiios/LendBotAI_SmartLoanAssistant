import re
from typing import Dict, Any
from app.core.logger import StructuredLogger

logger = StructuredLogger("KycAgent")

PAN_REGEX = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


class KycAgent:
    """
    KycAgent responsibilities:
    - Validate PAN format in real-time during collection
    - Verify customer identity (KYC) against CRM
    - Check document completeness
    - Decide whether application can proceed
    """

    def __init__(self, crm_service):
        self.crm_service = crm_service

    def validate_pan_format(self, pan: str) -> Dict[str, Any]:
        pan = pan.strip().upper()
        if not PAN_REGEX.match(pan):
            logger.info("PAN format invalid")
            return {
                "status": "INVALID",
                "reason": "PAN must be 10 characters: 5 letters, 4 digits, 1 letter (e.g. ABCDE1234F)",
            }
        logger.info("PAN format valid")
        return {"status": "VALID", "pan": pan}

    def verify_contact(self, pan: str, phone: str, address: str) -> bool:
        record = self.crm_service.fetch_kyc(pan)
        digits = re.sub(r"[\s()-]", "", phone).removeprefix("+91")
        def normalize(text):
            return " ".join(text.casefold().split())
        return bool(record.get("phone") == digits and normalize(record.get("address", "")) == normalize(address))

    def verify_kyc(self, pan: str) -> Dict[str, Any]:
        kyc_data = self.crm_service.fetch_kyc(pan)

        if not kyc_data.get("kyc_verified"):
            logger.info("KYC verification failed")
            return {"status": "FAILED", "reason": "KYC not verified"}

        documents = kyc_data.get("documents", {})
        missing_docs = [doc for doc, present in documents.items() if doc != "payslip" and not present]

        if missing_docs:
            logger.info("KYC incomplete", missing=missing_docs)
            return {"status": "INCOMPLETE", "missing_documents": missing_docs}

        logger.info("KYC verified")
        return {"status": "VERIFIED", "documents": documents}

    def lookup_customer(self, identifier: str) -> Dict[str, Any]:
        """CRM-first lookup: find customer by phone or PAN and return profile for confirmation."""
        profile = self.crm_service.lookup_by_identifier(identifier)
        if profile is None:
            logger.info("CRM lookup failed")
            return {"status": "NOT_FOUND", "reason": "No matching customer found in our records."}
        logger.info("CRM lookup success", customer_id=profile["customer_id"])
        return {
            "status": "FOUND",
            "name": profile["name"],
            "city": profile.get("city", ""),
            "address": profile["address"],
            "phone": profile["phone"],
            "pan": profile["pan"],
            "pre_approved_limit": profile["pre_approved_limit"],
        }