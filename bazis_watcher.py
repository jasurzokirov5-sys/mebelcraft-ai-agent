"""MebelCraft BAZIS Scripts Watcher (Windows)
Telegram Desktop yoki Downloads papkasiga tushgan mebelcraft_*.js fayllarni
avtomatik ravishda Documents\\Bazis\\Scripts\\ papkasiga ko'chiradi.

Ishga tushirish:
    python bazis_watcher.py
"""
import os
import shutil
import time
from pathlib import Path

HOME = Path.home()
WATCH_DIRS = [
    HOME / "Downloads",
    HOME / "Downloads" / "Telegram Desktop",
]
BAZIS_SCRIPTS_DIR = Path(
    os.environ.get("BAZIS_SCRIPTS_DIR", str(HOME / "Documents" / "Bazis" / "Scripts"))
)
POLL_SECONDS = 2.0
PREFIX = "mebelcraft_"


def watch_once(seen: set) -> int:
    BAZIS_SCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    copied = 0
    for d in WATCH_DIRS:
        if not d.exists():
            continue
        for f in d.glob(f"{PREFIX}*.js"):
            sig = (str(f), f.stat().st_mtime_ns, f.stat().st_size)
            if sig in seen:
                continue
            target = BAZIS_SCRIPTS_DIR / f.name
            shutil.copy2(f, target)
            seen.add(sig)
            copied += 1
            print(f"[OK] Nusxalandi -> {target}")
    return copied


def main():
    print(f"Kuzatilayotgan papkalar: {[str(d) for d in WATCH_DIRS]}")
    print(f"BAZIS Scripts papkasi: {BAZIS_SCRIPTS_DIR}")
    print("To'xtatish uchun Ctrl+C bosing.")
    seen = set()
    try:
        while True:
            watch_once(seen)
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        print("\nWatcher to'xtatildi.")


if __name__ == "__main__":
    main()
