"""새 버전 알림: 언제 묻고 언제 접속하는가, 무엇을 보내는가, 잘못된 답을 어떻게 다루는가. 진짜 GitHub에는 접속하지 않는다
(컴퓨터 안의 작은 서버, conftest의 no_real_update_check)."""

import functools
import json
import os
import socket
import threading
import time
from dataclasses import replace
from datetime import date, datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QCoreApplication, Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtNetwork import QNetworkProxy  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from noseout import app, fetch, look, prefs, services, start, updates  # noqa: E402
from noseout.results import INDEX, MORE_LISTED  # noqa: E402
from parts_shop import Shop, qt, status  # noqa: E402,F401
from test_names_app import name_hit  # noqa: E402
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_scope_saving import locked  # noqa: E402
from test_typing import compose  # noqa: E402
from test_ui import FakeHit  # noqa: E402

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
    (release(), ("found", "v0.3.0")), (release(draft=True), ("trial", "")), (release(prerelease=True), ("trial", "")),
    (release("v0.4.0-rc1", prerelease=True), ("trial", "")), (b'{"tag_name": "v0.3.0"}', ("later", "")),
    (release(draft=[], prerelease=None), ("later", "")), (release(prerelease="false"), ("later", "")), (release(draft=0), ("later", "")),
    (release()[:-1] + b', "prerelease": true}', ("later", "")), (release()[:-1] + b', "tag_name": "v9.9.9"}', ("later", "")),
    (b"\r\n<!DOCTYPE html><html>login</html>", ("login", "")),
    (release("nightly"), ("later", "")), (release("v" + "1" * 9999), ("later", "")), (release(None), ("later", "")),
    (b"", ("later", "")), (b"{}", ("later", "")), (b"[]", ("later", "")), (b"null", ("later", "")), (b'{"tag_name": "v0.3', ("later", "")),
    (b"\xff\xfe\x00", ("later", "")), (b"[" * 900_000, ("later", "")), (b'{"tag_name": ' + b"9" * 9000 + b"}", ("later", ""))],
    ids="ok draft prerelease trial-tag no-flags empty-flags text-flag number-flag two-flags two-tags login-page odd long null empty no-tag list none cut not-text deep huge-number".split())
def test_read_release(body, kind):
    assert updates.read_release(body) == kind


def test_odd_saved_values_never_turn_it_on():
    for value in (True, 1, "ON", "yes", None, ["on"], "ask"):
        assert updates.stored({"update_check": value})["update_check"] == "ask"
    odd = updates.stored({"update_tried": float("nan"), "update_checked": 1e300, "update_latest": "http://x", "update_skipped": 7,
                          "update_asks": "1", "first_day": "어제"})
    assert odd == updates.stored({})
    assert updates.stored({"update_asks": 10 ** 30, "update_tried": 10 ** 400}) == {**updates.stored({}), "update_asks": updates.ASKS}


@pytest.mark.parametrize("text, state", [
    ('"update_check": "off", "update_check": "on"', "off"), ('"update_check": "on", "update_check": "off"', "off"),
    ('"update_check": "ask", "update_check": "on"', "off"), ('"update_check": null, "update_check": "on"', "off"),
    ('"update_check": "off", "update_ch\\u0065ck": "on"', "off"), ('"update_check": "on", "update_check": "on"', "on"),
    ('"update_check": "on", "update_tried": NaN', "on"), ('"update_check": "on", "update_asks": Infinity', "on"),
    ('"update_check": "on", "theme": "light", "theme": "dark"', "on")])
def test_two_answers_in_the_settings_are_not_a_yes(text, state):
    read = app.Settings.parse(f'{{"folders": ["D:\\\\docs"], {text}}}'.encode())
    assert read.update_check == state and read.folders == ["D:\\docs"] and read.theme == ("dark" if "theme" in text else "system")


# 요청 하나


@pytest.fixture
def shop(qt):  # noqa: F811
    made = Shop()
    made.goods["/latest"] = release()
    made.ask = functools.partial(updates.ask, allowed=lambda url: url.host() == "127.0.0.1")
    yield made
    made.close()


def asked(shop, address=None, stop=None, limit=20.0):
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


@pytest.mark.parametrize("act, why", [
    (status(404), "later"), (status(403, **{"X-RateLimit-Remaining": "0"}), "later"), (status(429, **{"Retry-After": "1"}), "later"),
    (status(500), "later"), (status(503), "later"), (status(204), "later"), (status(401, **{"WWW-Authenticate": "Basic"}), "later"),
    (status(407, **{"Proxy-Authenticate": "Basic"}), "offline"), (status(511), "login"),
    (page(b"<html><form>Wi-Fi login</form></html>"), "login"), (page(b"<html>" + b" " * updates.LARGEST), "login"), (page(b""), "later"),
    (page(release()[:40]), "later"), (page(release("latest")), "later"),
    (page(b"{" + b" " * updates.LARGEST + b"}"), "later"), (page(b"{" + b" " * updates.LARGEST * 4 + b"}", length=False), "later")],
    ids="404 403 429 500 503 204 401 407 511 login-page big-login-page empty cut-json odd-tag too-big too-big-unsaid".split())
def test_bad_answers_fail_once_and_quietly(shop, act, why):
    shop.acts.append(act)
    kind, took, longest = asked(shop)
    assert kind == (why, "") and took < 5 and longest < 1
    assert len(shop.asked) == 1                                    # 되풀이하지 않는다


@pytest.mark.parametrize("words", [b"not http at all\r\n\r\n", b""], ids=["not-http", "closes"])
def test_a_server_that_hangs_up(shop, words):
    def act(handler):
        handler.wfile.write(words)
        handler.close_connection = True

    shop.acts += [act] * 5
    assert asked(shop)[0] == ("later", "")
    wait_for(lambda: False, 0.3)
    assert len(shop.asked) < 4                                     # Qt가 그 자리에서 다시 보내는 것을 곧바로 멈춘다(그냥 두면 네 번 보낸다)


