"""C:\\photo 폴더의 이미지에서 바코드를 추출해 현재 폴더의 barcode.txt 로 저장."""
import csv
import sys
from pathlib import Path

import cv2
import numpy as np
from pyzbar.pyzbar import decode

try:  # 보조 디코더 (pip install zxing-cpp) - pyzbar 가 못 읽는 저해상도 바코드 대응
    import zxingcpp
except ImportError:
    zxingcpp = None

PHOTO_DIR = Path(r"C:\photo")
OUTPUT = Path.cwd() / "barcode.csv"
EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp"}


def load_gray(path: Path):
    # 한글/특수문자 경로 대응을 위해 imdecode 사용
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    return img


def build_candidates(img):
    # 바코드가 이미지 가장자리에 붙어 있으면 quiet zone 부족으로 인식 실패 → 흰 여백 추가
    img = cv2.copyMakeBorder(img, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    candidates = [img]
    if max(img.shape[:2]) < 1500:
        candidates.append(cv2.resize(img, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
        candidates.append(cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
    candidates.append(cv2.threshold(img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    candidates.append(cv2.GaussianBlur(img, (3, 3), 0))
    return candidates


def try_decode(img):
    """pyzbar 로 원본/확대/이진화/회전 시도 → 실패 시 zxing-cpp 로 재시도.
    반환: [(바코드값, 타입), ...]"""
    candidates = build_candidates(img)

    for cand in candidates:
        for rot in (None, cv2.ROTATE_90_CLOCKWISE):
            target = cand if rot is None else cv2.rotate(cand, rot)
            results = decode(target)
            if results:
                return [(r.data.decode("utf-8", errors="replace"), r.type) for r in results]

    if zxingcpp is not None:
        for cand in candidates:
            results = zxingcpp.read_barcodes(cand)
            if results:
                return [(r.text, r.format.name.upper()) for r in results]
    return []


def main():
    if not PHOTO_DIR.is_dir():
        sys.exit(f"폴더가 없습니다: {PHOTO_DIR}")

    files = sorted(p for p in PHOTO_DIR.iterdir() if p.suffix.lower() in EXTS)
    lines = []
    found = failed = 0

    for p in files:
        img = load_gray(p)
        if img is None:
            print(f"[읽기 실패] {p.name}")
            failed += 1
            continue

        seen = []
        for code, typ in try_decode(img):
            if (code, typ) not in seen:
                seen.append((code, typ))

        if seen:
            found += 1
            for code, typ in seen:
                lines.append([p.name, typ, code])
                print(f"{p.name}\t{typ}\t{code}")
        else:
            failed += 1
            lines.append([p.name, "NOT_FOUND", ""])
            print(f"[바코드 없음] {p.name}")

    # 다시 추출해도 barcode_input.py 가 기록한 '결과' 열은 유지
    prev = {}
    if OUTPUT.exists():
        with OUTPUT.open(encoding="utf-8-sig", newline="") as f:
            prev = {r.get("바코드", ""): r.get("결과", "") for r in csv.DictReader(f)}

    # utf-8-sig: 엑셀에서 한글 깨짐 방지
    with OUTPUT.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["파일명", "타입", "바코드", "결과"])
        for name, typ, code in lines:
            writer.writerow([name, typ, code, prev.get(code, "") if code else ""])
    print(f"\n총 {len(files)}개 이미지 / 인식 {found} / 실패 {failed}")
    print(f"저장: {OUTPUT}")


if __name__ == "__main__":
    main()
