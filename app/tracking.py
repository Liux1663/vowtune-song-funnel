import hashlib
import os
import time
import httpx


def _sha256_norm(val: str) -> str:
    return hashlib.sha256((val or "").strip().lower().encode("utf-8")).hexdigest()


async def send_meta_capi_purchase(order: dict, client_ip: str = "", user_agent: str = "") -> dict:
    """Server-side Meta Conversions API Purchase event for exact ROAS attribution."""
    pixel_id = os.getenv("META_PIXEL_ID", "").strip()
    token = os.getenv("META_CAPI_TOKEN", "").strip()
    if not pixel_id or not token:
        return {"sent": False, "reason": "meta_capi_not_configured"}

    payload = {
        "data": [
            {
                "event_name": "Purchase",
                "event_time": int(time.time()),
                "action_source": "website",
                "event_id": f"vowtune_{order['id']}",
                "user_data": {
                    "em": [_sha256_norm(order.get("email", ""))],
                    "client_ip_address": client_ip or None,
                    "client_user_agent": user_agent or None,
                },
                "custom_data": {
                    "currency": "USD",
                    "value": float(order.get("price_usd") or 29.0),
                    "content_name": f"VowTune {order.get('tier', 'standard')}",
                },
            }
        ]
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(
                f"https://graph.facebook.com/v21.0/{pixel_id}/events",
                params={"access_token": token},
                json=payload,
            )
            return {"sent": r.status_code == 200, "status": r.status_code}
    except Exception as e:
        return {"sent": False, "error": str(e)}
