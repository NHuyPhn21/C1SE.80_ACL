import html
import os
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

from backend.database import SessionLocal
from backend.models import TextRegion

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

VI_KINSHIP_PRONOUNS = {
    "anh", "chị", "em", "con", "cháu", "bố", "ba", "mẹ", "má",
    "ông", "bà", "cô", "chú", "bác", "thầy", "huynh", "đệ",
    "tỷ", "muội", "ta", "ngươi", "chàng", "nàng",
}
VI_GENERIC_PEER_PRONOUNS = {"tớ", "cậu", "bạn", "tôi"}

JA_FIRST_PERSON_STEMS = (
    "オレ", "俺", "おれ", "僕", "ぼく", "ボク",
    "私", "わたし", "ワタシ", "あたし", "アタシ",
    "うち", "ウチ", "わし", "拙者", "吾輩",
)
JA_SECOND_PERSON_STEMS = (
    "あんた", "アンタ", "あなた", "お前", "おまえ",
    "君", "きみ", "キミ", "貴様", "てめえ",
    "おねーちゃん", "お姉ちゃん", "姉ちゃん", "ねえちゃん",
    "お兄ちゃん", "おにいちゃん", "兄ちゃん", "にいちゃん",
)


def _safe_log(message: str) -> None:
    """Keep worker logs usable on Windows consoles with legacy encodings."""
    print(message.encode("ascii", "backslashreplace").decode("ascii"))


def _valid_translation(value: object) -> bool:
    text = str(value).strip()
    return bool(text and text not in {"...", "…", "N/A", "null"})


def _gemini_client(api_key: str | None = None):
    """Create Gemini client with provided API key. Key MUST be provided."""
    if not api_key:
        return None

    api_key = api_key.strip()
    if not api_key:
        return None

    return (
        genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=120000),
        )
        if (genai and types)
        else None
    )


def _deepl_client(api_key: str | None = None):
    """Create DeepL client with provided API key."""
    if not api_key:
        return None

    api_key = api_key.strip()
    if not api_key:
        return None

    try:
        import deepl
        return deepl.Translator(api_key)
    except ImportError:
        return None


def _run_with_timeout(function, timeout_seconds: int):
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(function)
    try:
        return future.result(timeout=timeout_seconds)
    except FutureTimeoutError as exc:
        future.cancel()
        raise TimeoutError(
            f"Translation provider timed out after {timeout_seconds} seconds"
        ) from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _extract_pronoun_register(
    glossary_pairs: list[tuple[str, str]],
) -> dict[str, object]:
    """
    Phân tích Custom Glossary để phát hiện hệ thống xưng hô tiếng Việt của dự án
    (ví dụ: chị ↔ em, anh ↔ em, bố/mẹ ↔ con) nhằm ngăn câu tiếng Nhật khuyết chủ ngữ
    bị dịch lệch sang đại từ mặc định 'cậu / tớ / tôi / bạn'.
    """
    active_kinship: list[str] = []
    explicit_generic: set[str] = set()
    self_pronouns: dict[str, str] = {}
    addr_pronouns: dict[str, str] = {}

    for src, dst in glossary_pairs:
        src_clean = src.strip()
        dst_clean = dst.strip().lower()
        tokens = re.findall(r"[a-zA-ZÀ-ỹ]+", dst_clean)
        for tok in tokens:
            if tok in VI_KINSHIP_PRONOUNS and tok not in active_kinship:
                active_kinship.append(tok)
            if tok in VI_GENERIC_PEER_PRONOUNS or tok == "mình":
                explicit_generic.add(tok)

        matched_kin = next((t for t in tokens if t in VI_KINSHIP_PRONOUNS), None)
        if matched_kin:
            if any(stem in src_clean for stem in JA_FIRST_PERSON_STEMS):
                self_pronouns[src_clean] = matched_kin
            if any(stem in src_clean for stem in JA_SECOND_PERSON_STEMS):
                addr_pronouns[src_clean] = matched_kin

    disallowed = sorted(VI_GENERIC_PEER_PRONOUNS - explicit_generic)
    has_register = bool(active_kinship and disallowed)
    return {
        "has_register": has_register,
        "active_kinship": active_kinship,
        "disallowed_defaults": disallowed,
        "allow_minh": "mình" in explicit_generic,
        "self_pronouns": self_pronouns,
        "addr_pronouns": addr_pronouns,
    }


