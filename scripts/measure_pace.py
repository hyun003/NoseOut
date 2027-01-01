"""파일 종류마다 읽는 데 걸리는 시간을 잰다(pace.py의 COSTS). 흔한 크기의 파일을 만들어 실제 엔진으로 색인한다.

    python scripts/measure_pace.py <빈 폴더> [--cpu] [--few]

--cpu는 GPU를 숨겨 CPU만으로 돌린다. --few는 종류마다 두 개씩만 읽는다(CPU에서 3분쯤)."""

from __future__ import annotations

import argparse
import os
import random
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image, ImageDraw, ImageFilter  # noqa: E402
from PySide6.QtCore import QMarginsF, QPoint  # noqa: E402
from PySide6.QtGui import QGuiApplication, QPageSize, QPainter, QPdfWriter  # noqa: E402

from noseout import engine, media, pace  # noqa: E402
from noseout.indexer import Indexer  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

WORDS = ("회의 자료 예산 분기 매출 계획 담당 일정 고객 요청 검토 결과 보고 제품 출시 지역 평균 비교 정리 확인 내용 다음 지난 이번 부서 "
         "project budget review schedule report customer release note summary design").split()


def text(chance: random.Random, count: int) -> str:
    return " ".join(chance.choice(WORDS) + ("." if i % 12 == 11 else "") for i in range(count))


def make(folder: Path, few: bool) -> None:
    chance, each = random.Random(5), 2 if few else 8
    for i in range(each):
        noise = Image.effect_noise((1000, 750), 60).convert("RGB").filter(ImageFilter.GaussianBlur(1)).resize((4000, 3000))
        ImageDraw.Draw(noise).ellipse((500 + 90 * i, 600, 2600, 2400), fill=(200 - 9 * i, 90, 40 + 20 * i))
        noise.save(folder / f"사진 {i}.jpg", quality=88)
        shot = Image.new("RGB", (1920, 1080), "white")
        draw = ImageDraw.Draw(shot)
        for line in range(40):
            draw.text((60, 30 + 25 * line), text(chance, 14).encode("ascii", "ignore").decode() or "report", fill="black")
        shot.save(folder / f"Screenshot {i}.png")
        (folder / f"짧은 글 {i}.txt").write_text(text(chance, 300), encoding="utf-8")
        (folder / f"긴 글 {i}.txt").write_text(text(chance, 12000), encoding="utf-8")
        for name, pages in (("짧은", 4), ("긴", 30)):
            if name == "긴" and i >= max(1, each // 2):
                continue
            writer = QPdfWriter(str(folder / f"{name} 문서 {i}.pdf"))
            writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
            writer.setPageMargins(QMarginsF(15, 15, 15, 15))
            painter = QPainter(writer)
            for page in range(pages):
                if page:
                    writer.newPage()
                for row in range(32):
                    painter.drawText(QPoint(0, 300 + 400 * row), text(chance, 9))
            painter.end()
    tool = media.find("ffmpeg")
    if not tool:
        return
    for i, minutes in enumerate((1, 3) if few else (1, 2, 4, 8)):
        common = [tool, "-v", "error", "-y", "-f", "lavfi", "-i"]
        sound = f"anoisesrc=color=pink:duration={60 * minutes}:seed={i}:amplitude=0.3"
        subprocess.run([*common, sound, "-b:a", "128k", str(folder / f"녹음 {i}.mp3")], check=True)
        if i < (1 if few else 3):
            subprocess.run([*common, f"testsrc2=size=1280x720:rate=30:duration={60 * minutes}", "-f", "lavfi", "-i", sound, "-c:v",
                            "mpeg4", "-b:v", "2M", "-c:a", "aac", "-shortest", str(folder / f"영상 {i}.mp4")], check=True)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("folder", type=Path)
    options.add_argument("--cpu", action="store_true")
    options.add_argument("--few", action="store_true")
    asked = options.parse_args()
    app = QGuiApplication.instance() or QGuiApplication([])
    files = asked.folder / ("few" if asked.few else "many")
    if not files.exists():
        files.mkdir(parents=True)
        make(files, asked.few)
    if asked.cpu:            # 층을 하나도 올리지 않아도(gpu_layers=0) CUDA 빌드는 큰 계산을 GPU에 넘긴다. GPU를 숨겨야 정말 CPU만 쓴다
        os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    config = engine.ServerConfig(gpu_layers=0) if asked.cpu else engine.ServerConfig()
    started = time.perf_counter()
    running = engine.Embedder(config)
    print(f"엔진을 띄우는 데 {time.perf_counter() - started:.1f}초")
    print("글 하나(PROBE):", [round(pace.probe(running), 3) for _ in range(3)])
    spent, last, sizes = defaultdict(list), [0.0], {p.name: p.stat().st_size for p in files.iterdir()}
    with IndexStore(asked.folder / f"{'cpu' if asked.cpu else 'gpu'}-{files.name}-{int(time.time())}.sqlite") as store, running:
        running.embed_image(str(next(files.glob("*.jpg"))))          # 첫 그림은 준비하느라 늦다

        def step(_done, _total, path, result) -> None:
            now = time.perf_counter()
            spent[Path(path).name].append(now - last[0])
            last[0] = now

        last[0] = time.perf_counter()
        Indexer(store, running).sync([files], progress=step)
        kinds = {Path(path).name: kind for path, kind in store.db.execute("SELECT path, kind FROM files")}
    groups = defaultdict(list)
    for name, seconds in spent.items():
        groups[kinds[name], name.rsplit(" ", 1)[0]].append((sum(seconds), sizes[name] / 1e6))
    for (kind, name), rows in sorted(groups.items()):
        print(f"{kind:10} {name:12} {len(rows)}개  평균 {sum(r[0] for r in rows) / len(rows):7.2f}초  {sum(r[1] for r in rows) / len(rows):6.2f}MB  "
              + " ".join(f"{s:.1f}/{m:.1f}MB" for s, m in rows))
    print(f"모두 {sum(s for rows in groups.values() for s, _ in rows):.0f}초")
    del app


if __name__ == "__main__":
    main()
