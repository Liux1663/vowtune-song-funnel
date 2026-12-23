import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from app.db import (
    DATA_DIR,
    add_ad_spend,
    count_recent_ip_orders,
    create_order,
    get_admin_summary,
    get_latest_order_by_email,
    get_order,
    get_order_by_gift_token,
    init_db,
    list_orders_by_email,
    log_event,
    update_order,
)
from app.lyrics_engine import VIBE_PROMPTS, compose_personalized_lyrics, get_preview_lyrics, get_style_prompt
from app.media_engine import build_gift_video_mp4, build_lyric_poster_pdf, ensure_landing_samples, generate_music_track
from app.tracking import send_meta_capi_purchase

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="VowTune Custom Song Funnel", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _cfg(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def _client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"


def _ip_hash(ip: str) -> str:
    return hashlib.sha256(f"vt_salt_{ip}".encode("utf-8")).hexdigest()[:24]


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    ensure_landing_samples()


class CreateOrderRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    sender_name: str = Field(default="", max_length=60)
    recipient_name: str = Field(..., min_length=1, max_length=60)
    relationship: str = Field(default="Partner / Spouse", max_length=60)
    occasion: str = Field(default="Anniversary", max_length=60)
    vibe_a: str = Field(default="acoustic_folk", max_length=40)
    vibe_b: str = Field(default="modern_country", max_length=40)
    voice_gender: str = Field(default="warm_male", max_length=30)
    favorite_memory: str = Field(default="", max_length=400)
    inside_joke: str = Field(default="", max_length=400)
    unspoken_message: str = Field(default="", max_length=400)
    session_id: str = Field(default="", max_length=64)
    utm_source: str = Field(default="", max_length=64)
    utm_medium: str = Field(default="", max_length=64)
    utm_campaign: str = Field(default="", max_length=128)
    utm_term: str = Field(default="", max_length=128)
    gclid: str = Field(default="", max_length=128)
    fbclid: str = Field(default="", max_length=128)


class EventRequest(BaseModel):
    event_name: str = Field(..., min_length=2, max_length=64)
    session_id: str = Field(default="", max_length=64)
    order_id: str = Field(default="", max_length=64)
    meta: dict = Field(default_factory=dict)
    utm_source: str = Field(default="", max_length=64)
    utm_campaign: str = Field(default="", max_length=128)
    utm_term: str = Field(default="", max_length=128)


class CheckoutRequest(BaseModel):
    tier: str = Field(..., pattern="^(standard|bundle)$")
    selected_version: str = Field(default="a", pattern="^(a|b)$")


class AdSpendRequest(BaseModel):
    spend_date: str = Field(..., min_length=8, max_length=20)
    channel: str = Field(default="Google Ads", max_length=40)
    amount_usd: float = Field(..., ge=0.0, le=5000.0)
    clicks: int = Field(default=0, ge=0)
    impressions: int = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=300)


