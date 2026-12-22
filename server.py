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
DEFAULT_SHEET_CSV = "https://docs.google.com/spreadsheets/d/1R1Sh8WgETJ64qvLVTzAV-2AKvzsT6TskHopW2QvUMh4/gviz/tq?tqx=out:csv&sheet=Listlar_50"
PRICES_SHEET_URL = os.environ.get("PRICES_SHEET_URL", DEFAULT_SHEET_CSV)
LOCAL_DB_FILE = "materials_db.json"
ORDERS_DB_FILE = "orders_db.json"
CRM_STAGES = [
    "Yangi murojaat",
    "O'lcham olish",
    "Dizayn va tasdiqlash",
    "Ishlab chiqarish",
    "Tayyor / olib ketish",
    "Yetkazish va o'rnatish",
    "To'lov va yopish",
]
FLATMA_TEMPLATES = [
    ("Garderob 1800", "Garderob 1800x2200x600, 3 eshik, 4 polka, 2 tortma, eman"),
    ("Kupe 2000", "Kupe 2000x2400x650, 2 eshik, 6 polka, 3 tortma, oq"),
    ("Oshxona 3000", "Oshxona 3000x2400x600, 6 eshik, 6 polka, 3 tortma, oq"),
    ("Kompyuter stoli 1200", "Shkaf 1200x750x600, 0 eshik, 1 polka, 3 tortma, yongoq"),
    ("Prihojka 1400", "Shkaf 1400x2100x420, 2 eshik, 4 polka, 2 tortma, eman"),
    ("Tumba 500", "Shkaf 500x550x450, 0 eshik, 0 polka, 2 tortma, oq"),
]


def load_orders_db() -> list:
    if os.path.exists(ORDERS_DB_FILE):
        try:
            with open(ORDERS_DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            pass
    return []


def save_orders_db(orders: list):
    try:
        with open(ORDERS_DB_FILE, "w", encoding="utf-8") as f:
            json.dump(orders, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
BAZIS_SCRIPTS_DIR = os.environ.get("BAZIS_SCRIPTS_DIR", "bazis_scripts")

MASTER_SKILL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "MASTER_SKILL.md")
FACADE_TYPES = {
    "kupe": "Kupe fasad (suriladigan)",
    "push_to_open": "Push-to-open fasad",
    "tutqichli": "Tutqichli fasad",
    "profil": "Profil tutqichli fasad",
    "ramkali": "Ramkali fasad",
    "shisha": "Shisha fasad",
    "akril": "Akril fasad",
    "buklanadigan": "Buklanadigan fasad",
    "oddiy": "Oddiy ochiladigan fasad",
}
HARDWARE_BRANDS = ["Hettich", "Blum", "Grass", "GTV", "Samet", "Boyard", "Hafele"]


def load_master_skill() -> str:
    if os.path.exists(MASTER_SKILL_PATH):
        try:
            with open(MASTER_SKILL_PATH, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return (
        "Sen professional Furniture Designer, Furniture Constructor, CAD Engineer va "
        "Manufacturing Technologist sifatida ishlaysan. Muhim o'lchamlar yetishmasa "
        "taxminiy deb belgila, furnitura model raqamini to'qib chiqarma, haqiqiy .b3d "
        "binary fayl yaratmaganingni ochiq ayt."
    )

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
    # 0. Load 50 verified Eman.uz materials if present
    eman_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "materials_eman50.json")
    if os.path.exists(eman_path):
        try:
            with open(eman_path, "r", encoding="utf-8") as f:
                eman_data = json.load(f)
            for k, v in eman_data.items():
                mats[k] = {
                    "name": v["name"],
                    "price": int(v["price"]),
                    "thickness": int(v.get("thickness", 16)),
                    "rgb": tuple(v.get("rgb", (223, 199, 157))),
                    "wood": bool(v.get("wood", False)),
                }
        except Exception as e:
            print("Eman50 load error:", e)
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


def tg_send_document(chat_id: int, filename: str, content_bytes: bytes, caption: str = ""):
    if not BOT_TOKEN:
        return None
    boundary = f"----MebelCraftDoc{uuid.uuid4().hex}"
    parts = []

    def add_field(name: str, value: str):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )

    add_field("chat_id", str(chat_id))
    if caption:
        add_field("caption", caption)
        add_field("parse_mode", "HTML")

    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{filename}\"\r\nContent-Type: application/javascript\r\n\r\n".encode("utf-8")
        + content_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print("Telegram sendDocument error:", e)
        return None


# --- BAZIS-Mebelshik API Tools (SKILL.md Rules) ---
def calculate_sheet_nesting(parts_list: list, sheet_w: int = 2800, sheet_h: int = 2070, kerf: int = 4, grain_lock: bool = False) -> dict:
    items = []
    for p in parts_list:
        qty = max(1, int(p.get("qty", 1)))
        pw = int(round(float(p.get("w", 0))))
        ph = int(round(float(p.get("h", 0))))
        if pw <= 0 or ph <= 0:
            continue
        for _ in range(qty):
            items.append({"name": p.get("name", "Detal"), "w": pw, "h": ph})

    # Sort descending by area then longest side
    items.sort(key=lambda x: (x["w"] * x["h"], max(x["w"], x["h"])), reverse=True)
    sheets = []
    total_part_area = 0
    oversized = []

    def try_place(sh, iw, ih, name):
        orientations = ((iw, ih),) if grain_lock else ((iw, ih), (ih, iw))
        best_idx, best_score, best_rw, best_rh = -1, float("inf"), 0, 0
        for fi, fr in enumerate(sh["free"]):
            for rw, rh in orientations:
                if rw <= fr["w"] and rh <= fr["h"]:
                    short_side = min(fr["w"] - rw, fr["h"] - rh)
                    if short_side < best_score:
                        best_score, best_idx, best_rw, best_rh = short_side, fi, rw, rh
        if best_idx == -1:
            return False
        fr = sh["free"].pop(best_idx)
        sh["placed"].append({"name": name, "x": fr["x"], "y": fr["y"], "w": best_rw, "h": best_rh})
        rem_w = fr["w"] - best_rw - kerf
        rem_h = fr["h"] - best_rh - kerf
        if rem_w > rem_h:
            if rem_w > 0:
                sh["free"].append({"x": fr["x"] + best_rw + kerf, "y": fr["y"], "w": rem_w, "h": fr["h"]})
            if rem_h > 0:
                sh["free"].append({"x": fr["x"], "y": fr["y"] + best_rh + kerf, "w": best_rw, "h": rem_h})
        else:
            if rem_h > 0:
                sh["free"].append({"x": fr["x"], "y": fr["y"] + best_rh + kerf, "w": fr["w"], "h": rem_h})
            if rem_w > 0:
                sh["free"].append({"x": fr["x"] + best_rw + kerf, "y": fr["y"], "w": rem_w, "h": best_rh})
        return True

    for item in items:
        iw, ih = item["w"], item["h"]
        fits = (iw <= sheet_w and ih <= sheet_h) if grain_lock else ((iw <= sheet_w and ih <= sheet_h) or (ih <= sheet_w and iw <= sheet_h))
        if not fits:
            oversized.append(f"{item['name']} ({iw}x{ih}mm)")
            continue
        total_part_area += iw * ih
        placed = False
        for sh in sheets:
            if try_place(sh, iw, ih, item["name"]):
                placed = True
                break
        if not placed:
            new_sh = {"free": [{"x": 0, "y": 0, "w": sheet_w, "h": sheet_h}], "placed": []}
            try_place(new_sh, iw, ih, item["name"])
            sheets.append(new_sh)

    sheet_count = max(1, len(sheets))
    total_sheet_area = sheet_count * sheet_w * sheet_h
    waste_pct = round(max(0.0, (1 - total_part_area / total_sheet_area) * 100), 1) if total_sheet_area > 0 else 0.0
    return {
        "algo": "guillotine_bssf",
        "sheet_w": sheet_w,
        "sheet_h": sheet_h,
        "sheets": sheet_count,
        "placed_count": len(items) - len(oversized),
        "total_parts": len(items),
        "used_area_m2": round(total_part_area / 1_000_000, 2),
        "waste_pct": waste_pct,
        "oversized": oversized,
    }


