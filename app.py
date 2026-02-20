"""
Smart Prescription Reader – Flask Backend
Improved OCR pipeline with multi-strategy medicine extraction engine.
"""

import os
import json
import re
import difflib
import base64
import io
import unicodedata
from collections import defaultdict

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

# ── Optional heavy dependencies ───────────────────────────────────────────────
try:
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

try:
    import pytesseract
    # On Windows, set the default path if it exists
    if os.name == "nt":
        win_path = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        if os.path.exists(win_path):
            pytesseract.pytesseract.tesseract_cmd = win_path
    # On Linux (Render/Heroku), tesseract is on PATH after apt install
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False

try:
    import cv2
    import numpy as np
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False

# ── App Setup ─────────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder="static")
CORS(app)
# Use /tmp on Linux/Render (ephemeral filesystem) or local uploads/ in dev
if os.name == "nt":
    UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")
else:
    UPLOAD_FOLDER = "/tmp/smartrx_uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

# ── Load Medicine Database ────────────────────────────────────────────────────
DB_PATH = os.path.join(os.path.dirname(__file__), "medicines.json")
with open(DB_PATH, "r", encoding="utf-8") as f:
    MEDICINE_DB: list[dict] = json.load(f)

# Build lookup structures
ALIAS_TO_MED: dict[str, dict] = {}    # alias_lower → medicine dict
NAME_TO_MED:  dict[str, dict] = {}    # canonical_lower → medicine dict
ALL_ALIASES:  list[str]       = []

for med in MEDICINE_DB:
    key = med["name"].lower()
    NAME_TO_MED[key] = med
    for alias in med.get("aliases", []):
        al = alias.lower().strip()
        ALIAS_TO_MED[al] = med
        ALL_ALIASES.append(al)

# Remove duplicates while preserving order
ALL_ALIASES = list(dict.fromkeys(ALL_ALIASES))

print(f"  Loaded {len(MEDICINE_DB)} medicines with {len(ALL_ALIASES)} aliases.")


# ═════════════════════════════════════════════════════════════════════════════
#  IMAGE PREPROCESSING ENGINE
# ═════════════════════════════════════════════════════════════════════════════

def preprocess_image(pil_img: "Image.Image") -> list["Image.Image"]:
    """
    Return multiple preprocessed variants to maximise OCR recall.
    We try 3 strategies and OCR all of them, then merge results.
    """
    variants = []

    # 1. Standard grayscale + CLAHE (best for most handwriting)
    gray = pil_img.convert("L")

    if CV2_AVAILABLE:
        cv_img = np.array(gray)

        # ── Variant A: CLAHE + Adaptive Threshold ──
        clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
        a = clahe.apply(cv_img)
        a = cv2.fastNlMeansDenoising(a, h=12, templateWindowSize=7, searchWindowSize=21)
        a = cv2.adaptiveThreshold(a, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY, 15, 8)
        variants.append(Image.fromarray(a))

        # ── Variant B: Otsu global threshold ──
        b = cv2.GaussianBlur(cv_img, (3, 3), 0)
        _, b = cv2.threshold(b, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        variants.append(Image.fromarray(b))

        # ── Variant C: Sharpened + dilate (bold strokes) ──
        kernel = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]])
        c = cv2.filter2D(cv_img, -1, kernel)
        c = cv2.dilate(c, np.ones((2, 2), np.uint8), iterations=1)
        variants.append(Image.fromarray(c))

    else:
        # Pillow-only fallback
        img = gray
        img = ImageEnhance.Contrast(img).enhance(2.5)
        img = ImageEnhance.Sharpness(img).enhance(2.5)
        img = img.filter(ImageFilter.MedianFilter(3))
        variants.append(img)

        # Second variant: auto-contrast
        variants.append(ImageOps.autocontrast(gray, cutoff=2))

    return variants


def scale_image(pil_img: "Image.Image", target_dpi: int = 300) -> "Image.Image":
    """Upscale small images to improve OCR quality."""
    w, h = pil_img.size
    if w < 800 or h < 600:
        scale = max(800 / w, 600 / h, 1.5)
        new_w, new_h = int(w * scale), int(h * scale)
        pil_img = pil_img.resize((new_w, new_h), Image.LANCZOS)
    return pil_img


# ═════════════════════════════════════════════════════════════════════════════
#  MULTI-PASS OCR ENGINE
# ═════════════════════════════════════════════════════════════════════════════

OCR_CONFIGS = [
    "--oem 3 --psm 6",   # Uniform block — best for prescriptions
    "--oem 3 --psm 11",  # Sparse text — catches scattered words
    "--oem 3 --psm 4",   # Single column
]


