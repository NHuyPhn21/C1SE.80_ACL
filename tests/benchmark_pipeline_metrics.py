from __future__ import annotations

import glob
import json
import os
import re
import statistics
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from ai_core.text_extractor import extract_manga_text, get_ai_models
from backend.image_utils import (
    DEFAULT_FONT_PATH,
    _apply_adaptive_clean_fill,
    _build_scanline_spans,
    _extract_bubble_playable_mask,
    _extract_roi_text_mask,
    _fit_text_inside_bubble_contour,
    resolve_project_path,
)

VAL_DIR = ROOT / "manga_dataset" / "images" / "val"
OUT_JSON = ROOT / "docs" / "evaluation_benchmark_results.json"

# Ground-truth verbatim Japanese dialogue from Manga109 (AisazuNihaIrarenai pp. 144-147, 37 bubbles)
PAGE1_IMG = Path(
    r"C:\Users\LAPTOP LENOVO\.gemini\antigravity\brain\03035198-a4b1-4217-98f8-6a7bf1cb736e\.user_uploaded\media_1796976692194_f829f86f.jpg"
)
PAGE2_IMG = Path(
    r"C:\Users\LAPTOP LENOVO\.gemini\antigravity\brain\03035198-a4b1-4217-98f8-6a7bf1cb736e\.user_uploaded\media_1796976704364_52226e13.jpg"
)

# Approximate (cx, cy) on 1024x724 page + verbatim Japanese ground truth for each bubble
GT_PAGE1 = [
    (782, 107, "あれ？もう帰っちゃうの？おねーちゃん"),
    (602, 109, "うん…お父さん寝ちゃったしねもうおそいから"),
    (908, 339, "じゃあマンションの入口まで送ってってやる"),
    (607, 330, "はは…そりゃどーも"),
    (805, 464, "お父さん天体望遠鏡買ってくれるってよかったね"),
    (791, 544, "えっ"),
    (715, 454, "いらねーよここからじゃ星が見えないんだ屋上は立入り禁止だし"),
    (435, 89, "そっか"),
    (226, 81, "ほんじゃ星が見たくなったらいつでもあたしんちにおいでよ"),
    (212, 195, "うんそのつもり！！オレは天文学者になるんだもん"),
    (410, 470, "今度はおねーちゃんちの廊下側で"),
    (401, 642, "北の空見ていい？"),
    (329, 418, "え？いいけど…"),
    (306, 473, "なんか見たいのあるの？"),
    (205, 332, "北の空には"),
    (198, 604, "アルカスがいるから"),
]

GT_PAGE2 = [
    (948, 91, "アルカス…？"),
    (742, 110, "ちょっと待ってよあんたいつかもそんなようなこといってなかった？塾の屋上で"),
    (609, 108, "そうだっけ…？覚えてない"),
    (940, 316, "アルカスってなんなの？"),
    (836, 300, "教えてよ"),
    (654, 313, "無知な人間はこれだからなーーっ"),
    (960, 495, "アルカスってのはね"),
    (789, 636, "子ぐまなんだ"),
    (661, 425, "なあに？ペットの名前？"),
    (600, 455, "ちがうよ！！もとは人間だけどくまにされちゃったんだ"),
    (432, 87, "は？"),
    (308, 96, "ギリシャ神話の中に出てくる話だよ"),
    (122, 114, "光で見えないけどあのへんに小ぐま座があるんだ"),
    (79, 217, "それがアルカス"),
    (429, 301, "そして"),
    (147, 310, "そのななめ下のほうに"),
    (89, 320, "大ぐま座があるんだ"),
    (277, 410, "大ぐまはアルカスの"),
    (124, 419, "お母さんなんだ"),
    (431, 468, "でもオレ"),
    (199, 512, "毎日星見てて気づいたんだ…"),
]