def nest_by_material(parts_list: list, sheet_w: int = 2800, sheet_h: int = 2070, kerf: int = 4, grain_lock: bool = False) -> dict:
    """Separate nesting strictly by material group (e.g. LDSP vs HDF 4mm)."""
    groups = {}
    for p in parts_list:
        mat_lbl = str(p.get("mat", "LDSP"))
        grp_key = "HDF 4mm" if "hdf" in mat_lbl.lower() else "LDSP"
        groups.setdefault(grp_key, []).append(p)
    results = {}
    for k, grp_parts in groups.items():
        # HDF back panels have no wood grain lock needed
        gl = grain_lock if k == "LDSP" else False
        results[k] = calculate_sheet_nesting(grp_parts, sheet_w, sheet_h, kerf, grain_lock=gl)
    return results

def build_bazis_detalirovka(p: dict, mat_name: str = "LDSP 16mm", thickness: int = 16, edge_comp_mm: float = 2.0, hdf_groove: bool = True) -> list:
    w, h, d = int(p["w"]), int(p["h"]), int(p["d"])
    doors, shelves, drawers = int(p.get("doors", 0)), int(p.get("shelves", 0)), int(p.get("drawers", 0))
    th = max(10, int(thickness))
    inner_w = max(100, w - 2 * th)
    facade_gap = 2.0
    runner_gap_side = 12.7  # teleskopik rels: 25.4 mm jami
    hdf_w = (inner_w + 20) if hdf_groove else (w - 4)
    hdf_h = (h - 2 * th + 20) if hdf_groove else (h - 4)

    parts = [
        {"name": "Yon devor (LDSP)", "w": round(h - edge_comp_mm, 1), "h": round(d - edge_comp_mm, 1), "qty": 2, "mat": mat_name, "edge": "2mm oldi"},
        {"name": "Tub / Qopqoq (LDSP)", "w": round(inner_w - edge_comp_mm, 1), "h": round(d - edge_comp_mm, 1), "qty": 2, "mat": mat_name, "edge": "2mm oldi"},
        {"name": "Orqa devor (HDF 4mm)", "w": round(hdf_h, 1), "h": round(hdf_w, 1), "qty": 1, "mat": "HDF 4mm", "edge": "Yoq"},
    ]
    if shelves > 0:
        parts.append({"name": "Polka (LDSP)", "w": round(inner_w - edge_comp_mm, 1), "h": round(d - 30 - edge_comp_mm, 1), "qty": shelves, "mat": mat_name, "edge": "0.4mm/2mm"})
    if drawers > 0:
        dr_box_w = max(100, round(inner_w - 2 * runner_gap_side - 2 * th, 1))
        dr_box_d = max(150, round(d - 50, 1))
        dr_box_h = 150
        parts.append({"name": "Tortma qutisi oldi (LDSP)", "w": dr_box_w, "h": dr_box_h, "qty": drawers, "mat": mat_name, "edge": "2mm (1 tomon)"})
        parts.append({"name": "Tortma qutisi orqasi (LDSP)", "w": dr_box_w, "h": dr_box_h, "qty": drawers, "mat": mat_name, "edge": "0.4mm (1 tomon)"})
        parts.append({"name": "Tortma yon devor (LDSP)", "w": dr_box_d, "h": dr_box_h, "qty": drawers * 2, "mat": mat_name, "edge": "0.4mm (1 tomon)"})
        parts.append({"name": "Tortma tubi (HDF 4mm)", "w": round(dr_box_w + 2 * th - 4, 1), "h": round(dr_box_d - 4, 1), "qty": drawers, "mat": "HDF 4mm", "edge": "Yoq"})
    if doors > 0:
        door_w = max(100, round((w / doors) - 2 * facade_gap - 2 * edge_comp_mm, 1))
        door_h = max(150, round((h - 2 * facade_gap) - 2 * edge_comp_mm, 1))
        parts.append({"name": "Eshik Fasad (LDSP)", "w": door_h, "h": door_w, "qty": doors, "mat": mat_name, "edge": "2mm (4 tomon)"})
    return parts


def calculate_edge_meters(det_parts: list) -> dict:
    """Calculate real edge banding meters (2mm vs 0.4mm) from part dimensions."""
    m_2mm = 0.0
    m_04mm = 0.0
    for dp in det_parts:
        qty = max(1, int(dp.get("qty", 1)))
        pw = float(dp.get("w", 0))
        ph = float(dp.get("h", 0))
        edge_lbl = str(dp.get("edge", "")).lower()
        if "4 tomon" in edge_lbl:
            perim_m = (2 * (pw + ph)) / 1000.0
            if "2mm" in edge_lbl:
                m_2mm += perim_m * qty
            else:
                m_04mm += perim_m * qty
        elif "oldi" in edge_lbl or "1 tomon" in edge_lbl:
            long_side_m = max(pw, ph) / 1000.0
            if "2mm" in edge_lbl:
                m_2mm += long_side_m * qty
            elif "0.4mm" in edge_lbl:
                m_04mm += long_side_m * qty
    total_m = m_2mm + m_04mm
    return {"edge_2mm_m": round(m_2mm, 1), "edge_04mm_m": round(m_04mm, 1), "total_m": round(total_m, 1)}


