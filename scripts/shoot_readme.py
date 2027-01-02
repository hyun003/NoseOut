"""README의 화면 사진과 시연 영상을 다시 만든다. 쓰는 법과 실제 화면과 다른 점은 docs/readme-media.md.

영상과 사진은 Wikimedia Commons의 CC0·퍼블릭 도메인 파일이고(SHOTS), 글과 말은 이 파일에 직접 쓴 것이다. 그것으로 만든 폴더를 진짜 앱이
진짜 엔진으로 읽고, 검색 창에 친 말의 결과를 그대로 찍는다. 창은 화면 바깥에서만 그린다: 화면, 클립보드, 마우스, 키보드를 건드리지 않는다.

usage: .venv\\Scripts\\python scripts\\shoot_readme.py [--work 폴더] [fetch] [make] [read] [find "말" ...] [stills] [film]
       (할 일을 적지 않으면 find만 빼고 차례로 모두 한다)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "media"
SHOWN = "D:\\자료"                      # 화면에 보이는 자료 폴더. 진짜 폴더의 이름은 찍지 않는다
SCALE = 2
BIG = (980, 640)                        # 미리보기를 연 창
SCREEN = (1600, 1000)
BAR = 32                                # Windows 11의 제목 표시줄
FPS = 25

# 이름: (Commons의 파일, 만든 사람, 라이선스)
SHOTS = {
    "해변": ("Forster breakwater and beach.webm", "JaredMcKenzie", "CC0"),
    "파도": ("Plage d'Isola Rossa - 2017 - vagues.webm", "Benoît Prieur", "CC0"),
    "풀밭의 개": ("Africanis Dogs Resting In Grass.ogv", "Umngeni", "CC0"),
    "먹는 개": ("Gisi-essen.webm", "Priwo", "퍼블릭 도메인"),
    "증기기관차": ("Mala Morava Steam locomotive 2024-07-27.webm", "Nostrifikator", "CC0"),
    "눈 오는 거리": ("Dublin snow benburb st.webm", "MdeVicente", "CC0"),
    "고양이": ("Kitten jumping on bamboo mat.webm", "Fumikas Sagisavas", "CC0"),
    "케이크1": ("Birthday Cake with Candles (Unsplash M20ylqCzSZw).jpg", "Annie Spratt", "CC0"),
    "케이크2": ("Birthday cake with seven candles.jpg", "Jeevan Singla", "CC0"),
    "등대": ("Belle Tout Lighthouse, June 2020 01.jpg", "Poliphilo", "CC0"),
    "눈 덮인 산": ("Snow-capped mountain range.jpg", "Mshuang2", "CC0"),
    "단풍길": ("Autumn Forest Pathway with Fallen Leaves.jpg", "Tojiwiv87", "CC0"),
    "해바라기": ("Sunflower Fields.jpg", "Wenchieh Yang", "CC0"),
    "말": ("Horse Field Grass Ear Middle.jpg", "Tawiki62", "CC0"),
    "텐트": ("Hiking and camping between Esja and Thingvellir.jpg", "Syced", "CC0"),
    "바닷가의 개": ("Dog in Chacachacare.jpg", "Wilfredo Rodríguez (Wilfredor)", "CC0"),
    "바다": ("Ocean coast at beach (Unsplash).jpg", "Tim Mossholder", "CC0"),
}
PINS = json.loads((Path(__file__).with_name("shoot_readme.json")).read_text(encoding="utf-8"))      # 파일: [크기, SHA-1]

# 영상: [(장면, 시작 초, 길이)]. 얼굴이 보일 만한 곳(기차의 승객, 해변을 걷는 사람)은 잘라 냈다. 사진은 천천히 다가가는 장면으로 만든다. 소리는 없다
FILMS = {
    "여행/여름 휴가.mp4": ("2026-07-19 15:20", [
        ("해바라기", 0, 8), ("해변", 2, 10), ("풀밭의 개", 1, 12), ("케이크1", 0, 8), ("텐트", 0, 10), ("등대", 0, 10), ("단풍길", 0, 8),
        ("파도", 2, 8), ("먹는 개", 2, 12), ("케이크2", 0, 9), ("눈 덮인 산", 0, 8)]),
    "여행/가을 나들이.mp4": ("2026-10-24 11:05", [
        ("단풍길", 0, 12), ("말", 0, 12), ("증기기관차", 0, 5), ("눈 덮인 산", 0, 12), ("텐트", 0, 10)]),
    "여행/겨울 여행.mp4": ("2026-12-13 17:40", [("눈 덮인 산", 0, 12), ("눈 오는 거리", 1, 14), ("등대", 0, 10)]),
    "집/주말 기록.mp4": ("2026-09-06 10:12", [("고양이", 0, 4), ("해바라기", 0, 9), ("케이크2", 0, 8)]),
}
PICTURES = {
    "여행/IMG_2041.jpg": ("2026-07-18 09:30", "바닷가의 개"), "여행/IMG_2057.jpg": ("2026-07-19 08:02", "바다"),
    "여행/IMG_3310.jpg": ("2026-10-24 10:40", "단풍길"), "집/IMG_2803.jpg": ("2026-09-06 12:30", "케이크1"),
}
# 녹음: [(시작 초, 말)]. Windows의 한국어 음성 합성으로 읽는다. 소리는 저장소에 넣지 않는다
SOUNDS = {
    "녹음/새로운 녹음 12.m4a": ("2026-11-03 14:00", [
        (2, "다들 오셨으니 시작하겠습니다. 먼저 지난주에 나온 이야기부터 볼게요."),
        (12, "전시회는 십일월 이십일에 열고, 준비는 그 전날 오후부터 합니다."),
        (24, "포스터는 두 가지 가운데 파란색으로 정했습니다."),
        (34, "예산은 작년보다 이십 퍼센트 줄어서, 간식은 직접 준비하기로 했습니다."),
        (48, "비가 오면 행사를 실내 강당으로 옮기겠습니다. 강당 예약은 제가 할게요."),
        (62, "다음 회의는 목요일 오전 열 시입니다. 수고하셨습니다.")]),
    "녹음/새로운 녹음 13.m4a": ("2026-11-09 19:30", [
        (2, "오늘 배운 것을 잊기 전에 말로 남겨 둡니다."),
        (9, "반죽은 냉장고에서 하룻밤 두고, 굽기 전에 한 시간쯤 꺼내 둡니다."),
        (22, "오븐은 이백이십 도로 미리 데우고, 처음 십 분은 물을 뿌려 줍니다.")]),
}
NOTES = {
    "문서/준비물.md": ("2026-07-10 21:00", "# 준비물\n\n- 텐트와 돗자리\n- 물과 간식\n- 여분의 배터리\n"),
    "문서/전시회 계획.md": ("2026-11-02 18:00", "# 전시회 계획\n\n작품은 열두 점. 포스터는 두 가지 안을 만들어 회의에서 고른다.\n"),
}

SCENE, WORDS, SAID = "연기를 뿜는 증기기관차", "바다, 강아지, 생일 케이크", "비가 오면 어디에서 하기로 했지"


# 자료


def fetch(work: Path) -> None:
    """한 번에 하나씩 받고, 서버가 기다리라고 한 만큼 기다린다. 크기와 SHA-1이 다르면 쓰지 않는다."""
    (work / "받은 것").mkdir(parents=True, exist_ok=True)
    for title, *_ in SHOTS.values():
        size, digest = PINS[title]
        target = work / "받은 것" / title
        if target.exists() and target.stat().st_size == size:
            continue
        url = "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(title)
        for _ in range(5):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "noseout-readme-media/1.0"}), timeout=180) as reply:
                    data = reply.read()
                break
            except urllib.error.HTTPError as error:
                if error.code != 429:
                    raise
                wait = int(error.headers.get("Retry-After") or 60)
                print(f"서버가 {wait}초 기다리라고 합니다", flush=True)
                time.sleep(wait + 1)
        else:
            raise SystemExit(f"받지 못했습니다: {title}")
        if len(data) != size or hashlib.sha1(data).hexdigest() != digest:
            raise SystemExit(f"Commons의 파일이 바뀌었습니다. 라이선스를 다시 확인하세요: {title}")
        target.write_bytes(data)
        print(f"받음: {title}", flush=True)
        time.sleep(5)


def ffmpeg(*args: str) -> None:
    from noseout import media

    subprocess.run([media.find("ffmpeg"), "-v", "error", "-y", "-threads", "4", *args], check=True, creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS)


def make(work: Path) -> None:
    """자료 폴더를 새로 만든다."""
    from PIL import Image, ImageOps

    sys.path.insert(0, str(Path(__file__).parent))
    from make_test_data import read_wav, tts_wav, write_wav16
    import numpy as np

    library, parts = work / "자료", work / "조각"
    parts.mkdir(parents=True, exist_ok=True)

    def place(name: str) -> Path:
        path = library / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def dated(path: Path, when: str) -> None:
        stamp = datetime.strptime(when, "%Y-%m-%d %H:%M").timestamp()
        os.utime(path, (stamp, stamp))

    def source(shot: str) -> Path:
        return work / "받은 것" / SHOTS[shot][0]

    # 색 정보를 모두 같게 한다: 이어 붙인 곳에서 바뀌면 ffmpeg가 필터를 다시 시작해, 앱이 읽는 장면의 시각이 밀린다
    same = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709,setsar=1"
    fill = f"scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,fps=25,{same}"
    for name, (when, shots) in FILMS.items():
        made = []
        for shot, start, seconds in shots:
            clip = parts / f"{shot}-{start}-{seconds}.mp4"
            made.append(clip)
            if clip.exists():
                continue
            if source(shot).suffix == ".jpg":
                still = parts / f"{shot}.jpg"
                ImageOps.fit(ImageOps.exif_transpose(Image.open(source(shot))).convert("RGB"), (2560, 1440)).save(still, quality=93)
                ffmpeg("-i", str(still), "-vf", f"zoompan=z='1+0.0006*on':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={seconds * 25}:s=1280x720:fps=25,{same}",
                       "-c:v", "libopenh264", "-b:v", "5M", "-g", "25", str(clip))
            else:
                ffmpeg("-ss", str(start), "-t", str(seconds), "-i", str(source(shot)), "-an", "-vf", fill, "-c:v", "libopenh264", "-b:v", "6M", "-g", "25", str(clip))
        listing = parts / "이을 것.txt"
        listing.write_text("".join(f"file '{clip.as_posix()}'\n" for clip in made), encoding="utf-8")
        ffmpeg("-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", "-movflags", "+faststart", str(place(name)))
        dated(place(name), when)
    for name, (when, shot) in PICTURES.items():
        picture = ImageOps.exif_transpose(Image.open(source(shot))).convert("RGB")
        picture.thumbnail((2400, 2400))
        picture.save(place(name), quality=90)            # EXIF는 옮기지 않는다
        dated(place(name), when)
    for name, (when, lines) in SOUNDS.items():
        said = []
        for number, (start, text) in enumerate(lines):
            voice = parts / f"{Path(name).stem}-{number}.wav"
            tts_wav(text, "ko-KR", voice)
            said.append((start, read_wav(voice)))
        sound = np.random.default_rng(1).normal(0, 40, int((said[-1][0] + len(said[-1][1]) / 16000 + 2) * 16000))
        for start, samples in said:
            sound[start * 16000:start * 16000 + len(samples)] += samples * .6
        write_wav16(np.clip(sound, -32768, 32767), parts / "소리.wav")
        ffmpeg("-i", str(parts / "소리.wav"), "-c:a", "aac", "-b:a", "64k", str(place(name)))
        dated(place(name), when)
    for name, (when, text) in NOTES.items():
        place(name).write_text(text, encoding="utf-8")
        dated(place(name), when)
    print(f"자료: {sum(path.is_file() for path in library.rglob('*'))}개")


# 앱


class Stage:
    """화면 바깥에 띄운 진짜 앱."""

    def __init__(self, work: Path, theme: str = "light"):
        from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
        from PySide6.QtWidgets import QApplication

        self.work, self.library, home = work, work / "자료", work / "home"
        self.qt = QApplication.instance() or QApplication([])
        # offscreen은 Windows의 글꼴을 모른다: 한국어 Windows의 기본 글꼴과 같은 것을 준다
        for file in ("malgun.ttf", "malgunbd.ttf", "SegoeIcons.ttf"):
            QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{file}")
        self.qt.setFont(QFont("Malgun Gothic", 9))
        from noseout import app, look, prefs, preview

        look.read_text_scale = lambda: 1.0
        if theme == "dark":                          # offscreen은 밝기를 바꾸지 못한다: 앱의 어두운 색을 바로 준다
            look.current = lambda: look.DARK
            self.qt.setPalette(QPalette(QColor("#222831")))
        app.install_korean(self.qt)
        self.qt.setQuitOnLastWindowClosed(False)
        home.mkdir(parents=True, exist_ok=True)
        (home / "settings.json").write_text(json.dumps({
            "folders": [str(self.library)], "name_folders": [], "theme": theme, "watch": False, "update_check": "off", "start_in_tray": True,
            "window_small": [20, 20, 600, 460], "window_large": [20, 20, *BIG]}, ensure_ascii=False), encoding="utf-8")
        self._hide_folder(app, preview)
        app.setup_logging(home)
        sys.excepthook = sys.__excepthook__          # 오류 창을 띄우지 않는다
        self.app = app.App(self.qt, home, register_hotkey=False, setup=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""))
        self.app.tray.showMessage = lambda *_: None
        scope = (self.app.settings.folders, self.app.settings.name_folders, self.app.settings.code_folders, self.app.settings.extra_files)
        assert scope == ([str(self.library)], [], [], []), scope          # 이름도 내용도 이 폴더에서만 모은다
        self.window = self.app.window
        self.app.start()
        self.window.summon()
        assert self.until(lambda: self.window.engine_ready, 120), "엔진이 켜지지 않았습니다"

    def _hide_folder(self, app, preview) -> None:
        """자료 폴더의 진짜 자리만 SHOWN으로 바꿔 보인다. 색인과 결과는 그대로다."""
        real, row, show = str(self.library), app.result_row, preview.PathLine.setPlainText

        def result_row(*args, **more):
            made = row(*args, **more)
            return replace(made, detail=made.detail.replace(real, SHOWN))

        app.result_row = result_row
        preview.PathLine.setPlainText = lambda line, text: show(line, text.replace(real, SHOWN))

    def until(self, done, seconds: float) -> bool:
        ends = time.monotonic() + seconds
        while time.monotonic() < ends:
            self.qt.processEvents()
            if done():
                return True
            time.sleep(.004)
        return bool(done())

    def wait(self, seconds: float) -> None:
        self.until(lambda: False, seconds)

    def read(self) -> None:
        """바뀐 것만 읽고, 말한 내용까지 받아쓴다."""
        began = time.monotonic()
        self.app.start_indexing([str(self.library)])
        busy = lambda: self.app.index_active or self.app.speech_active or self.app.speech_job["state"] == "running"  # noqa: E731
        calm = [0.0]

        def done() -> bool:
            calm[0] = 0.0 if busy() else calm[0] or time.monotonic()
            return bool(calm[0]) and time.monotonic() - calm[0] > 4
        assert self.until(done, 900), "다 읽지 못했습니다"
        print(f"읽기 {time.monotonic() - began:.0f}초, 남은 파일 {self.app.left_files}, 받아쓰기 {self.app.speech_job['state']}")

    def ask(self, text: str) -> float:
        """검색 칸에 넣고 내용의 답까지 기다린다."""
        began = time.monotonic()
        self.window.box.setText(text)
        self.settled()
        return time.monotonic() - began

    def settled(self) -> None:
        w = self.window
        assert self.until(lambda: not w.debounce.isActive() and w.text == w.box.text().strip() and w.content_state == "done" and w.list.count(), 30), w.status.text()
        assert w.index_info is not None

    def press(self, key, control=None) -> None:
        """창에 바로 주는 키. Windows에는 입력을 만들지 않는다."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyClick(self.window.box, key, control or Qt.KeyboardModifier.NoModifier)

    def report(self) -> list[dict]:
        from noseout.results import clock

        return [{"순위": n, "파일": Path(hit.path).relative_to(self.library).as_posix(), "점수": round(hit.score, 3),
                 "곳": [f"{clock(m.start)}-{clock(m.end)}" for m in getattr(hit, "moments", None) or []],
                 **({"키워드": {p.word: [clock(m.start) for m in p.moments] for p in hit.parts}, "함께": [clock(s.at) for s in hit.spots]}
                    if getattr(hit, "parts", None) else {})} for n, hit in enumerate(self.window.hits, 1)]

    def check(self) -> None:
        """보이는 글에 이 PC의 경로나 계정 이름이 없는지."""
        from PySide6.QtWidgets import QLabel, QLineEdit, QPlainTextEdit, QTextEdit

        from noseout import app

        texts = [w.text() for kind in (QLabel, QLineEdit) for w in self.window.page.findChildren(kind)]
        texts += [w.toPlainText() for kind in (QPlainTextEdit, QTextEdit) for w in self.window.page.findChildren(kind)]
        for hit in self.window.hits:
            row = app.result_row(hit, False, [])
            texts += [row.title, row.detail]
        for private in {str(self.library), "\\Users\\", "/Users/", REAL_USER}:
            assert not any(private.lower() in text.lower() for text in texts), "진짜 경로가 보입니다"

    def picture(self):
        """창을 실제 모양으로: 제목 표시줄을 얹고 모서리를 둥글게. 앱이 그린 것은 그대로다."""
        from PySide6.QtCore import QPointF, QRectF, Qt
        from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen

        from noseout import app

        w, dark = self.window, self.app.settings.theme == "dark"
        out = QImage(w.width() * SCALE, (w.height() + BAR) * SCALE, QImage.Format.Format_ARGB32_Premultiplied)
        out.setDevicePixelRatio(SCALE)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(.5, .5, w.width() - 1, w.height() + BAR - 1), 8, 8)
        p.setClipPath(shape)
        p.fillRect(QRectF(0, 0, w.width(), BAR), QColor("#202020" if dark else "#F3F3F3"))
        p.drawPixmap(QPointF(10, 8), app.app_icon().pixmap(16, 16))
        p.setPen(QColor("#FFFFFF" if dark else "#1A1A1A"))
        face = QFont("Malgun Gothic")
        face.setPixelSize(12)
        p.setFont(face)
        p.drawText(QRectF(34, 0, 300, BAR), Qt.AlignmentFlag.AlignVCenter, w.windowTitle())
        face = QFont("Segoe Fluent Icons")
        face.setPixelSize(10)
        p.setFont(face)
        for place, sign in enumerate("\uE8BB\uE922\uE921"):
            p.drawText(QRectF(w.width() - 46 * (place + 1), 0, 46, BAR), Qt.AlignmentFlag.AlignCenter, sign)
        p.drawPixmap(QPointF(0, BAR), w.grab())
        p.setClipping(False)
        p.setPen(QPen(QColor("#454545" if dark else "#C4C7CB"), 1))
        p.drawPath(shape)
        p.end()
        return out

    def close(self) -> None:
        self.app.quit()


