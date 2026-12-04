import asyncio
import math
import os
import re
from pathlib import Path
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

PORT = int(os.environ.get("PORT", 8080))
BOT_TOKEN = os.environ.get("MEBEL_BOT_TOKEN", "").strip()
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
PUBLIC_DIR = Path(__file__).parent / "public"

USER_MODELS = {}
CUSTOM_MATERIALS = {
    "oq": {"name": "Oq LDSP 16mm", "price_per_sheet": 480000},
    "eman": {"name": "Eman (Dub) LDSP 16mm", "price_per_sheet": 560000},
    "antratsit": {"name": "Antratsit LDSP 16mm", "price_per_sheet": 590000},
    "yongoq": {"name": "Yong'oq LDSP 16mm", "price_per_sheet": 620000},
}
SHEET_AREA_M2 = (2750 * 1830) / 1_000_000


def parse_furniture_prompt(text: str) -> dict:
    low = text.lower()
    m_type = "garderob"
    if "oshxona" in low or "kuxnya" in low:
        m_type = "oshxona"
    elif "komod" in low or "tumba" in low:
        m_type = "komod"
    elif "spalniy" in low or "kravat" in low:
        m_type = "spalniy"

    dims = re.search(r"(\d{3,4})\s*[xх×*]\s*(\d{3,4})\s*[xх×*]\s*(\d{3,4})", low)
    if dims:
        w, h, d = int(dims.group(1)), int(dims.group(2)), int(dims.group(3))
    elif m_type == "oshxona":
        w, h, d = 800, 820, 560
    elif m_type == "komod":
        w, h, d = 900, 850, 450
    else:
        w, h, d = 1200, 2100, 600

    w = max(300, min(4000, w))
    h = max(300, min(3200, h))
    d = max(200, min(1200, d))

    doors_m = re.search(r"(\d+)\s*eshik", low)
    shelves_m = re.search(r"(\d+)\s*polka", low)
    drawers_m = re.search(r"(\d+)\s*tortma", low)

    doors = int(doors_m.group(1)) if doors_m else (0 if m_type == "komod" else max(1, round(w / 450)))
    shelves = int(shelves_m.group(1)) if shelves_m else (1 if m_type == "komod" else 4)
    drawers = int(drawers_m.group(1)) if drawers_m else (4 if m_type == "komod" else 2)

    mat = "oq"
    for key in CUSTOM_MATERIALS:
        if key in low:
            mat = key
            break

    return {
        "type": m_type, "w": w, "h": h, "d": d,
        "doors": max(0, min(10, doors)),
        "shelves": max(0, min(20, shelves)),
        "drawers": max(0, min(12, drawers)),
        "mat": mat,
    }