def generate_bazis_js(p: dict, mat_name: str = "LDSP 16mm", thickness: int = 16, edge_comp_mm: float = 2.0, hdf_groove: bool = True, kupe: bool = False, include_cnc: bool = True) -> str:
    w, h, d = int(p["w"]), int(p["h"]), int(p["d"])
    m_type = p.get("type", "shkaf")
    doors, shelves, drawers = int(p.get("doors", 0)), int(p.get("shelves", 0)), int(p.get("drawers", 0))
    th = max(10, int(thickness))
    inner_w = max(100, w - 2 * th)
    facade_gap = 2
    runner_gap_side = 12.7
    safe_mat = mat_name.replace("'", "")
    hdf_w = (inner_w + 20) if hdf_groove else (w - 4)
    hdf_h = (h - 2 * th + 20) if hdf_groove else (h - 4)

    lines = [
        "// MebelCraft AI Bot — BAZIS-Mebelshik JavaScript API Skripti",
        f"// Rejim: {m_type.upper()}{' (KUPE)' if kupe else ''} | LDSP {th}mm | HDF 4mm ({'paz 10mm' if hdf_groove else 'ustidan'}) | Kromka: {edge_comp_mm}mm/tomon",
        "// Zazorlar: fasad 2mm | teleskopik rels 12.7mm/tomon (25.4mm jami)",
        "Undo.RecursiveChanging(Model);",
        "",
        f"var matLDSP = '{safe_mat}';",
        "var matHDF = 'HDF 4mm (Orqa devor)';",
        f"var T = {th};",
        f"var W = {w}, H = {h}, D = {d};",
        "",
    ]

    if m_type == "kuxnya":
        blocks = p.get("blocks") or [
            {"name": "PENAL", "w": 600, "h": 2400, "d": 600, "zone": "penal", "doors": 2},
            {"name": "PAS_BLOK", "w": max(400, w - 600), "h": 850, "d": 600, "zone": "pas", "doors": max(1, doors)},
        ]
        cur_x = 0
        for bi, b in enumerate(blocks, 1):
            bw, bh, bd = int(b.get("w", 600)), int(b.get("h", 850)), int(b.get("d", 600))
            ibw = max(100, bw - 2 * th)
            by = 100 if b.get("zone") == "pas" else 0
            bname = str(b.get("name", f"BLOK_{bi}")).replace("'", "")
            lines.append(f"var blk{bi} = AddBlock('{bname}');")
            lines.append(f"var b{bi}_L = AddPanel({round(bd - edge_comp_mm)}, {round(bh - edge_comp_mm)}); b{bi}_L.Name = '{bname} Chap yon'; b{bi}_L.SetMaterial(matLDSP); b{bi}_L.RotateY(90); b{bi}_L.Position.x = {cur_x}; b{bi}_L.Position.y = {by}; b{bi}_L.Position.z = 0;")
            lines.append(f"var b{bi}_R = AddPanel({round(bd - edge_comp_mm)}, {round(bh - edge_comp_mm)}); b{bi}_R.Name = '{bname} Ong yon'; b{bi}_R.SetMaterial(matLDSP); b{bi}_R.RotateY(90); b{bi}_R.Position.x = {cur_x + bw - th}; b{bi}_R.Position.y = {by}; b{bi}_R.Position.z = 0;")
            lines.append(f"var b{bi}_B = AddPanel({round(ibw - edge_comp_mm)}, {round(bd - edge_comp_mm)}); b{bi}_B.Name = '{bname} Tub'; b{bi}_B.SetMaterial(matLDSP); b{bi}_B.RotateX(90); b{bi}_B.Position.x = {cur_x + th}; b{bi}_B.Position.y = {by}; b{bi}_B.Position.z = 0;")
            lines.append(f"var b{bi}_T = AddPanel({round(ibw - edge_comp_mm)}, {round(bd - edge_comp_mm)}); b{bi}_T.Name = '{bname} Qopqoq'; b{bi}_T.SetMaterial(matLDSP); b{bi}_T.RotateX(90); b{bi}_T.Position.x = {cur_x + th}; b{bi}_T.Position.y = {by + bh - th}; b{bi}_T.Position.z = 0;")
            if include_cnc and hdf_groove:
                lines.append(f"MakeCut(b{bi}_L, 'Paz HDF 4x10mm', 16, 10, 4);")
            bd_cnt = int(b.get("doors", 0))
            if bd_cnt > 0:
                dw = max(100, round((bw / bd_cnt) - 2 * facade_gap - 2 * edge_comp_mm))
                dh = max(150, round(bh - 2 * facade_gap - 2 * edge_comp_mm))
                for di in range(bd_cnt):
                    dx = round(cur_x + di * (bw / bd_cnt) + facade_gap)
                    lines.append(f"var b{bi}_D{di+1} = AddPanel({dw}, {dh}); b{bi}_D{di+1}.Name = '{bname} Eshik #{di+1}'; b{bi}_D{di+1}.SetMaterial(matLDSP); b{bi}_D{di+1}.Position.x = {dx}; b{bi}_D{di+1}.Position.y = {by + facade_gap}; b{bi}_D{di+1}.Position.z = {bd};")
                    if include_cnc:
                        lines.append(f"AddFastener('Petlya D35 (chashka 22mm)', {dx + 22}, {by + 95}, {bd});")
            cur_x += bw
        lines.append(f"var stol = AddPanel({max(600, cur_x)}, 600); stol.Name = 'STOLESHNITSA 38mm'; stol.SetMaterial('Stoleshnitsa 38mm'); stol.RotateX(90); stol.Position.x = 0; stol.Position.y = 950; stol.Position.z = 0;")
        lines.append("")
        lines.append("Action.Commit();")
        return "\n".join(lines)

    # Standard Shkaf / Kupe
    lines.extend([
        f"var leftSide = AddPanel({round(d - edge_comp_mm)}, {round(h - edge_comp_mm)}); leftSide.Name = 'Chap yon devor'; leftSide.SetMaterial(matLDSP); leftSide.RotateY(90); leftSide.Position.x = 0; leftSide.Position.y = 0; leftSide.Position.z = 0;",
        f"var rightSide = AddPanel({round(d - edge_comp_mm)}, {round(h - edge_comp_mm)}); rightSide.Name = 'Ong yon devor'; rightSide.SetMaterial(matLDSP); rightSide.RotateY(90); rightSide.Position.x = W - T; rightSide.Position.y = 0; rightSide.Position.z = 0;",
        f"var bottomPanel = AddPanel({round(inner_w - edge_comp_mm)}, {round(d - edge_comp_mm)}); bottomPanel.Name = 'Tub'; bottomPanel.SetMaterial(matLDSP); bottomPanel.RotateX(90); bottomPanel.Position.x = T; bottomPanel.Position.y = 0; bottomPanel.Position.z = 0;",
        f"var topPanel = AddPanel({round(inner_w - edge_comp_mm)}, {round(d - edge_comp_mm)}); topPanel.Name = 'Qopqoq'; topPanel.SetMaterial(matLDSP); topPanel.RotateX(90); topPanel.Position.x = T; topPanel.Position.y = H - T; topPanel.Position.z = 0;",
        f"var backHDF = AddPanel({round(hdf_w)}, {round(hdf_h)}); backHDF.Name = 'Orqa devor HDF 4mm'; backHDF.SetMaterial(matHDF); backHDF.Position.x = {'T - 10' if hdf_groove else '2'}; backHDF.Position.y = {'T - 10' if hdf_groove else '2'}; backHDF.Position.z = {'16' if hdf_groove else '-4'};",
    ])
    if include_cnc:
        if hdf_groove:
            lines.append("MakeCut(leftSide, 'Paz HDF 4x10mm', 16, 10, 4);")
            lines.append("MakeCut(rightSide, 'Paz HDF 4x10mm', 16, 10, 4);")
        lines.append("AddFastener('Minifix D15', 37, 16, 0);")
        lines.append(f"AddFastener('Konfirmat D8', 37, {h - 16}, 0);")

    for si in range(shelves):
        sy = round((h / (shelves + 1)) * (si + 1))
        sd = round(d - (100 if kupe else 30) - edge_comp_mm)
        lines.append(f"var shelf{si+1} = AddPanel({round(inner_w - edge_comp_mm)}, {sd}); shelf{si+1}.Name = 'Polka #{si+1}'; shelf{si+1}.SetMaterial(matLDSP); shelf{si+1}.RotateX(90); shelf{si+1}.Position.x = T; shelf{si+1}.Position.y = {sy}; shelf{si+1}.Position.z = 0;")
    if drawers > 0:
        dr_box_w = max(100, round(inner_w - 2 * runner_gap_side - 2 * th))
        dr_box_d = max(150, round(d - (120 if kupe else 50)))
        for di in range(drawers):
            dy = 40 + di * 190
            dx0 = round(th + runner_gap_side)
            dz0 = d - dr_box_d
            lines.append(f"var drFront{di+1} = AddPanel({dr_box_w}, 150); drFront{di+1}.Name = 'Tortma oldi #{di+1}'; drFront{di+1}.SetMaterial(matLDSP); drFront{di+1}.Position.x = {dx0 + th}; drFront{di+1}.Position.y = {dy}; drFront{di+1}.Position.z = {d - 20};")
            lines.append(f"var drBack{di+1} = AddPanel({dr_box_w}, 150); drBack{di+1}.Name = 'Tortma orqasi #{di+1}'; drBack{di+1}.SetMaterial(matLDSP); drBack{di+1}.Position.x = {dx0 + th}; drBack{di+1}.Position.y = {dy}; drBack{di+1}.Position.z = {dz0};")
            lines.append(f"var drSideL{di+1} = AddPanel({dr_box_d}, 150); drSideL{di+1}.Name = 'Tortma chap yon #{di+1}'; drSideL{di+1}.SetMaterial(matLDSP); drSideL{di+1}.RotateY(90); drSideL{di+1}.Position.x = {dx0}; drSideL{di+1}.Position.y = {dy}; drSideL{di+1}.Position.z = {dz0};")
            lines.append(f"var drSideR{di+1} = AddPanel({dr_box_d}, 150); drSideR{di+1}.Name = 'Tortma ong yon #{di+1}'; drSideR{di+1}.SetMaterial(matLDSP); drSideR{di+1}.RotateY(90); drSideR{di+1}.Position.x = {dx0 + th + dr_box_w}; drSideR{di+1}.Position.y = {dy}; drSideR{di+1}.Position.z = {dz0};")
            lines.append(f"var drBot{di+1} = AddPanel({dr_box_w + 2 * th - 4}, {dr_box_d - 4}); drBot{di+1}.Name = 'Tortma tubi HDF #{di+1}'; drBot{di+1}.SetMaterial(matHDF); drBot{di+1}.RotateX(90); drBot{di+1}.Position.x = {dx0 + 2}; drBot{di+1}.Position.y = {dy - 4}; drBot{di+1}.Position.z = {dz0 + 2};")
            if include_cnc:
                lines.append(f"AddFastener('Teleskopik rels 12.7mm', {th}, {dy + 37}, 37);")
    if doors > 0:
        if kupe:
            overlap = 40
            kupe_w = max(200, round((inner_w + overlap * max(0, doors - 1)) / doors))
            kupe_h = max(300, round(h - 2 * th - 40))
            lines.append(f"var railTop = AddPanel({inner_w}, 80); railTop.Name = 'Yuqori kupe rels'; railTop.SetMaterial('Alyuminiy profil'); railTop.RotateX(90); railTop.Position.x = T; railTop.Position.y = {h - th - 45}; railTop.Position.z = {d - 85};")
            lines.append(f"var railBot = AddPanel({inner_w}, 60); railBot.Name = 'Pastki kupe rels'; railBot.SetMaterial('Alyuminiy profil'); railBot.RotateX(90); railBot.Position.x = T; railBot.Position.y = T; railBot.Position.z = {d - 85};")
            for di in range(doors):
                dx = round(th + di * (kupe_w - overlap))
                dz = (d - 45) if (di % 2 == 0) else (d - 80)
                lines.append(f"var kupeDoor{di+1} = AddPanel({kupe_w}, {kupe_h}); kupeDoor{di+1}.Name = 'Kupe eshik #{di+1}'; kupeDoor{di+1}.SetMaterial(matLDSP); kupeDoor{di+1}.Position.x = {dx}; kupeDoor{di+1}.Position.y = {th + 20}; kupeDoor{di+1}.Position.z = {dz};")
        else:
            door_w = max(100, round((w / doors) - 2 * facade_gap - 2 * edge_comp_mm))
            door_h = max(150, round((h - 2 * facade_gap) - 2 * edge_comp_mm))
            for di in range(doors):
                dx = round(di * (w / doors) + facade_gap)
                lines.append(f"var door{di+1} = AddPanel({door_w}, {door_h}); door{di+1}.Name = 'Eshik Fasad #{di+1}'; door{di+1}.SetMaterial(matLDSP); door{di+1}.Position.x = {dx}; door{di+1}.Position.y = {facade_gap}; door{di+1}.Position.z = D;")
                if include_cnc:
                    h_cnt = 5 if door_h > 2000 else (4 if door_h > 1600 else (3 if door_h > 900 else 2))
                    for hi in range(h_cnt):
                        hy = round(95 + (hi * (door_h - 190)) / max(1, h_cnt - 1))
                        lines.append(f"AddFastener('Petlya D35 (chashka 22mm)', {dx + 22}, {hy}, D);")

    lines.append("")
    lines.append("Action.Commit();")
    return "\n".join(lines)