async def _run_song_pipeline(order_id: str) -> None:
    order = get_order(order_id)
    if not order:
        return
    try:
        memories = json.loads(order["memories_json"] or "{}")
        vibe_a_info = VIBE_PROMPTS.get(order["vibe_a"], VIBE_PROMPTS["acoustic_folk"])
        title, lyrics = await compose_personalized_lyrics(
            recipient_name=order["recipient_name"],
            sender_name=order["sender_name"],
            relationship=order["relationship"],
            occasion=order["occasion"],
            vibe_label=vibe_a_info["label"],
            memories=memories,
        )
        update_order(order_id, song_title=title, lyrics_text=lyrics)

        style_a = get_style_prompt(order["vibe_a"], order["voice_gender"])
        style_b = get_style_prompt(order["vibe_b"], order["voice_gender"])

        (full_a, prev_a, mode_a), (full_b, prev_b, mode_b) = await asyncio.gather(
            generate_music_track(order_id, "a", style_a, lyrics),
            generate_music_track(order_id, "b", style_b, lyrics),
        )

        pdf_path, png_path = await asyncio.to_thread(
            build_lyric_poster_pdf,
            order_id,
            title,
            order["recipient_name"],
            order["sender_name"],
            order["occasion"],
            lyrics,
        )

        update_order(
            order_id,
            status="preview_ready",
            engine_mode=mode_a,
            full_a_path=str(full_a),
            full_b_path=str(full_b),
            preview_a_path=str(prev_a),
            preview_b_path=str(prev_b),
            poster_pdf_path=str(pdf_path),
            poster_png_path=str(png_path),
        )
        log_event(
            "preview_generated",
            order_id=order_id,
            meta={"engine": mode_a, "vibe_a": order["vibe_a"], "vibe_b": order["vibe_b"]},
            utm_source=order["utm_source"],
            utm_campaign=order["utm_campaign"],
            utm_term=order["utm_term"],
        )
    except Exception as exc:
        update_order(order_id, status="failed", error_msg=str(exc)[:300])


def _build_bundle_video_bg(order_id: str, ver: str) -> None:
    order = get_order(order_id)
    if not order or order.get("video_mp4_path"):
        return
    audio_field = "full_a_path" if ver == "a" else "full_b_path"
    audio_str = order.get(audio_field) or order.get("full_a_path") or ""
    if not audio_str:
        return
    src_audio = Path(audio_str)
    if not src_audio.exists():
        return
    try:
        vid = build_gift_video_mp4(
            order_id=order_id,
            song_title=order["song_title"] or f"For {order['recipient_name']}",
            recipient_name=order["recipient_name"],
            sender_name=order["sender_name"],
            occasion=order["occasion"],
            full_audio_path=src_audio,
        )
        if vid:
            update_order(order_id, video_mp4_path=str(vid))
    except Exception as exc:
        print(f"[video_bg] failed for {order_id}: {exc}")


def _finalize_paid_order(
    order_id: str,
    tier: str,
    selected_version: str,
    creem_checkout_id: str = "",
    bg: BackgroundTasks | None = None,
) -> dict:
    order = get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    tier_clean = "bundle" if tier == "bundle" else "standard"
    price = 41.0 if tier_clean == "bundle" else 29.0
    status = "paid_bundle" if tier_clean == "bundle" else "paid_standard"
    ver = "b" if selected_version == "b" else "a"

    already_same_or_higher = (
        order["status"] == "paid_bundle"
        or (order["status"] == "paid_standard" and tier_clean == "standard")
    )
    if already_same_or_higher:
        if tier_clean == "bundle" and not order.get("video_mp4_path"):
            if bg is not None:
                bg.add_task(_build_bundle_video_bg, order_id, order.get("selected_version") or ver)
            else:
                _build_bundle_video_bg(order_id, order.get("selected_version") or ver)
        return get_order(order_id) or order

    # Mark paid IMMEDIATELY (<10ms) so webhook responds 200 OK fast & buyer unlocks MP3/PDF right away
    update_order(
        order_id,
        status=status,
        tier=tier_clean,
        selected_version=ver,
        price_usd=price,
        creem_checkout_id=creem_checkout_id or order.get("creem_checkout_id", ""),
        paid_at=time.time(),
    )
    updated = get_order(order_id)
    log_event(
        "purchase",
        order_id=order_id,
        meta={"tier": tier_clean, "price_usd": price, "version": ver},
        utm_source=updated["utm_source"],
        utm_campaign=updated["utm_campaign"],
        utm_term=updated["utm_term"],
    )

    if tier_clean == "bundle" and not updated.get("video_mp4_path"):
        if bg is not None:
            bg.add_task(_build_bundle_video_bg, order_id, ver)
        else:
            _build_bundle_video_bg(order_id, ver)
            updated = get_order(order_id)
    return updated