def calculate_model(spec: dict) -> dict:
    w, h, d = spec["w"], spec["h"], spec["d"]
    doors, shelves, drawers = spec["doors"], spec["shelves"], spec["drawers"]
    mat_info = CUSTOM_MATERIALS.get(spec["mat"], CUSTOM_MATERIALS["oq"])

    has_divider = w > 900
    parts = [
        {"name": "Yon devor (Chap)", "w": d, "h": h, "qty": 1, "kromka": "1 old + 2 yon"},
        {"name": "Yon devor (O'ng)", "w": d, "h": h, "qty": 1, "kromka": "1 old + 2 yon"},
        {"name": "Ustki qopqoq", "w": w - 32, "h": d, "qty": 1, "kromka": "1 old"},
        {"name": "Pastki taglik", "w": w - 32, "h": d, "qty": 1, "kromka": "1 old"},
    ]
    if has_divider:
        parts.append({"name": "O'rta ustun", "w": d - 20, "h": h - 132, "qty": 1, "kromka": "1 old"})

    shelf_w = (w - 48) // 2 if has_divider else (w - 32)
    if shelves > 0:
        parts.append({"name": "Polka", "w": shelf_w, "h": d - 30, "qty": shelves, "kromka": "1 old"})

    door_w = 0
    if doors > 0:
        door_w = max(200, (w - (doors + 1) * 3) // doors)
        parts.append({"name": "Eshik (Fasad)", "w": door_w, "h": h - 110, "qty": doors, "kromka": "4 tomon"})

    if drawers > 0:
        dr_w = max(200, shelf_w - 26)
        parts.append({"name": "Tortma fasadi", "w": dr_w + 20, "h": 180, "qty": drawers, "kromka": "4 tomon"})
        parts.append({"name": "Tortma quti", "w": d - 80, "h": 140, "qty": drawers * 3, "kromka": "1 ustki"})

    total_area_m2 = sum((p["w"] * p["h"] * p["qty"]) / 1_000_000 for p in parts)
    sheets = max(1, math.ceil((total_area_m2 * 1.15) / SHEET_AREA_M2))
    waste_pct = round(max(4.0, (1 - total_area_m2 / (sheets * SHEET_AREA_M2)) * 100), 1)
    kromka_m = round(sum(((p["w"] + p["h"]) * 2 * p["qty"]) / 1000 * 0.55 for p in parts), 1)

    hinges = doors * (3 if h >= 1600 else 2)
    eksentrik = 8 + (4 if has_divider else 0)
    konfirmat = 12 + shelves * 4
    shelf_pins = shelves * 4
    handles = doors + drawers
    legs = 6 if w >= 1200 else 4

    ldsp_cost = sheets * mat_info["price_per_sheet"]
    kromka_cost = int(kromka_m * 9500)
    hw_cost = hinges * 24000 + drawers * 85000 + eksentrik * 4500 + konfirmat * 800 + shelf_pins * 1000 + handles * 28000 + legs * 12000
    labor_cost = int((ldsp_cost + hw_cost) * 0.30)
    total_cost = ldsp_cost + kromka_cost + hw_cost + labor_cost

    defects = []
    if shelf_w > 850:
        defects.append(f"Polka kengligi ({shelf_w} mm) katta — egilish xavfi bor.")
    if doors > 0 and door_w > 600:
        defects.append(f"Eshik eni ({door_w} mm) juda keng — oshiq-moshiqqa yuk tushadi.")
    if h > 2400 and d < 500:
        defects.append(f"Balandlik ({h} mm) chuqurlikka ({d} mm) nisbatan katta — devorga mahkamlash shart.")

    return {
        "spec": spec, "mat_info": mat_info, "parts": parts,
        "total_area_m2": round(total_area_m2, 2), "sheets": sheets,
        "waste_pct": waste_pct, "kromka_m": kromka_m,
        "hardware": {"hinges": hinges, "drawers": drawers, "eksentrik": eksentrik, "konfirmat": konfirmat, "handles": handles},
        "costs": {"ldsp": ldsp_cost, "kromka": kromka_cost, "hardware": hw_cost, "labor": labor_cost, "total": total_cost},
        "defects": defects,
    }


def model_url(spec: dict) -> str:
    return f"{PUBLIC_URL}/?{urlencode(spec)}" if PUBLIC_URL else ""


def format_uzs(val: int) -> str:
    return f"{val:,}".replace(",", " ") + " so'm"


def build_summary_text(calc: dict) -> str:
    s, c, hw = calc["spec"], calc["costs"], calc["hardware"]
    lines = [
        f"📐 *{s['type'].capitalize()}* (`{s['w']}×{s['h']}×{s['d']} mm`)",
        f"🎨 Material: {calc['mat_info']['name']}",
        f"🚪 Eshik: {s['doors']} ta | 📚 Polka: {s['shelves']} ta | 🗄 Tortma: {s['drawers']} ta",
        "",
        f"✂️ *Raskroy:* {calc['sheets']} ta list (2750×1830), maydon: {calc['total_area_m2']} m², chiqindi: {calc['waste_pct']}%, kromka: {calc['kromka_m']} m",
        f"🔩 *Furnitura:* {hw['hinges']} ta oshiq-moshiq, {hw['drawers']} juft rels, {hw['eksentrik']} ta eksentrik, {hw['konfirmat']} ta konfirmat, {hw['handles']} ta ruchka",
        f"💰 *Taxminiy smeta:* *{format_uzs(c['total'])}*",
    ]
    if calc["defects"]:
        lines.append("\n⚠️ *Aniqlangan kamchiliklar:*")
        for d in calc["defects"]:
            lines.append(f"• {d}")
        lines.append("👉 Tuzatish uchun /tuzat buyrug'ini bosing.")
    else:
        lines.append("\n✅ *Muhandislik tahlili:* Kamchilik topilmadi!")
    link = model_url(s)
    if link:
        lines.append(f"\n🔗 [3D Modelni Ochish]({link})")
    return "\n".join(lines)


async def tg_api(session: aiohttp.ClientSession, method: str, payload: dict):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=35)) as resp:
        return await resp.json()


