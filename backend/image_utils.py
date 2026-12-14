import base64
import json
import os
import re
import time
from pathlib import Path

import cv2
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

from backend.database import SessionLocal
from backend.models import ComicPage, TextRegion

# Tự động lấy đường dẫn thư mục gốc của dự án (chạy được trên mọi máy Windows/Linux/Cloud)
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_FONT_PATH = str(BASE_DIR / "assets" / "fonts" / "HLcomic1_normal.ttf")


def resolve_project_path(file_path: str) -> str:
    """Chuẩn hóa đường dẫn để tương thích cả Windows lẫn Linux khi đưa lên mạng."""
    if not file_path:
        return ""
    normalized = file_path.replace("\\", "/")
    if os.path.exists(normalized):
        return normalized
    candidate = BASE_DIR / normalized
    if candidate.exists():
        return str(candidate)
    return file_path


def _extract_roi_text_mask(roi: np.ndarray) -> np.ndarray:
    """
    Tách mặt nạ chữ tiếng Nhật triệt để (3 lớp kết hợp) nhưng bảo vệ tuyệt đối viền bóng thoại & nét tranh:
    1) Tách riêng khung tranh / viền bóng thoại / mảng tóc đi xuyên từ mép ROI vào (structural_art_mask).
    2) Mọi cụm nét mực nằm tách rời biên (border_touches == 0) trên nền trắng (kể cả chữ cọ dày như ごしごし)
       hoặc nằm lọt trong lòng bóng thoại trắng khép kín đều được quét sạch cả quầng xám nén JPEG (< 238).
    3) Trên nền xám screentone / cọ vẽ, dùng phép đóng hình thái học kích thước lớn (tới 55px) để đo tương phản
       cục bộ và tách sạch chữ mà không ăn vào đường nét kiến trúc.
    """
    roi_h, roi_w = roi.shape[:2]
    roi_area = max(1, roi_w * roi_h)
    combined_mask = np.zeros((roi_h, roi_w), dtype=np.uint8)

    # --- BƯỚC 1: XÁC ĐỊNH ĐƯỜNG VIỀN BÓNG THOẠI, KHUNG TRANH & NÉT VẼ XUYÊN BIÊN CẦN BẢO VỆ ---
    # Dùng ngưỡng 232 (thay vì 215) để không làm đứt đoạn các nét vẽ viền bóng thoại mảnh màu xám nhạt do nén JPEG
    _, dark_strict = cv2.threshold(roi, 232, 255, cv2.THRESH_BINARY_INV)
    num_d, labels_d, stats_d, _ = cv2.connectedComponentsWithStats(dark_strict, connectivity=8)

    structural_art = np.zeros_like(dark_strict)
    detached_white_text = np.zeros_like(dark_strict)

    for idx in range(1, num_d):
        x, y, w, h, area = stats_d[idx]
        if area < 2:
            continue

        border_touches = (
            int(x <= 1)
            + int(y <= 1)
            + int(x + w >= roi_w - 1)
            + int(y + h >= roi_h - 1)
        )
        span_w = w / float(roi_w)
        span_h = h / float(roi_h)
        span_max = max(span_w, span_h)

        # Phát hiện đường viền bóng thoại nằm lọt lòng trong bbox (kể cả bóng thoại tròn lơ lửng có nét mảnh bị đứt 1-5px do nén JPEG):
        # Viền bóng thoại trải rộng (span >= 0.36), nét mảnh (fill_density thấp), rỗng ở vùng tâm và bao quanh khoang trắng lớn.
        is_closed_bubble_outline = False
        is_truly_closed_loop = False
        filled_sub = None
        if (w * h >= roi_area * 0.14) or (span_w >= 0.36 and span_h >= 0.36):
            comp_sub = np.uint8(labels_d[y : y + h, x : x + w] == idx) * 255
            fill_density = area / float(max(1, w * h))
            # Hàn nhẹ khe hở 1-6px trên viền mảnh để đo chuẩn diện tích khoang trắng bên trong
            bridged = cv2.morphologyEx(
                comp_sub,
                cv2.MORPH_CLOSE,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)),
            )
            cnts_sub, _ = cv2.findContours(bridged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if cnts_sub:
                filled_sub = np.zeros_like(bridged)
                cv2.drawContours(filled_sub, cnts_sub, -1, 255, thickness=cv2.FILLED)
                filled_area = int(np.count_nonzero(filled_sub))
                bridged_ink = int(np.count_nonzero(bridged))
                enclosed_hole = max(0, filled_area - bridged_ink)
                if (
                    enclosed_hole >= max(100, int(roi_area * 0.08))
                    and enclosed_hole >= area * 1.4
                    and fill_density <= 0.26
                ):
                    is_closed_bubble_outline = True
                    is_truly_closed_loop = True

            # Dự phòng cho viền bóng thoại hở miệng lớn (hình chữ C/U quanh thoại): rộng nhưng rỗng ở chính giữa
            if not is_closed_bubble_outline and span_w >= 0.44 and span_h >= 0.44 and fill_density <= 0.15:
                cy1, cy2 = h // 4, max(h // 4 + 1, (3 * h) // 4)
                cx1, cx2 = w // 4, max(w // 4 + 1, (3 * w) // 4)
                center_box_area = max(1, (cy2 - cy1) * (cx2 - cx1))
                center_ink = int(np.count_nonzero(comp_sub[cy1:cy2, cx1:cx2]))
                if (center_ink / float(center_box_area)) <= 0.05:
                    is_closed_bubble_outline = True

        # Đường viền bóng thoại, khung panel (kể cả góc chéo / cung tròn bóng lân cận chạm mép bbox), mái tóc hoặc mảng đen lớn
        is_border_or_frame = (
            is_closed_bubble_outline
            or (border_touches >= 2 and (span_max > 0.12 or area > roi_area * 0.008))
            or (border_touches == 1 and (span_max > 0.24 or area > roi_area * 0.03))
            or (span_w > 0.86 and span_h > 0.86)
            or (area > roi_area * 0.32)
        )
        if is_border_or_frame:
            if is_truly_closed_loop and filled_sub is not None:
                # Lùi sâu 7px từ biên ngoài vào lòng bóng để chữ chạm mặt trong viền (như '送', 'る' ở ô 6)
                # bị xóa sạch mà phép dilate 3px không bao giờ ăn lẹm ra vỏ viền bóng thoại!
                inner_core = cv2.erode(
                    filled_sub,
                    cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)),
                    iterations=1,
                )
                # Protect 4px rim along ROI borders so touching panel frame lines are never eroded
                if border_touches > 0:
                    inner_core[:4, :] = 0
                    inner_core[-4:, :] = 0
                    inner_core[:, :4] = 0
                    inner_core[:, -4:] = 0
                outer_shell = cv2.bitwise_and(comp_sub, cv2.bitwise_not(inner_core))
                structural_art[y : y + h, x : x + w] = cv2.bitwise_or(
                    structural_art[y : y + h, x : x + w], outer_shell
                )
                inward_touching_text = cv2.bitwise_and(comp_sub, inner_core)
                if np.any(inward_touching_text):
                    detached_white_text[y : y + h, x : x + w] = cv2.bitwise_or(
                        detached_white_text[y : y + h, x : x + w], inward_touching_text
                    )
            else:
                structural_art[labels_d == idx] = 255
            continue

        # Cụm mực nằm hoàn toàn bên trong khung (border_touches == 0) -> kiểm tra nền xung quanh
        pad = 6
        py1, py2 = max(0, y - pad), min(roi_h, y + h + pad)
        px1, px2 = max(0, x - pad), min(roi_w, x + w + pad)
        patch_roi = roi[py1:py2, px1:px2]
        patch_dark = dark_strict[py1:py2, px1:px2]
        bg_ring = patch_roi[patch_dark == 0]
        comp_vals = roi[y : y + h, x : x + w][labels_d[y : y + h, x : x + w] == idx]

        bg_ref = float(np.percentile(bg_ring, 75)) if bg_ring.size > 0 else float(np.percentile(patch_roi, 85))
        fg_ref = float(np.percentile(comp_vals, 30)) if comp_vals.size > 0 else 255.0

        # Bắt trọn cả chữ cọ lớn (ごしごし), chữ in đậm, dấu câu nằm trên nền trắng hoặc nền xám sáng
        if border_touches == 0 and bg_ref >= 218.0 and (bg_ref - fg_ref) >= 35.0:
            detached_white_text[labels_d == idx] = 255
        elif bg_ref >= 120.0 and (bg_ref - fg_ref) >= 34.0 and span_max <= 0.76 and border_touches <= 1:
            detached_white_text[labels_d == idx] = 255

    protected_art = cv2.dilate(structural_art, np.ones((3, 3), np.uint8), iterations=1)

    if np.any(detached_white_text):
        # Nở rộng 7x7 để gom sạch toàn bộ viền xám khử răng cưa & nhiễu JPEG quanh nét chữ Nhật
        dilated_detached = cv2.dilate(
            detached_white_text,
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)),
            iterations=1,
        )
        combined_mask = cv2.bitwise_or(
            combined_mask,
            cv2.bitwise_and(dilated_detached, cv2.bitwise_not(protected_art)),
        )

    # --- BƯỚC 2: LÕI BÓNG THOẠI TRẮNG KHÉP KÍN (QUÉT SẠCH 100% CHẤM NHỎ & QUẦNG XÁM < 240) ---
    _, white_bin = cv2.threshold(roi, 222, 255, cv2.THRESH_BINARY)
    num_w, labels_w, stats_w, _ = cv2.connectedComponentsWithStats(white_bin, connectivity=8)
    cx, cy = roi_w // 2, roi_h // 2
    best_white = -1

    if num_w > 1:
        center_lbl = labels_w[cy, cx]
        # Nếu đúng điểm tâm (cx, cy) trùng vào nét mực chữ đen (== 0), quét lân cận bán kính 8px quanh tâm
        # để bắt đúng lòng trắng bên trong bóng thoại thay vì chọn nhầm nền trắng bên ngoài bóng thoại!
        if center_lbl == 0:
            win_r = min(10, max(3, min(roi_w, roi_h) // 8))
            patch_lbls = labels_w[max(0, cy - win_r) : min(roi_h, cy + win_r + 1), max(0, cx - win_r) : min(roi_w, cx + win_r + 1)]
            cand_ids = [int(v) for v in np.unique(patch_lbls) if v > 0 and stats_w[int(v), cv2.CC_STAT_AREA] >= roi_area * 0.08]
            if cand_ids:
                # Ưu tiên khoang trắng không chạm cả 4 cạnh ngoài của ROI (lòng trong của bóng thoại khép kín)
                def _interior_priority(cid: int) -> tuple[int, int]:
                    bx, by, bw, bh, area_c = stats_w[cid]
                    touches = int(bx <= 0) + int(by <= 0) + int(bx + bw >= roi_w) + int(by + bh >= roi_h)
                    return (-touches, int(area_c))

                center_lbl = max(cand_ids, key=_interior_priority)

        if center_lbl != 0 and stats_w[center_lbl, cv2.CC_STAT_AREA] >= roi_area * 0.08:
            best_white = center_lbl
        else:
            best_score = 0.0
            for idx in range(1, num_w):
                area = stats_w[idx, cv2.CC_STAT_AREA]
                if area < roi_area * 0.12:
                    continue
                bx, by, bw, bh, _ = stats_w[idx]
                touches = int(bx <= 0) + int(by <= 0) + int(bx + bw >= roi_w) + int(by + bh >= roi_h)
                if touches == 4 and num_w > 2:
                    continue
                dist = np.hypot((bx + bw / 2.0) - cx, (by + bh / 2.0) - cy)
                score = area / (dist + 12.0)
                if score > best_score:
                    best_score = score
                    best_white = idx

    if best_white != -1:
        white_comp = np.uint8(labels_w == best_white) * 255
        contours, _ = cv2.findContours(white_comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filled_interior = np.zeros_like(white_comp)
        cv2.drawContours(filled_interior, contours, -1, 255, thickness=cv2.FILLED)
        # Chặn tuyệt đối không bao giờ ăn lẹm qua đường nét đầu nhân vật / trang phục / khung viền (protected_art)!
        filled_interior = cv2.bitwise_and(filled_interior, cv2.bitwise_not(protected_art))

        safe_interior = cv2.erode(filled_interior, np.ones((3, 3), np.uint8), iterations=1)
        inner_ink = np.uint8((roi < 238) & (safe_interior > 0)) * 255
        if np.any(inner_ink):
            dilated_inner = cv2.dilate(
                inner_ink,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)),
                iterations=1,
            )
            combined_mask = cv2.bitwise_or(
                combined_mask,
                cv2.bitwise_and(
                    dilated_inner,
                    cv2.bitwise_and(safe_interior, cv2.bitwise_not(protected_art)),
                ),
            )

    # --- BƯỚC 3: HÌNH THÁI HỌC ĐA CỠ CHO NỀN XÁM SCREENTONE / CHỮ CHẠM NHẸ HẠT TRÁM ---
    k_bg = max(19, min(55, int(min(roi_w, roi_h) * 0.32) | 1))
    if k_bg % 2 == 0:
        k_bg += 1
    kernel_bg = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_bg, k_bg))
    local_bg = cv2.morphologyEx(roi, cv2.MORPH_CLOSE, kernel_bg)

    contrast = local_bg.astype(np.int16) - roi.astype(np.int16)
    ink_candidates = np.uint8((contrast >= 28) & (roi < 218) & (local_bg >= 115)) * 255
    ink_candidates = cv2.bitwise_and(ink_candidates, cv2.bitwise_not(protected_art))

    num_c, labels_c, stats_c, _ = cv2.connectedComponentsWithStats(ink_candidates, connectivity=8)
    tone_text = np.zeros_like(ink_candidates)
    for idx in range(1, num_c):
        x, y, w, h, area = stats_c[idx]
        if area < 3:
            continue
        border_touches = (
            int(x <= 1)
            + int(y <= 1)
            + int(x + w >= roi_w - 1)
            + int(y + h >= roi_h - 1)
        )
        span_max = max(w / float(roi_w), h / float(roi_h))
        if border_touches >= 2 and span_max > 0.38:
            continue
        if span_max > 0.80 or area > roi_area * 0.25:
            continue
        tone_text[labels_c == idx] = 255

    if np.any(tone_text):
        dilated_tone = cv2.dilate(
            tone_text,
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)),
            iterations=2,
        )
        combined_mask = cv2.bitwise_or(
            combined_mask,
            cv2.bitwise_and(dilated_tone, cv2.bitwise_not(protected_art)),
        )

    # --- BƯỚC 4: CHỮ TRẮNG / SÁNG MÀU TRÊN NỀN KHUNG ĐEN TUYỀN (INVERTED MONOLOGUE PANEL) ---
    if float(np.percentile(roi, 45)) <= 35.0:
        light_ink = np.uint8(roi >= 85) * 255
        num_l, labels_l, stats_l, _ = cv2.connectedComponentsWithStats(light_ink, connectivity=8)
        inv_text = np.zeros_like(light_ink)
        for idx in range(1, num_l):
            x, y, w, h, area = stats_l[idx]
            if area < 3:
                continue
            border_touches = (
                int(x <= 1)
                + int(y <= 1)
                + int(x + w >= roi_w - 1)
                + int(y + h >= roi_h - 1)
            )
            span_max = max(w / float(roi_w), h / float(roi_h))
            if border_touches >= 2 and span_max > 0.45:
                continue
            if span_max > 0.80 or area > roi_area * 0.25:
                continue
            inv_text[labels_l == idx] = 255
        if np.any(inv_text):
            dilated_inv = cv2.dilate(
                inv_text,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)),
                iterations=1,
            )
            combined_mask = cv2.bitwise_or(combined_mask, dilated_inv)

    return combined_mask


