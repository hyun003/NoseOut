"""장치를 고를 때 견주는 맞는 답(src/noseout/assets/device_check.json)을 만든다.
모델, 시험 입력(devices.TEXT, picture, sound), 엔진의 셈을 바꾸는 판이 바뀌었을 때만 다시 만든다. CUDA가 되는 PC에서 돌린다."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from noseout import devices, engine  # noqa: E402

if not any(card.cuda for card in devices.cards()):
    sys.exit("CUDA로 돌릴 수 없는 PC입니다.")
with engine.Embedder() as running:
    found = {name: [round(float(x), 6) for x in vector] for name, (vector, _) in devices.answers(running).items()}
devices.CHECK.write_text(json.dumps(found, separators=(",", ":")) + "\n", encoding="utf-8")
print(f"{devices.CHECK.name}: {devices.CHECK.stat().st_size:,} bytes")
