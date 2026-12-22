import asyncio
import os
import re
import httpx

VIBE_PROMPTS = {
    "acoustic_folk": {
        "label": "Warm Acoustic Folk",
        "desc": "Fingerpicked acoustic guitar, warm intimate studio vocals, soft piano swells",
        "style_prompt": "Warm indie acoustic folk ballad, intimate fingerpicked acoustic guitar, subtle soft strings, heartfelt studio vocal, 86 BPM, organic warm analog mix, emotional storytelling",
    },
    "modern_country": {
        "label": "Modern Country Ballad",
        "desc": "Nashville acoustic & pedal steel, heartfelt storytelling chorus, warm radio polish",
        "style_prompt": "Modern Nashville country love ballad, warm acoustic guitar, gentle pedal steel, steady soft snare, heartfelt emotional vocal, 92 BPM, radio-ready rich production",
    },
    "soul_rnb": {
        "label": "90s Soul & R&B",
        "desc": "Velvety electric piano, smooth groove, soulful harmonies and rich chorus",
        "style_prompt": "Smooth 90s R&B soul ballad, warm Rhodes electric piano, deep mellow bassline, subtle finger snaps, velvety soulful vocal harmonies, 78 BPM, romantic late-night studio sound",
    },
    "piano_cinematic": {
        "label": "Cinematic Piano Ballad",
        "desc": "Grand piano opening building into soaring cello & heartfelt chorus",
        "style_prompt": "Cinematic grand piano love ballad, delicate intimate piano opening, swelling warm cello and strings in chorus, clear emotional vocal, 74 BPM, tear-jerking wedding soundtrack feel",
    },
    "indie_pop": {
        "label": "Upbeat Indie Pop",
        "desc": "Bright guitar shimmer, feel-good driving rhythm, joyful sing-along chorus",
        "style_prompt": "Feel-good upbeat indie pop anthem, shimmering clean electric guitar, warm synth pad, uplifting clap groove, bright joyful vocal, 108 BPM, sunny celebratory energy",
    },
}

VOICE_MODIFIERS = {
    "warm_male": "warm tender male vocal",
    "warm_female": "warm expressive female vocal",
    "duet": "intimate male and female vocal duet",
}


def get_style_prompt(vibe_key: str, voice_gender: str) -> str:
    base = VIBE_PROMPTS.get(vibe_key, VIBE_PROMPTS["acoustic_folk"])["style_prompt"]
    voice = VOICE_MODIFIERS.get(voice_gender, VOICE_MODIFIERS["warm_male"])
    return f"{base}, {voice}, crisp studio mastering"