def generate_mask_for_page(page_id: int, output_dir: str = "data/masks"):
    out_dir_path = BASE_DIR / output_dir
    out_dir_path.mkdir(parents=True, exist_ok=True)
    db = SessionLocal()
    try:
        page = db.query(ComicPage).filter(ComicPage.id == page_id).first()
        if not page:
            return None

        orig_path = resolve_project_path(page.original_path)
        if not os.path.exists(orig_path):
            print(f"❌ Không tìm thấy ảnh gốc tại: {orig_path}")
            return None

        img_gray = cv2.imread(orig_path, cv2.IMREAD_GRAYSCALE)
        if img_gray is None:
            return None
        h_img, w_img = img_gray.shape[:2]
        mask = np.zeros((h_img, w_img), dtype=np.uint8)

        regions = db.query(TextRegion).filter(TextRegion.page_id == page_id).all()
        for region in regions:
            bbox = json.loads(region.bbox_json)
            x_min, y_min, x_max, y_max = map(int, bbox[:4])

            x1, y1 = max(0, x_min), max(0, y_min)
            x2, y2 = min(w_img, x_max), min(h_img, y_max)
            roi_w, roi_h = x2 - x1, y2 - y1

            if roi_w <= 8 or roi_h <= 8:
                continue

            roi = img_gray[y1:y2, x1:x2]
            roi_mask = _extract_roi_text_mask(roi)
            mask[y1:y2, x1:x2] = cv2.bitwise_or(mask[y1:y2, x1:x2], roi_mask)

        filename = os.path.basename(orig_path)
        mask_path = str(out_dir_path / f"mask_{filename}")
        cv2.imwrite(mask_path, mask)
        print(f"✅ Đã tạo ảnh mask bảo toàn viền & screentone tại: {mask_path}")
        return mask_path
    finally:
        db.close()


