"""EasySlip API v2: verify a Thai bank transfer slip from its image (https://document.easyslip.com/en/v2/)."""
import logging

import httpx
from django.conf import settings

log = logging.getLogger(__name__)


class EasySlipError(Exception):
    def __init__(self, code: str, status: int = 0):
        super().__init__(code)
        self.code, self.status = code, status


def verify(image: bytes, filename: str, content_type: str, *, amount: int, remark: str = "") -> dict:
    """Returns EasySlip's `data` object. Raises EasySlipError with the API's error.code (or NOT_CONFIGURED,
    NETWORK, BAD_RESPONSE)."""
    if not settings.EASYSLIP_API_KEY:
        raise EasySlipError("NOT_CONFIGURED")
    form = {"matchAmount": str(amount), "checkDuplicate": "true"}
    if remark:
        form["remark"] = remark[:255]
    try:
        r = httpx.post(f"{settings.EASYSLIP_URL}/verify/bank",
                       headers={"Authorization": f"Bearer {settings.EASYSLIP_API_KEY}"},
                       files={"image": (filename or "slip.jpg", image, content_type or "image/jpeg")},
                       data=form, timeout=settings.EASYSLIP_TIMEOUT)
    except httpx.HTTPError as e:
        raise EasySlipError("NETWORK") from e
    try:
        body = r.json()
    except ValueError as e:
        raise EasySlipError("BAD_RESPONSE", r.status_code) from e
    if not isinstance(body, dict) or not body.get("success") or not isinstance(body.get("data"), dict):
        error = body.get("error") if isinstance(body, dict) else None
        code = (error or {}).get("code") if isinstance(error, dict) else None
        raise EasySlipError(code or "BAD_RESPONSE", r.status_code)
    return body["data"]