@pytest.mark.parametrize("code", [301, 302, 307, 308])
@pytest.mark.parametrize("host, why", [("127.0.0.1", "later"), ("localhost", "login")])
def test_it_is_not_sent_elsewhere(shop, code, host, why):
    """다른 컴퓨터로 넘기는 것은 와이파이의 로그인 화면일 수 있다."""
    other = Shop()
    other.goods["/latest"] = release()
    shop.acts.append(status(code, Location=other.url.replace("127.0.0.1", host) + "/latest"))
    assert asked(shop)[0] == (why, "")
    assert len(shop.asked) == 1 and not other.asked
    other.close()


def test_the_real_address(no_real_update_check, monkeypatch):
    """코드에 적힌 주소로, 그 주소만, https로 부른다. 연결만 컴퓨터 안의 서버로 돌린다."""
    real = "https://api.github.com/repos/hyun003/NoseOut/releases/latest"
    assert no_real_update_check == real and updates.PAGE == "https://github.com/hyun003/NoseOut/releases/tag/"
    called, here = [], Shop()
    here.goods["/repos/hyun003/NoseOut/releases/latest"] = release()

    class Detour(updates.QNetworkAccessManager):
        def get(self, request):
            called.append(request.url().toString())
            assert request.url().host() == "api.github.com"
            request.setUrl(QUrl(here.url + request.url().path()))
            return super().get(request)

    monkeypatch.setattr(updates, "QNetworkAccessManager", Detour)
    monkeypatch.setattr(updates, "ADDRESS", no_real_update_check)
    settings = app.Settings(update_check="on")
    made = updates.Updates(lambda: settings, lambda keep=False, **values: [setattr(settings, *pair) for pair in values.items()] != [], lambda: True)
    made.version = "0.2.0"
    made.open_url = lambda url: called.append(url) or True
    made.tick()
    assert wait_for(lambda: made.news() == "0.3.0")
    made.open_page(made.news_tag())
    made.close()
    here.close()
    assert called == [real, "https://github.com/hyun003/NoseOut/releases/tag/v0.3.0"]
    assert [path for path, _ in here.asked] == ["/repos/hyun003/NoseOut/releases/latest"]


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
    assert kind == ("later", "") and 0.5 < took < 4 and longest < 1


def test_no_internet(shop):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        assert asked(shop, f"http://127.0.0.1:{closed.getsockname()[1]}/")[0] == ("offline", "")


def test_proxy_that_is_gone(shop, monkeypatch):
    dead = QNetworkProxy(QNetworkProxy.ProxyType.HttpProxy, "127.0.0.1", 9)
    monkeypatch.setattr(updates, "follow_system_proxy", lambda manager: manager.setProxy(dead))
    shop.ask = functools.partial(updates.ask, allowed=lambda url: True)
    assert asked(shop, "http://noseout.invalid/")[0] == ("offline", "")


def test_wifi_that_answers_in_place_of_https(shop):
    shop.ask = updates.ask
    with socket.create_server(("127.0.0.1", 0)) as odd:
        def serve():
            with odd.accept()[0] as line:
                line.recv(4096)
                line.sendall(b"HTTP/1.0 200 OK\r\n\r\n<html>login</html>" * 20)
        threading.Thread(target=serve, daemon=True).start()
        assert asked(shop, f"https://127.0.0.1:{odd.getsockname()[1]}/")[0] == ("unsafe", "")


def test_only_https(shop):
    shop.ask = updates.ask
    assert asked(shop)[0] == ("later", "") and not shop.asked


def test_it_stops_when_told(shop):
    shop.acts.append(lambda handler: shop.hold.wait(20))
    stop = threading.Event()
    QTimer.singleShot(200, stop.set)
    kind, took, _ = asked(shop, stop=stop)
    assert kind == ("later", "") and took < 4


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

    def save(self, keep=False, **values):
        for key, value in values.items() if self.writable or keep else ():
            setattr(self.settings, key, value)
        self.tried_first = getattr(self, "tried_first", None) or ("update_tried" in values and self.calls == 0)
        return self.writable

    def made(self, newcomer=False):
        def asker(address, stop):
            self.calls += 1
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        made = updates.Updates(lambda: self.settings, self.save, lambda: True, newcomer, asker)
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


@pytest.mark.parametrize("days", [-400, -1, 30])
def test_the_next_day_comes_even_if_the_clock_was_changed(desk, clock, days):
    d = desk(update_check="on")
    made = d.made()
    d.tick(made)
    clock.wall += days * DAY                                        # 확인하자마자 날짜를 바꾸고 계속 켜 둔다
    clock.pass_(DAY - 60)
    d.tick(made)
    assert d.calls == 1
    clock.pass_(60)
    d.tick(made)
    assert d.calls == 2


def test_it_does_not_ask_when_it_cannot_write_that_down(desk, clock):
    d = desk(update_check="on")
    made = d.made()
    d.writable = False
    d.tick(made)
    assert d.calls == 0 and d.settings.update_tried == 0            # 하지 않은 확인을 한 것으로 치지 않는다
    d.writable = True
    d.tick(made)
    assert d.calls == 1


def test_a_trial_version_is_not_an_answer(desk, clock):
    """시험 버전을 만나도 전에 확인한 정식 버전의 알림은 남고, [지금 확인]은 최신 버전이라고 하지 않는다."""
    d = desk(update_check="on")
    made = d.made()
    d.tick(made)
    checked = d.settings.update_checked
    d.answer = ("trial", "")
    clock.pass_(DAY)
    d.tick(made)
    made.check_now()
    assert wait_for(lambda: not made.checking()) and d.calls == 3
    assert made.news() == "0.3.0" and d.settings.update_checked == checked and "최신 버전입니다" not in made.result


def test_the_result_and_the_page_are_the_same_version(desk, clock):
    """[지금 확인]의 결과를 열어 둔 사이 저절로 더 새것을 찾았다."""
    d = desk(update_check="on")
    made, opened = d.made(), []
    made.open_url = lambda url: opened.append(url) or True
    made.check_now()
    assert wait_for(lambda: not made.checking()) and "0.3.0" in made.result and made.found == "v0.3.0"
    clock.pass_(DAY)
    d.answer = ("offline", "")
    d.tick(made)
    assert "0.3.0" in made.result and made.found == "v0.3.0"        # 저절로 한 확인의 실패는 보이지 않는다
    clock.pass_(DAY)
    d.answer = ("found", "v0.4.0")
    d.tick(made)
    assert made.news() == "0.4.0" and "0.4.0" in made.result and made.found == "v0.4.0"
    made.open_page(made.found)
    assert opened == [updates.page("v0.4.0")]