def encode_image_to_base64(image_path: str) -> str:
    with open(image_path, "rb") as img_file:
        return base64.b64encode(img_file.read()).decode("utf-8")


def _apply_adaptive_clean_fill(orig_img: np.ndarray, inpainted_img: np.ndarray, mask_img: np.ndarray) -> np.ndarray:
    """
    - Vùng bóng thoại trắng (local_bg >= 232): Tô trắng tinh [255, 255, 255].
    - Vùng khung đen tuyền chứa chữ trắng (dark_bg <= 32): Tô đen tuyền [0, 0, 0].
    - Vùng nền xám screentone: Giữ nguyên kết quả tái tạo mượt từ Telea/LaMa.
    """
    orig_gray = cv2.cvtColor(orig_img, cv2.COLOR_BGR2GRAY) if orig_img.ndim == 3 else orig_img
    kernel_bg = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (35, 35))
    local_bg = cv2.morphologyEx(orig_gray, cv2.MORPH_CLOSE, kernel_bg)
    dark_bg = cv2.morphologyEx(orig_gray, cv2.MORPH_OPEN, kernel_bg)

    result = inpainted_img.copy()
    pure_white_zone = (mask_img > 100) & (local_bg >= 232)
    pure_black_zone = (mask_img > 100) & (dark_bg <= 45) & (local_bg < 190)
    result[pure_white_zone] = [255, 255, 255]
    result[pure_black_zone] = [0, 0, 0]
    return result