def _contains_leaked_generic_pronoun(
    translated_map: dict[str, str],
    pronoun_info: dict[str, object],
) -> bool:
    """Kiểm tra xem bản dịch nháp có bị lọt 'tớ / cậu / bạn / tôi / mình' trái với Glossary không."""
    if not pronoun_info.get("has_register"):
        return False

    disallowed = list(pronoun_info.get("disallowed_defaults", []))
    pattern_words = [re.escape(w) for w in disallowed]
    regex = re.compile(r"\b(" + "|".join(pattern_words) + r")\b", flags=re.IGNORECASE) if pattern_words else None

    for text in translated_map.values():
        if not text:
            continue
        if regex and regex.search(text):
            return True
        if not pronoun_info.get("allow_minh"):
            # Phát hiện 'mình' đóng vai trò đại từ xưng hô (bỏ qua 'một mình', 'tự mình', 'chứng minh'...)
            scrubbed = re.sub(
                r"\b(một|tự|riêng|chính)\s+mình\b",
                "",
                text,
                flags=re.IGNORECASE,
            )
            if re.search(r"\bmình\b", scrubbed, flags=re.IGNORECASE):
                return True
    # Nếu chỉ lọt câu 'cho con / của con' trong ngữ cảnh anh/chị ↔ em thì cũng kích hoạt hậu kiểm
    if "con" not in pronoun_info.get("active_kinship", []):
        for text in translated_map.values():
            if text and re.search(r"\b(cho|của|với)\s+con\b", text, flags=re.IGNORECASE):
                return True
    return False


def _build_pronoun_prompt_rules(pronoun_info: dict[str, object]) -> str:
    """Sinh chỉ dẫn ngữ cảnh xưng hô cho câu tiếng Nhật khuyết chủ ngữ."""
    if not pronoun_info.get("has_register"):
        return ""
    kin_list = ", ".join(f"'{p}'" for p in pronoun_info["active_kinship"])
    ban_words = list(pronoun_info["disallowed_defaults"])
    if not pronoun_info.get("allow_minh"):
        ban_words.append("mình")
    ban_list = ", ".join(f"'{w}'" for w in ban_words)
    return (
        f"\nCRITICAL PRONOUN & ZERO-SUBJECT CONSISTENCY:\n"
        f"- Characters on this page address each other using the Glossary pronoun register ({kin_list}).\n"
        f"- Japanese frequently omits subjects/objects (zero-pronoun clauses or split bubbles). "
        f"Infer who is speaking each bubble from speech style (e.g. オレ/僕 vs あたし/あんた/おねーちゃん, "
        f"benefactive verbs like ～てやる/～てくれる, and adjacent continuation bubbles).\n"
        f"- NEVER default omitted pronouns to {ban_list} in dialogue between these characters; "
        f"always use the consistent Glossary pronouns ({kin_list}).\n"
    )


def _match_case(replacement: str, original: str) -> str:
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def _replace_word_preserve_case(text: str, target_word: str, replacement: str) -> str:
    pattern = re.compile(rf"\b{re.escape(target_word)}\b", flags=re.IGNORECASE)
    return pattern.sub(lambda m: _match_case(replacement, m.group(0)), text)


