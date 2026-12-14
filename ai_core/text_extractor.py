import os
import re
from pathlib import Path
from PIL import Image

# Tự động xác định thư mục gốc và đường dẫn trọng số YOLO (hỗ trợ override qua biến môi trường khi deploy Cloud)
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_YOLO_WEIGHTS = os.getenv("YOLO_WEIGHTS_PATH") or str(
    BASE_DIR / "models" / "yolo" / "manga_v14" / "weights" / "best.pt"
)

torch = None
YOLO = None
MangaOcr = None
_TORCH_PATCHED = False

# --- BIẾN TOÀN CỤC LƯU CACHE MODEL TRONG RAM/VRAM ---
_YOLO_MODEL = None
_MOCR_MODEL = None


def _ensure_ai_imports() -> None:
    """Lazy-load heavy AI libraries (torch, ultralytics, manga-ocr) only when OCR runs."""
    global torch, YOLO, MangaOcr, _TORCH_PATCHED

    if not _TORCH_PATCHED:
        try:
            import torch as _torch

            _original_load = _torch.load

            def patched_load(*args, **kwargs):
                kwargs["weights_only"] = False
                return _original_load(*args, **kwargs)

            _torch.load = patched_load
            torch = _torch
        except ImportError:
            torch = None
        _TORCH_PATCHED = True

    if YOLO is None:
        yolo_cfg_dir = BASE_DIR / "data" / ".ultralytics"
        yolo_cfg_dir.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("YOLO_CONFIG_DIR", str(yolo_cfg_dir))
        try:
            from ultralytics import YOLO as _YOLO

            YOLO = _YOLO
        except ImportError:
            YOLO = None

    if MangaOcr is None:
        try:
            from manga_ocr import MangaOcr as _MangaOcr

            MangaOcr = _MangaOcr
        except ImportError:
            MangaOcr = None


def get_ai_models(yolo_weight_path: str = DEFAULT_YOLO_WEIGHTS):
    """Chỉ tải YOLO và MangaOCR vào RAM/GPU đúng 1 lần duy nhất trong suốt phiên chạy."""
    global _YOLO_MODEL, _MOCR_MODEL

    _ensure_ai_imports()
    if YOLO is None or MangaOcr is None:
        raise RuntimeError(
            "Thiếu thư viện AI ('ultralytics' hoặc 'manga-ocr'). Vui lòng cài đặt đầy đủ trước khi chạy pipeline OCR."
        )

    if _YOLO_MODEL is None:
        print(f"⏳ [Init] Đang nạp mô hình YOLOv8 từ: {yolo_weight_path}...")
        _YOLO_MODEL = YOLO(yolo_weight_path)

    if _MOCR_MODEL is None:
        print("⏳ [Init] Đang nạp mô hình MangaOCR vào bộ nhớ...")
        try:
            _MOCR_MODEL = MangaOcr()
        except Exception:
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"
            _MOCR_MODEL = MangaOcr()

    return _YOLO_MODEL, _MOCR_MODEL


def _filter_overlapping_boxes(boxes_with_conf: list[tuple]) -> list[list[int]]:
    """
    Loại bỏ các bounding box bị trùng lặp hoặc nằm lọt lòng nhau (IoU / Containment).
    boxes_with_conf: danh sách [(x1, y1, x2, y2, conf), ...]
    """
    boxes_with_conf.sort(key=lambda b: b[4], reverse=True)
    kept_boxes = []

    for x1, y1, x2, y2, conf in boxes_with_conf:
        area_curr = max(1, (x2 - x1) * (y2 - y1))
        is_duplicate = False

        for kx1, ky1, kx2, ky2 in kept_boxes:
            ix1, iy1 = max(x1, kx1), max(y1, ky1)
            ix2, iy2 = min(x2, kx2), min(y2, ky2)
            inter_w, inter_h = max(0, ix2 - ix1), max(0, iy2 - iy1)
            inter_area = inter_w * inter_h

            if inter_area > 0:
                area_kept = max(1, (kx2 - kx1) * (ky2 - ky1))
                iou = inter_area / float(area_curr + area_kept - inter_area)
                containment = inter_area / float(min(area_curr, area_kept))

                # Nếu trùng nhau > 35% hoặc nằm đè bên trong nhau > 60% -> Bỏ qua box trùng
                if iou > 0.35 or containment > 0.60:
                    is_duplicate = True
                    break

        if not is_duplicate:
            kept_boxes.append([x1, y1, x2, y2])

    return kept_boxes


def _is_ellipsis_only(text: str) -> bool:
    stripped = text.strip()
    return not stripped or all(ch in ".．…・ー—~〜!！?？ " for ch in stripped)