def _clean_phrase(text: str, fallback: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    return t[:140] if t else fallback


def _fallback_compose(
    recipient_name: str,
    sender_name: str,
    relationship: str,
    occasion: str,
    memories: dict,
) -> tuple[str, str]:
    name = _clean_phrase(recipient_name, "My Love")
    sender = _clean_phrase(sender_name, "Me")
    met = _clean_phrase(memories.get("favorite_memory", ""), "the first night we talked past midnight")
    joke = _clean_phrase(memories.get("inside_joke", ""), "the quiet laugh only the two of us share")
    wish = _clean_phrase(memories.get("unspoken_message", ""), "you are still the best part of every ordinary day")
    occ = _clean_phrase(occasion, "every season ahead")

    title = f"For {name} (Every Ordinary Day)"
    lyrics = f"""[Verse 1]
I still go back to {met}
How the whole room slowed down when you walked in
Didn't know a single moment could change the rest of my life
Now I measure all my best days by the look in your eyes

[Chorus]
Oh {name}, if I don't say it loud enough
Through the busy weeks and the quiet stuff
{wish}
From {occ} to the years we haven't seen yet
You're the home my heart will never forget

[Verse 2]
Still makes me smile thinking of {joke}
Little things nobody else would ever understand
Coffee on the counter, keys by the front door
Every year with you I somehow love you more

[Chorus]
Oh {name}, if I don't say it loud enough
Through the busy weeks and the quiet stuff
{wish}
From {occ} to the years we haven't seen yet
You're the home my heart will never forget

[Bridge]
So tonight press play and hear what I meant to say
When the words got stuck in the rush of the day
Every mile, every laugh, every hand I got to hold
You turned our little story into pure solid gold

[Outro]
Happy {occ}, {name}
Always yours, {sender}"""
    return title, lyrics


def _parse_title_and_lyrics(text: str, recipient_name: str) -> tuple[str, str] | None:
    lines = [ln.strip() for ln in (text or "").strip().splitlines()]
    title = f"For {recipient_name}"
    body_lines = []
    for ln in lines:
        cleaned = ln.lstrip("#* ").strip()
        if cleaned.upper().startswith("TITLE:"):
            title = cleaned.split(":", 1)[1].strip().strip('"').strip("*")
        else:
            body_lines.append(ln.replace("**", ""))
    lyrics = "\n".join(body_lines).strip()
    if "chorus" not in lyrics.lower() or len(lyrics) < 120:
        return None
    return title[:80], lyrics


async def compose_personalized_lyrics(
    recipient_name: str,
    sender_name: str,
    relationship: str,
    occasion: str,
    vibe_label: str,
    memories: dict,
) -> tuple[str, str]:
    system_prompt = (
        "You are an elite Nashville & indie songwriter crafting deeply personal gift songs. "
        "STRICT ANTI-CLICHE RULES: NEVER use words like 'tapestry', 'symphony', 'beacon', 'journey of life', "
        "or lazy rhymes like 'forever/together'. Use concrete sensory details from the user's real memories. "
        "Structure with exact tags: [Verse 1], [Chorus], [Verse 2], [Chorus], [Bridge], [Outro]. "
        "Keep total length 170-230 words so it sings naturally in a 2.5 to 3 minute track. "
        "First line MUST be: TITLE: <short memorable song title>"
    )
    user_prompt = (
        f"Recipient Name: {recipient_name}\n"
        f"From: {sender_name or 'Someone who loves them'}\n"
        f"Relationship: {relationship}\n"
        f"Occasion: {occasion}\n"
        f"Musical Vibe: {vibe_label}\n"
        f"Favorite Memory / How they met: {memories.get('favorite_memory', '')}\n"
        f"Inside Joke / Nickname / Little Habit: {memories.get('inside_joke', '')}\n"
        f"One Thing They Wish They Said More Often: {memories.get('unspoken_message', '')}\n"
        "Weave the recipient's exact first name into the Chorus, and include every specific memory naturally."
    )

    # Priority 1: Google Gemini API (free tier text lyrics)
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        gemini_model = os.getenv("GEMINI_LYRICS_MODEL", "gemini-3.5-flash-lite").strip()
        if gemini_model == "gemini-2.5-flash":
            gemini_model = "gemini-3.5-flash-lite"
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=35.0) as client:
                    resp = await client.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent",
                        headers={"x-goog-api-key": gemini_key, "Content-Type": "application/json"},
                        json={
                            "systemInstruction": {"parts": [{"text": system_prompt}]},
                            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                            "generationConfig": {"temperature": 0.85},
                        },
                    )
                    resp.raise_for_status()
                    cands = resp.json().get("candidates") or []
                    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                    text = "\n".join(p.get("text", "") for p in parts if p.get("text"))
                    parsed = _parse_title_and_lyrics(text, recipient_name)
                    if parsed:
                        return parsed
                    print(f"[lyrics_engine] Gemini attempt {attempt + 1} returned unparseable output (len={len(text)})")
            except Exception as exc:
                print(f"[lyrics_engine] Gemini attempt {attempt + 1} failed: {exc}")
            if attempt == 0:
                await asyncio.sleep(1.5)

    # Priority 2: OpenAI / DeepSeek / OpenRouter compatible API
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if api_key:
        base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "temperature": 0.85,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                text = resp.json()["choices"][0]["message"]["content"].strip()
                parsed = _parse_title_and_lyrics(text, recipient_name)
                if parsed:
                    return parsed
        except Exception:
            pass

    return _fallback_compose(recipient_name, sender_name, relationship, occasion, memories)


def get_preview_lyrics(full_lyrics: str) -> tuple[str, str]:
    """Split lyrics into visible hook (Verse 1 + Chorus 1) and locked remainder."""
    marker = "[Verse 2]"
    idx = full_lyrics.find(marker)
    if idx > 0:
        return full_lyrics[:idx].strip(), full_lyrics[idx:].strip()
    lines = full_lyrics.splitlines()
    split_at = max(6, len(lines) // 2)
    return "\n".join(lines[:split_at]).strip(), "\n".join(lines[split_at:]).strip()
