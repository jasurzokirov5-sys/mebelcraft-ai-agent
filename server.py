import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from flask import Flask, request, send_from_directory, jsonify

app = Flask(__name__, static_folder="public", static_url_path="")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL", "https://mebelcraft-ai-agent.onrender.com").rstrip("/")

MATERIALS = {
    "kashemir": {"name": "LDSP Kashemir (16mm)", "price": 155000},
    "eman": {"name": "LDSP Eman (16mm)", "price": 145000},
    "oq": {"name": "LDSP Oq Mat (16mm)", "price": 130000},
    "yongoq": {"name": "LDSP Yong'oq (18mm)", "price": 175000},
    "akril": {"name": "MDF Akril (18mm)", "price": 320000},
}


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


def parse_furniture_prompt(text: str) -> dict:
    low = text.lower()
    m_type = "shkaf"
    if "spalniy" in low:
        m_type = "spalniy"
    elif "kuxnya" in low or "oshxona" in low:
        m_type = "kuxnya"

    # First 3-number dimension is the main furniture size (e.g. 1500*2100*550)
    dims = re.findall(r"(\d{3,4})\s*[x×*]\s*(\d{3,4})\s*[x×*]\s*(\d{3,4})", low)
    w, h, d = (int(dims[0][0]), int(dims[0][1]), int(dims[0][2])) if dims else (1600, 2200, 600)

    def extract_count(pattern: str, default: int) -> int:
        m = re.search(pattern, low)
        return int(m.group(1)) if m else default

    doors = extract_count(r"(\d+)\s*(?:ta\s*)?eshik", 3)
    shelves = extract_count(r"(\d+)\s*(?:ta\s*)?polka", 5)
    # Match "2 ta 400*200*400 tortma" or "2 tortma" without picking up dimensions
    drawers = extract_count(r"\b(\d{1,2})\s*(?:ta\s*)?(?:\d+\s*[x×*]\s*\d+\s*[x×*]\s*\d+\s*)?tortma", 2)

    mat_id = "oq"
    for key in MATERIALS:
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


def build_report(p: dict) -> tuple[str, str]:
    mat = MATERIALS.get(p["mat"], MATERIALS["oq"])
    area_m2 = round(((p["w"] * p["h"] * 2) + (p["d"] * p["h"] * 2) + (p["w"] * p["d"] * (2 + p["shelves"]))) / 1_000_000, 2)
    sheets = max(1, int(area_m2 / 4.2) + 1)
    edge_m = round(area_m2 * 4.6, 1)
    mat_cost = int(area_m2 * 1.12 * mat["price"])
    hw_cost = (p["doors"] * 2 * 22000) + (p["drawers"] * 85000) + 120000
    total = int((mat_cost + edge_m * 6500 + hw_cost) * 1.35)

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
        f"💰 <b>Taxminiy smeta:</b> {total:,} so'm\n\n"
        f"{issue_text}"
    ).replace(",", " ")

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

    reply_kb = {
        "keyboard": [
            [{"text": "📐 Yangi Model"}, {"text": "🔍 Tahlil"}, {"text": "🔧 Tuzatish"}],
            [{"text": "✂️ Raskroy"}, {"text": "💰 Narx"}, {"text": "🌐 3D Agent"}],
        ],
        "resize_keyboard": True,
    }

    if text == "/start" or text == "🌐 3D Agent":
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": (
                "👋 <b>MebelCraft AI Agent</b>ga xush kelibsiz!\n\n"
                "Model yaratish uchun o'lchamlarni yozing, masalan:\n"
                "<code>Garderob 1500x2100x550, 3 eshik, 6 polka, 2 tortma, kashemir</code>"
            ),
            "parse_mode": "HTML",
            "reply_markup": {
                "inline_keyboard": [[{"text": "🌐 3D Agentni Ochish", "url": PUBLIC_URL}]]
            },
        })
        return

    if text == "/yarat" or text == "📐 Yangi Model":
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "✍️ Parametrlarni yozing:\n<code>/yarat Garderob 1500x2200x600, 3 eshik, 5 polka, 2 tortma, kashemir</code>",
            "parse_mode": "HTML",
            "reply_markup": reply_kb,
        })
        return

    clean_text = re.sub(r"^/\w+\s*", "", text)
    if not clean_text:
        clean_text = "Garderob 1600x2200x600, 3 eshik, 5 polka, 2 tortma, eman"

    params = parse_furniture_prompt(clean_text)
    report, url_3d = build_report(params)

    tg_api("sendMessage", {
        "chat_id": chat_id,
        "text": report,
        "parse_mode": "HTML",
        "reply_markup": {
            "inline_keyboard": [[{"text": "🌐 3D Model, Raskroy & DXF Ochish", "url": url_3d}]]
        },
    })


@app.route("/")
def index():
    return send_from_directory("public", "index.html")


@app.route("/health")
def health():
    return jsonify({"status": "ok", "webhook_url": f"{PUBLIC_URL}/webhook"})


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


if __name__ == "__main__":
    threading.Thread(target=setup_webhook, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
