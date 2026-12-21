"""A stand-in for a real payment gateway (Razorpay / Stripe / PayU ...).

Behaves like the real thing in the ways that matter for our design:
  * it is a SEPARATE system with its own record of what was charged
  * it is idempotent per idempotency key
  * it always delivers a signed webhook afterwards - even when our own server never saw
    the synchronous response (timeout / crash). That is what makes recovery possible.

Test cards:  ending 0000 -> declined | ending 9999 -> charged but the response is "lost"
"""
import hashlib
import hmac
import json
import threading
import time
import uuid

from .config import settings


class GatewayTimeout(Exception):
    """We charged the card but our server never saw the answer."""


_transactions: dict[str, dict] = {}  # gateway_ref -> record
_by_idem: dict[str, str] = {}
_refunds: dict[str, str] = {}
_mutex = threading.Lock()
_webhook_handler = None  # set by the payment service: callable(event: dict)


def set_webhook_handler(handler) -> None:
    global _webhook_handler
    _webhook_handler = handler


def sign(body: bytes) -> str:
    return hmac.new(settings.GATEWAY_SECRET.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign(body), signature or "")


def charge(idempotency_key: str, payment_id: int, amount: int, method: str, card: str = "", vpa: str = "", scenario: str = "normal") -> dict:
    digits = "".join(ch for ch in (card or "") if ch.isdigit())
    with _mutex:
        existing = _by_idem.get(idempotency_key)
        if existing:
            return dict(_transactions[existing])
        ref = "gw_" + uuid.uuid4().hex[:16]
        declined = (
            scenario == "decline"
            or (method == "CARD" and digits.endswith("0000"))
            or (method == "UPI" and vpa.lower().startswith("fail@"))
        )
        lost = scenario == "timeout" or (method == "CARD" and digits.endswith("9999"))
        record = {
            "gateway_ref": ref,
            "payment_id": payment_id,
            "amount": amount,
            "status": "FAILED" if declined else "SUCCESS",
            "reason": "Card declined by issuer" if declined else None,
        }
        _transactions[ref] = record
        _by_idem[idempotency_key] = ref
    _schedule_webhook(record)
    if lost and not declined:
        raise GatewayTimeout("gateway timed out")
    return dict(record)


def get_status(gateway_ref: str) -> dict | None:
    with _mutex:
        rec = _transactions.get(gateway_ref)
        return dict(rec) if rec else None


def find_by_idempotency(idempotency_key: str) -> dict | None:
    with _mutex:
        ref = _by_idem.get(idempotency_key)
        return dict(_transactions[ref]) if ref else None


def refund(gateway_ref: str) -> str:
    with _mutex:
        if gateway_ref.startswith("CASH-"):
            return "cash-refund-at-counter"
        if gateway_ref in _refunds:
            return _refunds[gateway_ref]
        rid = "rf_" + uuid.uuid4().hex[:14]
        _refunds[gateway_ref] = rid
        return rid


def build_event(record: dict) -> dict:
    return {
        "event_id": f"evt_{record['gateway_ref']}_{record['status']}",
        "type": "payment." + record["status"].lower(),
        "gateway_ref": record["gateway_ref"],
        "payment_id": record["payment_id"],
        "amount": record["amount"],
        "status": record["status"],
        "reason": record.get("reason"),
    }


def _schedule_webhook(record: dict) -> None:
    event = build_event(record)

    def deliver():
        time.sleep(settings.GATEWAY_WEBHOOK_DELAY)
        if _webhook_handler is not None:
            try:
                _webhook_handler(event)
            except Exception:  # noqa: BLE001 - a real gateway would retry; reconciliation also covers this
                pass

    threading.Thread(target=deliver, daemon=True, name="gateway-webhook").start()