def _deterministic_pronoun_harmonize(
    ja_dict: dict[str, str],
    translated_map: dict[str, str],
    pronoun_info: dict[str, object],
) -> dict[str, str]:
    """
    Lớp hậu kiểm ngôn ngữ tất định (chạy cả khi không có Gemini hoặc sau Gemini):
    Đồng bộ đại từ bị lọt ('tớ / cậu / tôi / bạn') trong cùng bóng thoại hoặc bóng thoại nối tiếp
    dựa trên cặp xưng hô của Custom Glossary (ví dụ: chị ↔ em, anh ↔ em).
    """
    if not pronoun_info.get("has_register") or not translated_map:
        return translated_map

    kinship: list[str] = list(pronoun_info.get("active_kinship", []))
    # Xác định cặp xưng hô 2 chiều phổ biến nhất từ Glossary
    pair_older = next((p for p in ("chị", "anh", "cô", "chú", "bố", "mẹ", "ông", "bà", "thầy") if p in kinship), None)
    pair_younger = next((p for p in ("em", "con", "cháu") if p in kinship), None)
    if not (pair_older and pair_younger):
        return translated_map

    self_map: dict[str, str] = dict(pronoun_info.get("self_pronouns", {}))
    younger_ja_markers = [k for k, v in self_map.items() if v == pair_younger] or ["オレ", "俺", "僕", "ぼく"]
    older_ja_markers = [k for k, v in self_map.items() if v == pair_older] or ["あたし", "私", "あんた"]

    result: dict[str, str] = {}
    prev_speaker: str | None = None

    for key, vi_text in translated_map.items():
        if not vi_text:
            result[key] = vi_text
            continue

        ja_src = ja_dict.get(key, "")
        low_vi = vi_text.lower()

        # Suy luận người đang nói bóng thoại này: pair_younger ('em') hay pair_older ('chị'/'anh')
        uses_ore = any(k in ("オレ", "俺", "おれ", "僕", "ぼく") for k in younger_ja_markers)
        speaker: str | None = None
        if (
            any(m in ja_src for m in younger_ja_markers)
            or any(addr in ja_src for addr in ("おねーちゃん", "お姉ちゃん", "姉ちゃん", "お兄ちゃん", "兄ちゃん"))
            or (uses_ore and any(cue in ja_src for cue in ("てやる", "てってや", "ねーよ", "ねえよ", "だもん")))
        ):
            speaker = pair_younger
        elif any(m in ja_src for m in older_ja_markers) or any(cue in ja_src for cue in ("あんた", "おいでよ")):
            speaker = pair_older
        elif re.search(rf"\b{re.escape(pair_younger)}\s+(sẽ|định|muốn|nghĩ|biết|thấy|nhận)\b", low_vi):
            speaker = pair_younger
        elif re.search(rf"\bnhà\s+{re.escape(pair_older)}\b", low_vi) and "あたし" in ja_src:
            speaker = pair_older
        elif any(cue in ja_src for cue in ("どーも", "どうも", "ありがと", "サンキュ")) and prev_speaker is not None:
            # Câu cảm ơn đáp lại ngay sau hành động giúp đỡ của người trước -> đổi luân phiên người nói!
            speaker = pair_older if prev_speaker == pair_younger else pair_younger
        elif any(cue in ja_src for cue in ("教えて", "そうだっけ", "覚えてない")):
            # Câu hỏi / đáp ngắn không có 'オレ' của nhân vật lớn hỏi lại
            speaker = pair_older
        elif prev_speaker is not None and len(ja_src) <= 28:
            speaker = prev_speaker

        if speaker is None:
            # Mặc định theo đại từ xuất hiện sẵn trong câu dịch
            has_y = bool(re.search(rf"\b{re.escape(pair_younger)}\b", low_vi))
            has_o = bool(re.search(rf"\b{re.escape(pair_older)}\b", low_vi))
            if has_y and not has_o:
                speaker = pair_younger
            elif has_o and not has_y:
                speaker = pair_older
            else:
                speaker = prev_speaker or pair_younger

        listener = pair_older if speaker == pair_younger else pair_younger
        fixed = vi_text

        for self_default in ("tớ", "tôi"):
            if self_default in pronoun_info["disallowed_defaults"]:
                fixed = _replace_word_preserve_case(fixed, self_default, speaker)
        for other_default in ("cậu", "bạn"):
            if other_default in pronoun_info["disallowed_defaults"]:
                fixed = _replace_word_preserve_case(fixed, other_default, listener)

        # Khi Glossary chỉ là anh/chị ↔ em (không có 'con'), DeepL hay dịch nhầm thành 'cho con'
        # nếu câu có nhắc 'お父さん / お母さん' (Bố / Mẹ)
        if "con" not in kinship and pair_younger == "em" and pair_older in ("chị", "anh"):
            fixed = re.sub(
                r"\b(cho|của|với)\s+con\b",
                lambda m: f"{m.group(1)} {_match_case('em', m.group(0).split()[-1])}",
                fixed,
                flags=re.IGNORECASE,
            )

        if not pronoun_info.get("allow_minh"):
            # Chỉ thay 'mình' khi đứng độc lập làm chủ ngữ đầu mệnh đề (không chạm 'một mình', 'tự mình')
            fixed = re.sub(
                r"(^|[.!?…]\s+)(Mình|mình)\b",
                lambda m: m.group(1) + _match_case(speaker, m.group(2)),
                fixed,
            )

        result[key] = fixed
        prev_speaker = speaker

    return result