def save(image, path: Path) -> None:
    """메타데이터 없는 WebP로. 모서리 밖은 투명하다."""
    from PIL import Image

    image = image.convertToFormat(image.Format.Format_RGBA8888)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.frombuffer("RGBA", (image.width(), image.height()), bytes(image.constBits()), "raw", "RGBA", image.bytesPerLine(), 1).save(path, quality=88, method=6)
    print(f"{path.name}: {path.stat().st_size / 1000:,.0f}KB")


def stills(stage: Stage, theme: str) -> None:
    from PySide6.QtCore import Qt

    for name, text in (("scene", SCENE), ("keywords", WORDS), ("speech", SAID)):
        stage.ask(text)
        stage.window.close_preview()
        stage.press(Qt.Key.Key_Down)
        media = stage.window.preview.media
        assert stage.until(lambda: stage.window.preview.stack.currentWidget() is media and media._ready, 15), "미리보기가 열리지 않았습니다"
        media.sound.setMuted(True)
        assert name == "speech" or stage.until(lambda: media._pictures and not media.screen.image.isNull(), 15), "장면이 나오지 않았습니다"
        stage.wait(1.0)
        stage.window.box.deselect()
        stage.check()
        save(stage.picture(), OUT / f"{name}-{theme}.webp")
        if theme == "light":
            print(json.dumps({"친 말": text, "결과": stage.report()[:4]}, ensure_ascii=False))