def normalize_ja(s: str) -> str:
    """Standard NFKC normalization + unify ellipsis/dash punctuation variants for fair CER calculation."""
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[.．…・]{2,}", "…", s)
    s = re.sub(r"[ー—―─\-]{2,}", "ーー", s)
    return s


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def evaluate_ocr_cer() -> dict:
    total_chars = 0
    total_edits = 0
    matched_edits = 0
    matched_chars = 0
    matched_count = 0
    details = []

    for page_name, img_path, gt_list in [
        ("AisazuNihaIrarenai_144_145", PAGE1_IMG, GT_PAGE1),
        ("AisazuNihaIrarenai_146_147", PAGE2_IMG, GT_PAGE2),
    ]:
        preds = extract_manga_text(str(img_path))
        used = set()
        for gx, gy, gt_raw in gt_list:
            gt_norm = normalize_ja(gt_raw)
            best_i = -1
            best_d = 1e9
            for idx, p in enumerate(preds):
                if idx in used:
                    continue
                x1, y1, x2, y2 = p["bbox"]
                if (x1 - 25) <= gx <= (x2 + 25) and (y1 - 25) <= gy <= (y2 + 25):
                    pcx, pcy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                    d = ((pcx - gx) ** 2 + (pcy - gy) ** 2) ** 0.5
                    if d < best_d:
                        best_d = d
                        best_i = idx
            if best_i != -1:
                used.add(best_i)
                pred_norm = normalize_ja(preds[best_i]["japanese_text"])
                ed = levenshtein(gt_norm, pred_norm)
                matched_count += 1
                matched_chars += len(gt_norm)
                matched_edits += ed
                total_chars += len(gt_norm)
                total_edits += ed
                details.append({"page": page_name, "gt": gt_norm, "pred": pred_norm, "edits": ed})
            else:
                total_chars += len(gt_norm)
                total_edits += len(gt_norm)
                details.append({"page": page_name, "gt": gt_norm, "pred": "<MISSED>", "edits": len(gt_norm)})

    ocr_char_acc_matched = (1.0 - matched_edits / max(1, matched_chars)) * 100.0
    end_to_end_char_acc = (1.0 - total_edits / max(1, total_chars)) * 100.0
    return {
        "ground_truth_bubbles": len(GT_PAGE1) + len(GT_PAGE2),
        "matched_bubbles": matched_count,
        "ground_truth_characters": total_chars,
        "matched_characters": matched_chars,
        "matched_edit_distance": matched_edits,
        "ocr_character_accuracy_on_detected_bubbles_pct": round(ocr_char_acc_matched, 2),
        "end_to_end_character_accuracy_pct": round(end_to_end_char_acc, 2),
        "sample_mismatches": [d for d in details if d["edits"] > 0][:8],
    }


