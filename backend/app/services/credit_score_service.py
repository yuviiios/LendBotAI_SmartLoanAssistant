from app.services.mock_client import read_mock


class CreditScoreService:
    async def get_score(self, pan: str) -> int | None:
        record = await read_mock("bureau", pan)
        if record and record["scale_max"] == 900 and 0 <= record["credit_score"] <= 900:
            return record["credit_score"]
        return None

    async def get_limit(self, pan: str) -> int | None:
        record = await read_mock("offers", pan)
        if record and record["preapproved_limit"] > 0:
            return record["preapproved_limit"]
        return None