async def _verify_creem_checkout_if_needed(order: dict, query_checkout_id: str, bg: BackgroundTasks) -> dict:
    if order["status"] in ("paid_standard", "paid_bundle"):
        return order
    api_key = _cfg("CREEM_API_KEY")
    cid = (query_checkout_id or order.get("creem_checkout_id") or "").strip()
    if not api_key or not cid or not cid.startswith("ch_"):
        return order
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(
                "https://api.creem.io/v1/checkouts",
                params={"checkout_id": cid},
                headers={"x-api-key": api_key},
            )
            if resp.status_code != 200:
                return order
            ch = resp.json()
            ch_status = str(ch.get("status") or "").lower()
            if ch_status not in ("completed", "paid", "succeeded"):
                return order
            meta = ch.get("metadata") or {}
            ref = str(ch.get("request_id") or meta.get("reference_id") or "")
            parts = ref.split(":")
            prod = ch.get("product")
            prod_id = prod.get("id") if isinstance(prod, dict) else str(prod or "")
            is_bundle = (prod_id == "prod_6uOnR5nGLM9xAvifNvJC8M") or (meta.get("tier") == "bundle") or (len(parts) > 1 and parts[1] == "bundle")
            tier = "bundle" if is_bundle else (order.get("tier") or "standard")
            ver = meta.get("selected_version") or (parts[2] if len(parts) > 2 else order.get("selected_version") or "a")
            updated = _finalize_paid_order(order["id"], tier, ver, creem_checkout_id=cid, bg=bg)
            await send_meta_capi_purchase(updated)
            return updated
    except Exception as exc:
        print(f"[creem_verify] error checking {cid}: {exc}")
        return order


def _render_html(filename: str) -> HTMLResponse:
    html = (STATIC_DIR / filename).read_text(encoding="utf-8")
    brand = _cfg("BRAND_NAME", "VowTune")
    legal_name = _cfg("MERCHANT_LEGAL_NAME", "VowTune Digital Content Studio")
    footer_entity = legal_name if brand.lower() in legal_name.lower() else f"{legal_name} ({brand})"
    replacements = {
        "{{BRAND_NAME}}": brand,
        "{{SUPPORT_EMAIL}}": _cfg("SUPPORT_EMAIL", "support@vowtune.com"),
        "{{MERCHANT_LEGAL_NAME}}": legal_name,
        "{{FOOTER_ENTITY}}": footer_entity,
        "{{GOOGLE_ADS_ID}}": _cfg("GOOGLE_ADS_ID", ""),
        "{{GOOGLE_ADS_PURCHASE_LABEL}}": _cfg("GOOGLE_ADS_PURCHASE_LABEL", ""),
        "{{META_PIXEL_ID}}": _cfg("META_PIXEL_ID", ""),
    }
    for k, v in replacements.items():
        html = html.replace(k, v)
    return HTMLResponse(content=html)


@app.get("/", response_class=HTMLResponse)
def page_home():
    return _render_html("index.html")


@app.get("/order/{order_id}", response_class=HTMLResponse)
def page_order(order_id: str):
    if not get_order(order_id):
        raise HTTPException(status_code=404, detail="Order not found")
    return _render_html("order.html")


@app.get("/gift/{gift_token}", response_class=HTMLResponse)
def page_gift(gift_token: str):
    if not get_order_by_gift_token(gift_token):
        raise HTTPException(status_code=404, detail="Gift link not found")
    return _render_html("gift.html")


@app.get("/admin", response_class=HTMLResponse)
def page_admin():
    return _render_html("admin.html")


@app.get("/find", response_class=HTMLResponse)
def page_find():
    return _render_html("find.html")


@app.get("/terms", response_class=HTMLResponse)
@app.get("/privacy", response_class=HTMLResponse)
@app.get("/refund", response_class=HTMLResponse)
@app.get("/contact", response_class=HTMLResponse)
def page_legal():
    return _render_html("legal.html")


