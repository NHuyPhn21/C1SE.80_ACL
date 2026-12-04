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
    Tách mặt nạ chữ tiếng Nhật chính xác trên cả 2 chế độ:
    1) Bóng thoại nền trắng khép kín: Lấp lỗ (fill internal holes) của lõi trắng bóng thoại,
       co biên 2px để bảo vệ tuyệt đối đường viền đen của bóng thoại rồi bắt sạch 100% nét chữ,
       dấu chấm, furigana, gạch dài 'ー' bên trong.
    2) Khung dẫn truyện nền xám / screentone / chữ nổi trên nền tranh (như tiếng hát, hồi tưởng):
       Ước lượng nền cục bộ bằng phép đóng hình thái học (Morphological Closing) để bắt trọn
       nét chữ tối màu có độ tương phản cục bộ cao mà không ăn vào khung tranh hay lan can.
    """
    roi_h, roi_w = roi.shape[:2]
    roi_area = roi_w * roi_h
    combined_mask = np.zeros((roi_h, roi_w), dtype=np.uint8)

    # --- CHẾ ĐỘ 1: LÕI BÓNG THOẠI TRẮNG KHÉP KÍN ---
    _, white_bin = cv2.threshold(roi, 222, 255, cv2.THRESH_BINARY)
    num_w, labels_w, stats_w, _ = cv2.connectedComponentsWithStats(white_bin, connectivity=8)
    cx, cy = roi_w // 2, roi_h // 2
    best_white = -1

    if num_w > 1:
        center_lbl = labels_w[cy, cx]
        if center_lbl != 0 and stats_w[center_lbl, cv2.CC_STAT_AREA] >= roi_area * 0.18:
            best_white = center_lbl
        else:
            best_score = 0.0
            for idx in range(1, num_w):
                area = stats_w[idx, cv2.CC_STAT_AREA]
                if area < roi_area * 0.16:
                    continue
                bx, by, bw, bh, _ = stats_w[idx]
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

        # Kiểm tra xem có phải bóng thoại thật sự (không tràn kín cả 4 góc khung lớn)
        corners_open = (
            int(white_comp[0, 0] > 0)
            + int(white_comp[0, roi_w - 1] > 0)
            + int(white_comp[roi_h - 1, 0] > 0)
            + int(white_comp[roi_h - 1, roi_w - 1] > 0)
        )
        if corners_open <= 2:
            safe_interior = cv2.erode(
                filled_interior, np.ones((3, 3), np.uint8), iterations=2
            )
            inner_ink = np.uint8((roi < 232) & (safe_interior > 0)) * 255
            if np.any(inner_ink):
                dilated_inner = cv2.dilate(
                    inner_ink,
                    cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)),
                    iterations=2,
                )
                # Không bao giờ cho phép mặt nạ lan ra ngoài lòng trắng của bóng thoại
                combined_mask = cv2.bitwise_or(
                    combined_mask, cv2.bitwise_and(dilated_inner, safe_interior)
                )

    # --- CHẾ ĐỘ 2: TƯƠNG PHẢN CỤC BỘ CHO NỀN XÁM / SCREENTONE / CHỮ NỔI ---
    k_bg = max(13, min(31, int(min(roi_w, roi_h) * 0.22) | 1))
    if k_bg % 2 == 0:
        k_bg += 1
    kernel_bg = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_bg, k_bg))
    local_bg = cv2.morphologyEx(roi, cv2.MORPH_CLOSE, kernel_bg)

    contrast = local_bg.astype(np.int16) - roi.astype(np.int16)
    ink_candidates = np.uint8(
        (((contrast >= 30) & (roi < 212) & (local_bg >= 118)) | ((roi < 195) & (local_bg >= 220)))
    ) * 255

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(ink_candidates, connectivity=8)
    text_mask = np.zeros_like(ink_candidates)
    artwork_mask = np.zeros_like(ink_candidates)

    for i in range(1, num_labels):
        x, y, w, h, area = stats[i]
        if area < 3:
            continue

        border_touches = (
            int(x <= 1)
            + int(y <= 1)
            + int(x + w >= roi_w - 1)
            + int(y + h >= roi_h - 1)
        )
        span_ratio = max(w / float(roi_w), h / float(roi_h))

        # Đường khung tranh / viền bóng thoại / lan can dài xuyên biên
        is_structural_line = (
            (border_touches >= 2 and span_ratio > 0.42)
            or (border_touches >= 1 and span_ratio > 0.58)
            or (w > roi_w * 0.82)
            or (h > roi_h * 0.82)
            or (area > roi_area * 0.25)
        )
        if is_structural_line:
            artwork_mask[labels == i] = 255
            continue

        pad = 5
        py1, py2 = max(0, y - pad), min(roi_h, y + h + pad)
        px1, px2 = max(0, x - pad), min(roi_w, x + w + pad)
        patch = roi[py1:py2, px1:px2]
        comp_pixels = roi[y : y + h, x : x + w][labels[y : y + h, x : x + w] == i]
        bg_p80 = float(np.percentile(patch, 80)) if patch.size > 0 else 0.0
        fg_mean = float(np.mean(comp_pixels)) if comp_pixels.size > 0 else 255.0

        # Chấp nhận cả nền trắng (>220) lẫn nền xám screentone (120..220) miễn nét chữ đậm hơn nền rõ rệt
        if bg_p80 >= 120.0 and (bg_p80 - fg_mean) >= 32.0:
            text_mask[labels == i] = 255
        else:
            artwork_mask[labels == i] = 255

    if np.any(text_mask):
        kernel_text = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        dilated_text = cv2.dilate(text_mask, kernel_text, iterations=2)
        protected_artwork = cv2.dilate(artwork_mask, np.ones((3, 3), np.uint8), iterations=1)
        clean_local_mask = cv2.bitwise_and(dilated_text, cv2.bitwise_not(protected_artwork))
        combined_mask = cv2.bitwise_or(combined_mask, clean_local_mask)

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
    Chỉ tô trắng tinh [255, 255, 255] ở những vùng có nền bóng thoại trắng thật sự (bg >= 236).
    Với các vùng nền xám screentone / cọ vẽ / bậc thang, giữ nguyên kết quả tái tạo mượt từ Telea/LaMa
    để không tạo vệt trắng loang lổ trên nền tranh.
    """
    orig_gray = cv2.cvtColor(orig_img, cv2.COLOR_BGR2GRAY) if orig_img.ndim == 3 else orig_img
    kernel_bg = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21))
    local_bg = cv2.morphologyEx(orig_gray, cv2.MORPH_CLOSE, kernel_bg)

    result = inpainted_img.copy()
    pure_white_zone = (mask_img > 127) & (local_bg >= 236)
    result[pure_white_zone] = [255, 255, 255]
    return result