def prepare_crop_for_ocr(pil_crop: Image.Image) -> Image.Image:
    """
    Tách sạch nhiễu tranh/tóc bên ngoài bóng thoại trắng, cắt sát (Tight-Crop) vào vùng mực chữ thực tế
    (+14px đệm trắng) và kéo tương phản cho ảnh chụp màn hình mờ để bộ mã hóa ViT 224x224 của MangaOCR
    đọc chính xác tối đa.
    """
    try:
        import cv2
        import numpy as np

        rgb = np.array(pil_crop.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        h, w = gray.shape[:2]
        if h < 16 or w < 16:
            return pil_crop

        _, wb = cv2.threshold(gray, 220, 255, cv2.THRESH_BINARY)
        num_l, labels, stats, _ = cv2.connectedComponentsWithStats(wb, connectivity=8)
        best_idx = -1
        best_score = 0.0
        # Ưu tiên vùng trắng bao quanh tâm bóng thoại (tránh chọn nhầm nền trắng bên ngoài viền bóng thoại!)
        cy, cx = h // 2, w // 2
        center_win = labels[max(0, cy - h // 5) : min(h, cy + h // 5 + 1), max(0, cx - w // 5) : min(w, cx + w // 5 + 1)]
        center_ids = set(int(v) for v in np.unique(center_win) if v > 0)

        for idx in range(1, num_l):
            bx, by, bw, bh, area = stats[idx]
            if area < (h * w * 0.14):
                continue
            if center_ids and idx not in center_ids:
                continue
            dist = np.hypot((bx + bw / 2.0) - (w / 2.0), (by + bh / 2.0) - (h / 2.0))
            score = area / (dist + 10.0)
            if score > best_score:
                best_score = score
                best_idx = idx

        if best_idx != -1:
            comp = np.uint8(labels == best_idx) * 255
            contours, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            hull = np.zeros_like(comp)
            cv2.drawContours(hull, contours, -1, 255, thickness=cv2.FILLED)
            hull_eroded = cv2.erode(hull, np.ones((2, 2), np.uint8), iterations=1)
            if np.count_nonzero(hull_eroded) >= (h * w * 0.08) and hull_eroded[cy, cx] > 0:
                clean_g = np.where(hull_eroded > 0, gray, 255).astype(np.uint8)
                if np.count_nonzero(clean_g < 185) >= 12:
                    ys, xs = np.where(clean_g < 220)
                    if xs.size >= 10:
                        pad = 14
                        y1 = max(0, int(ys.min()) - pad)
                        y2 = min(h, int(ys.max()) + pad + 1)
                        x1 = max(0, int(xs.min()) - pad)
                        x2 = min(w, int(xs.max()) + pad + 1)
                        if (x2 - x1) >= 14 and (y2 - y1) >= 14:
                            clean_g = clean_g[y1:y2, x1:x2]
                else:
                    clean_g = gray
            else:
                clean_g = gray
        else:
            clean_g = gray

        p2, p92 = float(np.percentile(clean_g, 2)), float(np.percentile(clean_g, 92))
        if p92 > 210.0 and p2 > 42.0 and (p92 - p2) > 20.0:
            clean_g = np.clip(
                (clean_g.astype(np.float32) - p2) * (255.0 / (p92 - p2)),
                0,
                255,
            ).astype(np.uint8)

        return Image.fromarray(clean_g).convert("RGB")
    except Exception:
        return pil_crop


def _is_blank_hallucination(text: str) -> bool:
    return _is_ellipsis_only(text) or text.strip() in ("そういえば、", "そういえば")


def _count_ja_chars(text: str) -> int:
    return sum(
        1
        for ch in text
        if (0x3040 <= ord(ch) <= 0x30FF) or (0x4E00 <= ord(ch) <= 0x9FFF) or (0x3400 <= ord(ch) <= 0x4DBF)
    )


def crop_bubble_exclusive(
    pil_img: Image.Image,
    target_bbox: list[int] | tuple[int, int, int, int],
    other_bboxes: list[list[int]] | None = None,
    pad_px: int = 3,
) -> Image.Image:
    """
    Cắt ảnh một bóng thoại để đưa vào MangaOCR, đồng thời tự động che trắng (Voronoi partition)
    phần chữ thuộc về bóng thoại lân cận khi 2 bóng thoại dính liền nhau (conjoined bubbles như ô 9 & 13, 11 & 18)
    có khung chữ nhật chồng lấn góc lên nhau -> triệt tiêu hiện tượng đọc và dịch lặp câu!
    """
    import numpy as np

    w_img, h_img = pil_img.size
    x1, y1, x2, y2 = map(int, target_bbox[:4])
    px1 = max(0, min(w_img - 1, x1 - pad_px))
    py1 = max(0, min(h_img - 1, y1 - pad_px))
    px2 = max(px1 + 1, min(w_img, x2 + pad_px))
    py2 = max(py1 + 1, min(h_img, y2 + pad_px))

    crop = pil_img.crop((px1, py1, px2, py2)).convert("RGB")
    if not other_bboxes:
        return crop

    arr = np.array(crop)
    cxi = (x1 + x2) / 2.0
    cyi = (y1 + y2) / 2.0
    rxi = max(8.0, (x2 - x1) / 2.0)
    ryi = max(8.0, (y2 - y1) / 2.0)

    modified = False
    for ob in other_bboxes:
        ox1, oy1, ox2, oy2 = map(int, ob[:4])
        if abs(ox1 - x1) + abs(oy1 - y1) + abs(ox2 - x2) + abs(oy2 - y2) <= 4:
            continue
        ix1 = max(px1, ox1)
        iy1 = max(py1, oy1)
        ix2 = min(px2, ox2)
        iy2 = min(py2, oy2)
        if ix2 <= ix1 or iy2 <= iy1:
            continue

        cxj = (ox1 + ox2) / 2.0
        cyj = (oy1 + oy2) / 2.0
        rxj = max(8.0, (ox2 - ox1) / 2.0)
        ryj = max(8.0, (oy2 - oy1) / 2.0)

        gx = np.arange(ix1, ix2, dtype=np.float32)[None, :]
        gy = np.arange(iy1, iy2, dtype=np.float32)[:, None]
        di = ((gx - cxi) / rxi) ** 2 + ((gy - cyi) / ryi) ** 2
        dj = ((gx - cxj) / rxj) ** 2 + ((gy - cyj) / ryj) ** 2
        # Lùi nhẹ ranh giới giao thoa (0.82) để cắt sạch rìa nét chữ của bóng bên cạnh lấn qua vùng chồng lấp
        belongs_to_other = (dj * 0.82) < di
        if np.any(belongs_to_other):
            sub = arr[iy1 - py1 : iy2 - py1, ix1 - px1 : ix2 - px1]
            sub[belongs_to_other] = 255
            modified = True

    return Image.fromarray(arr) if modified else crop


def deduplicate_overlapping_texts(
    items: list[tuple[list[int], str]],
) -> list[str]:
    """
    Hậu kiểm chống lặp câu cho các cặp bóng thoại dính liền nhau có bbox giao nhau:
    Nếu câu ngắn (hoặc đoạn đầu/cuối >= 4 chữ Nhật) bị đọc lặp vào bóng thoại dài hơn bên cạnh,
    tự động cắt bỏ phần bị tràn lặp đó.
    """
    texts = [t.strip() for _, t in items]
    n = len(items)
    for i in range(n):
        xi1, yi1, xi2, yi2 = items[i][0][:4]
        for j in range(i + 1, n):
            xj1, yj1, xj2, yj2 = items[j][0][:4]
            if min(xi2, xj2) <= max(xi1, xj1) - 6 or min(yi2, yj2) <= max(yi1, yj1) - 6:
                continue
            ti, tj = texts[i], texts[j]
            if not ti or not tj:
                continue
            # Sắp chỉ số long_idx / short_idx
            if len(ti) >= len(tj):
                l_idx, s_idx = i, j
            else:
                l_idx, s_idx = j, i
            t_long, t_short = texts[l_idx], texts[s_idx]
            if _count_ja_chars(t_short) >= 4 and t_short in t_long and _count_ja_chars(t_long) >= _count_ja_chars(t_short) + 2:
                trimmed = t_long.replace(t_short, "", 1).strip()
                if _count_ja_chars(trimmed) >= 2:
                    texts[l_idx] = trimmed
                    continue
            # Kiểm tra chồng lấp đuôi - đầu hoặc đầu - đuôi (>= 4 ký tự chữ Nhật)
            max_k = min(len(t_long), len(t_short))
            for k in range(max_k, 3, -1):
                if t_long.endswith(t_short[:k]) and _count_ja_chars(t_short[:k]) >= 4:
                    cand = t_long[:-k].strip()
                    if _count_ja_chars(cand) >= 2:
                        texts[l_idx] = cand
                        break
                if t_short.endswith(t_long[:k]) and _count_ja_chars(t_long[:k]) >= 4:
                    cand = t_long[k:].strip()
                    if _count_ja_chars(cand) >= 2:
                        texts[l_idx] = cand
                        break
            else:
                # Hậu kiểm mềm: Nếu sau dấu ngắt câu ('…', '．．．', '？', '！') ở cuối câu của 1 bóng
                # còn sót mảnh chữ vụn (>= 3 ký tự) mà >= 75% ký tự của mảnh đó nằm trong bóng kế bên giao nhau
                # (VD: 'え？いいけど．．．なん見た' giao với 'けどなんか見たいのあるの？') -> cắt sạch mảnh tràn!
                for idx_a, idx_b in ((i, j), (j, i)):
                    ta, tb = texts[idx_a], texts[idx_b]
                    m_tail = re.search(r"([…．.？！?!]+)\s*([^\s…．.？！?!]{2,10})$", ta)
                    if m_tail:
                        frag = m_tail.group(2)
                        ja_frag = [c for c in frag if _count_ja_chars(c) > 0]
                        if len(ja_frag) >= 3:
                            hit = sum(1 for c in ja_frag if c in tb)
                            if hit / float(len(ja_frag)) >= 0.75 and _count_ja_chars(ta[: m_tail.start(2)]) >= 2:
                                texts[idx_a] = ta[: m_tail.end(1)].strip()
    return texts


def run_smart_mocr(mocr, pil_crop: Image.Image) -> str:
    """
    Chạy MangaOCR kết hợp đối chiếu ảnh gốc và ảnh tách nền để không bao giờ bị ăn mất
    ký tự nằm sát viền bóng thoại (ví dụ chữ 'る' cuối câu '送ってってやる' hoặc 'て' trong 'アルカスって').
    """
    enhanced_crop = prepare_crop_for_ocr(pil_crop)
    enh_text = mocr(enhanced_crop).strip()
    if enhanced_crop is pil_crop:
        return enh_text

    raw_text = mocr(pil_crop).strip()
    if _is_blank_hallucination(enh_text) and not _is_blank_hallucination(raw_text):
        return raw_text
    if not _is_blank_hallucination(raw_text):
        enh_ja = _count_ja_chars(enh_text)
        raw_ja = _count_ja_chars(raw_text)
        # Nếu ảnh tách viền làm cụt mất 1-3 chữ sát mép bóng thoại so với ảnh gốc (nhưng cùng câu thoại)
        if raw_ja > enh_ja and (raw_ja - enh_ja) <= 4 and enh_ja >= 2:
            shared = sum(1 for ch in set(enh_text) if ch in raw_text)
            if shared >= max(2, int(len(set(enh_text)) * 0.65)):
                return raw_text
    return enh_text


def _contains_japanese_or_dialogue(text: str) -> bool:
    """Kiểm tra chuỗi OCR có chứa ký tự chữ Nhật (Hiragana/Katakana/Kanji) hoặc chữ cái/số hợp lệ."""
    for ch in text:
        code = ord(ch)
        if (
            0x3040 <= code <= 0x309F  # Hiragana
            or 0x30A0 <= code <= 0x30FF  # Katakana
            or 0x4E00 <= code <= 0x9FFF  # Kanji
            or 0x3400 <= code <= 0x4DBF
            or ch.isalnum()
        ):
            return True
    return False


def extract_manga_text(image_path: str, yolo_weight_path: str = DEFAULT_YOLO_WEIGHTS) -> list[dict]:
    """
    Nhận diện bóng thoại (class_id == 1) và trích xuất chữ tiếng Nhật.
    Hỗ trợ đa tỷ lệ cho cả trang đôi chuẩn, trang đơn lẻ, ảnh chụp màn hình và đoạn cắt nhỏ (1 khung / 1 bóng thoại).
    Trả về danh sách: [{"bbox": [x1, y1, x2, y2], "japanese_text": "..."}, ...]
    """
    yolo_model, mocr = get_ai_models(yolo_weight_path)

    img = Image.open(image_path).convert("RGB")
    w_img, h_img = img.size
    print(f"🔍 Đang quét YOLO + MangaOCR trên ảnh: {os.path.basename(image_path)} ({w_img}x{h_img})")

    results = yolo_model(img, conf=0.20, verbose=False)
    all_candidates = []

    for r in results:
        for box in r.boxes:
            if int(box.cls[0]) == 1:  # Chỉ lấy text_bubble
                x1, y1, x2, y2 = map(int, box.xyxy[0])
                conf = float(box.conf[0]) if box.conf is not None else 1.0
                all_candidates.append((x1, y1, x2, y2, conf))

    # Nếu là trang truyện đầy đủ có nhiều bóng thoại rõ ràng (>= 4 box conf >= 0.40),
    # tự động lọc bỏ các box nhiễu conf thấp (váy caro, tóc, khuôn mặt); còn đoạn cắt nhỏ vẫn giữ ngưỡng 0.20.
    high_conf_candidates = [b for b in all_candidates if b[4] >= 0.40]
    raw_candidates = high_conf_candidates if len(high_conf_candidates) >= 4 else all_candidates

    # Lượt 2 (Multi-Scale White Padding): Khi người dùng cắt 1 đoạn nhỏ trong trang khiến bóng thoại quá lớn sát mép
    if not raw_candidates:
        pad_x = max(120, int(w_img * 0.65))
        pad_y = max(120, int(h_img * 0.65))
        padded_canvas = Image.new("RGB", (w_img + pad_x * 2, h_img + pad_y * 2), (255, 255, 255))
        padded_canvas.paste(img, (pad_x, pad_y))
        padded_results = yolo_model(padded_canvas, conf=0.16, verbose=False)
        for r in padded_results:
            for box in r.boxes:
                if int(box.cls[0]) == 1:
                    px1, py1, px2, py2 = map(int, box.xyxy[0])
                    bx1 = max(0, px1 - pad_x)
                    by1 = max(0, py1 - pad_y)
                    bx2 = min(w_img, px2 - pad_x)
                    by2 = min(h_img, py2 - pad_y)
                    if bx2 - bx1 >= 16 and by2 - by1 >= 16:
                        conf = float(box.conf[0]) if box.conf is not None else 0.5
                        raw_candidates.append((bx1, by1, bx2, by2, conf))

    # LỌC SẠCH CÁC BOX TRÙNG NHAU TRƯỚC KHI CHẠY MANGA_OCR
    clean_bboxes = _filter_overlapping_boxes(raw_candidates)
    print(f"🧹 Đã lọc từ {len(raw_candidates)} box thô -> còn {len(clean_bboxes)} bóng thoại chuẩn.")

    # Lượt 3 (Single-Bubble Crop Fallback): Nếu cắt riêng đúng 1 ô chữ nhỏ mà YOLO không bắt viền bóng thoại,
    # tự động quét trực tiếp MangaOCR lên vùng trung tâm của ảnh cắt!
    if not clean_bboxes and max(w_img, h_img) <= 1400:
        margin_x = max(2, int(w_img * 0.03))
        margin_y = max(2, int(h_img * 0.03))
        if w_img - 2 * margin_x >= 16 and h_img - 2 * margin_y >= 16:
            direct_box = [margin_x, margin_y, w_img - margin_x, h_img - margin_y]
            direct_text = mocr(img.crop(tuple(direct_box))).strip()
            if direct_text and _contains_japanese_or_dialogue(direct_text):
                print(f"✨ [Fallback Crop OCR] Đọc trực tiếp đoạn cắt nhỏ -> {direct_text}")
                return [{"bbox": direct_box, "japanese_text": direct_text}]

    extracted_data = []
    seen_texts_nearby = []

    raw_extracted: list[tuple[list[int], str]] = []
    for x1, y1, x2, y2 in clean_bboxes:
        cropped_bubble = crop_bubble_exclusive(img, [x1, y1, x2, y2], clean_bboxes, pad_px=3)
        japanese_text = run_smart_mocr(mocr, cropped_bubble)
        if not japanese_text:
            continue
        raw_extracted.append(([x1, y1, x2, y2], japanese_text))

    deduped_texts = deduplicate_overlapping_texts(raw_extracted)

    for (x1, y1, x2, y2), japanese_text in zip((b for b, _ in raw_extracted), deduped_texts):
        if not japanese_text:
            continue

        # Chốt chặn phụ: Nếu 2 box nằm sát nhau mà đọc ra cùng 1 câu chữ Nhật giống hệt nhau thì bỏ qua
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        is_same_text_nearby = False
        for prev_text, pcx, pcy in seen_texts_nearby:
            if japanese_text == prev_text and len(japanese_text) > 4:
                if abs(cx - pcx) < 180 and abs(cy - pcy) < 180:
                    is_same_text_nearby = True
                    break
        if is_same_text_nearby:
            continue

        seen_texts_nearby.append((japanese_text, cx, cy))
        bubble_info = {
            "bbox": [x1, y1, x2, y2],
            "japanese_text": japanese_text
        }
        extracted_data.append(bubble_info)
        print(f"  + Bbox {bubble_info['bbox']} -> {japanese_text}")

    # Sắp xếp thứ tự bóng thoại theo chuẩn đọc Manga (Từ phải sang trái, từ trên xuống dưới)
    extracted_data.sort(key=lambda item: (item["bbox"][1] // 100, -item["bbox"][0]))
    return extracted_data