@app.get("/health")
def health():
    return {
        "status": "ok",
        "brand": _cfg("BRAND_NAME", "VowTune"),
        "gemini_lyria_configured": bool(_cfg("GEMINI_API_KEY")),
        "fal_configured": bool(_cfg("FAL_KEY")),
        "llm_configured": bool(_cfg("GEMINI_API_KEY") or _cfg("LLM_API_KEY")),
        "creem_configured": bool(_cfg("CREEM_CHECKOUT_29_URL") and _cfg("CREEM_CHECKOUT_41_URL")),
        "creem_api_configured": bool(_cfg("CREEM_API_KEY")),
    }


@app.get("/api/samples/{sample_key}")
def get_sample_audio(sample_key: str):
    if sample_key not in ("anniversary", "christmas", "wedding"):
        raise HTTPException(status_code=404, detail="Sample not found")
    p = DATA_DIR / "samples" / f"sample_{sample_key}.mp3"
    if not p.exists():
        p = DATA_DIR / "samples" / f"sample_{sample_key}.wav"
    if not p.exists():
        ensure_landing_samples()
        p = DATA_DIR / "samples" / f"sample_{sample_key}.mp3"
    return FileResponse(str(p), media_type="audio/mpeg" if p.suffix == ".mp3" else "audio/wav")


@app.post("/api/event")
def api_log_event(req: EventRequest):
    utm_source = req.utm_source
    utm_campaign = req.utm_campaign
    utm_term = req.utm_term
    if req.order_id and not utm_source:
        o = get_order(req.order_id)
        if o:
            utm_source = o.get("utm_source") or ""
            utm_campaign = utm_campaign or (o.get("utm_campaign") or "")
            utm_term = utm_term or (o.get("utm_term") or "")
    log_event(
        event_name=req.event_name,
        session_id=req.session_id,
        order_id=req.order_id,
        meta=req.meta,
        utm_source=utm_source,
        utm_campaign=utm_campaign,
        utm_term=utm_term,
    )
    return {"ok": True}


@app.post("/api/orders")
async def api_create_order(req: CreateOrderRequest, request: Request, bg: BackgroundTasks):
    clean_email = req.email.strip().lower()
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$", clean_email):
        raise HTTPException(status_code=422, detail="Please enter a valid email address (e.g. name@example.com).")

    ip = _client_ip(request)
    iph = _ip_hash(ip)
    max_free = int(_cfg("MAX_FREE_PER_IP_24H", "5") or "5")
    if ip not in ("127.0.0.1", "::1") and count_recent_ip_orders(iph) >= max_free:
        raise HTTPException(
            status_code=429,
            detail="You have reached the free preview limit for today. Use 'Find My Song' to access your existing previews or contact support.",
        )

    vibe_a = req.vibe_a if req.vibe_a in VIBE_PROMPTS else "acoustic_folk"
    vibe_b = req.vibe_b if req.vibe_b in VIBE_PROMPTS else "modern_country"
    if vibe_b == vibe_a:
        vibe_b = "modern_country" if vibe_a != "modern_country" else "acoustic_folk"

    order_id = "vt_" + secrets.token_hex(6)
    gift_token = "gift_" + secrets.token_hex(8)
    memories = {
        "favorite_memory": req.favorite_memory.strip(),
        "inside_joke": req.inside_joke.strip(),
        "unspoken_message": req.unspoken_message.strip(),
    }
    create_order(
        {
            "id": order_id,
            "gift_token": gift_token,
            "email": req.email.strip().lower(),
            "sender_name": req.sender_name.strip(),
            "recipient_name": req.recipient_name.strip(),
            "relationship": req.relationship.strip(),
            "occasion": req.occasion.strip(),
            "vibe_a": vibe_a,
            "vibe_b": vibe_b,
            "voice_gender": req.voice_gender,
            "memories_json": json.dumps(memories, ensure_ascii=False),
            "status": "generating",
            "ip_hash": iph,
            "utm_source": req.utm_source,
            "utm_medium": req.utm_medium,
            "utm_campaign": req.utm_campaign,
            "utm_term": req.utm_term,
            "gclid": req.gclid,
            "fbclid": req.fbclid,
            "created_at": time.time(),
        }
    )
    log_event(
        "order_submitted",
        session_id=req.session_id,
        order_id=order_id,
        meta={"occasion": req.occasion, "vibe_a": vibe_a, "vibe_b": vibe_b},
        utm_source=req.utm_source,
        utm_campaign=req.utm_campaign,
        utm_term=req.utm_term,
    )
    bg.add_task(_run_song_pipeline, order_id)
    return {"order_id": order_id, "redirect_url": f"/order/{order_id}"}


class LookupRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)


@app.post("/api/orders/lookup")
def api_lookup_orders(req: LookupRequest):
    rows = list_orders_by_email(req.email)
    out = []
    for r in rows:
        is_paid = r["status"] in ("paid_standard", "paid_bundle")
        out.append(
            {
                "id": r["id"],
                "recipient_name": r["recipient_name"],
                "occasion": r["occasion"],
                "song_title": r["song_title"] or f"For {r['recipient_name']}",
                "status": r["status"],
                "is_paid": is_paid,
                "order_url": f"/order/{r['id']}",
                "gift_url": f"/gift/{r['gift_token']}" if is_paid else "",
            }
        )
    return {"orders": out}


@app.get("/api/orders/{order_id}")
async def api_get_order(
    order_id: str,
    bg: BackgroundTasks,
    verify: int = Query(default=0),
    checkout_id: str = Query(default=""),
):
    order = get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if verify or checkout_id:
        order = await _verify_creem_checkout_if_needed(order, checkout_id, bg)

    is_paid = order["status"] in ("paid_standard", "paid_bundle")
    is_bundle = order["status"] == "paid_bundle"
    if is_bundle and not order.get("video_mp4_path"):
        bg.add_task(_build_bundle_video_bg, order_id, order.get("selected_version") or "a")
    visible_lyrics, locked_lyrics = get_preview_lyrics(order["lyrics_text"] or "")

    return {
        "id": order["id"],
        "status": order["status"],
        "engine_mode": order["engine_mode"],
        "recipient_name": order["recipient_name"],
        "sender_name": order["sender_name"],
        "relationship": order["relationship"],
        "occasion": order["occasion"],
        "vibe_a": order["vibe_a"],
        "vibe_a_label": VIBE_PROMPTS.get(order["vibe_a"], {}).get("label", order["vibe_a"]),
        "vibe_b": order["vibe_b"],
        "vibe_b_label": VIBE_PROMPTS.get(order["vibe_b"], {}).get("label", order["vibe_b"]),
        "song_title": order["song_title"],
        "lyrics_visible": order["lyrics_text"] if is_paid else visible_lyrics,
        "lyrics_locked_preview": "" if is_paid else locked_lyrics,
        "is_paid": is_paid,
        "is_bundle": is_bundle,
        "tier": order["tier"],
        "selected_version": order["selected_version"],
        "price_usd": order["price_usd"],
        "preview_a_url": f"/api/preview/{order_id}/a" if order["preview_a_path"] else "",
        "preview_b_url": f"/api/preview/{order_id}/b" if order["preview_b_path"] else "",
        "gift_url": f"/gift/{order['gift_token']}" if is_paid else "",
        "video_pending": bool(is_bundle and not order.get("video_mp4_path")),
        "downloads": {
            "mp3_a": f"/api/download/{order_id}/mp3_a" if (is_paid and (is_bundle or order["selected_version"] == "a")) else "",
            "mp3_b": f"/api/download/{order_id}/mp3_b" if (is_paid and (is_bundle or order["selected_version"] == "b")) else "",
            "poster_pdf": f"/api/download/{order_id}/poster_pdf" if is_paid else "",
            "video_mp4": f"/api/download/{order_id}/video_mp4" if (is_bundle and order["video_mp4_path"]) else "",
        },
        "creem_live": bool(_cfg("CREEM_API_KEY") or (_cfg("CREEM_CHECKOUT_29_URL") and _cfg("CREEM_CHECKOUT_41_URL"))),
        "allow_local_test_unlock": _cfg("ALLOW_LOCAL_TEST_UNLOCK", "1") == "1",
        "error_msg": order["error_msg"],
    }