def validate_bazis_syntax(js_code: str) -> dict:
    errors = []
    warnings = []
    if not js_code or not js_code.strip():
        return {"ok": False, "errors": ["Kod bo'sh."], "warnings": [], "panel_count": 0}
    if not re.search(r"Undo\.RecursiveChanging\s*\(\s*Model\s*\)", js_code):
        errors.append("Undo.RecursiveChanging(Model) topilmadi.")
    if not re.search(r"AddPanel\s*\(", js_code):
        errors.append("AddPanel(Eni, Boyi) topilmadi.")
    if not re.search(r"SetMaterial\s*\(", js_code):
        warnings.append("SetMaterial() biriktirilmagan.")
    if not re.search(r"Position(\.[xyz])?\s*=|Rotate", js_code):
        warnings.append("Position / Rotate koordinatalari topilmadi.")
    if not re.search(r"Action\.Commit\s*\(\s*\)", js_code):
        errors.append("Action.Commit() topilmadi.")
    panel_calls = re.findall(r"AddPanel\s*\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\)", js_code)
    for pw, ph in panel_calls:
        if float(pw) <= 0 or float(ph) <= 0:
            errors.append(f"Noto'g'ri panel o'lchami: AddPanel({pw}, {ph})")
    if js_code.count("{") != js_code.count("}"):
        errors.append("Jingalak qavslar {} mos emas.")
    if js_code.count("(") != js_code.count(")"):
        errors.append("Oddiy qavslar () mos emas.")
    block_count = len(re.findall(r"AddBlock\s*\(", js_code))
    cnc_count = len(re.findall(r"(AddFastener|MakeCut|AddHole)\s*\(", js_code))
    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings, "panel_count": len(panel_calls), "block_count": block_count, "cnc_count": cnc_count}