def run_lama_inpainting(
    image_path: str,
    mask_path: str,
    output_dir: str = "data/inpainted_pages",
    use_lama_api: bool = False,
    api_url: str = "http://127.0.0.1:8080/api/v1/inpaint"
):
    """Cơ chế Hybrid Inpainting thích ứng nền (Adaptive Background Inpainting)."""
    t0 = time.time()
    out_dir_path = BASE_DIR / output_dir
    out_dir_path.mkdir(parents=True, exist_ok=True)

    img_real_path = resolve_project_path(image_path)
    filename = os.path.basename(img_real_path)
    base_name, _ = os.path.splitext(filename)
    final_output_path = str(out_dir_path / f"cleaned_{base_name}.png")

    mask_img = cv2.imread(mask_path, cv2.IMREAD_GRAYSCALE)
    orig_img = cv2.imread(img_real_path)
    if mask_img is None or orig_img is None:
        return None

    if use_lama_api:
        try:
            payload = {
                "image": encode_image_to_base64(img_real_path),
                "mask": encode_image_to_base64(mask_path),
                "hd_strategy": "Resize",
                "hd_strategy_resize_limit": 1280
            }
            response = requests.post(api_url, json=payload, timeout=15)
            response.raise_for_status()

            with open(final_output_path, "wb") as f:
                f.write(response.content)

            cleaned_img = cv2.imread(final_output_path)
            if cleaned_img is not None:
                cleaned_img = _apply_adaptive_clean_fill(orig_img, cleaned_img, mask_img)
                cv2.imwrite(final_output_path, cleaned_img)

            print(f"✨ Đã tẩy chữ qua LaMa API ({time.time() - t0:.2f}s): {final_output_path}")
            return final_output_path
        except Exception:
            print("⚠️ LaMa API không phản hồi, tự động chuyển sang chế độ OpenCV Telea thích ứng nền...")

    inpainted = cv2.inpaint(orig_img, mask_img, inpaintRadius=5, flags=cv2.INPAINT_TELEA)
    cleaned_img = _apply_adaptive_clean_fill(orig_img, inpainted, mask_img)

    cv2.imwrite(final_output_path, cleaned_img)
    print(f"🚀 Đã tẩy chữ thích ứng nền ({time.time() - t0:.2f}s): {final_output_path}")
    return final_output_path


