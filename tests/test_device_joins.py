"""장치 고르기(devices.py)가 다른 기능과 만나는 곳: 엔진을 띄우는 길, 쉬었다 다시 켜기, 바뀐 파일, 뺀 폴더, 걸리는 시간, 지우기
(가짜 그래픽카드와 가짜 엔진)."""

import ast
import json
import logging
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
import requests  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import __main__ as command, app, devices, engine, erase, logs, pace, prefs, services, transcripts  # noqa: E402
from noseout.devices import Chooser  # noqa: E402
from noseout.indexer import Indexer, check_versions  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from speech_lab import Voices, lab, said  # noqa: E402,F401
from test_devices import LOST, NVIDIA, RADEON, REFUSED, RIGHT, Engine, pc, settled  # noqa: E402,F401
from test_first_run import wait_for  # noqa: E402
from test_index_isolation import states  # noqa: E402
from test_review_fixes import LONG, folder_with  # noqa: E402

SOURCE = Path(engine.__file__).parent


@pytest.fixture
def qt():
    return QApplication.instance() or QApplication([])


# 엔진을 띄우는 길


def test_engines_are_started_in_one_place():
    """엔진 프로그램은 engine.start만 실행하고, 엔진은 engine.launch와 장치 고르기만 만든다. 그래서 어디서 쓰든 확인한 장치다."""
    made, run = set(), set()
    for path in SOURCE.glob("*.py"):
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.FunctionDef):
                continue
            calls = [ast.unparse(node) for node in ast.walk(function) if isinstance(node, ast.Call)]
            if any(call.startswith(("Embedder(", "engine.Embedder(")) for call in calls):
                made.add(f"{path.stem}.{function.name}")
            if any(call.startswith("subprocess.") and ("SERVER_EXE" in call or "config.exe" in call or path.stem == "engine") for call in calls):
                run.add(f"{path.stem}.{function.name}")
    assert made == {"engine.launch", "devices._try", "devices._start"} and run == {"engine.start"}


def _search(folder):
    service = services.SearchService(folder / "index.sqlite")
    service.start()
    return service.embedder


def _wake(folder):
    service = services.SearchService(folder / "index.sqlite")
    service.start()
    service.used_at -= services.REST_SECONDS + 1
    service.rest()
    assert service.resting
    service.wake()
    service._launcher.shutdown(wait=True)
    return service.embedder


ROUTES = {
    "색인": lambda folder: services.IndexService(folder / "index.sqlite")._engine(),
    "받아쓰기": lambda folder: services.IndexService(folder / "index.sqlite")._speech_factory[1](),
    "캡처": lambda folder: services.CaptureService(folder / "index.sqlite")._factory(lambda: False),
    "찾기와 예시": _search,
    "쉬었다 켜기": _wake,
}


@pytest.mark.parametrize("route", ROUTES)
def test_wrong_card_answers_nobody(pc, tmp_path, monkeypatch, qt, route):
    """CUDA가 틀린 답을 내는 PC에서 앱을 처음 켰다. 어느 길로 엔진을 받아도 CPU의 맞는 답이다."""
    pc.cards, pc.wrong = [NVIDIA], {""}
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    running = ROUTES[route](tmp_path)
    assert (running.embed_texts(["글"])[0] == RIGHT["text"]).all() and not running.on_card and pc.open() == ["none"]
    running.close()


@pytest.mark.parametrize("what", [["index", "{folder}"], ["search", "글"]])
def test_command_line_goes_the_same_way(pc, tmp_path, monkeypatch, capsys, what):
    """명령줄도 앱과 같은 색인에 적는다."""
    pc.cards, pc.wrong = [NVIDIA], {""}
    db, root = tmp_path / "data" / "index.sqlite", folder_with(tmp_path, {"a.txt": LONG})
    db.parent.mkdir()
    with IndexStore(db) as store:
        check_versions(store)
    answered, real = [], Engine.embed_texts

    def embed_texts(self, texts):
        if texts[0] != devices.prompts.document(devices.TEXT):
            answered.append(self.device)
        return real(self, texts)

    monkeypatch.setattr(Engine, "embed_texts", embed_texts)
    monkeypatch.setattr(engine, "chooser", None)
    assert command.main(["--db", str(db), *(word.format(folder=root) for word in what)]) == 0
    assert answered and set(answered) == {"none"} and not pc.open()


# 쉬기와 장치


