from app.services.customer_directory import find_customer, customers_by_pan


class CRMService:
    def fetch_kyc(self, pan: str) -> dict:
        customer = find_customer(pan)
        if customer is None:
            return {"kyc_verified": False, "documents": {}}
        return {
            "phone": customer.phone, "address": customer.address,
            "customer_id": customer.customer_id,
            "kyc_verified": True,
            "documents": {"aadhaar": True},
        }

    def lookup_by_identifier(self, identifier: str) -> dict | None:
        """Look up a customer by phone number or PAN and return their CRM profile."""
        identifier = identifier.strip().upper()
        # Try PAN lookup first
        customer = find_customer(identifier)
        if customer:
            return self._profile_dict(customer)
        # Try phone lookup
        phone_digits = identifier.replace(" ", "").replace("-", "").removeprefix("+91")
        for customer in customers_by_pan().values():
            if customer.phone == phone_digits:
                return self._profile_dict(customer)
        return None

    @staticmethod
    def _profile_dict(customer) -> dict:
        return {
            "customer_id": customer.customer_id,
            "pan": customer.pan,
            "name": customer.name,
            "city": getattr(customer, "city", ""),
            "phone": customer.phone,
            "address": customer.address,
            "pre_approved_limit": customer.preapproved_limit,
            "kyc_verified": True,
        }