def _refine_pronouns_with_gemini(
    ja_dict: dict[str, str],
    deepl_draft: dict[str, str],
    glossary_pairs: list[tuple[str, str]],
    pronoun_info: dict[str, object],
    gemini_key: str,
    candidate_models: list[str],
) -> dict[str, str] | None:
    """
    Dùng Gemini đọc toàn bộ ngữ cảnh hội thoại trên trang để hiệu đính lại các câu
    khuyết chủ ngữ tiếng Nhật mà DeepL dịch nhầm sang 'tớ / cậu / bạn / tôi'.
    """
    client = _gemini_client(gemini_key)
    if not client:
        return None

    glossary_lines = "\n".join(f"- {src} -> {dst}" for src, dst in glossary_pairs)
    pronoun_rules = _build_pronoun_prompt_rules(pronoun_info)

    combined_payload = {
        k: {
            "ja": ja_dict.get(k, ""),
            "draft_vi": deepl_draft.get(k, ""),
        }
        for k in ja_dict
    }

    refine_prompt = (
        "You are a senior Vietnamese manga editor polishing a machine-translated manga page.\n"
        "Review the Japanese source ('ja') and DeepL draft ('draft_vi') for ALL bubbles on this page together.\n"
        f"\nMandatory Custom Glossary (MUST keep exact Vietnamese terms):\n{glossary_lines}\n"
        f"{pronoun_rules}"
        "Editing instructions:\n"
        "1. Fix inconsistent pronouns ('tớ', 'cậu', 'mình', 'bạn', 'tôi') and any reversed who-does-what-for-whom "
        "(such as ～てやる / ～てくれる in omitted-subject Japanese) so every bubble fits the exact speaker in the conversation.\n"
        "2. Preserve all Mandatory Custom Glossary terms accurately (note: distinguish different Kanji like 子ぐま = chú gấu con vs 小ぐま座 = Chòm sao Tiểu Hùng).\n"
        "3. Keep lines concise and natural for manga speech bubbles.\n"
        "4. Return ONLY a valid JSON object mapping each exact bubble ID key to its final Vietnamese string.\n\n"
        f"Page bubbles:\n{json.dumps(combined_payload, ensure_ascii=False, indent=2)}"
    )

    for model_name in candidate_models:
        try:
            _safe_log(f"  ✨ Refining page pronoun consistency via Gemini [{model_name}]...")
            response = _run_with_timeout(
                lambda m=model_name: client.models.generate_content(
                    model=m,
                    contents=refine_prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.15,
                        max_output_tokens=4096,
                    ),
                ),
                25,
            )
            response_text = (response.text or "").strip()
            if response_text.startswith("```"):
                response_text = (
                    response_text.removeprefix("```json")
                    .removeprefix("```")
                    .removesuffix("```")
                    .strip()
                )
            parsed = json.loads(response_text)
            if isinstance(parsed, dict):
                merged: dict[str, str] = {}
                for k in ja_dict:
                    cand = parsed.get(k)
                    if _valid_translation(cand):
                        merged[k] = _restore_deepl_glossary_xml(str(cand).strip(), glossary_pairs)
                    elif k in deepl_draft:
                        merged[k] = deepl_draft[k]
                if merged:
                    _safe_log(f"  ✓ Gemini pronoun refinement succeeded for {len(merged)} regions!")
                    return merged
        except Exception as exc:
            _safe_log(f"  ⚠️ Gemini pronoun refinement [{model_name}] skipped: {str(exc)[:120]}")
    return None


_MANGA_COLLOQUIAL_RULES: list[tuple[re.Pattern[str], str]] = [
    # Lời cảm ơn rút gọn khẩu ngữ: 'そりゃどーも' -> 'それはどうもありがとう'
    (re.compile(r"そりゃ[・…\s]*ど[ーう]も"), "それはどうもありがとう"),
    # Khẩu ngữ rút âm '～ねー / ～ねえ' -> '～ない' mà DeepL hay bỏ sót
    (re.compile(r"いらね[ーえ]"), "いらない"),
    (re.compile(r"(知|し)らね[ーえ]"), "知らない"),
    (re.compile(r"わかんね[ーえ]"), "わからない"),
    (re.compile(r"ちげ[ーえ]"), "違う"),
    (re.compile(r"すげ[ーえ]"), "すごい"),
    (re.compile(r"うるせ[ーえ]"), "うるさい"),
    # Động từ làm giúp thân mật '送ってってやる' (kể cả khi cụt chữ 'る' cuối ở OCR cũ) -> '送っていってあげる'
    (re.compile(r"送ってってや(る|$)"), "送っていってあげる"),
    (re.compile(r"ってってやる"), "っていってあげる"),
    (re.compile(r"てってやる"), "ていってあげる"),
    # Liên từ chuyển ý khẩu ngữ đầu câu
    (re.compile(r"^ほんじゃ"), "それでは"),
]