def test_reasons_are_short_and_plain():
    assert {"offline", "login", "unsafe", "later", "trial"} == set(updates.ANSWERS)
    assert all(len(text) <= 50 and "\n" not in text for text in updates.ANSWERS.values())
    assert "인터넷" in updates.ANSWERS["offline"] and "와이파이" in updates.ANSWERS["login"] and "GitHub" in updates.ANSWERS["later"]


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
    assert time.perf_counter() - started < 3 and made._thread.is_alive()
    go.set()
    wait_for(lambda: False, 0.2)
    assert d.settings.update_latest == ""


def test_skip_this_version_only(desk, clock):
    d = desk(update_check="on")
    made = d.made()
    d.tick(made)
    assert made.skip("v0.3.0")
    assert made.news() is None and d.made().news() is None          # 다시 켜도
    d.settings.update_latest = "v0.3.1"
    assert made.news() == "0.3.1"
    d.settings.update_latest = "v0.1.0"
    assert made.news() is None
    d.settings.update_latest, made.version = "v0.3.1", "0.3.1"      # 새 버전을 설치했다
    assert made.news() is None


@pytest.mark.parametrize("answer, said", [(("found", "v0.2.0"), "최신 버전입니다(0.2.0)."), (("trial", ""), updates.ANSWERS["trial"]),
                                          (("login", ""), updates.ANSWERS["login"]),
                                          (("found", "v0.3.0"), "새 버전 0.3.0이 나왔습니다."),
                                          (("offline", ""), updates.ANSWERS["offline"]), (("unsafe", ""), updates.ANSWERS["unsafe"]),
                                          (("later", ""), updates.ANSWERS["later"]),
                                          (("none", ""), updates.ANSWERS["later"])])      # 모르는 답을 최신 버전이라고 하지 않는다
@pytest.mark.parametrize("state", ["ask", "on", "off"])
def test_check_now(desk, clock, state, answer, said):
    d = desk(update_check=state, update_skipped="v0.3.0", update_tried=clock.wall)
    d.answer = answer
    made = d.made()
    made.check_now()
    assert made.checking() and made.result == "확인하는 중…"
    made.check_now()                                                # 거듭 눌러도 한 번
    assert wait_for(lambda: not made.checking())
    assert made.result == said and d.calls == 1 and made.state() == state and made.found == (answer[1] if answer[1] == "v0.3.0" else "")
    assert made.news() is None                                      # 건너뛴 버전이거나, 켜지 않았다
    assert bool(d.settings.update_checked) == (answer[0] == "found")


# 언제 묻는가


def test_people_who_used_it_before_are_asked_twice_at_most(desk, clock):
    d = desk()
    made = d.made()
    for _ in range(updates.ASKS):
        assert made.question()
        assert made.begin_asking()
        assert made.begin_asking()                                  # 가려졌다 다시 보여도 같은 한 번이다
        assert made.question()
        made.put_away()
    assert not made.question() and not d.made().question() and made.state() == "ask" and d.calls == 0


def test_it_does_not_ask_if_that_cannot_be_written_down(desk, clock):
    """적지 못한 채 물으면 앱을 켤 때마다 다시 묻는다."""
    d = desk()
    d.writable = False
    made = d.made()
    assert not made.begin_asking() and d.settings.update_asks == 0
    d.writable = True
    made.put_away()
    assert made.begin_asking() and d.settings.update_asks == 1


@pytest.mark.parametrize("on", [True, False])
def test_an_answer_ends_it(desk, clock, on):
    d = desk()
    made = d.made()
    assert made.begin_asking() and made.turn(on)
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
        assert made.begin_asking()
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
    monkeypatch.setattr(app, "QUIET_SECONDS", 0.0)
    monkeypatch.setattr(updates, "FIRST_MS", 10)
    monkeypatch.setattr(updates, "EVERY_MS", 10)
    monkeypatch.setattr(updates, "current_version", lambda: "0.2.0")
    monkeypatch.setattr(fetch, "is_secure", lambda url: True)
    monkeypatch.setattr(updates.ask, "__defaults__", (lambda url: url.host() == "127.0.0.1",))

    def make(settings=None, start=True, setup=False, **options):
        base = tmp_path / "home"
        if settings is not None:
            settings.save(base / "settings.json")
        one = app.App(qt, base, index_factory=FakeEmbedder, register_hotkey=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""),
                      setup=setup, **options)
        one.opened = []
        one.updates.open_url = lambda url: one.opened.append(url) or True
        made.append(one)
        if start:
            one.start()
            wait_for(lambda: one._counted and not one.index_active and one.name_job["state"] not in ("checking", "running"))
            one._one_line()
        return one

    make.path = tmp_path / "home" / "settings.json"
    yield make
    for one in made:
        one.quit()


def let(one, ok):
    """검색 창 아래의 자리를 비운다(ok), 또는 먼저 보일 일이 생긴다. 차례는 App._one_line이 정한다."""
    one._counted, one.name_job = True, {"state": "idle" if ok else "running", "added": 0 if ok else 3}
    one._one_line()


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
        one.show_settings("general")
        one.preferences.close_button.click()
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


def test_what_was_pressed_is_done_even_if_a_newer_version_comes_meanwhile(make_app, tmp_path):
    """[건너뛰기]와 [받으러 가기]를 누르고 있는 사이에 더 새 버전이 확인됐다: 누른 그 버전의 것을 한다."""
    one = make_app(someone(tmp_path, update_check="on", update_latest="v0.3.0", update_tried=time.time()))
    line, pages = one.window.update_line, []
    one.updates.open_url = lambda url: pages.append(url) or True
    one.window.show()
    let(one, True)
    for button, latest in ((line.go, "v0.3.1"), (line.skip, "v0.3.2")):
        assert button.isVisible()
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        one.settings.update_latest = latest
        one.updates.changed.emit()
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
    assert pages == [updates.page("v0.3.0")] and one.settings.update_skipped == "v0.3.1" and "0.3.2" in line.text.text()