@app.get("/api/gift/{gift_token}")
def api_get_gift(gift_token: str):
    order = get_order_by_gift_token(gift_token)
    if not order:
        raise HTTPException(status_code=404, detail="Gift not found")
    if order["status"] not in ("paid_standard", "paid_bundle"):
        raise HTTPException(status_code=402, detail="Gift has not been unlocked yet")
    is_bundle = order["status"] == "paid_bundle"
    return {
        "order_id": order["id"],
        "recipient_name": order["recipient_name"],
        "sender_name": order["sender_name"],
        "occasion": order["occasion"],
        "song_title": order["song_title"],
        "lyrics": order["lyrics_text"],
        "vibe_a_label": VIBE_PROMPTS.get(order["vibe_a"], {}).get("label", order["vibe_a"]),
        "vibe_b_label": VIBE_PROMPTS.get(order["vibe_b"], {}).get("label", order["vibe_b"]),
        "is_bundle": is_bundle,
        "selected_version": order["selected_version"],
        "audio_primary_url": f"/api/download/{order['id']}/{'mp3_b' if (not is_bundle and order['selected_version']=='b') else 'mp3_a'}?inline=1",
        "audio_secondary_url": f"/api/download/{order['id']}/mp3_b?inline=1" if is_bundle else "",
        "downloads": {
            "mp3_a": f"/api/download/{order['id']}/mp3_a" if (is_bundle or order["selected_version"] == "a") else "",
            "mp3_b": f"/api/download/{order['id']}/mp3_b" if (is_bundle or order["selected_version"] == "b") else "",
            "poster_pdf": f"/api/download/{order['id']}/poster_pdf",
            "video_mp4": f"/api/download/{order['id']}/video_mp4" if (is_bundle and order["video_mp4_path"]) else "",
        },
    }


@app.get("/api/preview/{order_id}/{variant}")
def api_stream_preview(order_id: str, variant: str):
    order = get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    path_str = order["preview_a_path"] if variant == "a" else order["preview_b_path"]
    p = Path(path_str) if path_str else Path("")
    if not p.exists():
        raise HTTPException(status_code=404, detail="Preview not ready")
    return FileResponse(str(p), media_type="audio/mpeg" if p.suffix == ".mp3" else "audio/wav")


@app.get("/api/download/{order_id}/{asset}")
def api_download_asset(order_id: str, asset: str, inline: int = Query(default=0)):
    order = get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["status"] not in ("paid_standard", "paid_bundle"):
        raise HTTPException(status_code=402, detail="Payment required to unlock full assets")

    is_bundle = order["status"] == "paid_bundle"
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", (order["recipient_name"] or "song")).strip("_")[:32] or "song"

    if asset == "mp3_a":
        if not is_bundle and order["selected_version"] != "a":
            raise HTTPException(status_code=403, detail="Version A not included in this tier")
        p = Path(order["full_a_path"])
        media_type, fname = "audio/mpeg", f"VowTune_{safe_name}_VersionA.mp3"
    elif asset == "mp3_b":
        if not is_bundle and order["selected_version"] != "b":
            raise HTTPException(status_code=403, detail="Version B not included in this tier")
        p = Path(order["full_b_path"])
        media_type, fname = "audio/mpeg", f"VowTune_{safe_name}_VersionB.mp3"
    elif asset == "poster_pdf":
        p = Path(order["poster_pdf_path"])
        media_type, fname = "application/pdf", f"VowTune_{safe_name}_LyricPoster.pdf"
    elif asset == "video_mp4":
        if not is_bundle or not order["video_mp4_path"]:
            raise HTTPException(status_code=403, detail="Video is included in the Complete Keepsake Bundle")
        p = Path(order["video_mp4_path"])
        media_type, fname = "video/mp4", f"VowTune_{safe_name}_KeepsakeVideo.mp4"
    else:
        raise HTTPException(status_code=404, detail="Unknown asset")

    if not p.exists():
        raise HTTPException(status_code=404, detail="Asset file missing")
    if inline:
        return FileResponse(str(p), media_type=media_type)
    return FileResponse(str(p), media_type=media_type, filename=fname)


