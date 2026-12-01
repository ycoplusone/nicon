"""barcode.csv 의 바코드를 화면에 자동 입력하고 결과를 기록.

전제: 주 모니터의 왼쪽 절반이 브라우저.

흐름 (바코드 1건당):
  1. img/ninput.png 와 유사한 입력칸 클릭 → 바코드 입력
  2. img/nsubmit.png (등록하기) 클릭
  3. img/n8.png ×2 → img/n9.png ×2 → img/n0.png ×2 클릭
  4. 2초 대기 → 왼쪽 절반 중간 클릭 → Ctrl+A, Ctrl+C 로 페이지 텍스트 복사
     → "쿠폰등록 완료" 있으면 성공, "이미 사용 완료된" 있으면 중복
     → barcode.csv '결과' 열(바코드 옆)에 기록, 복사한 텍스트는 barcode_result.csv
  5. F5 로 새로고침

사용법:
  python barcode_input.py            # 전체 실행
  python barcode_input.py --limit 1  # 1건만 테스트
중단: ESC 키 (어느 창에서든 가능) / 마우스를 화면 왼쪽 위 모서리로 이동 / Ctrl+C
결과가 성공/중복/확인필요 인 바코드는 건너뛰므로 중단 후 다시 실행하면 이어서 진행됨.
(오류/비밀번호실패 는 다시 시도)
※ 실행 중 클립보드 내용이 덮어써집니다.
"""
import argparse
import csv
import ctypes
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pyautogui
import pyperclip

BASE = Path(__file__).resolve().parent
IMG = BASE / "img"
INPUT_CSV = BASE / "barcode.csv"
RESULT_CSV = BASE / "barcode_result.csv"

CONFIDENCE = 0.85       # 버튼 이미지 유사도 (0~1). 못 찾으면 낮추세요 (예: 0.75)

# 결과 판정 문구 (띄어쓰기는 무시하고 비교)
SUCCESS_WORDS = ("쿠폰등록 완료",)
DUP_WORDS = ("이미 사용 완료된",)
# 이 문구가 나오면 비밀번호 오입력 → 계정 잠금 방지를 위해 즉시 중단
PIN_FAIL_WORDS = ("입력 실패", "정확하게 입력", "비밀번호를 정확")
# 이 결과가 barcode.csv 에 있으면 다시 실행할 때 건너뜀 (오류/비밀번호실패 는 재시도)
DONE_RESULTS = ("성공", "중복", "확인필요")

# 텍스트 복사 전에 클릭할 위치 (화면 너비/높이 대비 비율). 왼쪽 절반의 가운데 = (0.25, 0.5)
# 링크나 버튼이 클릭되는 위치라면 빈 곳으로 조정하세요.
TEXT_CLICK_POS = (0.25, 0.5)

FIND_TIMEOUT = 10       # 이미지 찾기 최대 대기(초) - 화면이 늦게 뜨면 이 시간 안에서 알아서 기다림
CLICK_GAP = 0.15        # 클릭 사이 간격(초). 클릭이 씹히면 늘리세요 (예: 0.3)
RESULT_WAIT = 2         # 결과 출력 대기(초)
REFRESH_WAIT = 1        # 새로고침 직후 대기(초). 이후 입력칸이 보일 때까지는 locate 가 기다림

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05


class NotFound(Exception):
    pass


# ---------- ESC 키로 중단 ----------
class Stopped(Exception):
    pass


STOP = threading.Event()
VK_ESCAPE = 0x1B


def _esc_watcher():
    """어느 창이 활성화되어 있든 ESC 가 눌리면 STOP 설정 (Windows 전역 키 상태 확인)."""
    get_key = ctypes.windll.user32.GetAsyncKeyState
    get_key(VK_ESCAPE)  # 실행 전에 눌렸던 기록은 버림
    while not STOP.is_set():
        # 0x8000: 지금 눌려 있음 / 0x0001: 지난 확인 이후 눌렸다 뗌 (짧게 눌러도 감지)
        if get_key(VK_ESCAPE) & 0x8001:
            STOP.set()
            return
        time.sleep(0.03)