def _normalize_manga_colloquial_ja(text: str) -> str:
    """Chuẩn hóa nhẹ các từ lóng / nuốt âm đặc trưng của Manga Nhật sang dạng DeepL hiểu chính xác nhất."""
    if not text:
        return text
    out = text
    for pat, repl in _MANGA_COLLOQUIAL_RULES:
        out = pat.sub(repl, out)
    return out


def _prepare_deepl_glossary_xml(
    text: str,
    sorted_entries: list[tuple[str, str]],
) -> tuple[str, bool]:
    """
    Áp dụng từ điển thuật ngữ (Custom Glossary) trực tiếp cho DeepL JA -> VI bằng thẻ XML <keep>:
    - Khớp ưu tiên cụm từ dài nhất trước (ví dụ '大先生' trước '先生') trong 1 lượt quét duy nhất.
    - Bọc bản dịch chuẩn tiếng Việt trong <keep>...</keep> với ignore_tags=['keep'] để DeepL giữ nguyên
      100% thuật ngữ của dự án nhưng vẫn dịch mượt ngữ pháp tiếng Nhật xung quanh.
    """
    if not sorted_entries or not text:
        return _normalize_manga_colloquial_ja(text), False

    pattern = re.compile(
        "|".join(re.escape(src) for src, _ in sorted_entries if src)
    )
    lookup = {src: dst for src, dst in sorted_entries if src}

    pos = 0
    parts: list[str] = []
    matched_any = False

    for match in pattern.finditer(text):
        start, end = match.span()
        if start > pos:
            seg = _normalize_manga_colloquial_ja(text[pos:start])
            parts.append(html.escape(seg, quote=False))
        target_val = html.escape(lookup[match.group(0)], quote=False)
        parts.append(f"<keep>{target_val}</keep>")
        matched_any = True
        pos = end

    if not matched_any:
        return _normalize_manga_colloquial_ja(text), False

    if pos < len(text):
        seg = _normalize_manga_colloquial_ja(text[pos:])
        parts.append(html.escape(seg, quote=False))

    xml_text = "".join(parts)
    # Tách nhẹ 2 thẻ <keep> đứng liền kề trong tiếng Nhật (VD: ルフィ先生 -> Luffy Tiên sinh)
    xml_text = xml_text.replace("</keep><keep>", "</keep> <keep>")
    return xml_text, True


def _restore_deepl_glossary_xml(
    translated_text: str,
    sorted_entries: list[tuple[str, str]],
) -> str:
    """Gỡ thẻ <keep>...</keep>, giải mã thực thể XML và chuẩn hóa khoảng trắng quanh thuật ngữ."""
    if not translated_text:
        return ""

    # Đảm bảo không dính chữ giữa từ tiếng Việt và thẻ <keep>...</keep>
    cleaned = re.sub(r"(\w)<keep>", r"\1 <keep>", translated_text)
    cleaned = re.sub(r"</keep>(\w)", r"</keep> \1", cleaned)
    cleaned = cleaned.replace("<keep>", "").replace("</keep>", "")
    cleaned = html.unescape(cleaned)

    # Hậu kiểm: nếu còn sót từ gốc chưa dịch thì thay thế nốt bằng thuật ngữ đích
    for src, dst in sorted_entries:
        if src and src in cleaned:
            cleaned = cleaned.replace(src, dst)

    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    cleaned = re.sub(r"\s+([,.;:!?…~]+)", r"\1", cleaned)
    # Viết hoa chữ cái đầu câu hoặc ngay sau dấu chấm hỏi / chấm than (VD: 'về rồi à? chị' -> 'về rồi à? Chị')
    cleaned = re.sub(
        r"(^|[.!?]\s+)([a-zà-ỹ])",
        lambda m: m.group(1) + m.group(2).upper(),
        cleaned,
    )
    return cleaned