def _extract_bubble_playable_mask(
    img_gray_cleaned: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    occupied_mask: np.ndarray | None = None,
    margin_px: int | None = None,
) -> tuple[np.ndarray, float, float, bool]:
    """
    Trích xuất mặt nạ nhị phân chính xác từng pixel của vùng lòng trắng bóng thoại (đã trừ vùng bị chiếm
    và lùi biên an toàn margin_px khỏi đường viền đen của bóng thoại / đầu nhân vật nhô vào).
    Trả về: (playable_mask [raw_h x raw_w], local_cx, local_cy, is_white_bubble).
    """
    raw_w = x2 - x1
    raw_h = y2 - y1
    roi = img_gray_cleaned[y1:y2, x1:x2]

    _, white_mask = cv2.threshold(roi, 224, 255, cv2.THRESH_BINARY)
    if occupied_mask is not None:
        white_mask = cv2.bitwise_and(white_mask, cv2.bitwise_not(occupied_mask[y1:y2, x1:x2]))

    white_mask = cv2.morphologyEx(white_mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(white_mask, connectivity=8)
    best_label = -1
    cx_init, cy_init = raw_w // 2, raw_h // 2

    if num_labels > 1:
        center_label = labels[cy_init, cx_init]
        if center_label != 0 and stats[center_label, cv2.CC_STAT_AREA] > (raw_w * raw_h * 0.12):
            best_label = center_label
        else:
            max_score = 0.0
            for i in range(1, num_labels):
                area = stats[i, cv2.CC_STAT_AREA]
                if area < (raw_w * raw_h * 0.10):
                    continue
                bx, by, bw, bh, _ = stats[i]
                dist_to_center = np.hypot((bx + bw / 2.0) - cx_init, (by + bh / 2.0) - cy_init)
                score = area / (dist_to_center + 10.0)
                if score > max_score:
                    max_score = score
                    best_label = i

    pad = margin_px if margin_px is not None else max(4, min(8, int(min(raw_w, raw_h) * 0.045)))

    if best_label == -1:
        # Không phải bóng thoại nền trắng (ví dụ chữ nổi trên nền xám screentone) -> dùng khung chữ nhật co biên
        fallback = np.zeros((raw_h, raw_w), dtype=np.uint8)
        px = min(pad, max(1, raw_w // 6))
        py = min(pad, max(1, raw_h // 6))
        fallback[py : raw_h - py, px : raw_w - px] = 255
        if occupied_mask is not None:
            fallback = cv2.bitwise_and(fallback, cv2.bitwise_not(occupied_mask[y1:y2, x1:x2]))
        ys, xs = np.where(fallback > 0)
        if xs.size > 0:
            return fallback, float(np.mean(xs)), float(np.mean(ys)), False
        return fallback, raw_w / 2.0, raw_h / 2.0, False

    bubble_comp = np.uint8(labels == best_label) * 255
    # Chỉ lấp các lỗ nhỏ bên trong lòng trắng (nếu còn sót hạt), TUYỆT ĐỐI giữ nguyên vết lõm do viền cong hoặc đầu nhân vật!
    inv = cv2.bitwise_not(bubble_comp)
    num_h, labels_h, stats_h, _ = cv2.connectedComponentsWithStats(inv, connectivity=8)
    filled_bubble = bubble_comp.copy()
    for h_idx in range(1, num_h):
        hx, hy, hw, hh, h_area = stats_h[h_idx]
        touches_edge = hx == 0 or hy == 0 or (hx + hw >= raw_w) or (hy + hh >= raw_h)
        if not touches_edge and h_area < (raw_w * raw_h * 0.08):
            filled_bubble[labels_h == h_idx] = 255

    # Chặn cứng mọi pixel tối của viền đen bóng thoại (roi <= 205) và vùng chữ đã chiếm
    filled_bubble[roi <= 205] = 0
    if occupied_mask is not None:
        filled_bubble[occupied_mask[y1:y2, x1:x2] > 0] = 0

    if pad > 0:
        k_erode = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad * 2 + 1, pad * 2 + 1))
        playable = cv2.erode(filled_bubble, k_erode, iterations=1)
        if np.count_nonzero(playable) < (raw_w * raw_h * 0.05):
            playable = cv2.erode(filled_bubble, np.ones((3, 3), np.uint8), iterations=1)
    else:
        playable = filled_bubble

    padded = cv2.copyMakeBorder(playable, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    dist = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1]
    max_dist = float(dist.max())
    if max_dist <= 1.5:
        return playable, raw_w / 2.0, raw_h / 2.0, True

    core_y, core_x = np.where(dist >= max_dist * 0.65)
    weights = dist[core_y, core_x] ** 2
    local_cx = float(np.average(core_x, weights=weights))
    local_cy = float(np.average(core_y, weights=weights))
    return playable, local_cx, local_cy, True


def get_bubble_safe_zone(
    img_gray_cleaned: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    occupied_mask: np.ndarray = None
):
    """Hàm tương thích ngược trả về (center_x, center_y, safe_w, safe_h) của bóng thoại."""
    raw_w = x2 - x1
    raw_h = y2 - y1
    playable, local_cx, local_cy, _ = _extract_bubble_playable_mask(
        img_gray_cleaned, x1, y1, x2, y2, occupied_mask=occupied_mask
    )
    row = playable[min(raw_h - 1, max(0, int(local_cy))), :] > 0
    col = playable[:, min(raw_w - 1, max(0, int(local_cx)))] > 0

    lx = int(local_cx)
    while lx > 0 and row[lx - 1]:
        lx -= 1
    rx = int(local_cx)
    while rx < raw_w - 1 and row[rx + 1]:
        rx += 1
    ty = int(local_cy)
    while ty > 0 and col[ty - 1]:
        ty -= 1
    by = int(local_cy)
    while by < raw_h - 1 and col[by + 1]:
        by += 1

    safe_w = max(16.0, 2.0 * min(local_cx - lx, rx - local_cx))
    safe_h = max(16.0, 2.0 * min(local_cy - ty, by - local_cy))
    return (x1 + local_cx, y1 + local_cy, safe_w, safe_h)


def _build_scanline_spans(
    playable_mask: np.ndarray,
    anchor_cx: float,
    anchor_cy: float,
) -> tuple[np.ndarray, np.ndarray, int, int]:
    """
    Trên từng dòng pixel y của bóng thoại, đo chính xác đoạn ngang [left_x[y], right_x[y]]
    nằm hoàn toàn trong vùng lòng trắng an toàn quanh trục tâm bóng thoại.
    """
    h, w = playable_mask.shape[:2]
    left_x = np.zeros(h, dtype=np.float32)
    right_x = np.zeros(h, dtype=np.float32)

    icx = min(w - 1, max(0, int(round(anchor_cx))))
    icy = min(h - 1, max(0, int(round(anchor_cy))))

    def measure_row(ry: int, ref_x: int) -> tuple[int, int, int]:
        row = playable_mask[ry, :] > 0
        if not np.any(row):
            return 0, 0, -1
        # Tìm tất cả các đoạn liên tục màu trắng trên dòng ry
        padded = np.concatenate(([False], row, [False]))
        starts = np.flatnonzero(padded[1:] & ~padded[:-1])
        ends = np.flatnonzero(~padded[1:] & padded[:-1])  # exclusive
        best_seg = None
        best_dist = 1e9
        for s, e in zip(starts, ends):
            if e - s < 10:
                continue
            if s <= ref_x < e:
                return int(s), int(e), int((s + e) // 2)
            mid = (s + e) // 2
            d = min(abs(ref_x - s), abs(ref_x - e), abs(ref_x - mid))
            if d < best_dist and d <= max(18, w // 5):
                best_dist = d
                best_seg = (int(s), int(e), int(mid))
        return best_seg if best_seg is not None else (0, 0, -1)

    # Quét từ tâm icy đi lên và đi xuống để bám theo độ nghiêng tự nhiên của bóng thoại
    cur_ref = icx
    top_valid = icy
    for ry in range(icy, -1, -1):
        s, e, mid = measure_row(ry, cur_ref)
        if mid == -1 or (e - s) < 12:
            break
        left_x[ry] = float(s)
        right_x[ry] = float(e)
        cur_ref = int(round(0.7 * cur_ref + 0.3 * mid))
        top_valid = ry

    cur_ref = icx
    bot_valid = icy
    for ry in range(icy, h):
        s, e, mid = measure_row(ry, cur_ref)
        if mid == -1 or (e - s) < 12:
            break
        left_x[ry] = float(s)
        right_x[ry] = float(e)
        cur_ref = int(round(0.7 * cur_ref + 0.3 * mid))
        bot_valid = ry

    return left_x, right_x, top_valid, bot_valid


def _wrap_into_variable_line_widths(
    word_widths: list[float],
    space_w: float,
    words: list[str],
    line_limits: list[float],
) -> list[str] | None:
    """
    Quy hoạch động xếp N âm tiết tiếng Việt (GIỮ NGUYÊN VẸN 100% TỪ) vào đúng K dòng
    sao cho chiều dài dòng thứ k <= line_limits[k] (bám khít đường cong hẹp ở đỉnh/đáy hình elip,
    rộng ở phần bụng giữa bóng thoại!).
    """
    n = len(words)
    k_lines = len(line_limits)
    if n == 0 or k_lines <= 0:
        return None
    if any(lim < 10.0 for lim in line_limits):
        return None

    inf = 1e12
    # dp[line_idx][word_idx] = chi phí nhỏ nhất để xếp words[word_idx:] vào line_limits[line_idx:]
    dp = [[inf] * (n + 1) for _ in range(k_lines + 1)]
    choice = [[-1] * (n + 1) for _ in range(k_lines + 1)]
    dp[k_lines][n] = 0.0

    for l_idx in range(k_lines - 1, -1, -1):
        limit = line_limits[l_idx]
        remaining_lines = k_lines - 1 - l_idx
        for i in range(n - 1, -1, -1):
            # Mỗi dòng còn lại phải có ít nhất 1 từ
            if (n - i) < (k_lines - l_idx):
                continue
            line_w = 0.0
            for j in range(i + 1, n - remaining_lines + 1):
                w_px = word_widths[j - 1]
                line_w = w_px if j == i + 1 else (line_w + space_w + w_px)
                if line_w > limit:
                    break
                if dp[l_idx + 1][j] >= inf:
                    continue

                fill_ratio = line_w / max(1.0, limit)
                # Ưu tiên lấp đầy cân đối theo hình dáng elip (fill_ratio ~ 0.78..0.92 đẹp nhất)
                slack = 1.0 - fill_ratio
                orphan_pen = 18.0 if (l_idx == k_lines - 1 and (j - i) == 1 and n >= 4) else 0.0
                cost = (slack ** 2) * 80.0 + orphan_pen + dp[l_idx + 1][j]
                if cost < dp[l_idx][i]:
                    dp[l_idx][i] = cost
                    choice[l_idx][i] = j

    if dp[0][0] >= inf:
        return None

    result: list[str] = []
    curr = 0
    for l_idx in range(k_lines):
        nxt_j = choice[l_idx][curr]
        if nxt_j == -1:
            return None
        result.append(" ".join(words[curr:nxt_j]))
        curr = nxt_j
    return result if curr == n else None


def _fit_text_inside_bubble_contour(
    draw: ImageDraw.ImageDraw,
    words: list[str],
    font_cache: dict[int, ImageFont.FreeTypeFont],
    max_font_size: int,
    min_font_size: int,
    left_x: np.ndarray,
    right_x: np.ndarray,
    top_valid: int,
    bot_valid: int,
    anchor_cx: float,
    anchor_cy: float,
    stroke_pad_px: float = 3.0,
) -> tuple[int, list[str], list[tuple[float, float, float]], int] | None:
    """
    Tìm cỡ chữ lớn nhất (từ max_font_size xuống min_font_size) và cách ngắt dòng hình kim cương/elip
    để MỌI DÒNG CHỮ (kể cả viền trắng stroke) nằm 100% bên trong [left_x[y], right_x[y]] của bóng thoại.
    Trả về: (font_size, lines, [(line_top_y, line_left_bound, line_right_bound), ...], line_spacing)
    """
    avail_total_h = bot_valid - top_valid + 1
    if avail_total_h < 12:
        return None

    for size in range(max_font_size, min_font_size - 1, -1):
        font = font_cache[size]
        word_widths = [draw.textlength(w, font=font) for w in words]
        space_w = draw.textlength(" ", font=font)

        sample_bbox = font.getbbox("Ấg")
        glyph_h = max(size, int(sample_bbox[3] - sample_bbox[1]))
        line_spacing = max(2, int(round(size * 0.18)))
        step_y = glyph_h + line_spacing

        max_possible_lines = min(len(words), max(1, (avail_total_h + line_spacing) // step_y))
        if max_possible_lines <= 0:
            continue

        # Thử số lượng dòng K từ ít nhất có thể tới nhiều dòng (ưu tiên ít dòng gọn gàng nếu vừa chiều ngang)
        total_raw_len = sum(word_widths) + space_w * max(0, len(words) - 1)
        peak_w = float(np.max(right_x[top_valid : bot_valid + 1] - left_x[top_valid : bot_valid + 1]))
        if max(word_widths) + stroke_pad_px * 2 > peak_w:
            continue

        min_k = max(1, int(total_raw_len // max(1.0, peak_w)))

        best_layout_for_size = None
        best_center_dist = 1e9

        for k_lines in range(min_k, max_possible_lines + 1):
            block_h = k_lines * glyph_h + (k_lines - 1) * line_spacing
            if block_h > avail_total_h:
                break

            min_top = top_valid
            max_top = bot_valid - block_h + 1
            ideal_top = int(round(anchor_cy - block_h / 2.0))

            # Quét các vị trí đặt khối chữ quanh tâm thị giác (dịch lên/xuống nếu đầu nhân vật nhô vào đáy bóng thoại!)
            candidate_tops = sorted(
                set(
                    max(min_top, min(max_top, ideal_top + delta))
                    for delta in (0, -6, 6, -12, 12, -20, 20, -30, 30)
                ),
                key=lambda ty: abs((ty + block_h / 2.0) - anchor_cy),
            )
            mid_top = (min_top + max_top) // 2
            if mid_top not in candidate_tops:
                candidate_tops.append(mid_top)

            for top_y in candidate_tops:
                line_bounds: list[tuple[float, float, float]] = []
                line_limits: list[float] = []
                valid_bands = True

                for l_idx in range(k_lines):
                    ry1 = top_y + l_idx * step_y
                    ry2 = min(bot_valid, ry1 + glyph_h - 1)
                    if ry2 < ry1:
                        valid_bands = False
                        break
                    # Bề ngang an toàn thực tế tại đúng cao độ dòng l_idx!
                    l_bound = float(np.max(left_x[ry1 : ry2 + 1])) + stroke_pad_px
                    r_bound = float(np.min(right_x[ry1 : ry2 + 1])) - stroke_pad_px
                    avail_w = r_bound - l_bound
                    if avail_w < 12.0:
                        valid_bands = False
                        break
                    line_bounds.append((float(ry1), l_bound, r_bound))
                    line_limits.append(avail_w)

                if not valid_bands:
                    continue

                # Chống tràn ngang sang cột kế bên trong bóng thoại đôi thông nhau:
                # Khóa bề rộng mỗi dòng <= 1.28x trung vị bề rộng của khối dòng đang xét
                if len(line_limits) >= 3:
                    med_w = float(np.median(line_limits))
                    cap_w = med_w * 1.28
                    capped_bounds: list[tuple[float, float, float]] = []
                    capped_limits: list[float] = []
                    for ry_top, lb, rb in line_bounds:
                        span = rb - lb
                        if span > cap_w:
                            mid = (lb + rb) / 2.0
                            # Ưu tiên giữ biên sát tâm khối chữ chung
                            ref_mid = float(np.median([(b[1] + b[2]) / 2.0 for b in line_bounds]))
                            new_lb = max(lb, min(rb - cap_w, ref_mid - cap_w / 2.0))
                            new_rb = new_lb + cap_w
                            capped_bounds.append((ry_top, new_lb, new_rb))
                            capped_limits.append(cap_w)
                        else:
                            capped_bounds.append((ry_top, lb, rb))
                            capped_limits.append(span)
                    line_bounds = capped_bounds
                    line_limits = capped_limits

                wrapped = _wrap_into_variable_line_widths(
                    word_widths, space_w, words, line_limits
                )
                if wrapped is not None:
                    c_dist = abs((top_y + block_h / 2.0) - anchor_cy)
                    if c_dist < best_center_dist:
                        best_center_dist = c_dist
                        best_layout_for_size = (size, wrapped, line_bounds, line_spacing)
                    if c_dist <= 4.0:
                        break

            if best_layout_for_size is not None and best_center_dist <= 8.0:
                break

        if best_layout_for_size is not None:
            return best_layout_for_size

    return None


def _deduplicate_db_regions(regions: list) -> list:
    """Khử các vùng chữ bị lưu trùng trong Database."""
    kept = []
    for r in regions:
        if not r.translated_text or not r.translated_text.strip():
            continue

        bbox = json.loads(r.bbox_json)
        x1, y1, x2, y2 = map(int, bbox[:4])
        area_curr = max(1, (x2 - x1) * (y2 - y1))
        orig_clean = (r.original_text or "").strip()

        is_dup = False
        for kr, kx1, ky1, kx2, ky2 in kept:
            ix1, iy1 = max(x1, kx1), max(y1, ky1)
            ix2, iy2 = min(x2, kx2), min(y2, ky2)
            inter_area = max(0, ix2 - ix1) * max(0, iy2 - iy1)
            area_kept = max(1, (kx2 - kx1) * (ky2 - ky1))

            iou = inter_area / float(area_curr + area_kept - inter_area) if inter_area > 0 else 0
            containment = inter_area / float(min(area_curr, area_kept)) if inter_area > 0 else 0

            if iou > 0.40 or containment > 0.65:
                is_dup = True
                break

            k_orig = (kr.original_text or "").strip()
            if orig_clean and k_orig and len(orig_clean) >= 4 and len(k_orig) >= 4:
                if (orig_clean in k_orig or k_orig in orig_clean) and inter_area > 0:
                    is_dup = True
                    break

        if not is_dup:
            kept.append((r, x1, y1, x2, y2))

    return [item[0] for item in kept]


def _normalize_vietnamese_text(text: str) -> str:
    """Chuẩn hóa khoảng trắng và gắn liền dấu câu vào âm tiết trước."""
    cleaned = re.sub(r"\s+", " ", text.strip())
    cleaned = re.sub(r"\s+([,.;:!?…~]+)", r"\1", cleaned)
    return cleaned


def _wrap_words_balanced(
    draw: ImageDraw.ImageDraw,
    words: list[str],
    font: ImageFont.FreeTypeFont,
    max_width: float,
) -> list[str] | None:
    """Hàm ngắt dòng cân bằng trên khung chữ nhật đều (dùng cho vùng không viền bóng thoại & test)."""
    if not words:
        return []
    word_widths = [draw.textlength(w, font=font) for w in words]
    if any(w_px > max_width for w_px in word_widths):
        return None
    space_w = draw.textlength(" ", font=font)
    n = len(words)
    inf = 1e12
    dp = [inf] * (n + 1)
    nxt = [n] * (n + 1)
    dp[n] = 0.0
    for i in range(n - 1, -1, -1):
        line_w = 0.0
        for j in range(i + 1, n + 1):
            w_idx = j - 1
            line_w = word_widths[w_idx] if j == i + 1 else (line_w + space_w + word_widths[w_idx])
            if line_w > max_width:
                break
            slack = (max_width - line_w) / max(1.0, max_width)
            if j == n:
                orphan_penalty = 22.0 if (j - i == 1 and n >= 3) else 0.0
                cost = (slack ** 2) * 35.0 + orphan_penalty
            else:
                cost = (slack ** 2) * 100.0 + 14.0
            total = cost + dp[j]
            if total < dp[i]:
                dp[i] = total
                nxt[i] = j
    if dp[0] >= inf:
        return None
    lines: list[str] = []
    curr = 0
    while curr < n:
        end = nxt[curr]
        lines.append(" ".join(words[curr:end]))
        curr = end
    return lines


def _emergency_wrap_inside_spans(
    draw: ImageDraw.ImageDraw,
    words: list[str],
    font: ImageFont.FreeTypeFont,
    max_width: float,
) -> list[str]:
    """Dự phòng cuối cùng ở cỡ chữ nhỏ nhất (6pt) cho tên riêng nước ngoài siêu dài (VD: YAREMENKO)."""
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        if draw.textlength(word, font=font) <= max_width:
            current = word
        else:
            chunk = ""
            for ch in word:
                test_chunk = chunk + ch
                if chunk and draw.textlength(test_chunk, font=font) > max_width - 6:
                    lines.append(chunk + "-")
                    chunk = ch
                else:
                    chunk = test_chunk
            current = chunk
    if current:
        lines.append(current)
    return lines


def render_translated_text_on_page(
    page_id: int,
    inpainted_image_path: str,
    font_path: str = DEFAULT_FONT_PATH,
    output_dir: str = "data/rendered_pages"
):
    out_dir_path = BASE_DIR / output_dir
    out_dir_path.mkdir(parents=True, exist_ok=True)
    db = SessionLocal()

    try:
        page = db.query(ComicPage).filter(ComicPage.id == page_id).first()
        if not page:
            return None

        resolved_font = resolve_project_path(font_path)
        img = Image.open(inpainted_image_path).convert("RGB")
        img_gray_cleaned = cv2.imread(inpainted_image_path, cv2.IMREAD_GRAYSCALE)
        draw = ImageDraw.Draw(img)

        h_img, w_img = img_gray_cleaned.shape[:2]
        occupied_mask = np.zeros((h_img, w_img), dtype=np.uint8)

        raw_regions = db.query(TextRegion).filter(TextRegion.page_id == page_id).all()
        regions = _deduplicate_db_regions(raw_regions)

        # Ưu tiên vẽ các bóng thoại gọn trước, khung lớn bao trùm vẽ sau để tự động né vùng đã chiếm
        regions.sort(key=lambda r: (
            (json.loads(r.bbox_json)[2] - json.loads(r.bbox_json)[0]) *
            (json.loads(r.bbox_json)[3] - json.loads(r.bbox_json)[1])
        ))

        auto_default_cap = max(15, min(28, int(min(w_img, h_img) * 0.022)))

        for region in regions:
            bbox = json.loads(region.bbox_json)
            x1, y1, x2, y2 = map(int, bbox[:4])

            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w_img, x2), min(h_img, y2)
            raw_w, raw_h = x2 - x1, y2 - y1
            if raw_w <= 16 or raw_h <= 16:
                continue

            text = _normalize_vietnamese_text(region.translated_text)
            if not text:
                continue
            words = text.split()

            if region.font_size is not None:
                max_font_size = max(6, min(72, int(region.font_size)))
            else:
                max_font_size = auto_default_cap

            font_cache = {
                size: ImageFont.truetype(resolved_font, size)
                for size in range(6, max_font_size + 1)
            }
            alignment = region.alignment if region.alignment in ("left", "right") else "center"

            # Lượt 1: Dàn chữ lọt lòng 100% biên dạng cong của bóng thoại với đệm biên chuẩn (4..7px)
            playable, local_cx, local_cy, is_white_bubble = _extract_bubble_playable_mask(
                img_gray_cleaned, x1, y1, x2, y2, occupied_mask=occupied_mask
            )
            left_x, right_x, top_valid, bot_valid = _build_scanline_spans(
                playable, local_cx, local_cy
            )
            contour_fit = _fit_text_inside_bubble_contour(
                draw,
                words,
                font_cache,
                max_font_size=max_font_size,
                min_font_size=8,
                left_x=left_x,
                right_x=right_x,
                top_valid=top_valid,
                bot_valid=bot_valid,
                anchor_cx=local_cx,
                anchor_cy=local_cy,
                stroke_pad_px=2.5,
            )

            # Lượt 2: Nếu câu dịch quá dài trong bóng thoại nhỏ hẹp, giảm nhẹ đệm biên xuống 2px và cho phép hạ tới 6pt
            # (VẪN NẰM TRỌN 100% BÊN TRONG VIỀN ĐEN BÓNG THOẠI — tuyệt đối không tràn ra ngoài!)
            if contour_fit is None and is_white_bubble:
                tight_playable, local_cx, local_cy, _ = _extract_bubble_playable_mask(
                    img_gray_cleaned, x1, y1, x2, y2, occupied_mask=occupied_mask, margin_px=2
                )
                left_x, right_x, top_valid, bot_valid = _build_scanline_spans(
                    tight_playable, local_cx, local_cy
                )
                contour_fit = _fit_text_inside_bubble_contour(
                    draw,
                    words,
                    font_cache,
                    max_font_size=min(max_font_size, 14),
                    min_font_size=6,
                    left_x=left_x,
                    right_x=right_x,
                    top_valid=top_valid,
                    bot_valid=bot_valid,
                    anchor_cx=local_cx,
                    anchor_cy=local_cy,
                    stroke_pad_px=1.5,
                )

            if contour_fit is not None:
                best_font_size, best_lines, line_bounds, _ = contour_fit
                font = font_cache[best_font_size]
                stroke_w = max(2, int(round(best_font_size * 0.13)))
                is_dark_panel = (not is_white_bubble) and float(
                    np.median(img_gray_cleaned[y1:y2, x1:x2])
                ) < 55.0
                fg_color = "white" if is_dark_panel else "black"
                halo_color = "black" if is_dark_panel else "white"

                # Tìm trục tâm ngang chung mượt mà của khối chữ, đồng thời kẹp chặt từng dòng vào [l_bound, r_bound]
                shared_axis_x = float(
                    np.median([(lb + rb) / 2.0 for _, lb, rb in line_bounds])
                )

                drawn_boxes: list[tuple[int, int, int, int]] = []
                for line_str, (ry_top, l_bound, r_bound) in zip(best_lines, line_bounds):
                    lb_x1, lb_y1, lb_x2, lb_y2 = draw.textbbox((0, 0), line_str, font=font)
                    lw = lb_x2 - lb_x1
                    avail_span = r_bound - l_bound

                    if alignment == "left":
                        local_dx = l_bound - lb_x1
                    elif alignment == "right":
                        local_dx = r_bound - lw - lb_x1
                    else:
                        target_left = shared_axis_x - lw / 2.0
                        clamped_left = max(l_bound, min(r_bound - lw, target_left))
                        if lw > avail_span:
                            clamped_left = (l_bound + r_bound - lw) / 2.0
                        local_dx = clamped_left - lb_x1

                    local_dy = ry_top - lb_y1
                    px_x = x1 + local_dx
                    px_y = y1 + local_dy

                    px_x = max(2.0 - lb_x1, min(w_img - lw - lb_x1 - 2.0, px_x))
                    px_y = max(2.0 - lb_y1, min(h_img - (lb_y2 - lb_y1) - lb_y1 - 2.0, px_y))

                    draw.text(
                        (px_x, px_y),
                        line_str,
                        font=font,
                        fill=fg_color,
                        stroke_width=stroke_w,
                        stroke_fill=halo_color,
                    )
                    drawn_boxes.append(
                        (
                            int(px_x + lb_x1),
                            int(px_y + lb_y1),
                            int(px_x + lb_x2),
                            int(px_y + lb_y2),
                        )
                    )

                if drawn_boxes:
                    pad_occ = 5
                    ox1 = max(0, min(b[0] for b in drawn_boxes) - pad_occ)
                    oy1 = max(0, min(b[1] for b in drawn_boxes) - pad_occ)
                    ox2 = min(w_img, max(b[2] for b in drawn_boxes) + pad_occ)
                    oy2 = min(h_img, max(b[3] for b in drawn_boxes) + pad_occ)
                    occupied_mask[oy1:oy2, ox1:ox2] = 255
                continue

            # Dự phòng cuối cùng (khi gặp tên riêng siêu dài như YAREMENKO trong bóng thoại quá hẹp ở 6..8pt):
            # Tự động gạch nối tên riêng vừa đúng chiều rộng thực tế của bóng thoại chứ KHÔNG tràn viền!
            span_widths = right_x[top_valid : bot_valid + 1] - left_x[top_valid : bot_valid + 1]
            inner_safe_w = (
                float(np.percentile(span_widths, 65)) - 4.0
                if span_widths.size > 0 and float(np.max(span_widths)) >= 18.0
                else raw_w * 0.78
            )
            inner_safe_w = max(20.0, inner_safe_w)

            fallback_size = 7 if raw_w < 70 else 8
            font = font_cache[fallback_size]
            best_lines = _emergency_wrap_inside_spans(draw, words, font, inner_safe_w)
            line_spacing = 2
            full_text = "\n".join(best_lines)
            t_left, t_top, t_right, t_bottom = draw.multiline_textbbox(
                (0, 0), full_text, font=font, spacing=line_spacing, align=alignment
            )
            text_w = t_right - t_left
            text_h = t_bottom - t_top

            cx_global = x1 + local_cx
            cy_global = y1 + (
                (top_valid + bot_valid) / 2.0 if bot_valid > top_valid else local_cy
            )
            draw_x = cx_global - (text_w / 2.0) - t_left
            draw_y = cy_global - (text_h / 2.0) - t_top
            draw_x = max(2.0 - t_left, min(w_img - text_w - t_left - 2.0, draw_x))
            draw_y = max(2.0 - t_top, min(h_img - text_h - t_top - 2.0, draw_y))

            draw.multiline_text(
                (draw_x, draw_y),
                full_text,
                font=font,
                fill="black",
                spacing=line_spacing,
                align=alignment,
                stroke_width=2,
                stroke_fill="white",
            )
            pad_occ = 5
            occupied_mask[
                max(0, int(draw_y + t_top - pad_occ)) : min(h_img, int(draw_y + t_bottom + pad_occ)),
                max(0, int(draw_x + t_left - pad_occ)) : min(w_img, int(draw_x + t_right + pad_occ)),
            ] = 255

        filename = os.path.basename(resolve_project_path(page.original_path))
        output_path = str(out_dir_path / f"final_{filename}")
        img.save(output_path, quality=95)
        print(f"✅ Đã xuất bản thành công tại: {output_path}")
        return output_path

    finally:
        db.close()


def process_comic_page(page_id: int, font_path: str = DEFAULT_FONT_PATH, use_lama_api: bool = False):
    """Hàm tổng hợp tạo mặt nạ thích ứng nền + tẩy chữ + dàn chữ theo biên dạng bóng thoại."""
    db = SessionLocal()
    try:
        page = db.query(ComicPage).filter(ComicPage.id == page_id).first()
        if not page:
            return None
        orig_path = resolve_project_path(page.original_path)
    finally:
        db.close()

    mask_file = generate_mask_for_page(page_id=page_id)
    if not mask_file:
        return None

    cleaned_file = run_lama_inpainting(
        image_path=orig_path,
        mask_path=mask_file,
        use_lama_api=use_lama_api
    )
    if not cleaned_file:
        return None

    db = SessionLocal()
    try:
        page = db.query(ComicPage).filter(ComicPage.id == page_id).first()
        if page is not None:
            page.clean_path = str(Path(cleaned_file).relative_to(BASE_DIR)).replace("\\", "/")
            db.commit()
    finally:
        db.close()

    return render_translated_text_on_page(
        page_id=page_id,
        inpainted_image_path=cleaned_file,
        font_path=font_path
    )


if __name__ == "__main__":
    t_start = time.time()
    print("=== BẮT ĐẦU CHẠY PIPELINE ACL SIÊU TỐC ===")
    final_img = process_comic_page(page_id=1, use_lama_api=False)
    print(f"=== HOÀN THÀNH TOÀN BỘ TRONG {time.time() - t_start:.2f} GIÂY ===")
