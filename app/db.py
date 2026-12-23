import json
import os
import sqlite3
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("VOWTUNE_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "vowtune.db"


def ensure_dirs() -> None:
    for sub in ("", "audio", "previews", "posters", "videos", "samples"):
        (DATA_DIR / sub).mkdir(parents=True, exist_ok=True)


def get_conn() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                gift_token TEXT UNIQUE NOT NULL,
                email TEXT NOT NULL,
                sender_name TEXT DEFAULT '',
                recipient_name TEXT NOT NULL,
                relationship TEXT NOT NULL,
                occasion TEXT NOT NULL,
                vibe_a TEXT NOT NULL,
                vibe_b TEXT NOT NULL,
                voice_gender TEXT DEFAULT 'warm_male',
                memories_json TEXT NOT NULL,
                song_title TEXT DEFAULT '',
                lyrics_text TEXT DEFAULT '',
                status TEXT DEFAULT 'generating',
                engine_mode TEXT DEFAULT 'demo',
                selected_version TEXT DEFAULT 'a',
                tier TEXT DEFAULT '',
                price_usd REAL DEFAULT 0,
                creem_checkout_id TEXT DEFAULT '',
                full_a_path TEXT DEFAULT '',
                full_b_path TEXT DEFAULT '',
                preview_a_path TEXT DEFAULT '',
                preview_b_path TEXT DEFAULT '',
                poster_pdf_path TEXT DEFAULT '',
                poster_png_path TEXT DEFAULT '',
                video_mp4_path TEXT DEFAULT '',
                error_msg TEXT DEFAULT '',
                ip_hash TEXT DEFAULT '',
                utm_source TEXT DEFAULT '',
                utm_medium TEXT DEFAULT '',
                utm_campaign TEXT DEFAULT '',
                utm_term TEXT DEFAULT '',
                gclid TEXT DEFAULT '',
                fbclid TEXT DEFAULT '',
                created_at REAL NOT NULL,
                paid_at REAL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS funnel_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT DEFAULT '',
                order_id TEXT DEFAULT '',
                event_name TEXT NOT NULL,
                meta_json TEXT DEFAULT '{}',
                utm_source TEXT DEFAULT '',
                utm_campaign TEXT DEFAULT '',
                utm_term TEXT DEFAULT '',
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ad_spend (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                spend_date TEXT NOT NULL,
                channel TEXT NOT NULL,
                amount_usd REAL NOT NULL,
                clicks INTEGER DEFAULT 0,
                impressions INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_orders_created ON orders(created_at);
            CREATE INDEX IF NOT EXISTS idx_orders_ip ON orders(ip_hash, created_at);
            CREATE INDEX IF NOT EXISTS idx_orders_token ON orders(gift_token);
            CREATE INDEX IF NOT EXISTS idx_events_name ON funnel_events(event_name, created_at);
            """
        )
        conn.commit()
    finally:
        conn.close()


def count_recent_ip_orders(ip_hash: str, window_seconds: int = 86400) -> int:
    cutoff = time.time() - window_seconds
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE ip_hash = ? AND created_at >= ? AND status != 'failed'",
            (ip_hash, cutoff),
        ).fetchone()
        return int(row["c"]) if row else 0
    finally:
        conn.close()


def create_order(order: dict) -> None:
    conn = get_conn()
    try:
        cols = list(order.keys())
        placeholders = ",".join(["?"] * len(cols))
        conn.execute(
            f"INSERT INTO orders ({','.join(cols)}) VALUES ({placeholders})",
            [order[k] for k in cols],
        )
        conn.commit()
    finally:
        conn.close()


def update_order(order_id: str, **fields) -> None:
    if not fields:
        return
    conn = get_conn()
    try:
        sets = ", ".join([f"{k} = ?" for k in fields.keys()])
        vals = list(fields.values()) + [order_id]
        conn.execute(f"UPDATE orders SET {sets} WHERE id = ?", vals)
        conn.commit()
    finally:
        conn.close()


def get_order(order_id: str) -> dict | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_order_by_gift_token(token: str) -> dict | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM orders WHERE gift_token = ?", (token,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_latest_order_by_email(email: str) -> dict | None:
    em = (email or "").strip().lower()
    if not em:
        return None
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM orders WHERE email = ? ORDER BY created_at DESC LIMIT 1",
            (em,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_orders_by_email(email: str, limit: int = 10) -> list[dict]:
    em = (email or "").strip().lower()
    if not em:
        return []
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT id, gift_token, recipient_name, occasion, song_title, status, price_usd, created_at FROM orders WHERE email = ? ORDER BY created_at DESC LIMIT ?",
            (em, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def log_event(
    event_name: str,
    session_id: str = "",
    order_id: str = "",
    meta: dict | None = None,
    utm_source: str = "",
    utm_campaign: str = "",
    utm_term: str = "",
) -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO funnel_events (session_id, order_id, event_name, meta_json, utm_source, utm_campaign, utm_term, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id[:64],
                order_id[:64],
                event_name[:64],
                json.dumps(meta or {}, ensure_ascii=False),
                utm_source[:64],
                utm_campaign[:128],
                utm_term[:128],
                time.time(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def add_ad_spend(spend_date: str, channel: str, amount_usd: float, clicks: int, impressions: int, notes: str) -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO ad_spend (spend_date, channel, amount_usd, clicks, impressions, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (spend_date, channel, float(amount_usd), int(clicks), int(impressions), notes[:300], time.time()),
        )
        conn.commit()
    finally:
        conn.close()


def get_admin_summary() -> dict:
    conn = get_conn()
    try:
        events = {
            r["event_name"]: int(r["c"])
            for r in conn.execute("SELECT event_name, COUNT(*) AS c FROM funnel_events GROUP BY event_name").fetchall()
        }
        google_events = {
            r["event_name"]: int(r["c"])
            for r in conn.execute(
                "SELECT event_name, COUNT(*) AS c FROM funnel_events WHERE utm_source = 'google' GROUP BY event_name"
            ).fetchall()
        }
        orders = [dict(r) for r in conn.execute("SELECT * FROM orders ORDER BY created_at DESC LIMIT 50").fetchall()]
        paid_orders = [o for o in orders if o["status"] in ("paid_standard", "paid_bundle")]
        total_revenue = round(sum(float(o["price_usd"] or 0) for o in paid_orders), 2)
        spend_rows = [dict(r) for r in conn.execute("SELECT * FROM ad_spend ORDER BY spend_date DESC, id DESC LIMIT 60").fetchall()]
        total_spend = round(sum(float(s["amount_usd"] or 0) for s in spend_rows), 2)
        total_clicks = sum(int(s["clicks"] or 0) for s in spend_rows)
        paid_count = len(paid_orders)
        cpa = round(total_spend / paid_count, 2) if paid_count > 0 else None
        aov = round(total_revenue / paid_count, 2) if paid_count > 0 else None
        roas = round(total_revenue / total_spend, 2) if total_spend > 0 else None
        paywall_views = events.get("paywall_view", 0)
        checkout_clicks = events.get("checkout_click", 0)
        paywall_ctr = round((checkout_clicks / paywall_views) * 100, 1) if paywall_views > 0 else 0.0

        # $300 Stop-Loss Traffic Light
        if total_spend < 20:
            verdict = "READY"
            verdict_text = "准备就绪：等待第 1 轮 $100（$20/天×5天）实投数据。"
        elif paid_count >= 2 and (roas or 0) >= 1.0:
            verdict = "GREEN"
            verdict_text = f"绿灯放量：已验证真实买单 {paid_count} 笔（ROAS {roas}x），保留胜出关键词进入第 2 轮 $180 放大！"
        elif paid_count >= 1 or paywall_ctr >= 6.0:
            verdict = "YELLOW"
            verdict_text = f"黄灯优化：已有强购买意愿（成交 {paid_count} 笔 / 付费墙点击率 {paywall_ctr}%），优化掉率最高步骤后再加预算。"
        elif total_spend >= 100 and paid_count == 0 and paywall_ctr < 3.0:
            verdict = "RED"
            verdict_text = "红灯止损：首轮 $100 已满且 0 成交、付费墙点击 <3%，立即停投保住剩余 $180！"
        else:
            verdict = "TESTING"
            verdict_text = f"第 1 轮测试进行中（已消耗 ${total_spend:.2f} / $100 首轮上限），继续观察到 $100 节点。"

        return {
            "events": events,
            "google_events": google_events,
            "google_orders": sum(1 for o in orders if o.get("utm_source") == "google"),
            "total_orders": len(orders),
            "paid_count": paid_count,
            "total_revenue": total_revenue,
            "total_spend": total_spend,
            "total_clicks": total_clicks,
            "avg_cpc": round(total_spend / total_clicks, 2) if total_clicks > 0 else None,
            "cpa": cpa,
            "aov": aov,
            "roas": roas,
            "paywall_ctr": paywall_ctr,
            "budget_cap": 300.0,
            "budget_remaining": round(max(0.0, 300.0 - total_spend), 2),
            "verdict": verdict,
            "verdict_text": verdict_text,
            "orders": orders,
            "spend_rows": spend_rows,
        }
    finally:
        conn.close()