def run_lama_inpainting(
    image_path: str,
    mask_path: str,
    output_dir: str = "data/inpainted_pages",
    use_lama_api: bool = False,
    api_url: str = "http://127.0.0.1:8080/api/v1/inpaint"
):
    """
    Cơ chế Hybrid Inpainting thích ứng nền (Adaptive Background Inpainting):
    - Nền bóng thoại trắng: Làm sạch trắng tinh 100% không lem mực.
    - Nền xám screentone / tranh vẽ: Tái tạo mượt kết cấu nền bằng Telea / LaMa, không để lại vết trắng.
    """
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


def get_bubble_safe_zone(
    img_gray_cleaned: np.ndarray,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    occupied_mask: np.ndarray = None
):
    """
    Tìm tâm thị giác và vùng an toàn (Safe-Zone) rộng rãi nhất bên trong bóng thoại để dàn chữ ngang tiếng Việt
    mà không chạm viền đen và không đè lên bóng thoại kế bên.
    """
    raw_w = x2 - x1
    raw_h = y2 - y1
    roi = img_gray_cleaned[y1:y2, x1:x2]

    _, white_mask = cv2.threshold(roi, 228, 255, cv2.THRESH_BINARY)

    if occupied_mask is not None:
        occ_roi = occupied_mask[y1:y2, x1:x2]
        white_mask = cv2.bitwise_and(white_mask, cv2.bitwise_not(occ_roi))

    kernel = np.ones((3, 3), np.uint8)
    white_mask = cv2.morphologyEx(white_mask, cv2.MORPH_CLOSE, kernel)
    white_mask = cv2.erode(white_mask, kernel, iterations=1)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(white_mask, connectivity=8)
    best_label = -1

    cx_init, cy_init = raw_w // 2, raw_h // 2
    if num_labels > 1:
        center_label = labels[cy_init, cx_init]
        if center_label != 0 and stats[center_label, cv2.CC_STAT_AREA] > (raw_w * raw_h * 0.14):
            best_label = center_label
        else:
            max_score = 0.0
            for i in range(1, num_labels):
                area = stats[i, cv2.CC_STAT_AREA]
                if area < (raw_w * raw_h * 0.12):
                    continue
                bx, by, bw, bh, _ = stats[i]
                dist_to_center = np.hypot((bx + bw / 2.0) - cx_init, (by + bh / 2.0) - cy_init)
                score = area / (dist_to_center + 10.0)
                if score > max_score:
                    max_score = score
                    best_label = i

    # Nếu là vùng screentone xám hoặc chữ nổi không viền bóng trắng -> dùng trực tiếp lòng bbox (trừ vùng đã chiếm)
    if best_label == -1:
        if occupied_mask is not None:
            occ_roi = occupied_mask[y1:y2, x1:x2]
            free_y, free_x = np.where(occ_roi == 0)
            if free_x.size > (raw_w * raw_h * 0.25):
                f_cx = float(np.mean(free_x))
                f_cy = float(np.mean(free_y))
                f_w = min(float(np.percentile(free_x, 94) - np.percentile(free_x, 6)), raw_w * 0.88)
                f_h = min(float(np.percentile(free_y, 94) - np.percentile(free_y, 6)), raw_h * 0.86)
                return (x1 + f_cx, y1 + f_cy, max(f_w, raw_w * 0.55), max(f_h, raw_h * 0.55))
        return (x1 + raw_w / 2.0, y1 + raw_h / 2.0, raw_w * 0.88, raw_h * 0.86)

    bubble_mask = np.uint8(labels == best_label) * 255
    contours, _ = cv2.findContours(bubble_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled_bubble = np.zeros_like(bubble_mask)
    cv2.drawContours(filled_bubble, contours, -1, 255, thickness=cv2.FILLED)
    if occupied_mask is not None:
        filled_bubble = cv2.bitwise_and(filled_bubble, cv2.bitwise_not(occupied_mask[y1:y2, x1:x2]))

    padded = cv2.copyMakeBorder(filled_bubble, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    dist = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1]

    max_dist = float(dist.max())
    if max_dist <= 2.0:
        return (x1 + raw_w / 2.0, y1 + raw_h / 2.0, raw_w * 0.84, raw_h * 0.84)

    core_y, core_x = np.where(dist >= max_dist * 0.62)
    weights = dist[core_y, core_x] ** 2
    local_cx = float(np.average(core_x, weights=weights))
    local_cy = float(np.average(core_y, weights=weights))

    # Đo độ rộng thực tế qua dải băng ngang quanh tâm để tận dụng tối đa chiều ngang bóng thoại dọc tiếng Nhật
    band_half_h = max(2, int(raw_h * 0.16))
    by1 = max(0, int(local_cy) - band_half_h)
    by2 = min(raw_h, int(local_cy) + band_half_h + 1)
    row_widths = []
    for ry in range(by1, by2):
        row = filled_bubble[ry, :] > 0
        lx = int(local_cx)
        while lx > 0 and row[lx - 1]:
            lx -= 1
        rx = int(local_cx)
        while rx < raw_w - 1 and row[rx + 1]:
            rx += 1
        row_widths.append(2.0 * min(local_cx - lx, rx - local_cx))
    chord_w = float(np.median(row_widths)) if row_widths else raw_w * 0.80

    col = filled_bubble[:, int(local_cx)] > 0
    ty = int(local_cy)
    while ty > 0 and col[ty - 1]:
        ty -= 1
    by = int(local_cy)
    while by < raw_h - 1 and col[by + 1]:
        by += 1
    chord_h = 2.0 * min(local_cy - ty, by - local_cy)

    safe_w = max(chord_w * 0.90, max_dist * 1.68, raw_w * 0.56)
    safe_h = max(chord_h * 0.88, max_dist * 1.65, raw_h * 0.58)

    safe_w = min(safe_w, raw_w * 0.90)
    safe_h = min(safe_h, raw_h * 0.88)

    return (x1 + local_cx, y1 + local_cy, safe_w, safe_h)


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
    """Chuẩn hóa khoảng trắng và gắn liền dấu câu vào âm tiết trước để dấu ! ? , . không bao giờ rớt lẻ dòng."""
    cleaned = re.sub(r"\s+", " ", text.strip())
    cleaned = re.sub(r"\s+([,.;:!?…~]+)", r"\1", cleaned)
    return cleaned


def _wrap_words_balanced(
    draw: ImageDraw.ImageDraw,
    words: list[str],
    font: ImageFont.FreeTypeFont,
    max_width: float,
) -> list[str] | None:
    """
    Thuật toán quy hoạch động (Dynamic Programming) ngắt dòng cân đối cho tiếng Việt:
    - TUYỆT ĐỐI KHÔNG cắt đôi âm tiết tiếng Việt (nếu có bất kỳ từ nào dài hơn max_width -> trả về None
      để vòng lặp tự động hạ cỡ chữ xuống cho đến khi từ nằm trọn trên 1 dòng).
    - Cân bằng độ dài các dòng (tránh dòng quá dài đi kèm dòng cuối 1 chữ mồ côi).
    """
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


def _emergency_wrap_at_min_font(
    draw: ImageDraw.ImageDraw,
    words: list[str],
    font: ImageFont.FreeTypeFont,
    max_width: float,
) -> list[str]:
    """Chỉ dùng ở cỡ chữ nhỏ nhất (8pt) khi gặp tên riêng nước ngoài siêu dài vượt cả chiều ngang bóng thoại."""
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
                if chunk and draw.textlength(test_chunk, font=font) > max_width:
                    lines.append(chunk)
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

        # Ưu tiên vẽ bóng thoại gọn trước, khung to vẽ sau để chống đè chữ thông minh
        regions.sort(key=lambda r: (
            (json.loads(r.bbox_json)[2] - json.loads(r.bbox_json)[0]) *
            (json.loads(r.bbox_json)[3] - json.loads(r.bbox_json)[1])
        ))

        auto_default_cap = max(16, min(30, int(min(w_img, h_img) * 0.024)))

        for region in regions:
            bbox = json.loads(region.bbox_json)
            x1, y1, x2, y2 = map(int, bbox[:4])

            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w_img, x2), min(h_img, y2)
            raw_w, raw_h = x2 - x1, y2 - y1
            if raw_w <= 16 or raw_h <= 16:
                continue

            center_x, center_y, box_width, box_height = get_bubble_safe_zone(
                img_gray_cleaned, x1, y1, x2, y2, occupied_mask=occupied_mask
            )

            text = _normalize_vietnamese_text(region.translated_text)
            if not text:
                continue
            words = text.split()

            if region.font_size is not None:
                max_font_size = max(8, min(72, int(region.font_size)))
            else:
                max_font_size = auto_default_cap

            font_cache = {
                size: ImageFont.truetype(resolved_font, size)
                for size in range(8, max_font_size + 1)
            }
            alignment = region.alignment if region.alignment in ("left", "right") else "center"

            best_font_size = 8
            best_lines: list[str] = []
            best_line_spacing = 2

            # Vòng 1: Giữ nguyên vẹn 100% âm tiết tiếng Việt trong lòng Safe-Zone chuẩn
            for size in range(max_font_size, 7, -1):
                font = font_cache[size]
                lines = _wrap_words_balanced(draw, words, font, box_width)
                if lines is None:
                    continue

                line_spacing = max(2, int(size * 0.20))
                full_text = "\n".join(lines)
                t_left, t_top, t_right, t_bottom = draw.multiline_textbbox(
                    (0, 0), full_text, font=font, spacing=line_spacing, align=alignment
                )
                if (t_right - t_left) <= box_width and (t_bottom - t_top) <= box_height:
                    best_font_size = size
                    best_lines = lines
                    best_line_spacing = line_spacing
                    break

            # Vòng 2: Với các bóng thoại dọc siêu hẹp của Nhật, nới nhẹ chiều ngang lên 94% khung bbox
            # để vẫn giữ trọn âm tiết tiếng Việt ở cỡ chữ dễ đọc (8..13pt) thay vì cắt đôi chữ!
            if not best_lines:
                relaxed_w = max(box_width, raw_w * 0.94)
                relaxed_h = max(box_height, raw_h * 0.94)
                for size in range(min(max_font_size, 14), 7, -1):
                    font = font_cache[size]
                    lines = _wrap_words_balanced(draw, words, font, relaxed_w)
                    if lines is None:
                        continue
                    line_spacing = max(2, int(size * 0.18))
                    full_text = "\n".join(lines)
                    t_left, t_top, t_right, t_bottom = draw.multiline_textbbox(
                        (0, 0), full_text, font=font, spacing=line_spacing, align=alignment
                    )
                    if (t_right - t_left) <= relaxed_w and (t_bottom - t_top) <= relaxed_h:
                        best_font_size = size
                        best_lines = lines
                        best_line_spacing = line_spacing
                        box_width = relaxed_w
                        break

            # Vòng 3 (Chỉ dành cho tên riêng nước ngoài siêu dài vượt cả khung ở 8pt)
            if not best_lines:
                best_font_size = 8
                best_line_spacing = 2
                best_lines = _emergency_wrap_at_min_font(
                    draw, words, font_cache[8], max(box_width, raw_w * 0.94)
                )

            font = font_cache[best_font_size]
            full_text = "\n".join(best_lines)

            t_left, t_top, t_right, t_bottom = draw.multiline_textbbox(
                (0, 0), full_text, font=font, spacing=best_line_spacing, align=alignment
            )
            text_w = t_right - t_left
            text_h = t_bottom - t_top

            if alignment == "left":
                draw_x = center_x - (box_width / 2.0) - t_left
            elif alignment == "right":
                draw_x = center_x + (box_width / 2.0) - text_w - t_left
            else:
                draw_x = center_x - (text_w / 2.0) - t_left
            draw_y = center_y - (text_h / 2.0) - t_top

            # Giữ chữ luôn nằm gọn trong biên trang truyện
            draw_x = max(2.0 - t_left, min(w_img - text_w - t_left - 2.0, draw_x))
            draw_y = max(2.0 - t_top, min(h_img - text_h - t_top - 2.0, draw_y))

            stroke_w = max(2, int(round(best_font_size * 0.14)))
            draw.multiline_text(
                (draw_x, draw_y),
                full_text,
                font=font,
                fill="black",
                spacing=best_line_spacing,
                align=alignment,
                stroke_width=stroke_w,
                stroke_fill="white",
            )

            # Đánh dấu đúng vùng chữ thực tế vừa vẽ (+6px đệm) để không chặn oan bóng thoại sát bên
            pad_occ = 6
            occ_x1 = max(0, int(draw_x + t_left - pad_occ))
            occ_y1 = max(0, int(draw_y + t_top - pad_occ))
            occ_x2 = min(w_img, int(draw_x + t_right + pad_occ))
            occ_y2 = min(h_img, int(draw_y + t_bottom + pad_occ))
            occupied_mask[occ_y1:occ_y2, occ_x1:occ_x2] = 255

        filename = os.path.basename(resolve_project_path(page.original_path))
        output_path = str(out_dir_path / f"final_{filename}")
        img.save(output_path, quality=95)
        print(f"✅ Đã xuất bản thành công tại: {output_path}")
        return output_path

    finally:
        db.close()


def process_comic_page(page_id: int, font_path: str = DEFAULT_FONT_PATH, use_lama_api: bool = False):
    """Hàm tổng hợp tạo mặt nạ thích ứng nền + tẩy chữ + dàn chữ cân đối tiếng Việt."""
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