def export_to_js_file(filename: str, js_code: str, out_dir: str = None) -> str:
    target_dir = out_dir or BAZIS_SCRIPTS_DIR
    os.makedirs(target_dir, exist_ok=True)
    safe_name = filename if filename.endswith(".js") else f"{filename}.js"
    path = os.path.join(target_dir, safe_name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(js_code)
    return path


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

    if p.get("is_kupe"):
        rt_l, rt_r = proj(x0, y1 - 6, z1), proj(x1, y1 - 6, z1)
        rb_l, rb_r = proj(x0, y0 + 6, z1), proj(x1, y0 + 6, z1)
        draw_line(rt_l[0], rt_l[1], rt_r[0], rt_r[1], (148, 163, 184))
        draw_line(rb_l[0], rb_l[1], rb_r[0], rb_r[1], (148, 163, 184))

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
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": load_master_skill()}]},
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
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

    assumed_dims = not bool(dims)
    facade_type = "oddiy"
    if ("kupe" in low) or ("купе" in low):
        facade_type = "kupe"
    elif "push-to-open" in low or "push to open" in low or "push" in low:
        facade_type = "push_to_open"
    elif "profil" in low or "gola" in low:
        facade_type = "profil"
    elif "ramka" in low:
        facade_type = "ramkali"
    elif "shisha" in low or "oyna" in low or "glass" in low:
        facade_type = "shisha"
    elif "akril" in low or "acrylic" in low:
        facade_type = "akril"
    elif "buklan" in low or "garmoshka" in low or "fold" in low:
        facade_type = "buklanadigan"
    elif "tutqich" in low:
        facade_type = "tutqichli"

    hardware_brand = "Tasdiqlanmagan (so'ralsin)"
    for br in HARDWARE_BRANDS:
        if br.lower() in low:
            hardware_brand = br
            break

    is_kupe = (facade_type == "kupe")
    return {
        "type": m_type,
        "is_kupe": is_kupe,
        "assumed_dims": assumed_dims,
        "facade_type": facade_type,
        "hardware_brand": hardware_brand,
        "w": w,
        "h": h,
        "d": d,
        "doors": doors,
        "shelves": shelves,
        "drawers": drawers,
        "mat": mat_id,
    }


def run_engineering_checklist(p: dict, det_parts: list, nest_groups: dict, edge_info: dict, thickness: int = 16, edge_comp_mm: float = 2.0, hdf_groove: bool = True) -> list:
    """Section 12: 11-point Automated Engineering Verification."""
    w, h, d = int(p.get("w", 0)), int(p.get("h", 0)), int(p.get("d", 0))
    doors = int(p.get("doors", 0))
    shelves = int(p.get("shelves", 0))
    drawers = int(p.get("drawers", 0))
    is_kupe = bool(p.get("is_kupe") or p.get("facade_type") == "kupe")
    th = max(10, int(thickness))
    inner_w = w - 2 * th
    door_w = (w / doors) if doors > 0 else 0
    door_h = max(150, h - 4)
    hinges_per_door = 5 if door_h > 2000 else (4 if door_h > 1600 else (3 if door_h > 900 else 2))

    # 1. Dimensions match
    dim_ok = (w >= 250 and h >= 300 and d >= 200 and inner_w > 100)
    # 2. Material thickness accounted
    thick_ok = any(int(x.get("w", 0)) > 0 and "LDSP" in str(x.get("mat", "")) for x in det_parts) and th in (16, 18, 22, 25)
    # 3. HDF back wall accounted
    hdf_ok = any("HDF" in str(x.get("mat", "")) for x in det_parts)
    # 4. Edge compensation applied
    edge_ok = (edge_comp_mm >= 0 and edge_info.get("total_m", 0) > 0)
    # 5. Facade clearance & opening
    if doors == 0:
        facade_status, facade_note = "PASS", "Fasad yo'q (ochiq korpus)."
    elif not is_kupe and door_w > 600:
        facade_status, facade_note = "WARN", f"1 eshik eni {round(door_w)} mm (>600 mm — petlyaga og'irlik tushadi)."
    elif is_kupe and door_w > 1200:
        facade_status, facade_note = "WARN", f"Kupe eshik eni {round(door_w)} mm (>1200 mm — profilni kuchaytiring)."
    else:
        facade_status, facade_note = "PASS", f"{doors} ta eshik, eni ~{round(door_w)} mm, zazor 2 mm."
    # 6. Drawer clearance (12.7mm x 2 = 25.4mm)
    dr_w = inner_w - 25.4 - 2 * th
    if drawers == 0:
        dr_status, dr_note = "PASS", "Tortma yo'q."
    elif dr_w >= 150 and d >= 350:
        dr_status, dr_note = "PASS", f"Teleskopik 12.7×2=25.4 mm zazor, quti eni {round(dr_w,1)} mm."
    else:
        dr_status, dr_note = "FAIL", f"Tortma sig'maydi (quti eni {round(dr_w,1)} mm, chuqurlik {d} mm)."
    # 7. Hinge count by height
    if is_kupe:
        hng_status, hng_note = "PASS", "Kupe tizimi (rolik/rels, petlya talab qilinmaydi)."
    elif doors == 0:
        hng_status, hng_note = "PASS", "Eshik yo'q."
    else:
        hng_status, hng_note = "PASS", f"Balandlik {h} mm → har bir eshikka {hinges_per_door} ta petlya."
    # 8. Shelf span rigidity (<= 950mm)
    if shelves == 0:
        shelf_status, shelf_note = "PASS", "Polka yo'q."
    elif inner_w <= 950:
        shelf_status, shelf_note = "PASS", f"Polka eni {inner_w} mm (≤ 950 mm — egilmaydi)."
    else:
        shelf_status, shelf_note = "WARN", f"Polka eni {inner_w} mm (> 950 mm — vertikal peregorodka kerak)."
    # 9. Oversized sheet check (2800x2070)
    oversized = []
    for g in (nest_groups or {}).values():
        oversized.extend(g.get("oversized") or [])
    if oversized:
        sheet_status, sheet_note = "FAIL", "Listga sig'magan detal: " + ", ".join(oversized[:3])
    else:
        sheet_status, sheet_note = "PASS", "Barcha detallar 2800×2070 mm listga sig'adi."
    # 10. Prisadka edge distance (>= 15mm)
    cup_edge = 22.0
    conf_edge = 37.0
    pris_ok = (d >= 200 and cup_edge >= 15 and conf_edge >= 15)
    # 11. Assembly feasibility
    asm_ok = (dim_ok and dr_status != "FAIL" and sheet_status != "FAIL" and d >= 450)
    asm_status = "PASS" if asm_ok else ("WARN" if (dim_ok and dr_status != "FAIL" and sheet_status != "FAIL") else "FAIL")
    asm_note = "Yig'ish va o'rnatish texnologik jihatdan yaroqli." if asm_ok else (
        f"Chuqurlik {d} mm (<450 mm) — ichki tortma/ilgich cheklangan." if d < 450 else "Kritik xatolarni tuzating."
    )

    return [
        {"id": 1, "name": "O'lchamlar mosligi", "status": "PASS" if dim_ok else "FAIL", "note": f"{w}×{h}×{d} mm (ichki eni {inner_w} mm)"},
        {"id": 2, "name": "Material qalinligi", "status": "PASS" if thick_ok else "WARN", "note": f"LDSP {th} mm hisobga olingan"},
        {"id": 3, "name": "Orqa devor (HDF 4mm)", "status": "PASS" if hdf_ok else "FAIL", "note": "Pazga 10 mm kirgan (+20 mm)" if hdf_groove else "Ustidan qoqiladi (-4 mm)"},
        {"id": 4, "name": "Kromka kompensatsiyasi", "status": "PASS" if edge_ok else "WARN", "note": f"{edge_comp_mm} mm/tomon, jami {edge_info.get('total_m', 0)} m"},
        {"id": 5, "name": "Fasad ochilishi va zazor", "status": facade_status, "note": facade_note},
        {"id": 6, "name": "Tortma chiqishi (25.4 mm)", "status": dr_status, "note": dr_note},
        {"id": 7, "name": "Petlya / rels soni", "status": hng_status, "note": hng_note},
        {"id": 8, "name": "Polka mustahkamligi", "status": shelf_status, "note": shelf_note},
        {"id": 9, "name": "2800×2070 listga sig'ish", "status": sheet_status, "note": sheet_note},
        {"id": 10, "name": "Prisadka chetdan masofa", "status": "PASS" if pris_ok else "WARN", "note": f"Petlya chashka {cup_edge} mm, Minifix {conf_edge} mm (≥15 mm)"},
        {"id": 11, "name": "Yig'ish imkoniyati", "status": asm_status, "note": asm_note},
    ]


def build_production_package(p: dict, mats: dict = None, thickness: int = 16, edge_comp_mm: float = 2.0, hdf_groove: bool = True) -> dict:
    """Section 13: 12-section Complete Production Package."""
    if mats is None:
        mats = load_materials()
    mat = mats.get(p.get("mat", "oq"), mats["oq"])
    det_parts = build_bazis_detalirovka(p, mat["name"], thickness=thickness, edge_comp_mm=edge_comp_mm, hdf_groove=hdf_groove)
    is_wood = bool(mat.get("wood")) or bool(re.search(r"eman|dub|yongoq|дуб|ясень|орех|сосна|древ", mat["name"], re.I))
    nest_groups = nest_by_material(det_parts, 2800, 2070, 4, grain_lock=is_wood)
    edge_info = calculate_edge_meters(det_parts)
    checklist = run_engineering_checklist(p, det_parts, nest_groups, edge_info, thickness=thickness, edge_comp_mm=edge_comp_mm, hdf_groove=hdf_groove)
    js_code = generate_bazis_js(p, mat["name"], thickness=thickness, edge_comp_mm=edge_comp_mm, hdf_groove=hdf_groove, kupe=bool(p.get("is_kupe")), include_cnc=True)
    lint = validate_bazis_syntax(js_code)

    facade_key = p.get("facade_type", "kupe" if p.get("is_kupe") else "oddiy")
    facade_label = FACADE_TYPES.get(facade_key, FACADE_TYPES["oddiy"])
    brand = p.get("hardware_brand", "Tasdiqlanmagan (so'ralsin)")
    door_h = max(150, int(p["h"]) - 4)
    hinges_per_door = 5 if door_h > 2000 else (4 if door_h > 1600 else (3 if door_h > 900 else 2))
    total_hinges = 0 if p.get("is_kupe") else int(p.get("doors", 0)) * hinges_per_door

    ldsp_nest = nest_groups.get("LDSP", {"sheets": 0, "waste_pct": 0, "used_area_m2": 0})
    hdf_nest = nest_groups.get("HDF 4mm", {"sheets": 0, "waste_pct": 0, "used_area_m2": 0})
    edge_cost = int(round(edge_info["edge_2mm_m"] * 1098 + edge_info["edge_04mm_m"] * 1464))
    hdf_cost = int(round(hdf_nest["used_area_m2"] * 1.10 * 29679))
    mat_cost = int(ldsp_nest["used_area_m2"] * 1.12 * mat["price"]) + hdf_cost
    hw_cost = (int(p.get("doors", 0)) * 2 * 22000) + (int(p.get("drawers", 0)) * 85000) + 120000
    total_est = int((mat_cost + edge_cost + hw_cost) * 1.35)

    sections = {
        "1_dizayn": f"{p.get('type', 'shkaf').upper()} — {facade_label}, material: {mat['name']}.",
        "2_3d_model": f"{PUBLIC_URL}/?{urllib.parse.urlencode(p)}",
        "3_umumiy_olcham": f"{p['w']}×{p['h']}×{p['d']} mm ({'taxminiy standart — aniqlashtirish kerak' if p.get('assumed_dims') else 'foydalanuvchi kiritgan aniq o‘lcham'})",
        "4_ichki_konstruksiya": f"LDSP {thickness} mm korpus, HDF 4 mm ({'pazga 10 mm' if hdf_groove else 'ustidan'}), polka: {p.get('shelves', 0)} ta, tortma: {p.get('drawers', 0)} ta (5-detalli quti).",
        "5_raskroy": f"LDSP: {ldsp_nest['sheets']} list ({ldsp_nest['waste_pct']}% chiqindi) | HDF 4mm: {hdf_nest['sheets']} list ({hdf_nest['waste_pct']}% chiqindi) | {len(det_parts)} pozitsiya ({sum(x['qty'] for x in det_parts)} detal).",
        "6_kromka": f"Jami {edge_info['total_m']} m (PVX 2mm: {edge_info['edge_2mm_m']} m / 0.4mm: {edge_info['edge_04mm_m']} m) — ~{edge_cost:,} so'm".replace(",", " "),
        "7_furnitura": f"Brend: {brand} (aniq model raqami tasdiqlanmagan — katalogdan tanlang). Petlya: {total_hinges} ta, teleskopik rels: {p.get('drawers', 0)} juft, Minifix/Konfirmat.",
        "8_prisadka": "Petlya chashka D35 chuqurlik 12-13 mm (chetdan 22 mm), Minifix D15 (chetdan 37 mm), Konfirmat D8, teleskopik rels 12.7 mm/tomon.",
        "9_material_sarfi": f"LDSP maydoni: {ldsp_nest['used_area_m2']} m² | HDF maydoni: {hdf_nest['used_area_m2']} m² | Taxminiy smeta: {total_est:,} so'm".replace(",", " "),
        "10_yigish_ketma_ketligi": [
            "1. Yon devorlar va tub/qopqoqni Minifix/Konfirmat bilan yig'ish.",
            "2. Diagonalni tekshirib, HDF 4 mm orqa devorni pazga o'rnatish.",
            "3. Ichki polkalar va vertikal peregorodkalarni qotirish.",
            "4. Tortma qutilarini yig'ib, teleskopik relslarga (12.7 mm zazor) o'rnatish.",
            "5. Fasad/kupe eshiklarni osish va 2 mm zazorlarni sozlash.",
        ],
        "11_texnik_chizmalar": "Front, Side, Top, 3D Perspective, Interior va Exploded View 3D Web-agentda mavjud.",
        "12_eksport_fayllar": "BAZIS-Mebelshik .js API skripti (eslatma: haqiqiy .b3d binary fayl yaratilmaydi — tayyor .js skript BAZIS ichida ishga tushiriladi).",
    }
    return {
        "assumed_dims": bool(p.get("assumed_dims")),
        "facade_type": facade_key,
        "facade_label": facade_label,
        "hardware_brand": brand,
        "bazis_honest_note": "Haqiqiy BAZIS .b3d binary fayl yaratilmaydi; o'rniga tayyor .js API skript taqdim etiladi.",
        "detalirovka": det_parts,
        "nesting": nest_groups,
        "edge": edge_info,
        "checklist": checklist,
        "checklist_summary": {
            "pass": sum(1 for c in checklist if c["status"] == "PASS"),
            "warn": sum(1 for c in checklist if c["status"] == "WARN"),
            "fail": sum(1 for c in checklist if c["status"] == "FAIL"),
        },
        "bazis_lint": lint,
        "sections": sections,
    }


def build_report(p: dict, mats: dict = None) -> tuple[str, str]:
    if mats is None:
        mats = load_materials()
    mat = mats.get(p["mat"], mats["oq"])
    det_parts = build_bazis_detalirovka(p, mat["name"])
    is_wood = bool(mat.get("wood")) or bool(re.search(r"eman|dub|yongoq|дуб|ясень|орех|сосна|древ", mat["name"], re.I))
    nest_groups = nest_by_material(det_parts, 2800, 2070, 4, grain_lock=is_wood)
    nest = nest_groups.get("LDSP") or calculate_sheet_nesting(det_parts, 2800, 2070, 4, grain_lock=is_wood)
    hdf_nest = nest_groups.get("HDF 4mm")
    sheets = nest["sheets"]
    hdf_sheets = hdf_nest["sheets"] if hdf_nest else 0
    area_m2 = nest["used_area_m2"]
    edge_info = calculate_edge_meters(det_parts)
    edge_m = edge_info["total_m"]
    # Verified Eman.uz PVX edge pricing: 21x2.0mm = 1098 so'm/m, 21x0.8mm = 1464 so'm/m
    edge_cost = int(round(edge_info["edge_2mm_m"] * 1098 + edge_info["edge_04mm_m"] * 1464))
    edge_cost_str = f"{edge_cost:,}".replace(",", " ")
    hdf_txt = f" + HDF {hdf_sheets} list" if hdf_sheets else ""
    hdf_cost = int(round((hdf_nest["used_area_m2"] * 1.10 * 29679) if hdf_nest else 0))
    mat_cost = int(area_m2 * 1.12 * mat["price"]) + hdf_cost
    hw_cost = (p["doors"] * 2 * 22000) + (p["drawers"] * 85000) + 120000
    total = int((mat_cost + edge_cost + hw_cost) * 1.35)
    total_str = f"{total:,}".replace(",", " ")

    issues = []
    if p["d"] < 450:
        issues.append("⚠️ Chuqurlik tor (min 450 mm tavsiya etiladi).")
    if p["w"] > 1000 and p["shelves"] > 0 and p["doors"] < 2:
        issues.append("⚠️ Polka uzun — vertikal peregorodka kerak.")
    issue_text = "\n".join(issues) if issues else "✅ Muhandislik tahlili: Kamchilik topilmadi!"

    label = "Spalniy komplekt" if p["type"] == "spalniy" else ("Oshxona (Kuxnya)" if p["type"] == "kuxnya" else "Garderob")
    dim_tag = " <i>(taxminiy standart)</i>" if p.get("assumed_dims") else ""
    facade_lbl = FACADE_TYPES.get(p.get("facade_type", "oddiy"), FACADE_TYPES["oddiy"])
    hw_br = p.get("hardware_brand", "Tasdiqlanmagan (so'ralsin)")
    msg = (
        f"📐 <b>{label}</b> ({p['w']}×{p['h']}×{p['d']} mm){dim_tag}\n"
        f"🚪 Fasad: {facade_lbl} | 🔩 Brend: {hw_br}\n"
        f"🎨 Material: {mat['name']}\n"
        f"🚪 Eshik: {p['doors']} ta | 📚 Polka: {p['shelves']} ta | 🗄 Tortma: {p['drawers']} ta\n\n"
        f"✂️ <b>Raskroy:</b> LDSP {sheets} list ({nest['waste_pct']}% chiqindi){hdf_txt} | kromka: {edge_m} m (2mm: {edge_info['edge_2mm_m']}m / 0.4mm: {edge_info['edge_04mm_m']}m — {edge_cost_str} so'm)\n"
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
                "🎨 Materiallar: /materiallar\n"
                "📦 Tayyor shablonlar: /templates\n"
                "👥 Mini-CRM (buyurtmalar): /crm\n"
                "🏷 Chegirmali KP (tijorat taklifi): <code>/offer 10 Garderob 1800x2200x600</code>\n"
                "💻 BAZIS skript: <code>/bazis ...</code>\n"
                "📋 12-bo'limli hujjat: <code>/hujjat ...</code>\n"
                "📤 3D eksport (.obj/.stl): /obj\n"
                "➕ Material qo'shish: <code>/material_qoshish antrasit 165000</code>"
            ),
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [[{"text": "🌐 3D Agentni Ochish", "url": PUBLIC_URL}]]},
        })
        return

    if text.lower().startswith("/templates"):
        lines = ["📦 <b>Flatma Tayyor Shablonlari:</b>", ""]
        for i, (title, cmd_txt) in enumerate(FLATMA_TEMPLATES, 1):
            lines.append(f"{i}. <b>{title}</b>\n   <code>/yarat {cmd_txt}</code>")
        lines.append("\nShablonni nusxalab yuboring yoki 3D Agentdagi <b>Flatma Studio</b> bo'limidan bir bosishda oching.")
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [[{"text": "✨ Flatma Studio ni ochish", "url": PUBLIC_URL}]]},
        })
        return

    if text.lower().startswith("/obj") or text.lower().startswith("/stl"):
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": (
                "📤 <b>3D Eksport (.OBJ / .STL)</b>\n\n"
                "3D modelni Blender, 3ds Max, SolidWorks yoki 3D printer uchun <b>.obj</b> va <b>.stl</b> formatida "
                "3D Web Agent ichidagi <b>✨ Flatma Studio → 3D Eksport</b> bo'limidan bevosita yuklab olishingiz mumkin."
            ),
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [[{"text": "🌐 3D Eksportni ochish", "url": PUBLIC_URL}]]},
        })
        return

    if text.lower().startswith("/crm") or text.lower().startswith("/orders"):
        raw = re.sub(r"^/(crm|orders)\s*", "", text, flags=re.I).strip()
        orders = load_orders_db()
        if raw.lower().startswith("add "):
            parts_raw = [x.strip() for x in raw[4:].split("|")]
            client = parts_raw[0] if parts_raw else "Mijoz"
            phone = parts_raw[1] if len(parts_raw) > 1 else ""
            note = parts_raw[2] if len(parts_raw) > 2 else ""
            oid = (max([o.get("id", 0) for o in orders]) + 1) if orders else 1
            orders.insert(0, {
                "id": oid,
                "client": client,
                "phone": phone,
                "note": note,
                "stage": CRM_STAGES[0],
                "date": time.strftime("%Y-%m-%d"),
            })
            save_orders_db(orders)
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": f"✅ Buyurtma qo'shildi: <b>#{oid} {client}</b> ({phone})\nBosqich: <i>{CRM_STAGES[0]}</i>",
                "parse_mode": "HTML",
            })
            return
        if raw.lower().startswith("stage "):
            m = re.match(r"stage\s+(\d+)\s+(\d+)", raw, flags=re.I)
            if m:
                oid, st_idx = int(m.group(1)), int(m.group(2))
                if 1 <= st_idx <= len(CRM_STAGES):
                    for o in orders:
                        if o.get("id") == oid:
                            o["stage"] = CRM_STAGES[st_idx - 1]
                            save_orders_db(orders)
                            tg_api("sendMessage", {
                                "chat_id": chat_id,
                                "text": f"🔄 Buyurtma <b>#{oid}</b> bosqichi yangilandi: <b>{o['stage']}</b>",
                                "parse_mode": "HTML",
                            })
                            return
            tg_api("sendMessage", {
                "chat_id": chat_id,
                "text": "✍️ Namuna: <code>/crm stage 1 3</code> (1-buyurtmani 3-bosqichga o'tkazish)",
                "parse_mode": "HTML",
            })
            return
        if raw.lower().startswith("del "):
            m = re.match(r"del\s+(\d+)", raw, flags=re.I)
            if m:
                oid = int(m.group(1))
                new_orders = [o for o in orders if o.get("id") != oid]
                if len(new_orders) != len(orders):
                    save_orders_db(new_orders)
                    tg_api("sendMessage", {"chat_id": chat_id, "text": f"🗑 Buyurtma <b>#{oid}</b> o'chirildi.", "parse_mode": "HTML"})
                    return
        lines = [f"👥 <b>MebelCraft Mini-CRM ({len(orders)} ta buyurtma)</b>", ""]
        if not orders:
            lines.append("Hozircha buyurtmalar yo'q.")
        else:
            for o in orders[:15]:
                lines.append(f"• <b>#{o['id']} {o['client']}</b> ({o.get('phone') or 'tel yoq'}) — <i>{o['stage']}</i>")
                if o.get("note"):
                    lines.append(f"  └ {o['note']}")
        lines.append("\n<b>Bosqichlar:</b> " + ", ".join([f"{i}.{s}" for i, s in enumerate(CRM_STAGES, 1)]))
        lines.append("\n<b>Buyruqlar:</b>\n<code>/crm add Ali | +998901234567 | Garderob 1800</code>\n<code>/crm stage 1 4</code>\n<code>/crm del 1</code>")
        tg_api("sendMessage", {"chat_id": chat_id, "text": "\n".join(lines), "parse_mode": "HTML"})
        return

    if text.lower().startswith("/offer"):
        raw = re.sub(r"^/offer\s*", "", text, flags=re.I).strip()
        disc_pct = 0
        m_disc = re.match(r"^(\d{1,2})%?\s+(.*)$", raw)
        if m_disc:
            disc_pct = min(50, max(0, int(m_disc.group(1))))
            raw = m_disc.group(2).strip()
        if not raw:
            raw = "Garderob 1800x2200x600, 3 eshik, 4 polka, 2 tortma, eman"
        params = parse_furniture_prompt(raw, mats)
        report, url_3d = build_report(params, mats)
        mat = mats.get(params["mat"], mats["oq"])
        det_parts = build_bazis_detalirovka(params, mat["name"], thickness=16, edge_comp_mm=2.0, hdf_groove=True)
        area_m2 = sum((dp["w"] * dp["h"] * dp["qty"]) / 1_000_000 for dp in det_parts)
        base_price = int(round(area_m2 * mat["price"] * 1.45, -3))
        discount_sum = int(round(base_price * disc_pct / 100.0, -3))
        final_price = base_price - discount_sum
        lines = [
            "🏷 <b>Flatma-style Tijorat Taklifi (KP)</b>",
            f"Model: <b>{params['type'].upper()} {params['w']}×{params['h']}×{params['d']} mm</b>",
            f"Material: {mat['name']} ({area_m2:.2f} m²)",
            f"Boshlang'ich narx (taxminiy): <b>{base_price:,} so'm</b>".replace(",", " "),
        ]
        if disc_pct > 0:
            lines.append(f"Chegirma ({disc_pct}%): <b>-{discount_sum:,} so'm</b>".replace(",", " "))
        lines.append(f"Yakuniy taklif: <b>{final_price:,} so'm</b>".replace(",", " "))
        lines.append("\n<i>* Narx materiallar va ishlab chiqarish uchun taxminiy hisoblangan.</i>")
        tg_api("sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [[{"text": "🌐 3D Model va To'liq Smeta", "url": url_3d}]]},
        })
        return

    if text.lower().startswith("/bazis"):
        raw_arg = re.sub(r"^/bazis\s*", "", text, flags=re.I).strip() or "Shkaf 900x2100x550, 2 eshik, 4 polka, 2 tortma, eman"
        params = parse_furniture_prompt(raw_arg, mats)
        mat = mats.get(params["mat"], mats["oq"])
        det_parts = build_bazis_detalirovka(params, mat["name"], thickness=16, edge_comp_mm=2.0, hdf_groove=True)
        is_kupe = bool(params.get("is_kupe")) or ("kupe" in raw_arg.lower()) or ("купе" in raw_arg.lower())
        is_wood = bool(re.search(r"eman|dub|yongoq|дуб|ясень|орех|сосна|древ", mat["name"], re.I))
        nest = calculate_sheet_nesting(det_parts, 2800, 2070, 4, grain_lock=is_wood)
        js_code = generate_bazis_js(params, mat["name"], thickness=16, edge_comp_mm=2.0, hdf_groove=True, kupe=is_kupe, include_cnc=True)
        lint = validate_bazis_syntax(js_code)
        fname = f"mebelcraft_{params['type']}_{params['w']}x{params['h']}x{params['d']}.js"
        export_to_js_file(fname, js_code)

        tbl = ["💻 <b>BAZIS-Mebelshik Detalirovka & .js Skript</b>",
               f"O'lcham: {params['w']}×{params['h']}×{params['d']} mm | {mat['name']}",
               f"Nesting (2800×2070): <b>{nest['sheets']} list</b> • chiqindi: <b>{nest['waste_pct']}%</b>",
               f"Linter: {'✅ Xatosiz' if lint['ok'] else '🔴 Xato'} ({lint['panel_count']} panel)",
               ""]
        for dp in det_parts:
            tbl.append(f"• {dp['name']}: {dp['w']}×{dp['h']} mm × {dp['qty']} ({dp['edge']})")
        caption = "\n".join(tbl)
        sent_doc = tg_send_document(chat_id, fname, js_code.encode("utf-8"), caption)
        if not sent_doc:
            tg_api("sendMessage", {"chat_id": chat_id, "text": caption, "parse_mode": "HTML"})
        return

    if text.lower().startswith("/hujjat") or text.lower().startswith("/passport"):
        raw_arg = re.sub(r"^/(hujjat|passport)\s*", "", text, flags=re.I).strip() or "Shkaf 900x2100x550, 2 eshik, 4 polka, 2 tortma, eman"
        params = parse_furniture_prompt(raw_arg, mats)
        pkg = build_production_package(params, mats)
        s = pkg["sections"]
        cs = pkg["checklist_summary"]
        out_lines = [
            "📋 <b>12-bo'limli Ishlab Chiqarish Hujjati</b>",
            f"1. <b>Dizayn:</b> {s['1_dizayn']}",
            f"3. <b>O'lcham:</b> {s['3_umumiy_olcham']}",
            f"4. <b>Konstruksiya:</b> {s['4_ichki_konstruksiya']}",
            f"5. <b>Raskroy:</b> {s['5_raskroy']}",
            f"6. <b>Kromka:</b> {s['6_kromka']}",
            f"7. <b>Furnitura:</b> {s['7_furnitura']}",
            f"8. <b>Prisadka:</b> {s['8_prisadka']}",
            f"9. <b>Sarf:</b> {s['9_material_sarfi']}",
            f"12. <b>Eksport:</b> {s['12_eksport_fayllar']}",
            "",
            f"✅ <b>11-bandli tekshiruv:</b> PASS {cs['pass']} | WARN {cs['warn']} | FAIL {cs['fail']}",
        ]
        for c in pkg["checklist"]:
            icon = "✅" if c["status"] == "PASS" else ("⚠️" if c["status"] == "WARN" else "🔴")
            out_lines.append(f"{icon} {c['id']}. {c['name']}: {c['note']}")
        tg_api("sendMessage", {"chat_id": chat_id, "text": "\n".join(out_lines), "parse_mode": "HTML"})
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