def test_closing_without_an_answer(make_app, tmp_path):
    window = make_app(someone(tmp_path)).window
    for expected in (True, True, False, False):
        window.summon()
        assert window.update_line.isVisible() == expected
        window.escape()


@pytest.mark.parametrize("finish", ["accept", "reject"])
def test_first_run_says_nothing(make_app, shop, tmp_path, monkeypatch, finish):
    """첫 설정 창을 띄우고 끝까지 마친다. 폴더를 고르자마자 묻지 않고, 처음 쓴 날이 남아 3일 뒤에 묻는다."""
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setattr(app, "setup_candidates", lambda: [("문서", str(docs))])
    one = make_app(None, setup=True)
    assert wait_for(one.setup.isVisible)
    assert not one.window.update_line.isVisible() and not make_app.path.exists()      # 파일을 만들면 첫 설정 창이 다시 나오지 않는다
    for box, _path in one.setup.boxes:
        box.setChecked(True)
    one.setup.drive_box.setChecked(False)
    getattr(one.setup, finish)()
    now = saved(make_app)
    assert now["folders"] == ([str(docs)] if finish == "accept" else []) and now["first_day"] == date.today().isoformat()
    one.window.hide()
    one.window.show()
    wait_for(lambda: False, 0.1)
    assert not one.window.update_line.isVisible() and saved(make_app)["update_asks"] == 0
    one.quit()
    if finish == "accept":
        again = make_app(app.Settings(**{**now, "first_day": "2020-01-01", "watch": False}))
        assert again.window.update_line.isVisible() and saved(make_app)["update_asks"] == 1 and not shop.asked


def test_someone_else_can_take_the_place(make_app, tmp_path):
    one = make_app(someone(tmp_path), start=False)
    line = one.window.update_line
    let(one, False)
    one.window.show()
    assert not line.isVisible() and one.updates.settings().update_asks == 0
    let(one, True)
    assert line.isVisible() and one.updates.settings().update_asks == 1
    let(one, False)
    assert not line.isVisible() and one.window.jobs.isVisible()
    let(one, True)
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
    line, row = one.window.update_line, one.preferences.update_row
    one.updates.changed.emit()                                      # 다른 것이 바뀌어도 주소는 남고, 골라서 복사할 수 있다
    assert updates.page("v0.3.0") in line.text.text() and line.go.isVisible()
    assert line.text.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    one.show_settings("general")
    one.updates.result, one.updates.found = "새 버전 0.3.0이 나왔습니다.", "v0.3.0"
    one.updates.changed.emit()
    row.go.click()
    one.updates.changed.emit()
    assert updates.page("v0.3.0") in row.result.text() and row.result.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    one.window.hide()
    one.window.show()
    assert line.isVisible() and "브라우저" not in line.text.text()
    assert one.updates.open_page("") == ""                          # 번호가 없으면 아무것도 열지 않는다


def test_settings_tab(make_app, shop, tmp_path):
    one = make_app(someone(tmp_path), start=False)
    dialog, row = one.preferences, one.preferences.update_row
    one.show_settings("general")
    assert not row.box.isChecked() and not row.checked.isVisible()
    dialog.theme_box.setCurrentIndex(1)                             # 다른 것만 바꿔도 '아직 묻지 않음'은 그대로다
    assert saved(make_app)["theme"] != "system" and saved(make_app)["update_check"] == "ask" and not shop.asked
    row.button.click()
    assert not row.button.isEnabled() and row.result.text() == "확인하는 중…"
    assert wait_for(row.button.isEnabled)
    assert "새 버전 0.3.0이 나왔습니다" in row.result.text() and row.go.isVisible() and row.checked.isVisible()
    row.go.click()
    assert one.opened == [updates.page("v0.3.0")]
    assert saved(make_app)["update_check"] == "ask" and not one.window.update_line.go.isVisible()
    row.box.setChecked(True)
    assert saved(make_app)["update_check"] == "on"
    assert one.updates.news() == "0.3.0" and len(shop.asked) == 1   # 방금 확인했으니 또 묻지 않는다
    assert dialog.restore_defaults() and "새 버전 알리기" in dialog.general_undo.text.text() and saved(make_app)["update_check"] == "off"


def test_the_link_in_settings_by_keyboard(make_app, tmp_path):
    """[지금 확인] → Tab → [받으러 가기]에서 Enter. 신호를 직접 보내지 않고 키만 누른다."""
    one = make_app(someone(tmp_path), start=False)
    one.show_settings("general")
    dialog, row = one.preferences, one.preferences.update_row
    dialog.activateWindow()
    row.button.setFocus()
    QTest.keyClick(row.button, Qt.Key.Key_Space)
    assert wait_for(lambda: row.button.isEnabled() and row.go.isVisible())
    row.button.setFocus()
    seen = []
    while not one.opened and len(seen) < 6:
        QTest.keyClick(dialog.focusWidget(), Qt.Key.Key_Tab)
        seen.append(dialog.focusWidget())
        if row.go.hasFocus():
            QTest.keyClick(row.go, Qt.Key.Key_Return)
    assert one.opened == [updates.page("v0.3.0")] and dialog.isVisible() and row.go in seen


def choices(make_app):
    now = saved(make_app)
    return {name: now[name] for name in ("update_check", "update_tried", "update_skipped")}