def evaluate_20_page_speed() -> dict:
    val_imgs = sorted(glob.glob(str(VAL_DIR / "*.jpg")))
    get_ai_models()
    # Warm-up on first image
    _ = extract_manga_text(val_imgs[0])

    ocr_times = []
    render_times = []
    total_local_times = []
    bubble_counts = []

    font_file = resolve_project_path(DEFAULT_FONT_PATH)
    font_cache = {sz: ImageFont.truetype(font_file, sz) for sz in range(6, 29)}
    sample_words = "ĐÂY LÀ CÂU THOẠI TIẾNG VIỆT KIỂM THỬ TỐC ĐỘ DÀN TRANG.".split()
    for idx, img_p in enumerate(val_imgs):
        t0 = time.perf_counter()
        bubbles = extract_manga_text(img_p)
        t1 = time.perf_counter()

        # Real Stage B: 4-mode adaptive mask + OpenCV Telea inpainting + Contour-Scanline DP typesetting
        orig_bgr = cv2.imread(img_p)
        orig_gray = cv2.cvtColor(orig_bgr, cv2.COLOR_BGR2GRAY)
        h_img, w_img = orig_bgr.shape[:2]
        mask = np.zeros((h_img, w_img), dtype=np.uint8)
        for b in bubbles:
            x1, y1, x2, y2 = [max(0, int(v)) for v in b["bbox"]]
            x2, y2 = min(w_img, x2), min(h_img, y2)
            if x2 > x1 + 8 and y2 > y1 + 8:
                mask[y1:y2, x1:x2] = np.maximum(
                    mask[y1:y2, x1:x2],
                    _extract_roi_text_mask(orig_gray[y1:y2, x1:x2]),
                )
        telea = cv2.inpaint(orig_bgr, mask, 3, cv2.INPAINT_TELEA)
        cleaned_bgr = _apply_adaptive_clean_fill(orig_bgr, telea, mask)
        cleaned_gray = cv2.cvtColor(cleaned_bgr, cv2.COLOR_BGR2GRAY)
        pil_canvas = Image.fromarray(cv2.cvtColor(cleaned_bgr, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil_canvas)
        occupied = np.zeros((h_img, w_img), dtype=np.uint8)
        for b in bubbles:
            x1, y1, x2, y2 = [max(0, int(v)) for v in b["bbox"]]
            x2, y2 = min(w_img, x2), min(h_img, y2)
            if x2 > x1 + 16 and y2 > y1 + 16:
                playable, lcx, lcy, _ = _extract_bubble_playable_mask(
                    cleaned_gray, x1, y1, x2, y2, occupied_mask=occupied
                )
                lx, rx, tv, bv = _build_scanline_spans(playable, lcx, lcy)
                fit = _fit_text_inside_bubble_contour(
                    draw,
                    sample_words,
                    font_cache,
                    max_font_size=22,
                    min_font_size=8,
                    left_x=lx,
                    right_x=rx,
                    top_valid=tv,
                    bot_valid=bv,
                    anchor_cx=lcx,
                    anchor_cy=lcy,
                    stroke_pad_px=2.5,
                )
                if fit is not None:
                    f_sz, lines, spans, _ = fit
                    for line_txt, (ly, lb, rb) in zip(lines, spans):
                        draw.text(((lb + rb) / 2.0, ly), line_txt, font=font_cache[f_sz], fill=(20, 20, 20))
        t2 = time.perf_counter()

        ocr_dt = t1 - t0
        ren_dt = t2 - t1
        ocr_times.append(ocr_dt)
        render_times.append(ren_dt)
        total_local_times.append(ocr_dt + ren_dt)
        bubble_counts.append(len(bubbles))

    return {
        "validation_pages_tested": len(val_imgs),
        "avg_bubbles_per_page": round(statistics.mean(bubble_counts), 1),
        "phase1_detect_and_ocr_sec_mean": round(statistics.mean(ocr_times), 2),
        "phase2_inpaint_and_typeset_sec_mean": round(statistics.mean(render_times), 2),
        "total_local_pipeline_sec_mean": round(statistics.mean(total_local_times), 2),
        "total_local_pipeline_sec_max": round(max(total_local_times), 2),
        "estimated_with_batch_cloud_api_sec_mean": round(statistics.mean(total_local_times) + 1.4, 2),
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("Running MangaOCR Character Accuracy benchmark on 37 Manga109 ground-truth bubbles...")
    cer_res = evaluate_ocr_cer()
    print("CER Result:", json.dumps(cer_res, ensure_ascii=False, indent=2))

    print("\nRunning 20-page Manga109 validation speed benchmark...")
    spd_res = evaluate_20_page_speed()
    print("Speed Result:", json.dumps(spd_res, ensure_ascii=False, indent=2))

    report = {
        "dataset": "Manga109 (20 validation double-pages for speed; 37 ground-truth speech bubbles / 2 double-pages for CER)",
        "ocr_accuracy_benchmark": cer_res,
        "processing_speed_benchmark": spd_res,
    }
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved benchmark report to: {OUT_JSON}")