def main_keyboard():
    return {
        "keyboard": [
            [{"text": "📐 Yangi Model"}, {"text": "🔍 Tahlil"}, {"text": "🛠 Tuzatish"}],
            [{"text": "✂️ Raskroy"}, {"text": "💰 Narx"}, {"text": "📤 Fayl Yuklash"}],
        ],
        "resize_keyboard": True,
    }


def inline_3d_markup(spec: dict):
    link = model_url(spec)
    if not link or not link.startswith("https://"):
        return None
    return {
        "inline_keyboard": [
            [{"text": "🧊 3D Modelni Ochish (MebelCraft AI)", "web_app": {"url": link}}],
            [{"text": "🌐 Brauzerda Ochish", "url": link}],
        ]
    }


async def send_msg(session: aiohttp.ClientSession, chat_id: int, text: str, spec: dict = None):
    markup = inline_3d_markup(spec) if spec else None
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "Markdown",
        "reply_markup": markup or main_keyboard(),
    }
    res = await tg_api(session, "sendMessage", payload)
    if not res.get("ok"):
        payload.pop("parse_mode", None)
        await tg_api(session, "sendMessage", payload)


async def handle_message(session: aiohttp.ClientSession, msg: dict):
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()

    if "document" in msg:
        fname = msg["document"].get("file_name", "fayl")
        await send_msg(session, chat_id, f"📥 `{fname}` qabul qilindi! To'liq tahlil uchun 3D Agent sahifasini oching:", USER_MODELS.get(chat_id, parse_furniture_prompt("Garderob 1200x2100x600")))
        return

    if not text:
        return

    low = text.lower()
    if low.startswith("/start"):
        spec = USER_MODELS.get(chat_id) or parse_furniture_prompt("Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, eman")
        USER_MODELS[chat_id] = spec
        welcome = (
            "👋 *MebelCraft AI Agent* botiga xush kelibsiz!\n\n"
            "📌 *Namuna buyruqlar:*\n"
            "• `/yarat Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, eman`\n"
            "• `/yarat Oshxona 800x820x560, 2 eshik, 2 polka, oq`\n"
            "• `/yarat Komod 900x850x450, 0 eshik, 4 tortma, antratsit`"
        )
        await tg_api(session, "sendMessage", {"chat_id": chat_id, "text": welcome, "parse_mode": "Markdown", "reply_markup": main_keyboard()})
        if inline_3d_markup(spec):
            await tg_api(session, "sendMessage", {"chat_id": chat_id, "text": "🧊 Interaktiv 3D MebelCraft AI sahifasi:", "reply_markup": inline_3d_markup(spec)})
        return

    if low.startswith("/yarat") or low == "📐 yangi model":
        body = text[6:].strip() if low.startswith("/yarat") else ""
        if not body:
            await send_msg(session, chat_id, "✍️ Parametrlarni yozing:\n`/yarat Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, eman`")
            return
        spec = parse_furniture_prompt(body)
        USER_MODELS[chat_id] = spec
        await send_msg(session, chat_id, build_summary_text(calculate_model(spec)), spec)
        return

    if low.startswith("/tahlil") or low == "🔍 tahlil":
        spec = USER_MODELS.get(chat_id) or parse_furniture_prompt("Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, eman")
        USER_MODELS[chat_id] = spec
        calc = calculate_model(spec)
        msg_text = ("⚠️ *Kamchiliklar:*\n" + "\n".join(f"• {d}" for d in calc["defects"]) + "\n\n👉 /tuzat bosing.") if calc["defects"] else "✅ *Kamchiliklar tahlili:* Xato topilmadi (`0` ta xato)."
        await send_msg(session, chat_id, msg_text, spec)
        return

    if low.startswith("/tuzat") or low == "🛠 tuzatish":
        spec = dict(USER_MODELS.get(chat_id) or parse_furniture_prompt("Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, eman"))
        if spec["doors"] > 0 and spec["w"] / spec["doors"] > 550:
            spec["doors"] = max(spec["doors"] + 1, math.ceil(spec["w"] / 500))
        USER_MODELS[chat_id] = spec
        await send_msg(session, chat_id, "🛠 *Model avtomatik tuzatildi!*\n\n" + build_summary_text(calculate_model(spec)), spec)
        return

    if low.startswith("/raskroy") or low == "✂️ raskroy":
        spec = USER_MODELS.get(chat_id) or parse_furniture_prompt("Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, eman")
        calc = calculate_model(spec)
        lines = [f"✂️ *Raskroy ({calc['sheets']} ta list, 2750×1830):*", f"• Maydon: `{calc['total_area_m2']} m²` | Chiqindi: `{calc['waste_pct']}%` | Kromka: `{calc['kromka_m']} m`", ""]
        for p in calc["parts"]:
            lines.append(f"• {p['name']}: `{p['w']}×{p['h']} mm` — {p['qty']} dona")
        await send_msg(session, chat_id, "\n".join(lines), spec)
        return

    if low.startswith("/narx") or low == "💰 narx":
        spec = USER_MODELS.get(chat_id) or parse_furniture_prompt("Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, eman")
        calc = calculate_model(spec)
        c = calc["costs"]
        lines = [
            f"💰 *Smeta ({calc['mat_info']['name']}):*",
            f"• LDSP: `{format_uzs(c['ldsp'])}`",
            f"• Kromka: `{format_uzs(c['kromka'])}`",
            f"• Furnitura: `{format_uzs(c['hardware'])}`",
            f"• Ish haqi: `{format_uzs(c['labor'])}`",
            f"\n💵 *JAMI:* *{format_uzs(c['total'])}*",
        ]
        await send_msg(session, chat_id, "\n".join(lines), spec)
        return

    if low.startswith("/yuklash") or low == "📤 fayl yuklash":
        spec = USER_MODELS.get(chat_id) or parse_furniture_prompt("Garderob 1500x2200x600")
        await send_msg(session, chat_id, "📤 Fayl tahlili uchun pastdagi *3D Modelni Ochish* tugmasini bosing.", spec)
        return

    if re.search(r"\d{3,4}\s*[xх×*]\s*\d{3,4}", low):
        spec = parse_furniture_prompt(text)
        USER_MODELS[chat_id] = spec
        await send_msg(session, chat_id, build_summary_text(calculate_model(spec)), spec)
        return

    await send_msg(session, chat_id, "Namuna: `/yarat Garderob 1500x2200x600, 3 eshik, 5 polka, eman`")


