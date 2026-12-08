import os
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
    raw_candidates = []

    for r in results:
        for box in r.boxes:
            if int(box.cls[0]) == 1:  # Chỉ lấy text_bubble
                x1, y1, x2, y2 = map(int, box.xyxy[0])
                conf = float(box.conf[0]) if box.conf is not None else 1.0
                raw_candidates.append((x1, y1, x2, y2, conf))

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

    for x1, y1, x2, y2 in clean_bboxes:
        cropped_bubble = img.crop((x1, y1, x2, y2))
        japanese_text = mocr(cropped_bubble).strip()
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