def test_turning_it_on_that_cannot_be_saved(make_app, shop, tmp_path):
    """켜졌다고 하지도, 접속하지도, 확인했다고 적지도 않는다. 다시 누르면 된다."""
    one = make_app(someone(tmp_path))
    line, row = one.window.update_line, one.preferences.update_row
    one.show_settings("general")
    with locked(make_app.path):
        line.yes.click()
        wait_for(lambda: False, 0.2)
        assert line.isVisible() and line.yes.isVisible() and line.no.isVisible()
        assert line.text.text() == f"{updates.QUESTION}\n{updates.NOT_SAVED}"
        assert one.updates.state() == "ask" and not row.box.isChecked() and not shop.asked
    assert choices(make_app) == {"update_check": "ask", "update_tried": 0.0, "update_skipped": ""}
    one._persist()                                                  # 다른 저장이 하지 않은 일을 적어 넣지 않는다
    assert choices(make_app) == {"update_check": "ask", "update_tried": 0.0, "update_skipped": ""}
    line.yes.click()
    assert wait_for(lambda: line.text.text() == "새 버전 0.3.0이 나왔습니다") and len(shop.asked) == 1
    assert saved(make_app)["update_check"] == "on" and row.box.isChecked()


def test_a_no_that_cannot_be_saved_holds_until_the_app_ends(make_app, shop, tmp_path):
    one = make_app(someone(tmp_path))
    line = one.window.update_line
    with locked(make_app.path):
        line.no.click()
        assert line.isVisible() and updates.NOT_SAVED in line.text.text() and one.updates.state() == "ask"
    for _ in range(3):
        one.window.hide()
        one.window.show()
        wait_for(lambda: False, 0.05)
        assert not line.isVisible()
    assert saved(make_app)["update_check"] == "ask" and saved(make_app)["update_asks"] == 1
    one.quit()
    again = make_app().window.update_line                           # 다시 켜면 아직 정하지 않은 것이다
    assert again.isVisible() and again.text.text() == updates.QUESTION
    again.no.click()
    assert not again.isVisible() and saved(make_app)["update_check"] == "off" and not shop.asked


@pytest.mark.parametrize("gone", ["window", "place"])
def test_a_skip_that_cannot_be_saved_holds_until_the_app_ends(make_app, tmp_path, gone):
    one = make_app(someone(tmp_path, update_check="on", update_latest="v0.3.0", update_tried=time.time()))
    line = one.window.update_line
    with locked(make_app.path):
        line.skip.click()
        assert line.text.text() == f"새 버전 0.3.0이 나왔습니다\n{updates.NOT_SAVED}" and line.skip.isVisible()
        assert one.settings.update_skipped == ""
    if gone == "window":
        one.window.hide()
        one.window.show()
    else:                                                           # 같은 자리에 다른 줄이 나왔다
        let(one, False)
        let(one, True)
    assert not line.isVisible() and saved(make_app)["update_skipped"] == ""
    one.settings.update_latest = "v0.3.1"                           # 그다음 버전은 알린다
    one.updates.changed.emit()
    assert line.isVisible() and "0.3.1" in line.text.text()
    one.quit()
    assert make_app(someone(tmp_path, update_check="on", update_latest="v0.3.0", update_tried=time.time())).window.update_line.isVisible()


@pytest.mark.parametrize("flag", ["draft", "prerelease"])
def test_meeting_a_trial_version(make_app, shop, tmp_path, flag):
    """알리던 정식 버전은 그대로 알리고, 확인한 때도 바꾸지 않는다."""
    shop.goods["/latest"] = release("v0.4.0", **{flag: True})
    one = make_app(someone(tmp_path, update_check="on", update_latest="v0.3.0", update_checked=1e9))
    one.show_settings("general")
    row = one.preferences.update_row
    row.button.click()
    assert wait_for(row.button.isEnabled) and shop.asked
    assert one.window.update_line.isVisible() and "0.3.0" in one.window.update_line.text.text()
    assert row.result.text() == updates.ANSWERS["trial"] and not row.go.isVisible()
    assert saved(make_app)["update_latest"] == "v0.3.0" and saved(make_app)["update_checked"] == 1e9


def test_it_writes_only_its_own_part(make_app, shop, tmp_path):
    """앱이 켜진 사이 밖에서 고친 설정과, 이 버전이 모르는 칸은 그대로 둔다."""
    one = make_app(someone(tmp_path, theme="dark"))
    now = {**saved(make_app), "theme": "light", "exclusions": ["D:\\밖에서"], "from_a_newer_version": {"a": [1, None]}}
    make_app.path.write_text(json.dumps(now), encoding="utf-8")
    one.window.update_line.yes.click()
    assert wait_for(lambda: one.updates.news() and not one.updates._busy)
    one.window.update_line.skip.click()
    after = saved(make_app)
    assert {k: v for k, v in after.items() if not k.startswith("update_")} == {k: v for k, v in now.items() if not k.startswith("update_")}
    assert after["update_check"] == "on" and after["update_skipped"] == "v0.3.0" and len(shop.asked) == 1


@pytest.mark.parametrize("outside", ["off", "ask", "unsure", "damaged", "locked", "gone"])
def test_the_file_is_looked_at_again_right_before_connecting(make_app, shop, tmp_path, outside):
    one = make_app(someone(tmp_path, update_check="on", update_tried=time.time()))
    wait_for(lambda: False, 0.05)
    one.settings.update_tried -= 2 * DAY                            # 하루가 지났다
    text = make_app.path.read_text(encoding="utf-8")
    now = {"off": text.replace('"update_check": "on"', '"update_check": "off"'), "ask": text.replace('"update_check": "on"', '"update_check": "ask"'),
           "unsure": text.replace('"update_check": "on"', '"update_check": "off", "update_check": "on"'), "damaged": text[:60]}.get(outside, text)
    make_app.path.write_text(now, encoding="utf-8")
    if outside == "gone":
        make_app.path.unlink()
    if outside == "locked":
        with locked(make_app.path):
            one.updates.tick()
            wait_for(lambda: False, 0.2)
            assert not shop.asked
        assert wait_for(lambda: one.updates.news(), 5) and len(shop.asked) == 1        # 풀리면 그때 한 번
        return
    one.updates.tick()
    wait_for(lambda: False, 0.3)
    assert not shop.asked and not one.updates._busy
    if outside in ("off", "ask", "unsure"):
        assert one.updates.state() == ("ask" if outside == "ask" else "off") and not one.preferences.update_row.box.isChecked()
    assert (make_app.path.read_text(encoding="utf-8") if make_app.path.exists() else None) == (None if outside == "gone" else now) \
        or outside == "ask" and saved(make_app)["update_asks"] == 1