def wait(sec: float):
    """time.sleep 대신 사용. 대기 중 ESC 가 눌리면 즉시 Stopped 발생."""
    if STOP.wait(sec):
        raise Stopped


def check_stop():
    if STOP.is_set():
        raise Stopped


_templates = {}


def _template(name: str):
    if name not in _templates:
        t = cv2.imdecode(np.fromfile(str(IMG / name), np.uint8), cv2.IMREAD_GRAYSCALE)
        if t is None:
            raise FileNotFoundError(IMG / name)
        _templates[name] = t
    return _templates[name]


def best_match(screen_gray, tmpl):
    """화면에서 '가장' 유사한 위치를 찾음 (원본 크기 → 실패 시 배율 변경).
    pyautogui.locateOnScreen 은 기준을 넘는 '첫 번째' 위치를 반환해서
    키패드의 8/0 이 6 으로 잘못 잡히는 문제가 있었음."""
    best = (0.0, None)
    for scale in (1.0, 0.9, 1.1, 0.8, 1.25):
        t = tmpl if scale == 1.0 else cv2.resize(tmpl, None, fx=scale, fy=scale)
        th, tw = t.shape[:2]
        if th > screen_gray.shape[0] or tw > screen_gray.shape[1]:
            continue
        res = cv2.matchTemplate(screen_gray, t, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(res)
        if score > best[0]:
            best = (score, (x + tw // 2, y + th // 2))
        if best[0] >= CONFIDENCE:  # 원본 크기에서 충분히 맞으면 배율 시도 생략
            break
    return best


def grab():
    """버튼 찾기용: 주 모니터의 왼쪽 절반만 캡처 (파일로 저장하지 않음)."""
    shot = pyautogui.screenshot()
    w, h = shot.size
    return shot.crop((0, 0, w // 2, h))


def locate(name: str, timeout: float = FIND_TIMEOUT):
    """img/<name> 과 가장 유사한 위치의 중심 좌표 반환. timeout 동안 재시도."""
    tmpl = _template(name)
    end = time.time() + timeout
    score = 0.0
    while time.time() < end:
        screen = cv2.cvtColor(np.array(grab()), cv2.COLOR_RGB2GRAY)
        score, pos = best_match(screen, tmpl)
        if score >= CONFIDENCE:
            return pos
        wait(0.3)
    raise NotFound(f"{name} (최고 유사도 {score:.2f})")


def click(name: str, times: int = 1):
    for _ in range(times):
        # 키패드가 클릭마다 재배열될 수 있으므로 매번 다시 찾음
        check_stop()
        x, y = locate(name)
        pyautogui.click(x, y)
        wait(CLICK_GAP)


def copy_page_text(timeout: float = 2.0) -> str:
    """왼쪽 절반 중간 클릭 → Ctrl+A → Ctrl+C 로 브라우저 페이지 텍스트를 가져옴."""
    check_stop()
    w, h = pyautogui.size()
    pyautogui.click(int(w * TEXT_CLICK_POS[0]), int(h * TEXT_CLICK_POS[1]))
    pyperclip.copy("")  # 이전 클립보드 내용과 구분하기 위해 비움
    pyautogui.hotkey("ctrl", "a")
    pyautogui.hotkey("ctrl", "c")
    end = time.time() + timeout
    while time.time() < end:
        text = pyperclip.paste()
        if text:
            return text
        wait(0.1)
    return ""


def has_any(text: str, words) -> bool:
    t = "".join(text.split())  # 공백/줄바꿈 무시
    return any("".join(w.split()) in t for w in words)


def judge(text: str) -> str:
    if has_any(text, SUCCESS_WORDS):
        return "성공"
    if has_any(text, DUP_WORDS):
        return "중복"
    return "확인필요"


def read_barcode_csv():
    with INPUT_CSV.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fields = list(reader.fieldnames or [])
    if "결과" not in fields:
        fields.insert(fields.index("바코드") + 1, "결과")
    return fields, rows


def load_barcodes():
    """처리할 (파일명, 바코드) 목록과 건너뛴 건수 반환."""
    _, rows = read_barcode_csv()
    codes, seen, skipped = [], set(), 0
    for r in rows:
        code = (r.get("바코드") or "").strip()
        if not code or r.get("타입") == "NOT_FOUND" or code in seen:
            continue
        seen.add(code)
        if (r.get("결과") or "") in DONE_RESULTS:
            skipped += 1
            continue
        codes.append((r["파일명"], code))
    return codes, skipped


def update_barcode_csv(code: str, result: str):
    """barcode.csv 의 해당 바코드 행 '결과' 열에 기록 (바코드 열 바로 옆)."""
    for attempt in range(5):
        try:
            fields, rows = read_barcode_csv()
            for r in rows:
                if (r.get("바코드") or "").strip() == code:
                    r["결과"] = result
            with INPUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)
            return
        except PermissionError:
            print(f"\n   barcode.csv 가 다른 프로그램(엑셀 등)에서 열려 있습니다. 닫아주세요... ({attempt + 1}/5)")
            time.sleep(3)
    print(f"   barcode.csv 기록 실패 ({code} → {result}). barcode_result.csv 에는 남아 있습니다.")


def append_result(row):
    new = not RESULT_CSV.exists()
    with RESULT_CSV.open("a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["시각", "파일명", "바코드", "결과", "페이지텍스트"])
        w.writerow(row)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="처리할 최대 건수 (0=전체)")
    ap.add_argument("--delay", type=int, default=5, help="시작 전 대기(초) - 브라우저로 전환할 시간")
    args = ap.parse_args()

    todo, skipped = load_barcodes()
    if args.limit:
        todo = todo[: args.limit]
    print(f"처리 대상 {len(todo)}건 (이미 처리된 {skipped}건 제외)")

    threading.Thread(target=_esc_watcher, daemon=True).start()
    print(f"{args.delay}초 후 시작합니다. 브라우저를 주 모니터 왼쪽 절반에 띄워두세요.")
    print("중단: ESC 키")
    try:
        wait(args.delay)
        run(todo)
    except Stopped:
        print("\n\nESC 입력 → 중단했습니다. 진행 중이던 바코드는 기록되지 않아 다음 실행 때 다시 시도합니다.")
        return

    print(f"\n완료. 결과: {INPUT_CSV} (결과 열), 상세: {RESULT_CSV}")


def run(todo):
    for i, (fname, code) in enumerate(todo, 1):
        check_stop()
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{i}/{len(todo)}] {code}", end=" ... ", flush=True)
        try:
            click("ninput.png")
            pyautogui.hotkey("ctrl", "a")
            pyautogui.write(code, interval=0.01)
            wait(CLICK_GAP)

            click("nsubmit.png")
            click("n8.png", 2)
            click("n9.png", 2)
            click("n0.png", 2)

            wait(RESULT_WAIT)
            text = copy_page_text()
            flat = " ".join(text.split())  # CSV 한 칸에 들어가도록 줄바꿈 제거

            if has_any(text, PIN_FAIL_WORDS):
                append_result([ts, fname, code, "비밀번호실패", flat])
                update_barcode_csv(code, "비밀번호실패")
                print("\n!!! 비밀번호 입력 실패 문구 감지 → 계정 잠금 방지를 위해 중단합니다.")
                return

            result = judge(text)
            append_result([ts, fname, code, result, flat])
            update_barcode_csv(code, result)
            print(result)
            if result == "확인필요":
                print("    복사된 텍스트:", flat[:200] or "(없음)")
        except NotFound as e:
            append_result([ts, fname, code, "오류", f"이미지 못 찾음: {e}"])
            update_barcode_csv(code, "오류")
            print(f"오류 ({e} 못 찾음)")

        check_stop()
        pyautogui.press("f5")
        wait(REFRESH_WAIT)


if __name__ == "__main__":
    main()