def run_ocr(pil_img: "Image.Image") -> tuple[str, float]:
    """
    Multi-pass OCR: run several image variants × several PSM modes.
    Returns the best (longest) text and average confidence.
    """
    if not TESSERACT_AVAILABLE:
        return (
            "[Tesseract not installed – download from "
            "https://github.com/UB-Mannheim/tesseract/wiki and add to PATH]",
            0.0
        )
    if not PIL_AVAILABLE:
        return "[Pillow not installed]", 0.0

    pil_img = scale_image(pil_img.convert("RGB"))
    variants = preprocess_image(pil_img)

    best_text = ""
    all_confs: list[float] = []

    for variant in variants:
        for cfg in OCR_CONFIGS:
            try:
                data = pytesseract.image_to_data(
                    variant, config=cfg,
                    output_type=pytesseract.Output.DICT
                )
                confs = [int(c) for c in data["conf"]
                         if str(c).isdigit() and int(c) >= 0]
                text = pytesseract.image_to_string(variant, config=cfg).strip()

                if len(text) > len(best_text):
                    best_text = text
                if confs:
                    all_confs.extend(confs)
            except Exception:
                pass

    avg_conf = round(sum(all_confs) / len(all_confs), 1) if all_confs else 0.0
    return best_text, avg_conf


# ═════════════════════════════════════════════════════════════════════════════
#  TEXT NORMALISATION
# ═════════════════════════════════════════════════════════════════════════════

# Common OCR character substitution mistakes
OCR_FIXES = {
    "0": "o", "1": "l", "|": "l", "@": "a",
    "5": "s", "8": "b", "€": "e", "£": "b",
}
# Common OCR prefix/suffix noise
NOISE_PATTERN = re.compile(r"[^a-zA-Z0-9\s\-\./]")


def normalize_text(text: str) -> str:
    """Clean OCR output for better matching."""
    # Unicode normalisation (accents etc.)
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")

    # Fix obvious OCR character substitutions
    cleaned = []
    for ch in text:
        cleaned.append(OCR_FIXES.get(ch, ch))
    text = "".join(cleaned)

    # Lowercase for matching
    text = text.lower()

    # Collapse multiple spaces/newlines
    text = re.sub(r"\s+", " ", text)
    return text.strip()


# ═════════════════════════════════════════════════════════════════════════════
#  DOSAGE EXTRACTOR
# ═════════════════════════════════════════════════════════════════════════════

DOSAGE_RE = re.compile(
    r"""
    (?:^|\s)                           # word boundary
    (\d+(?:\.\d+)?                     # number
    \s*                                # optional space
    (?:mg|mcg|ml|g|iu|units?|tab|caps?|drops?|puffs?))  # unit
    (?:\s*/\s*\d+\s*(?:mg|mcg|ml|g|iu))?  # optional combined dose e.g. 200/500mg
    """,
    re.IGNORECASE | re.VERBOSE
)

FREQ_RE = re.compile(
    r"(?:once|twice|thrice|"
    r"(?:1|2|3|4|five|six)\s*(?:times?|x)\s*(?:a\s*)?(?:day|daily)|"
    r"(?:od|bd|tds|qid|sos|prn|q\d+h|tid|bid))",
    re.IGNORECASE
)


def extract_dosage_near(text: str, alias: str) -> str:
    """Find dosage mentioned near an alias in the raw text."""
    pattern = re.compile(
        rf"(?i){re.escape(alias)}" +
        r"[\s,\-:]*(\d+(?:\.\d+)?\s*(?:mg|mcg|ml|g|iu|tab|caps?|units?)[\w/\s]*)?",
        re.IGNORECASE
    )
    m = pattern.search(text)
    if m and m.group(1):
        return m.group(1).strip()

    # Fallback: scan any dosage string within 60 chars after alias
    pos = text.lower().find(alias.lower())
    if pos != -1:
        window = text[pos: pos + 60]
        dm = DOSAGE_RE.search(window)
        if dm:
            return dm.group(1).strip()
    return ""


# ═════════════════════════════════════════════════════════════════════════════
#  MULTI-STRATEGY MEDICINE EXTRACTION ENGINE
# ═════════════════════════════════════════════════════════════════════════════

def build_ngrams(words: list[str], max_n: int = 4) -> list[tuple[str, int, int]]:
    """Generate n-grams of 1..max_n words. Returns (text, start_idx, end_idx)."""
    ngrams = []
    for n in range(1, max_n + 1):
        for i in range(len(words) - n + 1):
            gram = " ".join(words[i: i + n])
            ngrams.append((gram, i, i + n - 1))
    return ngrams