def test_two_answers_in_the_file_never_connect(make_app, shop, tmp_path):
    someone(tmp_path).save(make_app.path)
    text = make_app.path.read_text(encoding="utf-8").replace('"update_check": "ask"', '"update_check": "off", "update_check": "on"')
    make_app.path.write_text(text, encoding="utf-8")
    one = make_app()
    one.show_settings("general")
    wait_for(lambda: False, 0.3)
    assert one.updates.state() == "off" and not shop.asked and not one.preferences.update_row.box.isChecked()
    one.preferences.update_row.button.click()                       # 누른 한 번은 되고, 저장하면서 끔으로 정리된다
    assert wait_for(one.preferences.update_row.button.isEnabled) and len(shop.asked) == 1
    assert make_app.path.read_text(encoding="utf-8").count('"update_check"') == 1 and saved(make_app)["update_check"] == "off"


def test_it_asks_while_the_window_stays_open(make_app, tmp_path):
    """첫날부터 창을 열어 둔 채 사흘이 지났다."""
    one = make_app(someone(tmp_path, first_day=date.today().isoformat()))
    wait_for(lambda: False, 0.1)
    line = one.window.update_line
    assert not line.isVisible()
    one.settings.first_day = "2020-01-01"
    assert wait_for(line.isVisible, 3) and line.yes.isVisible() and saved(make_app)["update_asks"] == 1
    wait_for(lambda: False, 0.1)
    assert saved(make_app)["update_asks"] == 1


@pytest.mark.parametrize("meanwhile", ["nothing", "turned-on", "news", "declined"])
def test_the_right_line_comes_back_at_once(make_app, shop, tmp_path, meanwhile):
    """막아 둔 사이 상태가 바뀌었으면, 풀자마자 그때 맞는 줄이 나온다."""
    asking = meanwhile != "news"
    one = make_app(someone(tmp_path, **({} if asking else {"update_check": "on", "update_tried": time.time()})))
    line = one.window.update_line
    assert line.isVisible() == asking
    let(one, False)
    assert not line.isVisible()
    if meanwhile == "turned-on":
        one.updates.turn(True)
        assert wait_for(one.updates.news)
    elif meanwhile == "news":
        one.updates.check_now()
        assert wait_for(one.updates.news)
    elif meanwhile == "declined":
        one.updates.turn(False)
    assert not line.isVisible()
    let(one, True)
    want = {"nothing": updates.QUESTION, "declined": ""}.get(meanwhile, "새 버전 0.3.0이 나왔습니다")
    assert line.text.text() == want and line.isVisible() == bool(want)
    assert line.yes.isVisible() == line.no.isVisible() == (meanwhile == "nothing") and line.go.isVisible() == line.skip.isVisible() == ("나왔" in want)


# 줄이 차지하는 자리


@pytest.fixture
def results(make_app, tmp_path):
    """결과 20개를 보이고 줄은 막아 둔 검색 창."""
    one = make_app(someone(tmp_path), start=False)
    window, asked_for = one.window, []
    let(one, False)
    window.show()
    window.engine_is_ready("")
    window.query.connect(lambda request, text: asked_for.append(request))
    window.box.setText("사진")
    assert wait_for(lambda: asked_for)
    window.show_results(asked_for[-1], "사진", [FakeHit(str(tmp_path / f"사진{i}.png"), "image", "image", None, "사진") for i in range(20)])
    wait_for(lambda: len(window.hits) == 20 and window.list.count() >= 20)
    return one


def whole(view) -> bool:
    return view.viewport().rect().contains(view.visualItemRect(view.currentItem()))


@pytest.mark.parametrize("line", ["", "parts", "version"])
@pytest.mark.parametrize("how", ["list", "grid"])
def test_the_first_result_is_whole_in_the_smallest_window(results, how, line):
    """가장 작은 창에서도 첫 결과 하나는 이름까지 온전히 보인다. 아래에 한 줄이 있을 때도."""
    window = results.window
    results.updates.question = lambda: line == "version"
    results._ask = start.Ask("media", "영상이 24개 있습니다. 장면으로도 찾으려면 163MB를 받아야 합니다.") if line == "parts" else start.Ask()
    window.set_view(how)
    window.resize(1, 1)
    let(results, True)
    wait_for(lambda: False, 0.1)
    window.resize(1, 1)
    wait_for(lambda: False, 0.1)
    view = getattr(window, how)
    view.setCurrentRow(0)
    view.scrollToTop()
    assert [one for one in window.lines if one.isVisible()] == ([] if not line else [window.ask if line == "parts" else window.update_line])
    assert whole(view) and view.viewport().height() >= view.visualItemRect(view.item(0)).height() > 40


def test_the_smallest_window_grows_with_the_view_and_the_text(results, monkeypatch):
    """목록에서 줄여 둔 창을 격자로 바꾸거나 글자를 키우면, 첫 결과가 보일 만큼만 커진다."""
    window = results.window
    results.updates.question = lambda: False
    window.set_view("list")
    window.resize(1, 1)
    wait_for(lambda: False, 0.1)
    low = window.height()
    window.set_view("grid")
    assert wait_for(lambda: window.height() > low)
    window.grid.setCurrentRow(0)
    assert whole(window.grid)
    monkeypatch.setattr(look, "text_scale", lambda: 2.25)
    window.restyle()
    wait_for(lambda: False, 0.1)
    window.grid.setCurrentRow(0)
    window.grid.scrollToTop()
    assert whole(window.grid)


@pytest.mark.parametrize("how", ["list", "grid", "small"])
def test_the_chosen_result_is_not_covered(results, how):
    window, line = results.window, results.window.update_line
    window.set_view("grid" if how == "grid" else "list")
    window.resize(*((400, 290) if how == "small" else (560, 400)))
    view = window.grid if how == "grid" else window.list
    wait_for(lambda: False, 0.1)
    view.setCurrentRow(view.count() - 1)
    view.scrollToBottom()
    wait_for(lambda: False, 0.05)
    assert whole(view)
    let(results, True)
    assert line.isVisible() and whole(view) and view.currentRow() == view.count() - 1
    results.updates.save(update_check="on", update_tried=time.time(), update_latest="v0.3.0")
    results.updates.changed.emit()
    results.updates.open_url = lambda url: False
    line.go.click()                                                 # 글이 길어져 줄이 높아진다
    assert updates.PAGE in line.text.text() and whole(view)
    wait_for(lambda: False, 0.05)
    assert whole(view)