def film(stage: Stage) -> None:
    """친 것부터 다음 자리로 옮기는 것까지 한 번에, 실제 빠르기로 찍는다. 잘라 내거나 빨리 돌린 곳이 없다."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    stage.ask(WORDS), stage.ask(SCENE)                     # 재생기와 엔진이 처음 켜지는 시간을 찍지 않는다
    stage.press(Qt.Key.Key_Down)
    stage.wait(2)
    stage.window.preview.media.sound.setMuted(True)
    stage.window.close_preview()
    stage.window.box.setText("")
    stage.window.box.setFocus()
    stage.wait(.6)
    from noseout import media

    width, height, pad = (BIG[0] + 40) * SCALE, (BIG[1] + BAR + 40) * SCALE, 20
    raw = stage.work / "화면.mkv"
    encoder = subprocess.Popen([media.find("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{width}x{height}", "-r", str(FPS), "-i", "-",
                                "-c:v", "ffv1", "-threads", "4", "-slices", "4", "-pix_fmt", "bgr0", str(raw)], stdin=subprocess.PIPE)
    frames: queue.Queue = queue.Queue(60)

    def write() -> None:
        while (one := frames.get()) is not None:
            encoder.stdin.write(one[0] * one[1])
        encoder.stdin.close()

    writer = threading.Thread(target=write)
    writer.start()
    began, sent, grabs = time.monotonic(), 0, 0

    def shoot() -> None:
        nonlocal sent, grabs
        due = int((time.monotonic() - began) * FPS) + 1 - sent
        if due <= 0:
            return
        canvas = QImage(width, height, QImage.Format.Format_RGB32)
        canvas.setDevicePixelRatio(SCALE)
        canvas.fill(QColor("#E4E8EC"))
        p = QPainter(canvas)
        at = stage.window.geometry()
        p.drawImage(QPointF(at.x() - 20 + pad, at.y() - 20 + pad), stage.picture())
        p.end()
        frames.put((bytes(canvas.constBits()), due))
        sent, grabs = sent + due, grabs + 1

    def roll(seconds: float, done=None) -> None:
        ends = time.monotonic() + seconds
        while time.monotonic() < ends and not (done and done()):
            stage.qt.processEvents()
            shoot()
            time.sleep(.002)

    def write_in(text: str, each: float) -> None:
        for letter in text:
            stage.window.box.insert(letter)
            roll(each)

    w, view = stage.window, stage.window.preview.media
    fresh = lambda text: w.text == text and w.content_state == "done" and not w.debounce.isActive() and w.list.count()  # noqa: E731
    marks = {}
    roll(.5)
    write_in(SCENE, .085)
    typed = time.monotonic()
    roll(5, lambda: fresh(SCENE))
    marks["첫 결과까지"] = round(time.monotonic() - typed, 2)
    roll(1.3)
    stage.press(Qt.Key.Key_Down)
    roll(5, lambda: view._ready and not view.screen.image.isNull())
    roll(.9)
    view.toggle()
    roll(2.3)
    view.toggle()
    w.box.selectAll()
    roll(.35)
    w.box.insert("")
    write_in(WORDS, .085)
    typed = time.monotonic()
    roll(5, lambda: fresh(WORDS))
    marks["둘째 결과까지"] = round(time.monotonic() - typed, 2)
    roll(.9)
    stage.press(Qt.Key.Key_Down)
    roll(5, lambda: view._ready and not view.screen.image.isNull() and view.each.parts)
    roll(1.5)
    for _ in range(2):
        before = view.bar.position
        stage.press(Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        assert view.bar.position > before, "옮길 다음 자리가 없습니다"
        roll(1.1)
    view.toggle()
    roll(1.6)
    length = time.monotonic() - began
    frames.put(None)
    writer.join()
    assert encoder.wait() == 0
    stage.check()
    print(f"영상 {length:.1f}초, 초당 {grabs / length:.0f}번 그림, {marks}, 옮긴 자리 {view.time.text()}")
    clean = ("-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact")
    ffmpeg("-i", str(raw), "-an", "-vf", "scale=1632:-2:flags=lanczos,format=yuv420p", "-c:v", "libopenh264", "-b:v", "1500k", "-movflags", "+faststart", *clean, str(OUT / "demo.mp4"))
    look = "fps=10,scale=816:-2:flags=lanczos"
    ffmpeg("-i", str(raw), "-filter_complex", f"{look},split[a][b];[a]palettegen=max_colors=160:stats_mode=full[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle",
           *clean, str(OUT / "demo.gif"))
    for name in ("demo.mp4", "demo.gif"):
        print(f"{name}: {(OUT / name).stat().st_size / 1e6:.2f}MB")


def sources() -> None:
    """docs/media/SOURCES.md: 화면에 나오는 것의 출처."""
    used = {shot for _, shots in FILMS.values() for shot, *_ in shots} | {shot for _, shot in PICTURES.values()}
    rows = [f"| [{title}](https://commons.wikimedia.org/wiki/File:{urllib.parse.quote(title.replace(' ', '_'))}) | {maker} | {terms} |"
            for name, (title, maker, terms) in SHOTS.items() if name in used]
    (OUT / "SOURCES.md").write_text("\n".join([
        "# 화면 사진과 시연 영상의 출처", "",
        "이 폴더의 사진과 영상은 `scripts/shoot_readme.py`가 만들었습니다(이 파일도). 화면 속의 영상과 사진은 아래의 파일을 자르고 이어 붙인 것입니다. 모두 CC0이거나 퍼블릭 도메인입니다.", "",
        "| Wikimedia Commons의 파일 | 만든 사람 | 라이선스 |", "| --- | --- | --- |", *rows, "",
        "- 사진으로 만든 장면은 천천히 다가가게 움직인 것입니다. 소리는 모두 뺐습니다.",
        "- 녹음에서 한 말과 문서의 글은 직접 지었습니다. 말은 Windows의 한국어 음성 합성으로 읽었고, 그 소리는 저장소에 넣지 않았습니다. 화면에는 앱이 받아쓴 글만 보입니다.",
        "- 파일 이름, 날짜, `D:\\자료` 폴더는 지어낸 것입니다.", ""]), encoding="utf-8")


REAL_USER = os.environ.get("USERNAME") or "\\Users\\"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, default=ROOT / ".tmp" / "readme")
    parser.add_argument("--theme", choices=("light", "dark"), default="light", help="stills를 이 밝기로만 (따로 도는 프로세스가 쓴다)")
    parser.add_argument("what", nargs="*")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    steps = args.what or ["fetch", "make", "read", "stills", "film"]
    work = args.work.resolve()
    # 앱과 그 자식이 이 폴더 밖에 쓰지 않게 한다. Qt와 앱을 불러오기 전이어야 한다
    for name, folder in {"NOSEOUT_HOME": "home", "TEMP": "tmp", "TMP": "tmp", "LOCALAPPDATA": "user/local", "APPDATA": "user/roaming", "USERPROFILE": "user"}.items():
        (work / folder).mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(work / folder)
    screen = work / "screen.json"
    screen.write_text(json.dumps({"screens": [{"name": "readme", "x": 0, "y": 0, "width": SCREEN[0] * SCALE, "height": SCREEN[1] * SCALE, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}))
    os.chdir(work)                                          # configfile의 경로에는 드라이브의 ':'를 쓸 수 없다
    os.environ.update(QT_QPA_PLATFORM="offscreen:configfile=screen.json", QT_SCALE_FACTOR=str(SCALE))
    sys.path.insert(0, str(ROOT / "src"))
    if steps == ["sources"]:
        return sources()
    if "fetch" in steps:
        fetch(work)
    if "make" in steps:
        make(work)
    if not {"read", "find", "stills", "film"} & set(steps):
        return None
    OUT.mkdir(parents=True, exist_ok=True)
    stage = Stage(work, args.theme)
    try:
        if "read" in steps:
            stage.read()
        if "find" in steps:
            for text in steps[steps.index("find") + 1:]:
                print(json.dumps({"친 말": text, "걸린 시간": round(stage.ask(text), 2), "결과": stage.report()[:5]}, ensure_ascii=False))
            return None
        if "stills" in steps:
            stills(stage, args.theme)
        if "film" in steps:
            film(stage)
    finally:
        stage.close()
    if "stills" in steps and not args.what:                 # 밝기는 앱을 새로 띄워 바꾼다
        subprocess.run([sys.executable, __file__, "--work", str(work), "--theme", "dark", "stills"], check=True)
    sources()
    return None


if __name__ == "__main__":
    main()