@pytest.fixture
def service(pc, tmp_path, monkeypatch, qt):
    """NVIDIA PC에서 한 번 찾은 검색 서비스."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        check_versions(store)
    pc.cards = [NVIDIA]
    monkeypatch.setattr(engine, "chooser", settled(tmp_path))
    pc.engines.clear()
    made = services.SearchService(tmp_path / "index.sqlite")
    made.told = []
    made.failed.connect(lambda request, text: made.told.append(text))
    made.start()
    made.search(1, "등대")
    assert pc.open() == [""] and not made.told
    yield made
    made.shutdown()


def idle(service):
    service.used_at -= services.REST_SECONDS + 1
    service.rest()


def wake(service):
    service.wake()
    service._launcher.shutdown(wait=True)
    service._launcher = None
    QApplication.processEvents()


def test_resting_engine_is_not_a_bad_card(pc, service):
    """쓰지 않아 껐다: 고장도, 그래픽카드의 문제도 아니다. 그래픽카드로 다시 켠다."""
    idle(service)
    assert service.resting and not service._engine_down and not engine.chooser._rests and "그래픽카드" in engine.chooser.said()
    wake(service)
    assert not service.resting and pc.open() == [""]


def test_bad_card_is_not_a_dead_engine(pc, service):
    """그래픽카드가 안 되어 CPU로 이었다: 찾기는 그대로 되고, 검색 엔진이 끊긴 것으로 세지 않는다. 쉬었다 켜도 그래픽카드가 쉬는 동안은 CPU다."""
    pc.fails = lambda device, kind, content: LOST if device == "" else None
    service.search(2, "항구")
    service.search(3, "바다")
    assert pc.open() == ["none"] and not service._engine_down and not service.resting and not service.told
    engine.chooser.trouble("cuda", at_once=True)
    idle(service)
    assert service.resting and not service._engine_down          # 앞서 죽은 그래픽카드의 엔진을 지금 것으로 보지 않는다
    wake(service)
    assert pc.open() == ["none"]
    pc.fails = lambda device, kind, content: None
    idle(service)
    pc.now += devices.LONGEST_REST + 1                           # 그래픽카드가 다 쉬었다
    wake(service)
    assert pc.open() == [""] and not service.told


def test_engine_that_died_alone_is_not_resting(pc, service):
    """아무도 쓰지 않는 사이 스스로 죽었다: 쉬는 것이 아니고, 그래픽카드의 문제로 세지도 않는다. 다음에 찾을 때 켠다."""
    pc.engines[-1].dead = True
    idle(service)
    assert service._engine_down and not service.resting and not engine.chooser._rests
    service.search(2, "항구")
    assert pc.open() == [""] and not service._engine_down and not service.told


def test_waking_again_waits_only_when_the_cpu_fails_too(pc, service):
    """켤 때 그래픽카드가 안 되면 CPU로 켠다: 사용자에게 알릴 일이 아니다. 둘 다 안 될 때만 잠시 뒤에 다시 켠다."""
    idle(service)
    pc.broken = {"": RuntimeError("llama-server exited with 1")}
    wake(service)
    assert pc.open() == ["none"] and not service.resting and not service._no_wake
    idle(service)
    pc.broken = {"": RuntimeError("llama-server exited with 1"), "none": RuntimeError("llama-server exited with 1")}
    service._stop.wait = lambda seconds: None                    # 다시 해 보기 전에 기다리지 않는다
    wake(service)
    assert service.resting and service._no_wake and not pc.open()
    pc.broken = {}
    engines = len(pc.engines)
    service.wake()                                               # 60초가 지나지 않았다
    assert len(pc.engines) == engines and service.resting
    service._no_wake = (service._no_wake[0] - services.WAKE_AGAIN - 1, service._no_wake[1])
    wake(service)
    assert pc.open() and not service.resting


def test_choice_made_while_resting_is_used_when_it_wakes(pc, service):
    idle(service)
    engine.chooser.only_cpu = True
    wake(service)
    assert pc.open() == ["none"] and engine.chooser.said() == "CPU로만 읽습니다."


def test_example_vectors_are_not_kept_from_a_card_that_got_stuck(pc, service, monkeypatch):
    """예시의 벡터도 검색어의 것과 같이 버린다."""
    service._example_vectors["예시"] = service._vectors["말"] = RIGHT["text"]
    service.embedder.doubted = (b"x",)
    service.search(2, "항구")
    assert "예시" not in service._example_vectors and "말" not in service._vectors


# 바뀐 파일, 뺀 폴더


def test_trouble_with_telling_does_not_fail_the_request(pc, sailing):
    """앱을 끄는 사이 그래픽카드가 죽었다: 알릴 창이 없어져 오류가 나도, CPU가 이어받은 요청은 그대로 끝난다."""
    def gone():
        raise RuntimeError("Signal source has been deleted")

    engine.chooser.changed = gone
    pc.fails = lambda device, kind, content: LOST if device == "Vulkan0" and content == "글" else None
    with engine.launch(True) as running:
        assert running.embed_texts(["글"]).shape == (1, 768) and not running.on_card


@pytest.fixture
def sailing(pc, tmp_path, monkeypatch):
    """Vulkan으로 읽는 PC와 글 하나."""
    pc.cards = [RADEON]
    monkeypatch.setattr(engine, "chooser", settled(tmp_path))
    return folder_with(tmp_path, {"안/a.txt": LONG, "b.txt": LONG * 2})


def reading(db, root, **options):
    with IndexStore(db) as store:
        report = Indexer(store, engine.launch, **options).sync([root])
        vectors = dict(store.db.execute("SELECT path, count(vec) FROM files LEFT JOIN segments ON file = files.id GROUP BY path"))
        return report, states(store), {Path(path).name: count for path, count in vectors.items()}


@pytest.mark.parametrize("error", [LOST, REFUSED, engine.BadAnswer("zeros")])
def test_file_that_changes_while_the_cpu_does_it_again(pc, tmp_path, sailing, error):
    """그래픽카드에서 안 된 것을 CPU로 다시 하는 사이에 파일이 바뀌었다: 맞게 셈했어도 옛 내용이므로 적지 않는다."""
    target = sailing / "안" / "a.txt"
    changed = []

    def fails(device, kind, content):
        if kind != "text" or devices.TEXT[:20] in content or LONG[:20] not in content:
            return None
        if device == "Vulkan0":
            return error
        if not changed:
            changed.append(target.write_text("새 내용 " + LONG, encoding="utf-8"))
        return None

    pc.fails = fails
    report, found, vectors = reading(tmp_path / "index.sqlite", sailing / "안")
    assert changed and report.results[str(target)].startswith("retry later") and found == {"a.txt": "pending"} and vectors == {"a.txt": 0}
    pc.fails = lambda device, kind, content: None
    assert reading(tmp_path / "index.sqlite", sailing / "안")[1:] == ({"a.txt": "done"}, {"a.txt": 1})


def test_folder_left_out_while_the_cpu_does_it_again(pc, tmp_path, sailing):
    """그 사이 사용자가 폴더를 뺐다: 읽던 파일이 끝나자마자 지우고, 이상한 답을 다시 만드는 일도 그 파일을 되살리지 않는다."""
    db, out = tmp_path / "index.sqlite", sailing / "안"
    service = services.IndexService(db)
    service.set_scope([str(sailing)], [], [], [])
    service.narrow()
    left = []

    def fails(device, kind, content):
        if kind != "text" or devices.TEXT[:20] in content or len(content) > len(LONG) * 1.5:       # b.txt는 그대로 읽는다
            return None
        if device == "Vulkan0":
            return engine.BadAnswer("zeros")
        if not left:
            service.set_scope([str(sailing)], [str(out)], [], [])
            left.append(service.narrow())
        return None

    pc.fails = fails
    service.run([str(sailing)])
    with IndexStore(db) as store:
        assert left and states(store) == {"b.txt": "done"}
        file = store.upsert_file(str(out / "a.txt"), "text", 10, 1.0, 1, 1)       # 아직 지우지 않은 뺀 파일에 잘못된 행이 있다
        store.add_segment(file, "chunk", "text", vector=RIGHT["text"])
        store.db.execute("UPDATE files SET state = 'done' WHERE id = ?", (file,))
        store.db.execute("UPDATE segments SET vec = x'00' WHERE file = ?", (file,))
        store.commit()
    asked = []
    pc.fails = lambda device, kind, content: asked.append(content) if kind == "text" and devices.TEXT[:20] not in content else None
    service.run([str(sailing)])
    service.erase(False)
    with IndexStore(db) as store:
        assert states(store) == {"b.txt": "done"} and not asked


def test_sentences_of_a_folder_left_out_are_not_sent_again(lab, tmp_path):  # noqa: F811
    """뺀 녹음(설정 창을 닫기 전이라 아직 남아 있다)의 잘못된 문장은 엔진에 보내지 않는다. 다시 넣으면 만든다."""
    voices = Voices(said((3, "얼룩말은 아프리카에 산다.")))
    check_versions(lab.store)
    lab.record()
    lab.run(voices)
    lab.store.db.execute("UPDATE lines SET vec = x'00'")
    lab.store.commit()
    voices.texts.clear(), voices.launched.clear()
    service = services.IndexService(lab.store.path, embedder_factory=lambda: None, speech_factory=(voices.recognizer, voices.embedder))
    service.transcribe([str(lab.folder)], [str(lab.folder)])
    lab.run(voices, allowed=lambda path: False)
    assert not voices.launched and not voices.texts and transcripts.odd(lab.store)
    service.transcribe([str(lab.folder)], [])
    assert voices.launched == ["text"] and not transcripts.odd(lab.store)


# 걸리는 시간


def test_pace_is_that_of_the_device_that_reads(pc, tmp_path):
    """찾는 엔진의 빠르기(0.4초)를 그대로 쓰면 그래픽카드로 읽는 PC에서 열 배쯤 길게 말하게 된다."""
    pc.cards, pc.speed = [RADEON], {"Vulkan0": 0.04, "none": 0.4}
    chooser = Chooser(tmp_path)
    assert chooser.pace(0.4) is None and chooser.undecided               # 아직 정하지 않았다
    chooser.settle()
    assert chooser.pace(0.4) == chooser.pace(None) == pytest.approx(0.04) and not chooser.undecided
    chooser.lacking = "room"                                             # 지금은 CPU로 읽는다
    assert chooser.pace(0.4) == 0.4
    chooser.lacking = ""
    chooser.trouble(chooser.target(True), at_once=True)
    assert chooser.pace(0.4) == 0.4
    chooser.only_cpu = True
    assert chooser.pace(0.4) == 0.4 and chooser.pace(None) is None
    pc.cards, pc.mark, pc.speed = [NVIDIA], "nvidia", {"": 0.03}
    chooser = settled(tmp_path)
    assert chooser.pace(0.02) == 0.02 and chooser.pace(None) == pytest.approx(0.03)       # 같은 장치면 여러 번 잰 쪽
    chooser.trouble("cuda", at_once=True)
    assert chooser.pace(0.02) is None                                    # 그래픽카드로 잰 값으로 CPU를 말하지 않는다
    pc.cards, pc.mark = [], "none"
    chooser = settled(tmp_path)
    assert chooser.pace(0.4) == 0.4


def test_device_is_timed_with_the_same_text():
    assert devices.TEXT == pace.PROBE


@pytest.fixture
def first_run(pc, tmp_path, monkeypatch, qt):
    """처음 켠 앱. 고른 폴더에는 글 2,000개가 있다고 센다."""
    made = []

    def launch(**settings):
        monkeypatch.setattr(app.App, "choose_device", True)
        monkeypatch.setattr(app, "check_folder", lambda path: None)
        monkeypatch.setattr(app, "QUIET_SECONDS", 0.0)
        one = app.App(qt, tmp_path / "home", register_hotkey=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""))
        one.setup.drive_box.setChecked(False)                            # 이 PC의 드라이브를 걷지 않는다
        made.append(one)
        one.start()
        return one

    yield launch
    pc.on_start = lambda device: None
    for one in made:
        one.quit()


def choose(setup, folder):
    assert setup.add_folder(str(folder))
    row = next(row for row in setup.rows if row.path == str(folder))
    assert wait_for(lambda: row.count is not None and row.count.done)


@pytest.mark.parametrize("card, speed, told", [(RADEON, {"Vulkan0": pace.FAST, "none": pace.SLOW}, pace.FAST), (None, {"none": pace.SLOW}, pace.SLOW)])
def test_first_window_does_not_wait_for_the_measuring(pc, first_run, tmp_path, monkeypatch, card, speed, told):
    """장치를 재는 동안에도 첫 실행 창이 뜨고 폴더를 고를 수 있다. 숫자는 지어내지 않고, 정해지면 그 장치의 빠르기로 말한다."""
    import threading

    held = threading.Event()
    real = pc.list
    monkeypatch.setattr(devices, "cards", lambda stop=None: held.wait(20) and real(stop))
    monkeypatch.setattr(services.pace, "probe", lambda embedder: speed["none"])
    pc.cards, pc.speed = [card] if card else [], speed
    one = first_run()
    assert wait_for(one.setup.isVisible) and wait_for(lambda: one.chooser.settling)
    choose(one.setup, folder_with(tmp_path, {f"{n}.txt": LONG for n in range(3)}))
    assert one.setup.total.text() == "모두 3개 · 걸리는 시간을 셈하는 중" and one.indexing.pace() is None
    held.set()
    assert wait_for(lambda: one.setup.probe is not None)
    assert one.setup.probe == one.indexing.pace() == pytest.approx(told) and one.setup.total.text() == "모두 3개 · 1분 안쪽"


def test_changing_the_device_changes_the_estimate(pc, first_run, monkeypatch):
    monkeypatch.setattr(services.pace, "probe", lambda embedder: embedder.embed_texts(["글"]) is not None and pace.SLOW)
    pc.cards, pc.speed = [RADEON], {"Vulkan0": pace.FAST}
    one = first_run()
    assert wait_for(lambda: one.setup.probe == pytest.approx(pace.FAST))
    assert one.apply_preferences({"device": "cpu"}) is None
    assert wait_for(lambda: one.setup.probe == pace.SLOW) and one.indexing.pace() == pace.SLOW
    assert one.apply_preferences({"device": "auto"}) is None
    assert wait_for(lambda: one.setup.probe == pytest.approx(pace.FAST))


def test_estimate_gives_up_when_nothing_can_be_measured(pc, first_run, tmp_path, monkeypatch):
    """정하지도 재지도 못했다: 언제까지나 셈하는 중이라고 하지 않는다."""
    monkeypatch.setattr(devices, "fingerprint", lambda: 1 / 0)
    monkeypatch.setattr(services.pace, "probe", lambda embedder: 1 / 0)
    one = first_run()
    choose(one.setup, folder_with(tmp_path, {"a.txt": LONG}))
    assert wait_for(lambda: one.setup.total.text() == "모두 1개 · 걸리는 시간은 시작하고 몇 분 뒤에 알려 드립니다.")


# 켤 때와 지우기


def test_erasing_at_the_start_does_not_wait_for_the_measuring(pc, first_run, tmp_path, monkeypatch):
    """꺼져 있던 사이 뺀 폴더가 있으면 켜자마자 지운다. 장치를 재는 몇십 초를 기다리지 않는다."""
    order = []
    real = services.IndexService._erase
    monkeypatch.setattr(services.IndexService, "_erase", lambda self, now=False: (order.append("erase"), real(self, now)))
    monkeypatch.setattr(Chooser, "settle", lambda self, stop=None: order.append("settle"))
    first_run()
    assert wait_for(lambda: "settle" in order) and order[:2] == ["erase", "settle"]


def test_erasing_everything_keeps_what_is_known_of_the_card(pc, tmp_path, monkeypatch):
    """device.json에는 그래픽카드의 이름과 걸린 시간뿐이다: 모두 지우기가 남기고, 쓰다 만 것만 치운다."""
    pc.cards = [RADEON]
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    service = services.IndexService(tmp_path / "index.sqlite")
    root = folder_with(tmp_path, {"비밀 회의.txt": "얼룩말 " + LONG})
    service.settle_device()
    service.run([str(root)])
    service.release_engine()
    saved = json.loads((tmp_path / devices.FILE).read_text(encoding="utf-8"))
    assert set(saved) == {"mark", "way", "title", "shared", "nth", "cpu_seconds", "cards"}
    assert not [word for word in ("비밀", "얼룩말", "chosen", str(tmp_path)[:12]) if word in json.dumps(saved, ensure_ascii=False)]
    left = tmp_path / f"{devices.FILE}.ab12cd_9.tmp"
    erase.begin(tmp_path, False)
    outcome = erase.carry_out(tmp_path, 1, 0)
    assert outcome.whole and not outcome.notes and not (tmp_path / "index.sqlite").exists()
    assert json.loads((tmp_path / devices.FILE).read_text(encoding="utf-8")) == saved
    left.write_text("{", encoding="utf-8")
    erase.resume(tmp_path)                                               # 다음에 켤 때
    assert not left.exists() and (tmp_path / devices.FILE).exists()


def test_row_made_again_says_nothing_about_the_file(tmp_path, pc, monkeypatch):
    """다시 읽을 표시에는 파일 번호와 때만 있다. 파일을 지우면 표시도 함께 없어진다."""
    pc.cards = [RADEON]
    monkeypatch.setattr(engine, "chooser", settled(tmp_path))
    root = folder_with(tmp_path, {"a.txt": LONG})
    reading(tmp_path / "index.sqlite", root)
    with IndexStore(tmp_path / "index.sqlite") as store:
        vector, = store.db.execute("SELECT vec FROM segments WHERE vec IS NOT NULL").fetchone()
        file, = store.files_with(vector)
        store.forget_vector(file, vector)
        assert json.loads(store.db.execute("SELECT info FROM files").fetchone()[0] or "{}").keys() <= {"chunks", "chars", "cut"}
        store.remove_file(file)
        store.commit()
        assert not store.files_with(vector) and not store.db.execute("SELECT 1 FROM files").fetchone()


@pytest.mark.parametrize("error", [engine.BadAnswer("not a vector"), devices.WrongAnswers("cosine 0.1"), devices.NotNow("room")])
def test_log_says_why_the_card_was_not_used(error):
    """앱이 쓴 글이라 사용자의 것이 없다. 종류만 적으면 그래픽카드를 쓰지 않은 까닭을 알 수 없다."""
    assert str(error) in logs.describe(error)


def test_device_line_stays_one_line_of_the_status(first_run, pc):
    """모두 지우는 동안에도 그래픽카드의 줄은 그대로다: 지우는 것이 아니다."""
    pc.cards = [RADEON]
    one = first_run()
    one.preferences.show()
    line = one.preferences.stats_labels["device"]
    assert wait_for(lambda: line.text() == f"그래픽카드({RADEON.title})로 읽습니다.")      # 정하면 묻지 않아도 바뀐다
    one.preferences.forget()
    assert line.text() == f"그래픽카드({RADEON.title})로 읽습니다." and one.preferences.stats_labels["ai"].text() == "지우는 중"
    one.preferences.hide()


@pytest.mark.parametrize("card", [NVIDIA, RADEON])
def test_log_of_the_device_choice_has_nothing_of_the_user(pc, tmp_path, monkeypatch, card):
    """장치를 재고, 적고, 확인하고, CPU로 잇는 동안 나는 모든 오류에 사용자의 경로와 글을 섞어 본다. 기록에는 종류만 남는다."""
    private = tmp_path / "사용자" / "비밀 폴더"
    handler = logs.LogFile(tmp_path)
    devices.log.addHandler(handler)
    level = devices.log.level
    devices.log.setLevel(logging.INFO)
    lost = [OSError(13, "denied", str(private / "일기.txt")), RuntimeError(f"broke at {private}"), requests.ConnectionError(f"일기의 글 {private}")]
    try:
        for error in lost:
            pc.cards, pc.broken, pc.wrong = [card], {card.device if card is RADEON else "": error}, set()
            pc.mark = str(error)                                             # 새 드라이버
            settled(tmp_path / "broken").launch(True).close()
            pc.broken = {}
            chooser = settled(tmp_path / "right")
            pc.fails = lambda device, kind, content, error=error: requests.ConnectionError(str(error)) if device != "none" and content == "일기의 글" else None
            with chooser.launch(True) as running:
                running.embed_texts(["일기의 글"])
            pc.broken = {"none": error}
            with chooser.launch(True) as running, pytest.raises(requests.ConnectionError):
                running.embed_texts(["일기의 글"])
            pc.broken, pc.fails = {}, lambda device, kind, content: None
        pc.wrong = {card.device if card is RADEON else ""}
        pc.mark = "wrong"
        with monkeypatch.context() as patch:
            patch.setattr(devices.prefs, "atomic_write", lambda *_: (_ for _ in ()).throw(lost[0]))
            settled(tmp_path / "unsaved")
            patch.setattr(devices, "CHECK", private / "device_check.json")
            settled(tmp_path / "unchecked")
            (tmp_path / "damaged").mkdir()
            (tmp_path / "damaged" / devices.FILE).write_text(json.dumps({"mark": str(private)}), encoding="utf-8")
            Chooser(tmp_path / "damaged").changed()
        told = Chooser(tmp_path / "told")
        told.changed = lambda: (_ for _ in ()).throw(lost[1])
        told.settle()
    finally:
        devices.log.removeHandler(handler)
        devices.log.setLevel(level)
        handler.close()
    text = (tmp_path / logs.NAME).read_text(encoding="utf-8")
    for event in ("did not work", "trying the CPU", "CPU engine did not start either", "could not be saved", "answers could not be read",
                  "remembered device could not be read", "could not be told", "is not used", "device: "):
        assert event in text, event
    assert not any(word in text for word in ("사용자", "비밀", "일기", str(tmp_path), tmp_path.as_posix()))