@app.post("/api/checkout/{order_id}")
async def api_start_checkout(order_id: str, req: CheckoutRequest, request: Request, bg: BackgroundTasks):
    order = get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    update_order(order_id, tier=req.tier, selected_version=req.selected_version)
    log_event(
        "checkout_click",
        order_id=order_id,
        meta={"tier": req.tier, "version": req.selected_version, "price_usd": 41 if req.tier == "bundle" else 29},
        utm_source=order["utm_source"],
        utm_campaign=order["utm_campaign"],
        utm_term=order["utm_term"],
    )

    base_checkout = _cfg("CREEM_CHECKOUT_41_URL") if req.tier == "bundle" else _cfg("CREEM_CHECKOUT_29_URL")
    app_base = _cfg("APP_BASE_URL", str(request.base_url).rstrip("/")).rstrip("/")
    success_url = f"{app_base}/order/{order_id}?paid=1"
    ref_id = f"{order_id}:{req.tier}:{req.selected_version}"

    # Priority 1: Official Creem Live Checkout Session API (guarantees dynamic success_url + metadata + instant verify!)
    creem_api_key = _cfg("CREEM_API_KEY")
    prod_id = _cfg("CREEM_PRODUCT_41_ID") if req.tier == "bundle" else _cfg("CREEM_PRODUCT_29_ID")
    if not prod_id and base_checkout:
        m = re.search(r"(prod_[A-Za-z0-9]+)", base_checkout)
        if m:
            prod_id = m.group(1)

    if creem_api_key and prod_id:
        try:
            async with httpx.AsyncClient(timeout=18.0) as client:
                resp = await client.post(
                    "https://api.creem.io/v1/checkouts",
                    headers={"x-api-key": creem_api_key, "Content-Type": "application/json"},
                    json={
                        "product_id": prod_id,
                        "request_id": ref_id,
                        "success_url": success_url,
                        "customer": {"email": order["email"]},
                        "metadata": {
                            "order_id": order_id,
                            "reference_id": ref_id,
                            "tier": req.tier,
                            "selected_version": req.selected_version,
                        },
                    },
                )
                if resp.status_code in (200, 201):
                    ch = resp.json()
                    ch_url = ch.get("checkout_url")
                    ch_id = ch.get("id") or ""
                    if ch_url:
                        if ch_id:
                            update_order(order_id, creem_checkout_id=ch_id)
                        return {"mode": "creem_api", "checkout_url": ch_url, "checkout_id": ch_id}
                print(f"[creem_api] checkout create returned {resp.status_code}: {resp.text[:250]}")
        except Exception as exc:
            print(f"[creem_api] checkout create failed, falling back to static link: {exc}")

    # Priority 2: Static Creem Payment Link fallback (with metadata[] query format)
    if base_checkout:
        sep = "&" if "?" in base_checkout else "?"
        params = urlencode(
            {
                "metadata[reference_id]": ref_id,
                "metadata[order_id]": order_id,
                "reference_id": ref_id,
                "customer_email": order["email"],
                "success_url": success_url,
            }
        )
        return {"mode": "creem", "checkout_url": f"{base_checkout}{sep}{params}"}

    if _cfg("ALLOW_LOCAL_TEST_UNLOCK", "1") == "1":
        updated = _finalize_paid_order(order_id, req.tier, req.selected_version, creem_checkout_id="local_demo_paid", bg=bg)
        await send_meta_capi_purchase(updated, _client_ip(request), request.headers.get("user-agent", ""))
        return {"mode": "local_demo", "unlocked": True, "gift_url": f"/gift/{updated['gift_token']}"}

    raise HTTPException(status_code=503, detail="Checkout gateway is not configured yet.")


