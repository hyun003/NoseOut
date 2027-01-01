"""새 버전 알림: 언제 묻고 언제 접속하는가, 무엇을 보내는가, 잘못된 답을 어떻게 다루는가. 진짜 GitHub에는 접속하지 않는다
(컴퓨터 안의 작은 서버, conftest의 no_real_update_check)."""

import functools
import json
import os
import socket
import threading
import time
from datetime import date, datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PySide6.QtNetwork import QNetworkProxy  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from noseout import app, fetch, prefs, services, updates  # noqa: E402
from parts_shop import Shop, qt, status  # noqa: E402,F401
from test_review_fixes import FakeEmbedder  # noqa: E402

DAY = updates.DAY


def wait_for(condition, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def release(tag="v0.3.0", **more) -> bytes:
    return json.dumps({"tag_name": tag, "draft": False, "prerelease": False, "body": "<b>설명</b>", "html_url": "https://evil.example/",
                       **more}).encode()


# 버전 번호


@pytest.mark.parametrize("one, other", [("0.10.0", "0.9.0"), ("v0.3.0", "0.2.0"), ("1.0", "0.99.99"), ("0.2.0.1", "0.2.0"), ("V2", "1.9"),
                                        ("v0.2.1", "v0.2")])
def test_newer(one, other):
    assert updates.newer(one, other) and not updates.newer(other, one)


def test_the_same_version_is_not_newer():
    assert not updates.newer("v0.3", "0.3.0") and not updates.newer("0.3.0", "v0.3.0.0")
    assert not updates.newer("v0.1.0", "0.2.0")                     # 지금 저장소의 모습: 릴리스는 v0.1.0, 앱은 0.2.0


@pytest.mark.parametrize("text", ["", "v", "0.3.0-beta", "0.3.0\n", " 0.3.0", "0..3", "0.3.", "1.2.3.4.5", "0.03.0", "vv1", "٣.٠", "１.０",
                                  "0.3.0/../../evil", "0.3.0?x=1", "9" * 6, "1." * 5000 + "1", "-1.0", None, 3, 0.3, ["0.3.0"], True], ids=lambda text: ascii(text)[:20])
def test_odd_versions_are_not_versions(text):
    assert updates.numbers(text) is None
    assert not updates.newer(text, "0.0.1") and not updates.newer("9.9.9", text)
    with pytest.raises(ValueError):
        updates.page(text)


def test_sentence_and_page():
    assert updates.came_out("0.3.0") == "새 버전 0.3.0이 나왔습니다"
    assert [updates.came_out(f"0.3.{n}")[10] for n in range(10)] == list("이이가이가가이이이가")
    assert updates.page("v0.3.0") == "https://github.com/hyun003/NoseOut/releases/tag/v0.3.0"
    assert updates.current_version() == updates.VERSION_FILE.read_text(encoding="ascii").strip()


def test_version_of_the_exe(monkeypatch):
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    assert updates.current_version().startswith("3.14.")             # 지금 도는 python.exe의 버전 정보
    monkeypatch.setattr(updates.sys, "executable", __file__)
    assert updates.current_version() == "" and not updates.newer("9.9.9", "")      # 모르면 알리지 않는다


@pytest.mark.parametrize("body, kind", [
    (release(), ("found", "v0.3.0")), (release(draft=True), ("none", "")), (release(prerelease=True), ("none", "")),
    (release("nightly"), ("later", "")), (release("v" + "1" * 9999), ("later", "")), (release(None), ("later", "")),
    (b"", ("later", "")), (b"{}", ("later", "")), (b"[]", ("later", "")), (b"null", ("later", "")), (b'{"tag_name": "v0.3', ("later", "")),
    (b"\xff\xfe\x00", ("later", "")), (b"[" * 900_000, ("later", "")), (b'{"tag_name": ' + b"9" * 9000 + b"}", ("later", ""))],
    ids="ok draft prerelease odd long null empty no-tag list none cut not-text deep huge-number".split())
def test_read_release(body, kind):
    assert updates.read_release(body) == kind


def test_odd_saved_values_never_turn_it_on():
    for value in (True, 1, "ON", "yes", None, ["on"], "ask"):
        assert updates.stored({"update_check": value})["update_check"] == "ask"
    odd = updates.stored({"update_tried": float("nan"), "update_checked": 1e300, "update_latest": "http://x", "update_skipped": 7,
                          "update_asks": "1", "first_day": "어제"})
    assert odd == updates.stored({})
    assert updates.stored({"update_asks": 10 ** 30, "update_tried": 10 ** 400}) == {**updates.stored({}), "update_asks": updates.ASKS}


# 요청 하나


@pytest.fixture
def shop(qt):  # noqa: F811
    made = Shop()
    made.goods["/latest"] = release()
    made.ask = functools.partial(updates.ask, allowed=lambda url: url.host() == "127.0.0.1")
    yield made
    made.close()


def asked(shop, address=None, stop=None, limit=5.0):
    """앱처럼 다른 스레드에서 묻고, 그동안 화면 스레드가 가장 오래 멈춘 시간을 함께 준다."""
    out, longest, last = [], [0.0], [time.perf_counter()]

    def beat():
        now = time.perf_counter()
        longest[0], last[0] = max(longest[0], now - last[0]), now

    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(beat)
    timer.start(5)
    worker = threading.Thread(target=lambda: out.append(shop.ask(address or shop.url + "/latest", stop or threading.Event())), daemon=True)
    started = time.perf_counter()
    worker.start()
    assert wait_for(lambda: out, limit), "끝나지 않았다"
    timer.stop()
    worker.join(2)
    return out[0], time.perf_counter() - started, longest[0]


def test_what_is_sent(shop):
    assert asked(shop)[0] == ("found", "v0.3.0")
    (path, headers), = shop.asked
    assert path == "/latest"
    assert headers == {"Host": shop.url[7:], "User-Agent": "NoseOut", "Accept": "application/vnd.github+json", "Accept-Encoding": "identity",
                       "Accept-Language": "*", "Connection": "Keep-Alive"}      # 몸통(Content-Length)도, 버전 번호도 없다


def page(body: bytes, kind="text/html", length=True):
    def act(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", kind)
        if length:
            handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        handler.close_connection = True
    return act


@pytest.mark.parametrize("act", [
    status(404), status(403, **{"X-RateLimit-Remaining": "0"}), status(429, **{"Retry-After": "1"}), status(500), status(503), status(204),
    status(401, **{"WWW-Authenticate": "Basic"}), status(407, **{"Proxy-Authenticate": "Basic"}),
    page(b"<html><form>Wi-Fi login</form></html>"), page(b""), page(release()[:40]), page(release("latest")),
    page(b"{" + b" " * updates.LARGEST + b"}"), page(b"{" + b" " * updates.LARGEST * 4 + b"}", length=False)],
    ids="404 403 429 500 503 204 401 407 login-page empty cut-json odd-tag too-big too-big-unsaid".split())
def test_bad_answers_fail_once_and_quietly(shop, act):
    shop.acts.append(act)
    kind, took, longest = asked(shop)
    assert kind == ("later", "") and took < 3 and longest < 0.5
    assert len(shop.asked) == 1                                    # 되풀이하지 않는다


@pytest.mark.parametrize("words", [b"not http at all\r\n\r\n", b""], ids=["not-http", "closes"])
def test_a_server_that_hangs_up(shop, words):
    def act(handler):
        handler.wfile.write(words)
        handler.close_connection = True

    shop.acts += [act] * 5
    assert asked(shop)[0] == ("later", "")
    wait_for(lambda: False, 0.3)
    assert len(shop.asked) <= 2                                    # Qt가 그 자리에서 다시 보내는 것을 곧바로 멈춘다(그냥 두면 네 번까지 보낸다)


@pytest.mark.parametrize("code", [301, 302, 307])
def test_it_is_not_sent_elsewhere(shop, code):
    other = Shop()
    other.goods["/latest"] = release()
    shop.acts.append(status(code, Location=other.url + "/latest"))
    assert asked(shop)[0] == ("later", "")
    assert len(shop.asked) == 1 and not other.asked
    other.close()


def drip(handler):
    """받는 쪽이 살아 있다고 느끼게 조금씩만 보낸다."""
    handler.send_response(200)
    handler.end_headers()
    for byte in release() * 100:
        handler.wfile.write(bytes([byte]))
        handler.wfile.flush()
        time.sleep(0.05)


@pytest.mark.parametrize("how", ["silent", "drip"])
def test_slow_server(shop, monkeypatch, how):
    monkeypatch.setattr(updates, "LONGEST", 0.6)
    shop.acts.append(drip if how == "drip" else lambda handler: shop.hold.wait(20))
    kind, took, longest = asked(shop)
    assert kind == ("later", "") and 0.5 < took < 2.5 and longest < 0.5


def test_no_internet_proxy_and_broken_tls(shop, monkeypatch):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        assert asked(shop, f"http://127.0.0.1:{closed.getsockname()[1]}/")[0] == ("offline", "")
    dead = QNetworkProxy(QNetworkProxy.ProxyType.HttpProxy, "127.0.0.1", 9)
    monkeypatch.setattr(updates, "follow_system_proxy", lambda manager: manager.setProxy(dead))
    shop.ask = functools.partial(updates.ask, allowed=lambda url: True)
    assert asked(shop, "http://noseout.invalid/")[0] == ("offline", "")
    monkeypatch.setattr(updates, "follow_system_proxy", lambda manager: None)
    shop.ask = updates.ask                                          # 가로채는 와이파이: https 자리에서 다른 말을 한다
    with socket.create_server(("127.0.0.1", 0)) as odd:
        def serve():
            with odd.accept()[0] as line:
                line.recv(4096)
                line.sendall(b"HTTP/1.0 200 OK\r\n\r\n<html>login</html>" * 20)
        threading.Thread(target=serve, daemon=True).start()
        assert asked(shop, f"https://127.0.0.1:{odd.getsockname()[1]}/")[0] == ("unsafe", "")


def test_only_https(shop):
    assert updates.ADDRESS.startswith("https://") and updates.PAGE.startswith("https://github.com/hyun003/NoseOut/")
    shop.ask = updates.ask
    assert asked(shop)[0] == ("later", "") and not shop.asked


def test_it_stops_when_told(shop):
    shop.acts.append(lambda handler: shop.hold.wait(20))
    stop = threading.Event()
    QTimer.singleShot(200, stop.set)
    kind, took, _ = asked(shop, stop=stop)
    assert kind == ("later", "") and took < 1.5


# 언제 확인하는가


class Clock:
    """벽시계와 켜진 시간을 따로 움직인다."""

    def __init__(self, monkeypatch):
        self.wall, self.up = datetime(2027, 1, 10, 9).timestamp(), 1000.0
        clock = self

        class Day(date):
            @classmethod
            def today(cls):
                return cls.fromtimestamp(clock.wall)

        monkeypatch.setattr(updates, "time", self)
        monkeypatch.setattr(updates, "date", Day)

    def time(self):
        return self.wall

    def monotonic(self):
        return self.up

    def pass_(self, seconds):
        self.wall += seconds
        self.up += seconds


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


class Desk:
    """설정과 가짜 응답. made()는 앱을 켠 것과 같다."""

    def __init__(self, **settings):
        self.settings = app.Settings(folders=["D:\\docs"], **settings)
        self.answer, self.calls, self.writable, self.all = ("found", "v0.3.0"), 0, True, []

    def save(self, **values):
        for key, value in values.items():
            setattr(self.settings, key, value)
        self.tried_first = getattr(self, "tried_first", None) or ("update_tried" in values and self.calls == 0)
        return self.writable

    def made(self, newcomer=False):
        def asker(address, stop):
            self.calls += 1
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        made = updates.Updates(lambda: self.settings, self.save, newcomer, asker)
        made.version = "0.2.0"
        self.all.append(made)
        return made

    def tick(self, made):
        made.tick()
        return wait_for(lambda: not made._busy, 5)


@pytest.fixture
def desk(qt):  # noqa: F811
    desks = []

    def make(**settings):
        desks.append(Desk(**settings))
        return desks[-1]

    yield make
    for one in desks:
        for made in one.all:
            made.close()


def test_once_a_day_even_when_it_fails_or_restarts(desk, clock):
    d = desk(update_check="on")
    d.answer = ("offline", "")
    first = d.made()
    d.tick(first)
    assert d.calls == 1 and d.tried_first and d.settings.update_tried == clock.wall and d.settings.update_checked == 0
    for _ in range(40):                                             # 30분마다 살핀다
        clock.pass_(1800)
        d.tick(first)
    d.tick(d.made())                                                # 앱을 다시 켰다
    assert d.calls == 1
    clock.pass_(5 * 3600)
    d.answer = ("found", "v0.3.0")
    d.tick(first)
    assert d.calls == 2 and d.settings.update_checked == clock.wall and first.news() == "0.3.0"
    clock.pass_(3 * DAY)                                            # 며칠 켜 둔 앱: 밀린 날만큼 하지 않는다
    for _ in range(5):
        d.tick(first)
    assert d.calls == 3


def test_changing_the_clock_does_not_repeat_it(desk, clock):
    d = desk(update_check="on")
    made = d.made()
    d.tick(made)
    for days in (30, 365, -400, 2, 2):                              # 앱이 켜진 채 날짜를 바꾼다
        clock.wall += days * DAY
        d.tick(made)
    assert d.calls == 1
    clock.wall = d.settings.update_tried - 400 * DAY                # 시계가 뒤로 간 채 다시 켰다: 지금부터 하루를 센다
    again = d.made()
    d.tick(again)
    assert d.calls == 1 and d.settings.update_tried == clock.wall
    clock.pass_(DAY)
    d.tick(again)
    assert d.calls == 2                                             # 영영 확인하지 않는 일은 없다


def test_it_does_not_ask_when_it_cannot_write_that_down(desk, clock):
    d = desk(update_check="on")
    d.writable = False
    d.tick(d.made())
    assert d.calls == 0


def test_a_crash_inside_is_quiet(desk, clock):
    d = desk(update_check="on")
    d.answer = RuntimeError("boom")
    made = d.made()
    d.tick(made)
    assert d.calls == 1 and made.news() is None and made.result == ""


def test_turning_it_off_drops_the_answer(desk, clock):
    d = desk(update_check="on")
    made, go = d.made(), threading.Event()
    made.asker = lambda address, stop: (go.wait(5), ("found", "v0.3.0"))[1]
    made.tick()
    made.turn(False)
    go.set()
    wait_for(lambda: False, 0.2)
    assert d.settings.update_latest == "" and made.news() is None and not made._busy


def test_a_check_stuck_where_it_cannot_be_stopped(desk, clock, monkeypatch):
    """프록시를 찾는 일은 중간에 그만두게 할 수 없다: 답을 기다리지 않고, 앱을 끌 때도 잠깐만 기다린다."""
    monkeypatch.setattr(updates, "LONGEST", -4.8)                   # 0.2초 뒤에 버린다
    d, go = desk(update_check="on"), threading.Event()
    made = d.made()
    made.asker = lambda address, stop: (go.wait(10), ("found", "v0.3.0"))[1]
    made.check_now()
    assert wait_for(lambda: not made.checking(), 3) and made.result == updates.ANSWERS["later"]
    started = time.perf_counter()
    made.close()
    assert time.perf_counter() - started < 1 and made._thread.is_alive()
    go.set()
    wait_for(lambda: False, 0.2)
    assert d.settings.update_latest == ""


def test_skip_this_version_only(desk, clock):
    d = desk(update_check="on")
    made = d.made()
    d.tick(made)
    made.skip()
    assert made.news() is None and d.made().news() is None          # 다시 켜도
    d.settings.update_latest = "v0.3.1"
    assert made.news() == "0.3.1"
    d.settings.update_latest = "v0.1.0"
    assert made.news() is None
    d.settings.update_latest, made.version = "v0.3.1", "0.3.1"      # 새 버전을 설치했다
    assert made.news() is None


@pytest.mark.parametrize("answer, said", [(("found", "v0.2.0"), "최신 버전입니다(0.2.0)."), (("none", ""), "최신 버전입니다(0.2.0)."),
                                          (("found", "v0.3.0"), "새 버전 0.3.0이 나왔습니다."),
                                          (("offline", ""), updates.ANSWERS["offline"]), (("unsafe", ""), updates.ANSWERS["unsafe"]),
                                          (("later", ""), updates.ANSWERS["later"])])
@pytest.mark.parametrize("state", ["ask", "on", "off"])
def test_check_now(desk, clock, state, answer, said):
    d = desk(update_check=state, update_skipped="v0.3.0", update_tried=clock.wall)
    d.answer = answer
    made = d.made()
    made.check_now()
    assert made.checking() and made.result == "확인하는 중…"
    made.check_now()                                                # 거듭 눌러도 한 번
    assert wait_for(lambda: not made.checking())
    assert made.result == said and d.calls == 1 and made.state() == state and made.found == (answer[1] == "v0.3.0")
    assert made.news() is None                                      # 건너뛴 버전이거나, 켜지 않았다
    assert bool(d.settings.update_checked) == (answer[0] in ("found", "none"))


# 언제 묻는가


def test_people_who_used_it_before_are_asked_twice_at_most(desk, clock):
    d = desk()
    made = d.made()
    for _ in range(updates.ASKS):
        assert made.question()
        made.asked()
        made.asked()                                                # 가려졌다 다시 보여도 같은 한 번이다
        assert made.question()
        made.put_away()
    assert not made.question() and not d.made().question() and made.state() == "ask" and d.calls == 0


@pytest.mark.parametrize("on", [True, False])
def test_an_answer_ends_it(desk, clock, on):
    d = desk()
    made = d.made()
    made.asked()
    made.turn(on)
    wait_for(lambda: not made._busy)
    assert not made.question() and made.state() == ("on" if on else "off") and d.calls == on
    clock.pass_(90 * DAY)
    assert not d.made().question()


def test_newcomers_are_asked_after_three_days(desk, clock):
    d = desk()
    made = d.made(newcomer=True)
    made.start()
    assert d.settings.first_day == "2027-01-10" and not made.question()
    clock.pass_(2 * DAY)
    assert not d.made().question()                                  # 이제 고른 폴더가 있어도 적어 둔 날을 쓴다
    clock.pass_(DAY)
    assert d.made().question()


def test_a_wrong_clock_neither_repeats_nor_forgets_the_question(desk, clock):
    d = desk()
    clock.wall += 3000 * DAY                                        # 처음 쓴 날 시계가 여러 해 앞서 있었다
    d.made(newcomer=True).start()
    clock.wall -= 3000 * DAY
    made = d.made()
    assert not made.question() and d.settings.first_day == "2027-01-10"
    clock.pass_(3 * DAY)
    for _ in range(updates.ASKS):
        assert made.question()
        made.asked()
        made.put_away()
    for days in (-2000, 5000, -4000, 4):
        clock.wall += days * DAY
        assert not made.question() and not d.made().question()


# 앱에 이은 것


@pytest.fixture
def make_app(qt, tmp_path, monkeypatch, shop):  # noqa: F811
    """진짜 요청 코드를 쓰되 컴퓨터 안의 서버로 보낸다. 켜자마자, 그리고 아주 자주 살핀다."""
    made = []
    monkeypatch.setattr(services.SearchService, "start", lambda self: None)
    monkeypatch.setattr(updates, "ADDRESS", shop.url + "/latest")
    monkeypatch.setattr(updates, "FIRST_MS", 10)
    monkeypatch.setattr(updates, "EVERY_MS", 10)
    monkeypatch.setattr(updates, "current_version", lambda: "0.2.0")
    monkeypatch.setattr(fetch, "is_secure", lambda url: True)
    monkeypatch.setattr(updates.ask, "__defaults__", (lambda url: url.host() == "127.0.0.1",))

    def make(settings=None, start=True, **options):
        base = tmp_path / "home"
        if settings is not None:
            settings.save(base / "settings.json")
        one = app.App(qt, base, index_factory=FakeEmbedder, register_hotkey=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""),
                      setup=False, **options)
        one.opened = []
        one.updates.open_url = lambda url: one.opened.append(url) or True
        made.append(one)
        if start:
            one.start()
        return one

    make.path = tmp_path / "home" / "settings.json"
    yield make
    for one in made:
        one.quit()


def someone(tmp_path, **more):
    folder = tmp_path / "docs"
    folder.mkdir(exist_ok=True)
    return app.Settings(folders=[str(folder)], watch=False, **more)


def saved(make_app):
    return json.loads(make_app.path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("state", ["ask", "off"])
def test_no_connection_before_it_is_turned_on(make_app, shop, tmp_path, state):
    for settings in (someone(tmp_path, update_check=state), None):         # 켜고, 다시 켠다
        one = make_app(settings)
        assert one.window.update_line.isVisible() == (state == "ask" and settings is not None)      # 두 번 물은 뒤에는 묻지 않는다
        for _ in range(3):
            one.window.hide()
            one.window.show()
            wait_for(lambda: False, 0.1)
        one.preferences.show()
        one.preferences.apply_now()
        one.updates.tick()
        wait_for(lambda: False, 0.2)
        one.quit()
    assert shop.asked == [] and one.updates._thread is None and saved(make_app)["update_check"] == state


def test_ask_then_turn_on_then_tell(make_app, shop, tmp_path):
    one = make_app(someone(tmp_path))
    line = one.window.update_line
    assert line.isVisible() and line.text.text() == updates.QUESTION and line.yes.isVisible() and not line.go.isVisible()
    assert one.window.box.hasFocus() or one.qt.platformName() == "offscreen"
    assert saved(make_app)["update_asks"] == 1
    line.yes.click()
    assert wait_for(lambda: line.text.text() == "새 버전 0.3.0이 나왔습니다")
    assert line.go.isVisible() and line.skip.isVisible() and not line.yes.isVisible() and len(shop.asked) == 1
    line.go.click()
    assert one.opened == ["https://github.com/hyun003/NoseOut/releases/tag/v0.3.0"] and line.isVisible()
    one.quit()
    again = make_app()                                              # 같은 날 다시 켜면 접속하지 않고 적어 둔 것으로 알린다
    wait_for(lambda: False, 0.2)
    assert again.window.update_line.isVisible() and len(shop.asked) == 1
    again.window.update_line.skip.click()
    assert not again.window.update_line.isVisible() and saved(make_app)["update_skipped"] == "v0.3.0"


def test_closing_without_an_answer(make_app, tmp_path):
    window = make_app(someone(tmp_path)).window
    for expected in (True, True, False, False):
        window.summon()
        assert window.update_line.isVisible() == expected
        window.escape()


def test_first_run_says_nothing(make_app, tmp_path):
    one = make_app(None)
    assert not one.window.update_line.isVisible() and not make_app.path.exists()      # 파일을 만들면 첫 설정 창이 다시 나오지 않는다
    one._persist()                                                  # 첫 설정을 마쳤다
    assert saved(make_app)["first_day"] == date.today().isoformat() and saved(make_app)["update_asks"] == 0


def test_someone_else_can_take_the_place(make_app, tmp_path):
    one = make_app(someone(tmp_path), start=False)
    line = one.window.update_line
    line.allow(False)
    one.window.show()
    assert not line.isVisible() and one.updates.settings().update_asks == 0
    line.allow(True)
    assert line.isVisible() and one.updates.settings().update_asks == 1
    line.allow(False)
    line.allow(True)
    assert line.isVisible() and one.updates.settings().update_asks == 1


def test_by_keyboard_without_stealing_the_query(make_app, tmp_path):
    one = make_app(someone(tmp_path, update_check="on", update_latest="v0.3.0", update_tried=time.time()))
    window, line = one.window, one.window.update_line
    window.activateWindow()
    assert wait_for(lambda: window.box.hasFocus()) and line.isVisible()
    seen = []
    for _ in range(40):
        QTest.keyClick(window.focusWidget(), Qt.Key.Key_Tab)
        seen.append(window.focusWidget())
    assert seen.index(line.go) + 1 == seen.index(line.skip) < seen.index(window.settings_button)
    line.go.setFocus()
    QTest.keyClick(line.go, Qt.Key.Key_Return)
    assert one.opened
    line.skip.setFocus()
    QTest.keyClick(line.skip, Qt.Key.Key_Return)
    assert not line.isVisible() and window.box.hasFocus()


def test_browser_that_does_not_open(make_app, tmp_path):
    one = make_app(someone(tmp_path, update_check="on", update_latest="v0.3.0", update_tried=time.time()))
    one.updates.open_url = lambda url: False
    one.window.update_line.go.click()
    assert updates.page("v0.3.0") in one.window.update_line.text.text()
    one.preferences.update_row.result.linkActivated.emit("page")
    assert updates.page("v0.3.0") in one.preferences.update_row.result.text()
    one.settings.update_latest = ""
    assert one.updates.open_page() == ""                            # 번호가 없으면 아무것도 열지 않는다


def test_settings_tab(make_app, shop, tmp_path):
    one = make_app(someone(tmp_path), start=False)
    dialog, row = one.preferences, one.preferences.update_row
    one.show_settings("general")
    assert not row.box.isChecked() and not dialog.pending() and "아직 없음" in row.note.text()
    dialog.theme_box.setCurrentIndex(1)                             # 다른 것만 바꿔도 '아직 묻지 않음'은 그대로다
    assert dialog.apply_now() and saved(make_app)["update_check"] == "ask" and not shop.asked
    row.button.click()
    assert not row.button.isEnabled() and row.result.text() == "확인하는 중…"
    assert wait_for(row.button.isEnabled)
    assert "새 버전 0.3.0이 나왔습니다" in row.result.text() and "받으러 가기" in row.result.text() and "아직 없음" not in row.note.text()
    row.result.linkActivated.emit("page")
    assert one.opened == [updates.page("v0.3.0")]
    assert saved(make_app)["update_check"] == "ask" and not one.window.update_line.go.isVisible()
    row.box.setChecked(True)
    assert dialog.pending() and dialog.apply_now() and saved(make_app)["update_check"] == "on"
    assert one.updates.news() == "0.3.0" and len(shop.asked) == 1   # 방금 확인했으니 또 묻지 않는다
    dialog.confirm = lambda title, text: "새 버전 알리기: 켬 → 끔" in text
    assert dialog.restore_defaults() and dialog.apply_now() and saved(make_app)["update_check"] == "off"


def test_answering_while_settings_are_open(make_app, tmp_path):
    one = make_app(someone(tmp_path))
    one.show_settings("general")
    one.window.update_line.yes.click()
    assert one.preferences.update_row.box.isChecked() and not one.preferences.pending()


def test_quitting_does_not_wait_for_the_server(make_app, shop, tmp_path):
    shop.acts.append(lambda handler: shop.hold.wait(20))
    one = make_app(someone(tmp_path, update_check="on"))
    assert wait_for(lambda: shop.asked)
    started = time.perf_counter()
    one.updates.close()
    assert time.perf_counter() - started < 0.4 and not one.updates._thread.is_alive()
    one.quit()


def test_unreadable_settings_are_left_alone(make_app, shop):
    make_app.path.parent.mkdir()
    make_app.path.write_bytes(b'{"update_check": "on"')
    one = make_app(None)
    wait_for(lambda: False, 0.2)
    assert not shop.asked and not one.window.update_line.isVisible() and make_app.path.read_bytes() == b'{"update_check": "on"'
