import hashlib
import hmac


class TestProvider:
    __test__ = False

    def __init__(self, public_url: str, signing_key: str) -> None:
        self.public_url = public_url.rstrip("/")
        self.signing_key = signing_key.encode()

    def payment_id(self, order_id: str) -> str:
        return f"test:{order_id}"

    def token(self, order_id: str) -> str:
        return hmac.new(self.signing_key, order_id.encode(), hashlib.sha256).hexdigest()

    def checkout_url(self, order_id: str) -> str:
        return f"{self.public_url}/test-pay/{order_id}?token={self.token(order_id)}"

    def verify(self, order_id: str, token: str) -> bool:
        return hmac.compare_digest(token, self.token(order_id))