@app.post("/api/webhooks/creem")
async def api_creem_webhook(
    request: Request,
    bg: BackgroundTasks,
    creem_signature: str = Header(default="", alias="creem-signature"),
):
    raw = await request.body()
    secret = _cfg("CREEM_WEBHOOK_SECRET")
    if secret:
        expected = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, creem_signature or ""):
            raise HTTPException(status_code=401, detail="Invalid Creem webhook signature")

    payload = json.loads(raw.decode("utf-8") or "{}")
    event_type = payload.get("eventType") or payload.get("type") or ""
    if event_type not in ("checkout.completed", "order.paid", "payment.succeeded"):
        return {"ok": True, "ignored": event_type}

    obj = payload.get("object") or payload.get("data") or payload
    meta = obj.get("metadata") or {}
    ref = str(obj.get("request_id") or meta.get("reference_id") or obj.get("reference_id") or "")
    parts = ref.split(":")
    order_id = str(meta.get("order_id") or (parts[0] if parts else "") or "")

    prod = obj.get("product") or {}
    prod_id = str(prod.get("id") if isinstance(prod, dict) else (prod or obj.get("product_id") or ""))
    ord_obj = obj.get("order") or {}
    amount_cents = float(ord_obj.get("total_amount") or ord_obj.get("amount") or obj.get("amount") or (prod.get("price") if isinstance(prod, dict) else 0) or 0)
    is_bundle_prod = (prod_id == "prod_6uOnR5nGLM9xAvifNvJC8M") or (amount_cents >= 3500)
    tier = str(meta.get("tier") or (parts[1] if len(parts) > 1 else ("bundle" if is_bundle_prod else "standard")))
    version = str(meta.get("selected_version") or (parts[2] if len(parts) > 2 else "a"))

    matched_order = get_order(order_id) if order_id else None
    if not matched_order:
        cust_email = str((obj.get("customer") or {}).get("email") or obj.get("customer_email") or "")
        matched_order = get_latest_order_by_email(cust_email)
        if matched_order:
            order_id = matched_order["id"]
            if matched_order.get("selected_version") in ("a", "b"):
                version = matched_order["selected_version"]

    if not matched_order:
        return JSONResponse({"ok": False, "detail": "Unmatched order"}, status_code=200)

    updated = _finalize_paid_order(order_id, tier, version, creem_checkout_id=str(obj.get("id") or ""), bg=bg)
    await send_meta_capi_purchase(updated)
    return {"ok": True, "order_id": order_id, "status": updated["status"]}


def _check_admin(password: str) -> None:
    expected = _cfg("ADMIN_PASSWORD", "vowtune2026")
    if password != expected:
        raise HTTPException(status_code=401, detail="Invalid admin password")


@app.get("/api/admin/summary")
def api_admin_summary(password: str = Query(default="")):
    _check_admin(password)
    return get_admin_summary()


@app.post("/api/admin/spend")
def api_admin_add_spend(req: AdSpendRequest, password: str = Query(default="")):
    _check_admin(password)
    add_ad_spend(req.spend_date, req.channel, req.amount_usd, req.clicks, req.impressions, req.notes)
    return {"ok": True, "summary": get_admin_summary()}