@pytest.mark.parametrize("how", ["list", "grid"])
@pytest.mark.parametrize("first", ["jobs", "ask"])
def test_the_chosen_result_is_not_covered_by_the_other_lines(results, monkeypatch, how, first):
    """하고 있는 일, 부품을 받을지 묻는 줄이 나오거나 서로 바뀌어도 같다."""
    window, doing = results.window, [start.Doing("2,192개 중 833개를 읽었습니다 · 약 6분 남음", "pause")]
    monkeypatch.setattr(results, "_doing", lambda: doing[0])
    window.set_view(how)
    window.resize(560, 400)
    view = window.grid if how == "grid" else window.list
    wait_for(lambda: False, 0.1)
    view.setCurrentRow(view.count() - 1)
    view.scrollToBottom()
    wait_for(lambda: False, 0.05)
    assert whole(view)
    results._ask = start.Ask("media", "영상이 24개 있습니다. 장면으로도 찾으려면 163MB를 받아야 합니다.")
    for line in (window.jobs, window.ask) if first == "jobs" else (window.ask, window.jobs):
        doing[0] = replace(doing[0], go="read" if line is window.ask else "pause")
        let(results, True)
        assert [one for one in window.lines if one.isVisible()] == [line] and whole(view)
        wait_for(lambda: False, 0.05)
        assert whole(view) and view.currentRow() == view.count() - 1


@pytest.mark.parametrize("how", ["list", "grid"])
def test_a_chosen_result_out_of_sight_is_not_followed(results, how):
    window = results.window
    window.set_view(how)
    view = window.grid if how == "grid" else window.list
    wait_for(lambda: False, 0.1)
    view.setCurrentRow(view.count() - 1)
    bar = view.verticalScrollBar()
    bar.setValue(0)
    wait_for(lambda: False, 0.05)
    assert not view.viewport().rect().intersects(view.visualItemRect(view.currentItem()))
    let(results, True)
    wait_for(lambda: False, 0.05)
    assert window.update_line.isVisible() and bar.value() == 0


def test_closing_the_preview_goes_back_to_the_small_window(results):
    """줄이 보이는 채로 미리보기를 열었다 닫아도 창은 원래 크기다."""
    window = results.window
    window.resize(420, 330)
    let(results, True)
    wait_for(lambda: False, 0.05)
    before = window.size()
    window.open_preview()
    wait_for(lambda: False, 0.05)
    assert window.width() > before.width()
    window.close_preview()
    wait_for(lambda: False, 0.05)
    assert window.size() == before


def test_nothing_is_cut_in_the_smallest_window(results):
    """묻는 글, 알리는 글, 저장하지 못했다는 글, 주소까지. 아래 단추와 겹치지도 않는다."""
    window, line, seen = results.window, results.window.update_line, []
    window.resize(1, 1)
    wait_for(lambda: False, 0.05)

    def check():
        for settled in (False, True):
            wait_for(lambda: False, 0.05) if settled else None
            shown = [one for one in line.buttons if one.isVisible()]
            assert line.text.height() >= line.text.heightForWidth(line.text.width())
            assert all(line.rect().contains(one.geometry()) and not one.geometry().intersects(line.text.geometry()) for one in shown)
            assert line.geometry().bottom() < window.settings_button.parentWidget().y()
        seen.append(line.text.text())

    let(results, True)
    check()
    with locked(results.settings_path):
        line.yes.click()
        check()
    results.updates.save(update_check="on", update_tried=time.time(), update_latest="v99999.99999.99999.99999")
    results.updates.changed.emit()
    check()
    results.updates.open_url = lambda url: False
    line.go.click()
    check()
    assert len(set(seen)) == 4 and updates.page("v99999.99999.99999.99999") in seen[-1]


def newer_came(one, tag="v0.3.0"):
    one.updates.save(update_check="on", update_tried=time.time(), update_latest=tag)
    one.updates.changed.emit()


def test_the_line_does_not_disturb_the_syllable_being_typed(results):
    """조합 중인 한글은 아직 text()에 없다. 줄이 나타나고 사라져도 그대로 이어 쓰고, 그 글자까지 찾는다."""
    window = results.window
    window.activateWindow()
    window.box.setFocus()
    compose(window, "고양", "이")
    assert window.box.query().endswith("고양이")
    typed, chosen = window.box.query(), window.list.currentRow()
    for ok in (True, False, True):
        let(results, ok)
        wait_for(lambda: False, 0.03)
        assert window.update_line.isVisible() == ok and window.box.hasFocus()
        assert window.box.query() == typed and window.list.currentRow() == chosen
    compose(window, "이", "")
    assert window.box.query() == typed and window.box.text().endswith("고양이")


def test_the_line_keeps_the_row_that_shows_more(results):
    """날짜와 종류를 알아들은 검색: 접어 둔 것을 펼치는 줄을 골라 둔 채로 줄이 나타나고 사라진다."""
    window = results.window
    window.resize(560, 300)
    window.box.setText("지난달 계약서 PDF")
    window._send()
    assert window.when.isVisible() and window.when.reading is not None
    named = [name_hit(f"C:\\docs\\계약{i}.pdf") for i in range(9)]
    for hit in named:
        hit.listed = True
    window.show_name_results(window.request, window.text, named)
    window.show_results(window.request, window.text, [FakeHit("C:\\docs\\다른.pdf", "pdf", "text", None, "계약서")])
    more = next(item for item in window.nav if item.data(INDEX) == MORE_LISTED)
    window.list.setCurrentItem(more)
    window.touched = True
    window.list.scrollToItem(more, window.list.ScrollHint.PositionAtBottom)
    for ok in (True, False, True):
        let(results, ok)
        wait_for(lambda: False, 0.03)
        assert window.update_line.isVisible() == ok and window.when.isVisible()
        assert window.list.currentItem() is more and whole(window.list)
    window.open_selected()
    assert window.listed_expanded and len(window.hits) == 10