def extract_medicines(raw_text: str) -> list[dict]:
    """
    Four-strategy extraction pipeline:
      1. Exact alias match (confidence 100)
      2. Substring match  (confidence 90)
      3. Edit-distance fuzzy match, cutoff 0.80 (confidence 75–95)
      4. Character-swap OCR correction + re-match (confidence 70)
    Deduplicates by canonical medicine name. Sorts by confidence desc.
    """
    if not raw_text or raw_text.startswith("["):
        return []

    norm_text = normalize_text(raw_text)
    words     = norm_text.split()
    ngrams    = build_ngrams(words, max_n=4)

    matched: dict[str, dict] = {}   # name → result dict

    def record(med: dict, score: int, dosage: str = ""):
        name = med["name"]
        if name in matched:
            if score <= matched[name]["confidence"]:
                return   # keep higher score
        dosage = dosage or extract_dosage_near(raw_text, med["aliases"][0])
        matched[name] = {
            **med,
            "confidence": score,
            "detected_dosage": dosage,
        }

    # ── Strategy 1 & 2: Exact and substring match ──────────────────────────
    for gram, s_idx, e_idx in ngrams:
        gram_lower = gram.lower().strip()
        if len(gram_lower) < 3:
            continue

        if gram_lower in ALIAS_TO_MED:
            med = ALIAS_TO_MED[gram_lower]
            record(med, 100)
            continue

        # Substring: "amox" matches "amoxicillin"
        for alias, med in ALIAS_TO_MED.items():
            if len(alias) >= 4 and gram_lower in alias and len(gram_lower) >= 4:
                record(med, 90)
                break
            if len(gram_lower) >= 5 and alias in gram_lower:
                record(med, 88)
                break

    # ── Strategy 3: Fuzzy sequence-match ──────────────────────────────────
    for gram, _, _ in ngrams:
        gram_lower = gram.lower().strip()
        if len(gram_lower) < 4:
            continue
        if any(alias == gram_lower for alias in ALIAS_TO_MED):
            continue   # already matched exactly

        matches = difflib.get_close_matches(
            gram_lower, ALL_ALIASES, n=1, cutoff=0.80
        )
        if matches:
            ratio = difflib.SequenceMatcher(None, gram_lower, matches[0]).ratio()
            score = int(50 + ratio * 50)   # 90–100 for ratio 0.80–1.0
            score = min(score, 95)         # cap at 95 (not exact)
            record(ALIAS_TO_MED[matches[0]], score)

    # ── Strategy 4: OCR character-correction re-match ──────────────────────
    # Handle common OCR mistakes: 0→o, 1→l, 5→s, rn→m, cl→d, li→h
    ocr_swap = str.maketrans("015", "ols")
    RE_RN = re.compile(r"rn")
    RE_CL = re.compile(r"cl(?=[a-z])")

    for gram, _, _ in ngrams:
        gram_lower = gram.lower().strip()
        if len(gram_lower) < 4:
            continue
        corrected = gram_lower.translate(ocr_swap)
        corrected = RE_RN.sub("m", corrected)
        corrected = RE_CL.sub("d", corrected)

        if corrected == gram_lower:
            continue  # no change, skip duplicate work

        if corrected in ALIAS_TO_MED:
            record(ALIAS_TO_MED[corrected], 80)
            continue

        matches = difflib.get_close_matches(
            corrected, ALL_ALIASES, n=1, cutoff=0.82
        )
        if matches:
            ratio = difflib.SequenceMatcher(None, corrected, matches[0]).ratio()
            score = int(40 + ratio * 35)   # 70–75 range
            record(ALIAS_TO_MED[matches[0]], score)

    # ── Sort by confidence and return ─────────────────────────────────────
    results = sorted(matched.values(), key=lambda x: x["confidence"], reverse=True)

    # ── Enrich: try to extract frequency from text ─────────────────────────
    for r in results:
        if not r.get("detected_frequency"):
            fm = FREQ_RE.search(raw_text)
            if fm:
                r["detected_frequency"] = fm.group(0).strip()

    return results


# ═════════════════════════════════════════════════════════════════════════════
#  FLASK ROUTES
# ═════════════════════════════════════════════════════════════════════════════

@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/api/status")
def status():
    return jsonify({
        "pil":              PIL_AVAILABLE,
        "tesseract":        TESSERACT_AVAILABLE,
        "opencv":           CV2_AVAILABLE,
        "medicines_loaded": len(MEDICINE_DB),
        "aliases_loaded":   len(ALL_ALIASES),
    })


