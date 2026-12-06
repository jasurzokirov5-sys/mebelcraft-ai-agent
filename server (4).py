import csv
import io
import json
import math
import os
import re
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zlib
from flask import Flask, request, send_from_directory, jsonify

app = Flask(__name__, static_folder="public", static_url_path="")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("BOT_TOKEN") or os.environ.get("TELEGRAM_TOKEN") or os.environ.get("TOKEN", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL", "https://mebelcraft-ai-agent.onrender.com").rstrip("/")
DEFAULT_SHEET_CSV = "https://docs.google.com/spreadsheets/d/1WDT4yU-cZastRfGsQPo8FvLQ3KkIYQFEniG77_VJsa8/export?format=csv"
PRICES_SHEET_URL = os.environ.get("PRICES_SHEET_URL", DEFAULT_SHEET_CSV)
LOCAL_DB_FILE = "materials_db.json"

BASE_MATERIALS = {
    "kashemir": {"name": "LDSP Kashemir (16mm)", "price": 155000, "rgb": (203, 187, 160)},
    "satin": {"name": "LDSP Satin (16mm)", "price": 160000, "rgb": (216, 207, 196)},
    "eman": {"name": "LDSP Eman (16mm)", "price": 145000, "rgb": (200, 157, 102)},
    "oq": {"name": "LDSP Oq Mat (16mm)", "price": 130000, "rgb": (226, 232, 240)},
    "yongoq": {"name": "LDSP Yong'oq (18mm)", "price": 175000, "rgb": (107, 68, 35)},
    "akril": {"name": "MDF Akril (18mm)", "price": 320000, "rgb": (241, 245, 249)},
}


def load_materials() -> dict:
    mats = {k: dict(v) for k, v in BASE_MATERIALS.items()}
    # 1. Load custom materials saved via Telegram admin command
    if os.path.exists(LOCAL_DB_FILE):
        try:
            with open(LOCAL_DB_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            for k, v in saved.items():
                mats[k] = {"name": v["name"], "price": int(v["price"]), "rgb": tuple(v.get("rgb", (190, 180, 165)))}
        except Exception as e:
            print("Local DB load error:", e)
    # 2. Optionally sync from Google Sheets CSV (when sheet is shared/accessible)
    if PRICES_SHEET_URL:
        try:
            req = urllib.request.Request(PRICES_SHEET_URL, headers={"User-Agent": "MebelCraftBot/1.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                csv_text = resp.read().decode("utf-8")
            if "material_id" in csv_text:
                reader = csv.DictReader(io.StringIO(csv_text))
                for row in reader:
                    mid = (row.get("material_id") or "").strip().lower()
                    if not mid:
                        continue
                    raw_p = re.sub(r"[^\d]", "", str(row.get("narx_som_m2") or ""))
                    price = int(raw_p) if raw_p else 150000
                    rgb_parts = [int(x.strip()) for x in (row.get("rgb") or "200,180,160").split(",") if x.strip().isdigit()]
                    rgb = tuple(rgb_parts[:3]) if len(rgb_parts) >= 3 else (200, 180, 160)
                    mats[mid] = {"name": (row.get("nomi") or mid).strip(), "price": price, "rgb": rgb}
        except Exception:
            pass
    return mats


def save_custom_material(mat_id: str, name: str, price: int, rgb=(185, 175, 160)):
    data = {}
    if os.path.exists(LOCAL_DB_FILE):
        try:
            with open(LOCAL_DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    data[mat_id] = {"name": name, "price": price, "rgb": list(rgb)}
    with open(LOCAL_DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def tg_api(method: str, payload: dict):
    if not BOT_TOKEN:
        return None
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"Telegram API error ({method}):", e)
        return None


def tg_send_photo(chat_id: int, png_bytes: bytes, caption: str, reply_markup: dict = None):
    if not BOT_TOKEN:
        return None
    boundary = f"----MebelCraft{uuid.uuid4().hex}"
    parts = []

    def add_field(name: str, value: str):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )

    add_field("chat_id", str(chat_id))
    add_field("caption", caption)
    add_field("parse_mode", "HTML")
    if reply_markup:
        add_field("reply_markup", json.dumps(reply_markup))

    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"model.png\"\r\nContent-Type: image/png\r\n\r\n".encode("utf-8")
        + png_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print("Telegram sendPhoto error:", e)
        return None


def render_isometric_png(p: dict, mats: dict) -> bytes:
    W_IMG, H_IMG = 640, 520
    buf = bytearray([15, 23, 42] * (W_IMG * H_IMG))

    def set_px(x: int, y: int, c: tuple):
        if 0 <= x < W_IMG and 0 <= y < H_IMG:
            idx = (y * W_IMG + x) * 3
            buf[idx], buf[idx + 1], buf[idx + 2] = c[0], c[1], c[2]

    def draw_line(x0, y0, x1, y1, c):
        x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            set_px(x0, y0, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def fill_poly(pts, c):
        ys = [pt[1] for pt in pts]
        min_y, max_y = max(0, int(min(ys))), min(H_IMG - 1, int(max(ys)))
        n = len(pts)
        for y in range(min_y, max_y + 1):
            nodes = []
            j = n - 1
            for i in range(n):
                yi, yj = pts[i][1], pts[j][1]
                xi, xj = pts[i][0], pts[j][0]
                if (yi < y <= yj) or (yj < y <= yi):
                    nodes.append(xi + (y - yi) / (yj - yi) * (xj - xi))
                j = i
            nodes.sort()
            for k in range(0, len(nodes) - 1, 2):
                x_start = max(0, int(math.ceil(nodes[k])))
                x_end = min(W_IMG - 1, int(math.floor(nodes[k + 1])))
                for x in range(x_start, x_end + 1):
                    idx = (y * W_IMG + x) * 3
                    buf[idx], buf[idx + 1], buf[idx + 2] = c[0], c[1], c[2]

    max_dim = max(p["w"], p["h"], p["d"], 1000)
    scale = 230.0 / max_dim
    fw, fh, fd = p["w"] * scale, p["h"] * scale, p["d"] * scale
    cx, cy = W_IMG * 0.48, H_IMG * 0.56

    def proj(x, y, z):
        return (cx + (x - z * 0.65), cy - y + (z * 0.35))

    base = mats.get(p["mat"], mats["oq"])["rgb"]
    c_front = base
    c_side = (max(0, base[0] - 32), max(0, base[1] - 32), max(0, base[2] - 32))
    c_top = (min(255, base[0] + 22), min(255, base[1] + 22), min(255, base[2] + 22))
    edge = (30, 41, 59)

    x0, x1 = -fw / 2, fw / 2
    y0, y1 = -fh / 2, fh / 2
    z0, z1 = -fd / 2, fd / 2

    top_pts = [proj(x0, y1, z0), proj(x1, y1, z0), proj(x1, y1, z1), proj(x0, y1, z1)]
    side_pts = [proj(x1, y0, z0), proj(x1, y1, z0), proj(x1, y1, z1), proj(x1, y0, z1)]
    front_pts = [proj(x0, y0, z1), proj(x1, y0, z1), proj(x1, y1, z1), proj(x0, y1, z1)]

    fill_poly(top_pts, c_top)
    fill_poly(side_pts, c_side)
    fill_poly(front_pts, c_front)

    for poly in (top_pts, side_pts, front_pts):
        for i in range(4):
            draw_line(poly[i][0], poly[i][1], poly[(i + 1) % 4][0], poly[(i + 1) % 4][1], edge)

    doors = max(1, min(6, p["doors"]))
    for i in range(1, doors):
        dx = x0 + (fw / doors) * i
        p_bot, p_top = proj(dx, y0, z1), proj(dx, y1, z1)
        draw_line(p_bot[0], p_bot[1], p_top[0], p_top[1], edge)

    if p["drawers"] > 0:
        dy = y0 + fh * 0.22
        p_l, p_r = proj(x0, dy, z1), proj(x1, dy, z1)
        draw_line(p_l[0], p_l[1], p_r[0], p_r[1], edge)

    for i in range(doors):
        hx = x0 + (fw / doors) * (i + 0.15 if i % 2 == 0 else i + 0.85)
        p1, p2 = proj(hx, -fh * 0.08, z1), proj(hx, fh * 0.08, z1)
        draw_line(p1[0], p1[1], p2[0], p2[1], (15, 23, 42))
        draw_line(p1[0] + 1, p1[1], p2[0] + 1, p2[1], (15, 23, 42))

    raw = b"".join(b"\x00" + bytes(buf[y * W_IMG * 3:(y + 1) * W_IMG * 3]) for y in range(H_IMG))
    compressed = zlib.compress(raw, 6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", W_IMG, H_IMG, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")


def parse_with_gemini(text: str, mats: dict):
    if not GEMINI_API_KEY:
        return None
    mat_keys = ", ".join(mats.keys())
    prompt = (
        f"Extract furniture parameters from this Uzbek/Russian request as strict JSON only "
        f"(keys: type in [shkaf, spalniy, kuxnya], w, h, d in mm, doors, shelves, drawers, mat in [{mat_keys}]): "
        f"{text}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        raw_txt = res["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_txt)
        return {
            "type": parsed.get("type", "shkaf"),
            "w": int(parsed.get("w", 1600)),
            "h": int(parsed.get("h", 2200)),
            "d": int(parsed.get("d", 600)),
            "doors": int(parsed.get("doors", 3)),
            "shelves": int(parsed.get("shelves", 5)),
            "drawers": int(parsed.get("drawers", 2)),
            "mat": parsed.get("mat", "oq") if parsed.get("mat") in mats else "oq",
        }
    except Exception as e:
        print("Gemini parse fallback:", e)
        return None


def parse_furniture_prompt(text: str, mats: dict = None) -> dict:
    if mats is None:
        mats = load_materials()
    ai_res = parse_with_gemini(text, mats)
    if ai_res:
        return ai_res

    low = text.lower()
    m_type = "shkaf"
    if "spalniy" in low:
        m_type = "spalniy"
    elif "kuxnya" in low or "oshxona" in low:
        m_type = "kuxnya"

    dims = re.findall(r"(\d{3,4})\s*[x×*]\s*(\d{3,4})\s*[x×*]\s*(\d{3,4})", low)
    w, h, d = (int(dims[0][0]), int(dims[0][1]), int(dims[0][2])) if dims else (1600, 2200, 600)

    def extract_count(pattern: str, default: int) -> int:
        m = re.search(pattern, low)
        return int(m.group(1)) if m else default

    doors = extract_count(r"(\d+)\s*(?:ta\s*)?eshik", 3)
    shelves = extract_count(r"(\d+)\s*(?:ta\s*)?polka", 5)
    drawers = extract_count(r"\b(\d{1,2})\s*(?:ta\s*)?(?:\d+\s*[x×*]\s*\d+\s*[x×*]\s*\d+\s*)?tortma", 2)

    mat_id = "oq"
    for key in mats:
        if key in low:
            mat_id = key
            break

    return {
        "type": m_type,
        "w": w,
        "h": h,
        "d": d,
        "doors": doors,
        "shelves": shelves,
        "drawers": drawers,
        "mat": mat_id,
    }


def build_report(p: dict, mats: dict = None) -> tuple[str, str]:
    if mats is None:
        mats = load_materials()
    mat = mats.get(p["mat"], mats["oq"])
    area_m2 = round(((p["w"] * p["h"] * 2) + (p["d"] * p["h"] * 2) + (p["w"] * p["d"] * (2 + p["shelves"]))) / 1_000_000, 2)
    sheets = max(1, int(area_m2 / 4.2) + 1)
    edge_m = round(area_m2 * 4.6, 1)
    mat_cost = int(area_m2 * 1.12 * mat["price"])
    hw_cost = (p["doors"] * 2 * 22000) + (p["drawers"] * 85000) + 120000
    total = int((mat_cost + edge_m * 6500 + hw_cost) * 1.35)
    total_str = f"{total:,}".replace(",", " ")

    issues = []
    if p["d"] < 450:
        issues.append("⚠️ Chuqurlik tor (min 450 mm tavsiya etiladi).")
    if p["w"] > 1000 and p["shelves"] > 0 and p["doors"] < 2:
        issues.append("⚠️ Polka uzun — vertikal peregorodka kerak.")
    issue_text = "\n".join(issues) if issues else "✅ Muhandislik tahlili: Kamchilik topilmadi!"

    label = "Spalniy komplekt" if p["type"] == "spalniy" else ("Oshxona (Kuxnya)" if p["type"] == "kuxnya" else "Garderob")
    msg = (
        f"📐 <b>{label}</b> ({p['w']}×{p['h']}×{p['d']} mm)\n"
        f"🎨 Material: {mat['name']}\n"
        f"🚪 Eshik: {p['doors']} ta | 📚 Polka: {p['shelves']} ta | 🗄 Tortma: {p['drawers']} ta\n\n"
        f"✂️ <b>Raskroy:</b> {sheets} ta list (2800×2070), maydon: {area_m2} m², kromka: {edge_m} m\n"
        f"🔩 <b>Furnitura:</b> {p['doors']*3} ta petlya, {p['drawers']} juft rels\n"
        f"💰 <b>Taxminiy smeta:</b> {total_str} so'm\n\n"
        f"{issue_text}"
    )

    query = urllib.parse.urlencode(p)
    url_3d = f"{PUBLIC_URL}/?{query}"
    return msg, url_3d


def handle_update(update: dict):
    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    if not text:
        return

    mats = load_materials()

    # Admin command: /material_qoshish antrasit 165000
    if text.lower().startswith("/material_qoshish"):
        parts = text.split()
        if len(parts) >= 3 and parts[-1].isdigit():
            price = int(parts[-1])
            name_raw = " ".join(parts[1:-1]).strip()
            mat_id = re.sub(r"[^a-z0-9_]", "", name_raw.lower()) or f"mat_{int(time.time())}"
            save_custom_material(mat_id, f"LDSP {name_raw.title()} (16mm)", price)
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": f"✅ Yangi material saqlandi:\n<b>{name_raw.title()}</b> — {price:,} so'm/m²\nEndi buyruqlarda <code>{mat_id}</code> so'zini ishlatishingiz mumkin.".replace(",", " "),
                "parse_mode": "HTML",
            })
        else:
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "✍️ Namuna: <code>/material_qoshish antrasit 165000</code>",
                "parse_mode": "HTML",
            })
        return

    if text.lower() == "/materiallar":
        lines = ["🎨 <b>Faol materiallar va narxlar:</b>"]
        for k, v in mats.items():
            lines.append(f"• <code>{k}</code> — {v['name']}: <b>{v['price']:,} so'm/m²</b>".replace(",", " "))
        lines.append("\nQo'shish: <code>/material_qoshish antrasit 165000</code>")
        tg_api("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
        return

    if text == "/start" or text == "🌐 3D Agent":
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": (
                "👋 <b>MebelCraft AI Agent</b>ga xush kelibsiz!\n\n"
                "Model yaratish uchun yozing:\n"
                "<code>Garderob 1500x2200x600, 3 eshik, 3 polka, 3 tortma, satin</code>\n\n"
                "Materiallar ro'yxati: /materiallar\n"
                "Yangi material qo'shish: <code>/material_qoshish antrasit 165000</code>"
            ),
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [[{"text": "🌐 3D Agentni Ochish", "url": PUBLIC_URL}]]},
        })
        return

    if text == "/yarat" or text == "📐 Yangi Model":
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "✍️ Parametrlarni yozing:\n<code>/yarat Garderob 1500x2200x600, 3 eshik, 3 polka, 3 tortma, satin</code>",
            "parse_mode": "HTML",
        })
        return

    clean_text = re.sub(r"^/\w+\s*", "", text)
    if not clean_text:
        clean_text = "Garderob 1600x2200x600, 3 eshik, 5 polka, 2 tortma, eman"

    params = parse_furniture_prompt(clean_text, mats)
    report, url_3d = build_report(params, mats)
    png_bytes = render_isometric_png(params, mats)
    inline_kb = {"inline_keyboard": [[{"text": "🌐 3D Model, Raskroy & DXF Ochish", "url": url_3d}]]}

    sent = tg_send_photo(chat_id, png_bytes, report, inline_kb)
    if not sent:
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": report,
            "parse_mode": "HTML",
            "reply_markup": inline_kb,
        })


@app.route("/")
def index():
    return send_from_directory("public", "index.html")


@app.route("/health")
def health():
    return jsonify({
        "status": "ok",
        "has_token": bool(BOT_TOKEN),
        "has_gemini": bool(GEMINI_API_KEY),
        "webhook_url": f"{PUBLIC_URL}/webhook",
    })


@app.route("/setwebhook")
def force_setwebhook():
    if not BOT_TOKEN:
        return jsonify({"ok": False, "error": "BOT_TOKEN topilmadi (Render Environment ga qo'shing)"}), 500
    res = tg_api("setWebhook", {"url": f"{PUBLIC_URL}/webhook", "drop_pending_updates": False})
    return jsonify({"ok": True, "has_token": True, "telegram_response": res})


@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True) or {}
    handle_update(data)
    return jsonify({"ok": True})


def setup_webhook():
    if not BOT_TOKEN:
        print("WARNING: TELEGRAM_BOT_TOKEN is not set!")
        return
    time.sleep(2)
    res = tg_api("setWebhook", {"url": f"{PUBLIC_URL}/webhook", "drop_pending_updates": False})
    print("setWebhook result:", res)


threading.Thread(target=setup_webhook, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