async def bot_polling_loop():
    if not BOT_TOKEN:
        return
    async with aiohttp.ClientSession() as session:
        try:
            await tg_api(session, "deleteWebhook", {"drop_pending_updates": False})
            await tg_api(session, "setMyCommands", {
                "commands": [
                    {"command": "start", "description": "Boshlash"},
                    {"command": "yarat", "description": "Yangi 3D mebel yaratish"},
                    {"command": "tahlil", "description": "Kamchiliklarni tekshirish"},
                    {"command": "tuzat", "description": "Avtomatik tuzatish"},
                    {"command": "raskroy", "description": "LDSP raskroy hisobi"},
                    {"command": "narx", "description": "Smeta hisobi (UZS)"},
                    {"command": "yuklash", "description": "Fayl yuklash"},
                ]
            })
        except Exception as e:
            print(f"Init error: {e}")

        offset = 0
        while True:
            try:
                res = await tg_api(session, "getUpdates", {"offset": offset, "timeout": 25})
                if res.get("ok"):
                    for upd in res.get("result", []):
                        offset = upd["update_id"] + 1
                        if "message" in upd:
                            await handle_message(session, upd["message"])
            except Exception as e:
                print(f"Polling error: {e}")
                await asyncio.sleep(3)


async def index_handler(request: web.Request):
    index_file = PUBLIC_DIR / "index.html"
    if not index_file.exists():
        return web.Response(text="MebelCraft AI Agent ishlamoqda.", content_type="text/plain")
    return web.FileResponse(index_file)


async def health_handler(request: web.Request):
    return web.json_response({"status": "ok", "bot_configured": bool(BOT_TOKEN)})


async def on_startup(app: web.Application):
    app["bot_task"] = asyncio.create_task(bot_polling_loop())


async def on_cleanup(app: web.Application):
    if app.get("bot_task"):
        app["bot_task"].cancel()


def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index_handler)
    app.router.add_get("/health", health_handler)
    if PUBLIC_DIR.exists():
        app.router.add_static("/public", PUBLIC_DIR)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