@app.route("/api/upload", methods=["POST"])
def upload():
    if "image" not in request.files:
        return jsonify({"error": "No image file provided"}), 400

    file = request.files["image"]
    if not file.filename:
        return jsonify({"error": "Empty filename"}), 400

    ext = file.filename.rsplit(".", 1)[-1].lower()
    if ext not in ("jpg", "jpeg", "png", "bmp", "tiff", "tif", "webp"):
        return jsonify({"error": f"Unsupported format: {ext}"}), 400

    if not PIL_AVAILABLE:
        return jsonify({"error": "Pillow not installed. Run: pip install pillow"}), 500

    try:
        img_bytes = file.read()
        pil_img   = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    except Exception as e:
        return jsonify({"error": f"Cannot open image: {str(e)}"}), 400

    raw_text, confidence = run_ocr(pil_img)
    medicines            = extract_medicines(raw_text)

    # Thumbnail for response (optional, keeps payload small)
    buf = io.BytesIO()
    thumb = pil_img.copy()
    thumb.thumbnail((600, 600))
    thumb.save(buf, format="JPEG", quality=65)
    img_b64 = base64.b64encode(buf.getvalue()).decode()

    return jsonify({
        "extracted_text":  raw_text,
        "confidence":      confidence,
        "medicines":       medicines,
        "image_preview":   f"data:image/jpeg;base64,{img_b64}",
        "total_found":     len(medicines),
    })


@app.route("/api/medicines")
def list_medicines():
    """Return full medicine database."""
    category = request.args.get("category", "").lower()
    if category:
        filtered = [m for m in MEDICINE_DB if category in m.get("category", "").lower()]
        return jsonify(filtered)
    return jsonify(MEDICINE_DB)


@app.route("/api/search")
def search_medicine():
    """Search medicines by name/alias."""
    q = request.args.get("q", "").lower().strip()
    if not q:
        return jsonify([])
    results = []
    for med in MEDICINE_DB:
        if q in med["name"].lower() or any(q in a for a in med.get("aliases", [])):
            results.append(med)
    return jsonify(results)


@app.route("/api/demo", methods=["GET"])
def demo():
    """
    Run the full OCR pipeline on the bundled demo prescription image.
    Allows testing the system without uploading a real prescription.
    """
    demo_path = os.path.join(os.path.dirname(__file__), "static", "demo_prescription.png")
    if not os.path.exists(demo_path):
        return jsonify({"error": "Demo image not found. Re-run the server."}), 404

    if not PIL_AVAILABLE:
        return jsonify({"error": "Pillow not installed."}), 500

    try:
        pil_img = Image.open(demo_path).convert("RGB")
    except Exception as e:
        return jsonify({"error": f"Cannot open demo image: {e}"}), 500

    raw_text, confidence = run_ocr(pil_img)
    medicines = extract_medicines(raw_text)

    buf = io.BytesIO()
    thumb = pil_img.copy()
    thumb.thumbnail((600, 600))
    thumb.save(buf, format="PNG")
    img_b64 = base64.b64encode(buf.getvalue()).decode()

    return jsonify({
        "extracted_text": raw_text,
        "confidence":     confidence,
        "medicines":      medicines,
        "image_preview":  f"data:image/png;base64,{img_b64}",
        "total_found":    len(medicines),
        "demo":           True,
    })


@app.route("/api/analyse-text", methods=["POST"])
def analyse_text():
    """
    Accept raw text (typed or pasted) and run ONLY the medicine extraction.
    Useful when OCR quality is poor or user wants to type manually.
    """
    data = request.get_json(silent=True) or {}
    text = data.get("text", "").strip()
    if not text:
        return jsonify({"error": "No text provided"}), 400

    medicines = extract_medicines(text)
    return jsonify({
        "extracted_text": text,
        "confidence":     100.0,
        "medicines":      medicines,
        "total_found":    len(medicines),
        "manual":         True,
    })


if __name__ == "__main__":
    print("=" * 62)
    print("  SmartRx AI – Smart Prescription Reader")
    print("  http://127.0.0.1:5000")
    print("=" * 62)
    print(f"  PIL      : {'✓' if PIL_AVAILABLE        else '✗  pip install pillow'}")
    print(f"  Tesseract: {'✓' if TESSERACT_AVAILABLE  else '✗  pip install pytesseract'}")
    print(f"  OpenCV   : {'✓' if CV2_AVAILABLE        else '✗  pip install opencv-python-headless'}")
    print(f"  Medicines: {len(MEDICINE_DB)} | Aliases: {len(ALL_ALIASES)}")
    print("=" * 62)
    app.run(debug=True, port=5000)