def _build_deepl_context(
    ja_dict: dict[str, str],
    sorted_entries: list[tuple[str, str]],
    pronoun_info: dict[str, object] | None = None,
) -> str:
    """Tạo ngữ cảnh toàn trang + bảng thuật ngữ truyền qua tham số context miễn phí của DeepL."""
    parts: list[str] = []
    if sorted_entries:
        glossary_hint = "; ".join(f"{src} = {dst}" for src, dst in sorted_entries[:30])
        parts.append(f"Project glossary: {glossary_hint}.")
    if pronoun_info and pronoun_info.get("has_register"):
        kin = "/".join(pronoun_info["active_kinship"])
        parts.append(f"Vietnamese pronoun register between speakers: {kin} (do not use cậu/tớ).")
    dialogue_lines = [txt.strip() for txt in ja_dict.values() if txt and txt.strip()]
    if dialogue_lines:
        parts.append("Page dialogue: " + " | ".join(dialogue_lines[:25]))
    return " ".join(parts)[:1800]


def translate_batch_dict(
    ja_dict: dict[str, str],
    api_key: str | None = None,
    project_id: int | None = None,
) -> dict[str, str]:
    """
    Dịch toàn bộ bóng thoại 1 trang qua DeepL (ưu tiên) kết hợp đồng bộ ngữ cảnh xưng hô
    toàn trang (Gemini + hậu kiểm ngôn ngữ) hoặc Gemini (dự phòng),
    áp dụng đồng nhất Custom Glossary của dự án cho cả 2 nhà cung cấp.
    """
    if not ja_dict:
        return {}

    # Load API keys & project glossary from database
    gemini_key = None
    deepl_key = None
    glossary_pairs: list[tuple[str, str]] = []

    if project_id:
        try:
            from services.settings_service import SettingsService
            settings = SettingsService()

            deepl_key = settings.load_api_key_for_pipeline(project_id, provider="deepl")
            if deepl_key:
                _safe_log(f"✓ Loaded custom DeepL API key from database for project {project_id}")

            gemini_key = settings.load_api_key_for_pipeline(project_id, provider="gemini")
            if gemini_key:
                _safe_log(f"✓ Loaded custom Gemini API key from database for project {project_id}")

            entries = settings.list_glossary(project_id)
            if entries:
                glossary_pairs = sorted(
                    [(e.source_term.strip(), e.target_term.strip()) for e in entries if e.source_term.strip()],
                    key=lambda pair: len(pair[0]),
                    reverse=True,
                )
        except Exception as e:
            _safe_log(f"❌ ERROR: Failed to load project settings from database: {e}")
            return {}

    # Fallback to system default DEEPL_API_KEY / GEMINI_API_KEY env vars if project has no custom key
    if not deepl_key:
        env_deepl_key = os.getenv("DEEPL_API_KEY", "").strip()
        if env_deepl_key and not env_deepl_key.lower().startswith(("your_", "replace_", "<")):
            deepl_key = env_deepl_key
    if api_key and not gemini_key:
        gemini_key = api_key
    if not gemini_key:
        env_gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        if env_gemini_key and not env_gemini_key.lower().startswith(("your_", "replace_", "<")):
            gemini_key = env_gemini_key

    pronoun_info = _extract_pronoun_register(glossary_pairs)
    pronoun_rules = _build_pronoun_prompt_rules(pronoun_info)

    glossary_rules = ""
    if glossary_pairs:
        lines = "\n".join(f"- {src} -> {dst}" for src, dst in glossary_pairs)
        glossary_rules = f"\nMandatory Custom Glossary (always use these exact Vietnamese terms):\n{lines}\n"

    prompt = (
        "You are a professional manga translator. Translate the following Japanese dialogue "
        "to Vietnamese naturally, concisely, emotionally, and with consistent pronouns across the page.\n"
        f"{glossary_rules}"
        f"{pronoun_rules}"
        "CRITICAL: Return ONLY a valid JSON object with EXACT same keys (IDs) as input, "
        "values are Vietnamese translations. No markdown, no extra text.\n\n"
        f"Input data:\n{json.dumps(ja_dict, ensure_ascii=False, indent=2)}"
    )

    configured_model = os.getenv("GEMINI_MODEL", "").strip()
    candidate_models = list(dict.fromkeys(
        model for model in (
            configured_model,
            "gemini-2.5-flash",
            "gemini-2.0-flash",
            "gemini-flash-latest",
        )
        if model
    ))

    # === TRY DEEPL FIRST (Batch + Custom Glossary XML <keep> + Full-Page Context) ===
    if deepl_key:
        _safe_log(
            f"→ Sending {len(ja_dict)} regions to DeepL "
            f"(glossary terms: {len(glossary_pairs)})..."
        )
        deepl_client = _deepl_client(deepl_key)
        if deepl_client:
            try:
                valid_items: list[tuple[str, str, str, bool]] = []
                any_xml_glossary = False
                for key, source_text in ja_dict.items():
                    clean_src = source_text.strip()
                    if not clean_src:
                        continue
                    prepared_text, used_xml = _prepare_deepl_glossary_xml(clean_src, glossary_pairs)
                    if used_xml:
                        any_xml_glossary = True
                    valid_items.append((key, clean_src, prepared_text, used_xml))

                translated: dict[str, str] = {}
                if valid_items:
                    page_context = _build_deepl_context(ja_dict, glossary_pairs, pronoun_info)
                    # Nếu có ít nhất 1 câu khớp Glossary, chuẩn hóa toàn lô sang XML để gộp 1 request duy nhất
                    batch_payload = [
                        (
                            item_prepared
                            if item_xml
                            else (
                                html.escape(_normalize_manga_colloquial_ja(item_src), quote=False)
                                if any_xml_glossary
                                else _normalize_manga_colloquial_ja(item_src)
                            )
                        )
                        for _, item_src, item_prepared, item_xml in valid_items
                    ]
                    deepl_kwargs: dict[str, object] = {
                        "source_lang": "JA",
                        "target_lang": "VI",
                    }
                    if page_context:
                        deepl_kwargs["context"] = page_context
                    if any_xml_glossary:
                        deepl_kwargs["tag_handling"] = "xml"
                        deepl_kwargs["ignore_tags"] = ["keep"]
                        deepl_kwargs["non_splitting_tags"] = ["keep"]

                    try:
                        batch_results = deepl_client.translate_text(batch_payload, **deepl_kwargs)
                        if not isinstance(batch_results, list):
                            batch_results = [batch_results]
                        for (key, _, _, _), res_obj in zip(valid_items, batch_results):
                            raw_out = (res_obj.text or "").strip() if res_obj else ""
                            if raw_out:
                                translated[key] = _restore_deepl_glossary_xml(raw_out, glossary_pairs)
                    except Exception as batch_exc:
                        _safe_log(f"  ↻ DeepL batch fallback to per-region ({str(batch_exc)[:80]})")
                        for key, clean_src, prepared_text, used_xml in valid_items:
                            try:
                                single_kwargs: dict[str, object] = {
                                    "source_lang": "JA",
                                    "target_lang": "VI",
                                }
                                if used_xml:
                                    single_kwargs["tag_handling"] = "xml"
                                    single_kwargs["ignore_tags"] = ["keep"]
                                    single_kwargs["non_splitting_tags"] = ["keep"]
                                res_single = deepl_client.translate_text(
                                    prepared_text if used_xml else clean_src,
                                    **single_kwargs,
                                )
                                if res_single and res_single.text:
                                    translated[key] = _restore_deepl_glossary_xml(
                                        res_single.text.strip(), glossary_pairs
                                    )
                            except Exception as item_exc:
                                _safe_log(f"  ✗ ID {key}: {str(item_exc)[:80]}")

                if translated:
                    # Nếu Glossary có quy định hệ xưng hô (VD: chị ↔ em) mà DeepL vẫn chèn đại từ mặc định
                    # ('tớ / cậu / bạn / tôi') ở các câu tiếng Nhật khuyết chủ ngữ -> đồng bộ lại toàn trang!
                    if _contains_leaked_generic_pronoun(translated, pronoun_info):
                        _safe_log(
                            "  ↻ Detected omitted-subject generic pronouns in DeepL output; "
                            "harmonizing with Glossary pronoun register..."
                        )
                        if gemini_key:
                            refined = _refine_pronouns_with_gemini(
                                ja_dict,
                                translated,
                                glossary_pairs,
                                pronoun_info,
                                gemini_key,
                                candidate_models,
                            )
                            if refined:
                                translated = refined
                        if _contains_leaked_generic_pronoun(translated, pronoun_info):
                            translated = _deterministic_pronoun_harmonize(
                                ja_dict, translated, pronoun_info
                            )

                if len(translated) == len(ja_dict):
                    _safe_log(f"✓ DeepL translated all {len(translated)} regions successfully!")
                    return translated
                elif translated:
                    _safe_log(f"✓ DeepL partial: {len(translated)}/{len(ja_dict)} translated")
                    return translated
                else:
                    _safe_log("⚠️ DeepL returned no valid translations")
            except Exception as e:
                _safe_log(f"⚠️ DeepL error: {str(e)[:300]}")
        else:
            _safe_log("⚠️ DeepL client unavailable")
    else:
        _safe_log("⚠️ No DeepL API key found, trying Gemini...")

    # === TRY GEMINI FALLBACK ===
    if gemini_key:
        client = _gemini_client(gemini_key)
        if client:
            for model_name in candidate_models:
                _safe_log(f"→ Sending {len(ja_dict)} regions to Gemini [{model_name}]...")
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.3,
                            max_output_tokens=8192,
                        ),
                    )
                    response_text = (response.text or "").strip()
                    _safe_log(f"  Raw response length: {len(response_text)} chars")

                    if response_text.startswith("```"):
                        response_text = response_text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()

                    parsed = json.loads(response_text)
                    if isinstance(parsed, dict):
                        translations = {}
                        for key in ja_dict:
                            if key in parsed and _valid_translation(parsed[key]):
                                translations[key] = str(parsed[key]).strip()

                        if translations and _contains_leaked_generic_pronoun(translations, pronoun_info):
                            translations = _deterministic_pronoun_harmonize(
                                ja_dict, translations, pronoun_info
                            )

                        if len(translations) == len(ja_dict):
                            _safe_log(f"✓ Gemini translated {len(translations)} regions successfully!")
                            return translations
                        elif translations:
                            _safe_log(f"✓ Gemini partial: {len(translations)}/{len(ja_dict)} translated")
                            return translations
                        else:
                            _safe_log("⚠️ Gemini returned no valid translations")
                    else:
                        _safe_log("⚠️ Gemini response is not a dict")
                except Exception as e:
                    err_str = str(e)
                    _safe_log(f"⚠️ Gemini [{model_name}] error: {err_str[:200]}")
        else:
            _safe_log("⚠️ Gemini client unavailable")
    else:
        _safe_log("⚠️ No Gemini API key found")

    _safe_log("❌ All translation providers failed")
    return {}


