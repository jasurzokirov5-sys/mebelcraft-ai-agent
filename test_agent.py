"""MebelCraft AI Agent & Bot — Comprehensive Functional Test Suite
Run:
    python3 test_agent.py
"""
import importlib
import json
import os
import py_compile
import re
import subprocess
import sys
import tempfile
import threading
import types

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_HTML = os.path.join(BASE_DIR, "index.html")
SERVER_PY = os.path.join(BASE_DIR, "server.py")
WATCHER_PY = os.path.join(BASE_DIR, "bazis_watcher.py")
EMAN50_JSON = os.path.join(BASE_DIR, "materials_eman50.json")


def run_all_tests():
    passed = 0
    failed = 0

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
        else:
            failed += 1
            print(f"[FAIL] {name}" + (f" — {detail}" if detail else ""))

    # 1. Syntax checks
    try:
        py_compile.compile(SERVER_PY, doraise=True)
        check("Syntax: server.py", True)
    except Exception as e:
        check("Syntax: server.py", False, str(e))

    try:
        py_compile.compile(WATCHER_PY, doraise=True)
        check("Syntax: bazis_watcher.py", True)
    except Exception as e:
        check("Syntax: bazis_watcher.py", False, str(e))

    with open(INDEX_HTML, "r", encoding="utf-8") as f:
        html = f.read()
    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.S)
    main_js = max(scripts, key=len)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
        tf.write(main_js)
        js_path = tf.name
    node_res = subprocess.run(["node", "--check", js_path], capture_output=True, text=True)
    check("Syntax: index.html JS", node_res.returncode == 0, node_res.stderr.strip())
    os.unlink(js_path)

    # 2. HTML integrity & duplicate IDs
    ids = re.findall(r'\bid="([^"]+)"', html)
    dups = sorted({x for x in ids if ids.count(x) > 1})
    check("HTML: No duplicate IDs", len(dups) == 0, f"total={len(ids)}, dups={dups}")

    for req_id in ["inpMaterial", "inpKromka", "inpStoleshnitsa", "btnGenBazisJS", "btnValidateBazisJS", "btnDownloadBazisJS", "bazisGrainLock", "bazisKupeMode", "bazisIncludeCNC", "btnSyncSheets", "btnRaskroyMat", "btnRaskroyPrev", "btnRaskroyNext", "raskroyPageLbl", "inpFacadeType", "inpHardwareBrand", "btnGenMasterDoc", "btnCopyMasterDoc", "masterCheckSummary", "masterCheckList", "masterDocPreview"]:
        check(f"HTML: Element #{req_id}", f'id="{req_id}"' in html)

    # 3. Materials JSON integrity
    with open(EMAN50_JSON, "r", encoding="utf-8") as f:
        eman50 = json.load(f)
    check("Catalog: materials_eman50.json has 50 items", len(eman50) == 50, f"count={len(eman50)}")

    # 4. Import server.py safely with mocked flask
    flask_mock = types.ModuleType("flask")
    class _FakeApp:
        def __init__(self, *a, **k): pass
        def route(self, *a, **k): return lambda f: f
    flask_mock.Flask = _FakeApp
    flask_mock.request = object()
    flask_mock.send_from_directory = lambda *a, **k: None
    flask_mock.jsonify = lambda *a, **k: a
    sys.modules["flask"] = flask_mock
    orig_thread = threading.Thread
    threading.Thread = lambda *a, **k: types.SimpleNamespace(start=lambda: None)
    sys.path.insert(0, BASE_DIR)
    import server as srv
    importlib.reload(srv)
    threading.Thread = orig_thread

    mats = srv.load_materials()
    check("Bot: load_materials() includes Eman50", len(mats) >= 50, f"total={len(mats)}")

    # 5. Prompt parser tests
    p_std = srv.parse_furniture_prompt("Garderob 1600x2200x600, 3 eshik, 5 polka, 2 tortma, eman", mats)
    check("Parser: standard shkaf", p_std["type"] == "shkaf" and p_std["w"] == 1600 and p_std["doors"] == 3 and not p_std["is_kupe"], str(p_std))

    p_kupe = srv.parse_furniture_prompt("Kupe shkaf 900x2100x550, 2 eshik, 4 polka, 2 tortma, eman", mats)
    check("Parser: kupe flag", p_kupe["is_kupe"] is True and p_kupe["w"] == 900, str(p_kupe))

    p_kux = srv.parse_furniture_prompt("Oshxona 2400x2400x600, 4 eshik, 4 polka, 2 tortma, oq", mats)
    check("Parser: kuxnya detection", p_kux["type"] == "kuxnya", str(p_kux))

    # 6. Detalirovka engineering rules tests
    det = srv.build_bazis_detalirovka(p_kupe, mats["eman"]["name"], thickness=16, edge_comp_mm=2.0, hdf_groove=True)
    dr = [x for x in det if "Tortma" in x["name"]][0]
    expected_dr_w = round((900 - 32) - 25.4 - 32, 1)  # 810.6 mm
    check("Detalirovka: telescopic 12.7mm x 2 clearance", dr["w"] == expected_dr_w, f"got={dr['w']}, exp={expected_dr_w}")
    hdf = [x for x in det if "HDF" in x["name"]][0]
    check("Detalirovka: HDF 4mm groove (+20mm)", hdf["w"] == (2100 - 32 + 20) and hdf["h"] == (900 - 32 + 20), str(hdf))
    door = [x for x in det if "Eshik" in x["name"]][0]
    check("Detalirovka: 2mm facade gap & edge comp", door["h"] == round((900 / 2) - 4 - 4, 1), str(door))
    dr_parts = [x for x in det if "Tortma" in x["name"]]
    check("Detalirovka: full 5-part drawer box", len(dr_parts) == 4 and sum(x["qty"] for x in dr_parts) == 2 * 5, f"types={len(dr_parts)}, qty={sum(x['qty'] for x in dr_parts)}")
    edge_res = srv.calculate_edge_meters(det)
    check("Edge calc: 2mm & 0.4mm split", edge_res["edge_2mm_m"] > 0 and edge_res["edge_04mm_m"] > 0 and edge_res["total_m"] == round(edge_res["edge_2mm_m"] + edge_res["edge_04mm_m"], 1), str(edge_res))
    check("Raskroy2D: uses Guillotine sheetLayouts", "sheetLayouts" in html and "layouts[raskroySheetIdx]" in html)

    # 7. 2D Guillotine BSSF Nesting tests
    n_free = srv.calculate_sheet_nesting(det, 2800, 2070, 4, grain_lock=False)
    n_lock = srv.calculate_sheet_nesting(det, 2800, 2070, 4, grain_lock=True)
    n_over = srv.calculate_sheet_nesting([{"name": "Gigant", "w": 3200, "h": 2200, "qty": 1}], 2800, 2070, 4)
    n_empty = srv.calculate_sheet_nesting([], 2800, 2070, 4)
    check("Nesting: Guillotine BSSF free (21 parts)", n_free["sheets"] <= 3 and n_free["placed_count"] == 21 and n_free["algo"] == "guillotine_bssf", str(n_free))
    check("Nesting: Guillotine BSSF grain_lock (21 parts)", n_lock["sheets"] <= 3 and n_lock["placed_count"] == 21, str(n_lock))
    check("Nesting: Oversized excluded from area", n_over["placed_count"] == 0 and n_over["used_area_m2"] == 0.0 and n_over["waste_pct"] == 100.0, str(n_over))
    check("Nesting: Empty input safe", n_empty["total_parts"] == 0, str(n_empty))

    # 8. BAZIS JS generator + syntax linter
    for mode, pm, kp in [
        ("shkaf", p_std, False),
        ("kupe", p_kupe, True),
        ("kuxnya", p_kux, False),
    ]:
        code = srv.generate_bazis_js(pm, "LDSP Eman 16mm", 16, 2.0, True, kupe=kp, include_cnc=True)
        lint = srv.validate_bazis_syntax(code)
        check(f"BAZIS JS ({mode})", lint["ok"] and lint["panel_count"] > 0, str(lint))
        if mode == "kuxnya":
            check("BAZIS JS (kuxnya AddBlock)", lint["block_count"] >= 2, f"blocks={lint['block_count']}")
        if mode == "kupe":
            check("BAZIS JS (kupe rails)", "Yuqori kupe rels" in code and "Pastki kupe rels" in code)

    bad_lint = srv.validate_bazis_syntax("var p = AddPanel(-50, 0);")
    check("Linter catches invalid JS", not bad_lint["ok"] and len(bad_lint["errors"]) >= 3, str(bad_lint["errors"]))

    # 9. Report & PNG rendering
    rep, url3d = srv.build_report(p_kupe, mats)
    nest_grp = srv.nest_by_material(det, 2800, 2070, 4, grain_lock=True)
    check("Nesting: material split (LDSP vs HDF 4mm)", "LDSP" in nest_grp and "HDF 4mm" in nest_grp and nest_grp["HDF 4mm"]["sheets"] == 1, f"LDSP={nest_grp['LDSP']['sheets']} list ({nest_grp['LDSP']['waste_pct']}%), HDF={nest_grp['HDF 4mm']['sheets']} list ({nest_grp['HDF 4mm']['waste_pct']}%)")
    check("Report: LDSP + HDF + split kromka price", "LDSP" in rep and "HDF" in rep and "2mm:" in rep and url3d.startswith("https://"), f"len={len(rep)}")
    png = srv.render_isometric_png(p_kupe, mats)
    check("PNG: valid isometric header", png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000, f"bytes={len(png)}")

    # 9b. Master Skill: assumed_dims, facade types, hardware brands, 11-point check, 12-section doc
    p_no_dim = srv.parse_furniture_prompt("Shkaf yasab ber, 2 eshik, 3 polka", mats)
    check("Master: assumed_dims=True when omitted", p_no_dim["assumed_dims"] is True, str(p_no_dim))
    check("Master: assumed_dims=False when explicit", p_kupe["assumed_dims"] is False)
    rep_no_dim, _ = srv.build_report(p_no_dim, mats)
    check("Master: report labels (taxminiy standart)", "taxminiy standart" in rep_no_dim)

    facade_cases = [
        ("kupe shkaf 1200x2100x600", "kupe"),
        ("push-to-open shkaf 900x2100x550", "push_to_open"),
        ("profil tutqichli shkaf 900x2100x550", "profil"),
        ("ramkali shkaf 900x2100x550", "ramkali"),
        ("shisha fasadli shkaf 900x2100x550", "shisha"),
        ("akril shkaf 900x2100x550", "akril"),
        ("buklanadigan eshikli shkaf 900x2100x550", "buklanadigan"),
        ("tutqichli shkaf 900x2100x550", "tutqichli"),
        ("oddiy shkaf 900x2100x550", "oddiy"),
    ]
    for prompt_txt, expected_ft in facade_cases:
        pr = srv.parse_furniture_prompt(prompt_txt, mats)
        check(f"Master facade: {expected_ft}", pr["facade_type"] == expected_ft, f"got={pr['facade_type']}")

    for br in ["Hettich", "Blum", "Grass", "GTV", "Samet", "Boyard", "Hafele"]:
        pr = srv.parse_furniture_prompt(f"Shkaf 900x2100x550 {br}", mats)
        check(f"Master brand: {br}", pr["hardware_brand"] == br, f"got={pr['hardware_brand']}")

    # Valid wardrobe 12-section package & 11-point check
    pkg_ok = srv.build_production_package(p_kupe, mats)
    check("Master: 12 sections complete", len(pkg_ok["sections"]) == 12, f"sections={len(pkg_ok['sections'])}")
    check("Master: 11 engineering checks present", len(pkg_ok["checklist"]) == 11, f"checks={len(pkg_ok['checklist'])}")
    check("Master: valid wardrobe has 0 FAIL", pkg_ok["checklist_summary"]["fail"] == 0, str(pkg_ok["checklist_summary"]))
    check("Master: BAZIS honesty (.b3d note)", ".b3d" in pkg_ok["bazis_honest_note"])

    # Defective wardrobe (thin depth 300, wide door 1100, wide shelf span >950, oversized height 3100)
    p_bad = {"type": "shkaf", "is_kupe": False, "facade_type": "oddiy", "hardware_brand": "Blum", "w": 1100, "h": 3100, "d": 300, "doors": 1, "shelves": 3, "drawers": 2, "mat": "eman"}
    pkg_bad = srv.build_production_package(p_bad, mats)
    bad_statuses = {c["id"]: c["status"] for c in pkg_bad["checklist"]}
    check("Master: catches wide door (check #5 WARN)", bad_statuses[5] == "WARN", str(bad_statuses))
    check("Master: catches drawer depth (check #6 FAIL)", bad_statuses[6] == "FAIL", str(bad_statuses))
    check("Master: catches wide shelf span (check #8 WARN)", bad_statuses[8] == "WARN", str(bad_statuses))
    check("Master: catches oversized sheet (check #9 FAIL)", bad_statuses[9] == "FAIL", str(bad_statuses))
    check("Master: MASTER_SKILL.md loaded", "UNIVERSAL FURNITURE ENGINEER" in srv.load_master_skill())

    # 10. Watcher unit test (dry folder copy)
    import bazis_watcher as bw
    with tempfile.TemporaryDirectory() as td_in, tempfile.TemporaryDirectory() as td_out:
        test_js = os.path.join(td_in, "mebelcraft_test.js")
        with open(test_js, "w", encoding="utf-8") as f:
            f.write("Action.Commit();")
        bw.WATCH_DIRS = [bw.Path(td_in)]
        bw.BAZIS_SCRIPTS_DIR = bw.Path(td_out)
        copied = bw.watch_once(set())
        check("Watcher: copies mebelcraft_*.js", copied == 1 and os.path.exists(os.path.join(td_out, "mebelcraft_test.js")))

    print(f"\n=== SUMMARY: {passed} PASSED | {failed} FAILED ===")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run_all_tests())