@app.route("/api/bazis", methods=["POST"])
def api_bazis():
    data = request.get_json(silent=True) or {}
    mats = load_materials()
    mat_id = data.get("mat", "eman")
    mat_name = mats.get(mat_id, mats["oq"])["name"]
    p = {
        "type": data.get("type", "shkaf"),
        "w": int(data.get("w", 900)),
        "h": int(data.get("h", 2100)),
        "d": int(data.get("d", 550)),
        "doors": int(data.get("doors", 2)),
        "shelves": int(data.get("shelves", 4)),
        "drawers": int(data.get("drawers", 2)),
    }
    edge_comp = float(data.get("edge_comp_mm", 2.0))
    hdf_groove = bool(data.get("hdf_groove", True))
    det = build_bazis_detalirovka(p, mat_name, thickness=int(data.get("thickness", 16)), edge_comp_mm=edge_comp, hdf_groove=hdf_groove)
    nest = calculate_sheet_nesting(det, 2800, 2070, 4)
    js_code = generate_bazis_js(p, mat_name, thickness=int(data.get("thickness", 16)), edge_comp_mm=edge_comp, hdf_groove=hdf_groove)
    lint = validate_bazis_syntax(js_code)
    return jsonify({"ok": lint["ok"], "detalirovka": det, "nesting": nest, "lint": lint, "js_code": js_code})


@app.route("/api/production_package", methods=["POST"])
def api_production_package():
    data = request.get_json(silent=True) or {}
    mats = load_materials()
    p = {
        "type": data.get("type", "shkaf"),
        "is_kupe": bool(data.get("is_kupe", data.get("facade_type") == "kupe")),
        "assumed_dims": bool(data.get("assumed_dims", False)),
        "facade_type": data.get("facade_type", "oddiy"),
        "hardware_brand": data.get("hardware_brand", "Tasdiqlanmagan (so'ralsin)"),
        "w": int(data.get("w", 900)),
        "h": int(data.get("h", 2100)),
        "d": int(data.get("d", 550)),
        "doors": int(data.get("doors", 2)),
        "shelves": int(data.get("shelves", 4)),
        "drawers": int(data.get("drawers", 2)),
        "mat": data.get("mat", "eman"),
    }
    pkg = build_production_package(
        p,
        mats,
        thickness=int(data.get("thickness", 16)),
        edge_comp_mm=float(data.get("edge_comp_mm", 2.0)),
        hdf_groove=bool(data.get("hdf_groove", True)),
    )
    return jsonify({"ok": pkg["checklist_summary"]["fail"] == 0, **pkg})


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