def translate_manga_text(
    page_id: int = None,
    batch_size: int = 1000,  # Gộp tất cả câu trong 1 request
    project_id: int | None = None,
):
    """
    Quét các bóng thoại chưa dịch trong SQLite và dịch theo từng lô (Batch).
    - Nếu truyền vào page_id: Chỉ dịch các bóng thoại của trang đó (dùng cho Pipeline).
    - Nếu không truyền page_id: Dịch toàn bộ các bóng thoại còn trống trong DB.
    """
    db = SessionLocal()
    try:
        query = db.query(TextRegion).filter(
            (TextRegion.translated_text == None) | (TextRegion.translated_text == "")
        )
        if page_id is not None:
            query = query.filter(TextRegion.page_id == page_id)

        regions = query.all()

        # Lọc các vùng thực sự có chữ tiếng Nhật
        valid_regions = [
            r for r in regions
            if r.original_text and r.original_text.strip()
        ]

        if not valid_regions:
            _safe_log("✅ Tất cả các bóng thoại đều đã có bản dịch!")
            return True

        _safe_log(f"🚀 Bắt đầu dịch GỘP (Batch Mode) cho {len(valid_regions)} bóng thoại...")
        t_start = time.time()

        # Keep requests small enough for long pages and avoid provider request timeouts.
        for i in range(0, len(valid_regions), batch_size):
            chunk = valid_regions[i : i + batch_size]
            payload = {str(r.id): r.original_text.strip() for r in chunk}

            _safe_log(f"⚡ Đang gửi 1 Request gộp {len(chunk)} câu thoại...")
            translated_map = translate_batch_dict(
                payload,
                api_key=None,
                project_id=project_id
            )

            if not translated_map:
                _safe_log(
                    f"❌ Không nhận được phản hồi dịch cho lô "
                    f"{i + 1}-{i + len(chunk)}. Lô này sẽ được đánh dấu chưa dịch."
                )
                continue

            # Cập nhật toàn bộ kết quả vào SQLite chỉ trong 1 lần commit
            for r in chunk:
                vi_text = translated_map.get(str(r.id), "").strip()
                if vi_text:
                    r.translated_text = vi_text
                    _safe_log(f"  [ID {r.id}] {r.original_text[:30]}... ➔ {vi_text[:30]}...")

            db.commit()

        _safe_log(f"🎉 Hoàn tất dịch {len(valid_regions)} bóng thoại chỉ trong {time.time() - t_start:.2f} giây!")
        return True

    except Exception as e:
        _safe_log(f"❌ Lỗi hệ thống khi dịch: {e}")
        return False
    finally:
        db.close()


if __name__ == "__main__":
    translate_manga_text()