def test_the_note_under_the_list_and_the_line_fit_together(results):
    """목록 아래의 안내 문구가 줄과 함께 나와도 가장 작은 창에서 둘 다 잘리지 않고, 사라지면 목록이 다시 넓어진다."""
    window, line = results.window, results.window.update_line
    window.resize(1, 1)
    newer_came(results)
    let(results, True)
    wait_for(lambda: False, 0.05)
    window.status.setText("내용 검색을 쓸 수 없습니다. 검색 엔진이 끝나서 다시 시작하는 중입니다. 이름으로 찾기는 그대로 됩니다.")
    wait_for(lambda: False, 0.05)
    assert window.status.isVisible() and line.isVisible()
    for text in (window.status, line.text):
        assert text.height() >= text.heightForWidth(text.width())
    assert window.status.geometry().bottom() < line.y() and line.geometry().bottom() < window.settings_button.parentWidget().y()
    both = window.list.viewport().height()
    window.status.quiet("")
    let(results, False)
    wait_for(lambda: False, 0.05)
    assert window.list.viewport().height() > both


@pytest.mark.parametrize("state", ["ask", "off", "on"])
def test_the_switch_in_settings_that_cannot_be_saved_goes_back(make_app, shop, tmp_path, state):
    """스위치는 제자리로 돌아가고 까닭을 그 자리에 보인다. 접속하지 않는다. 다시 누르면 되고, 그때도 이 기능의 칸만 바꾼다."""
    one = make_app(someone(tmp_path, update_check=state, update_asks=updates.ASKS, update_tried=time.time()))
    one.show_settings("general")
    row, want = one.preferences.update_row, state != "on"
    with locked(make_app.path):
        row.box.setChecked(want)
        assert row.box.isChecked() != want and row.problem.isVisible() and row.problem.text() == updates.NOT_SAVED
        assert one.updates.state() == state
        wait_for(lambda: False, 0.1)
    assert saved(make_app)["update_check"] == state and not shop.asked
    now = {**saved(make_app), "exclusions": ["D:\\밖에서"], "from_a_newer_version": 1}
    make_app.path.write_text(json.dumps(now), encoding="utf-8")
    row.box.setChecked(want)
    assert row.box.isChecked() == want and not row.problem.isVisible()
    assert saved(make_app) == {**now, "update_check": "on" if want else "off"}


def test_the_reason_goes_away_when_the_line_settles_it(make_app, tmp_path):
    one = make_app(someone(tmp_path))
    one.show_settings("general")
    row = one.preferences.update_row
    with locked(make_app.path):
        row.box.setChecked(True)
        assert row.problem.isVisible() and not row.box.isChecked()
        row.button.click()                                          # 확인한 결과와 섞이지 않는다
        assert not row.problem.isVisible() and wait_for(row.button.isEnabled) and row.result.text() == "새 버전 0.3.0이 나왔습니다."
        row.box.setChecked(True)
        assert row.problem.isVisible() and not row.box.isChecked()
    one.window.update_line.yes.click()
    assert row.box.isChecked() and not row.problem.isVisible()


def test_counting_searches_and_parts_later_write_only_their_own_part(make_app, tmp_path):
    """찾아 본 횟수와 부품의 [나중에]도 그 칸만 쓴다. 쓰지 못했으면 지금은 그렇게 하고, 다음에 함께 쓴다."""
    one = make_app(someone(tmp_path, searches=1, update_check="off"))
    now = {**saved(make_app), "theme": "light"}
    make_app.path.write_text(json.dumps(now), encoding="utf-8")
    one._searched()
    assert saved(make_app) == {**now, "searches": 2}
    one.window.ask.show_ask(start.Ask("media", "영상이 2개 있습니다."))
    with locked(make_app.path):
        one.window.ask.later.click()
        assert one.settings.parts_later == ["media"]
    one._searched()
    assert saved(make_app) == {**now, "searches": 3, "parts_later": ["media"]}


def test_what_is_left_is_said_when_it_may_not_ask(make_app, tmp_path, monkeypatch):
    """물은 횟수를 적지 못해 묻지 않는 동안에는 일이 끝난 뒤에 남은 안내가 그 자리에 나온다."""
    one = make_app(someone(tmp_path), start=False)
    monkeypatch.setattr(one, "_doing", lambda: start.Doing("아직 다 읽지 않은 파일이 3개 있습니다", "read"))
    with locked(make_app.path):
        let(one, True)
        one.window.show()
        for _ in range(2):
            assert one.window.jobs.isVisible() and not one.window.update_line.isVisible()
            one._one_line()
    one.window.hide()
    one.window.show()                        # 다음에 열면 묻는다
    assert one.window.update_line.isVisible() and not one.window.jobs.isVisible() and saved(make_app)["update_asks"] == 1


def test_answering_while_settings_are_open(make_app, tmp_path):
    one = make_app(someone(tmp_path))
    one.show_settings("general")
    one.window.update_line.yes.click()
    assert one.preferences.update_row.box.isChecked() and saved(make_app)["update_check"] == "on"


def test_quitting_does_not_wait_for_the_server(make_app, shop, tmp_path):
    shop.acts.append(lambda handler: shop.hold.wait(20))
    one = make_app(someone(tmp_path, update_check="on"))
    assert wait_for(lambda: shop.asked)
    started = time.perf_counter()
    one.updates.close()
    assert time.perf_counter() - started < 2 and not one.updates._thread.is_alive()
    one.quit()


def test_unreadable_settings_are_left_alone(make_app, shop):
    make_app.path.parent.mkdir()
    make_app.path.write_bytes(b'{"update_check": "on"')
    one = make_app(None)
    wait_for(lambda: False, 0.2)
    assert not shop.asked and not one.window.update_line.isVisible() and make_app.path.read_bytes() == b'{"update_check": "on"'
