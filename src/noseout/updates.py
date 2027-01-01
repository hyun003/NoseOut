"""새 버전 알림: 하루 한 번 GitHub의 최신 릴리스에서 버전 번호만 읽고, 새것이면 한 줄로 알린다. 받거나 설치하지 않는다.

- 사용자가 켰을 때와 [지금 확인]을 눌렀을 때만 접속한다. '아직 묻지 않음'과 '끔'에서는 접속하지 않는다. 저절로 접속하기 직전에 설정 파일을
  다시 읽어, 그 사이 꺼졌거나 읽을 수 없으면 접속하지 않는다.
- 정해 둔 HTTPS 주소 하나만 부르고, 다른 곳으로 넘기면 따라가지 않는다. 보내는 것은 정해 둔 머리글뿐이다: 지금 쓰는 버전도 보내지 않는다.
- 응답에서 쓰는 것은 형식을 확인한 정식 버전의 번호뿐이다. 여는 주소는 그 번호와 정해 둔 저장소 주소로 만든다.
- 시도한 때를 접속하기 전에 적는다. 실패해도, 앱을 다시 켜도, 하루가 지나야 다시 시도한다. 저절로 한 확인의 실패는 로그에만 남긴다.
- 저장하지 못한 답(켜기, 알리지 않기, 건너뛰기)은 정한 것으로 치지 않는다. 그 자리에 알리고, 거절과 건너뛰기는 이번 실행 동안만 지킨다.

다른 화면에서 쓰는 것 (모두 화면 스레드에서 부른다)
  Updates.state()           "ask"(아직 묻지 않음) | "on" | "off"
  Updates.turn(on)          켜기·끄기. 바로 저장한다. 저장하지 못하면 바꾸지 않고 False
  Updates.check_now()       지금 확인하기. 끝나면 changed가 오고 result에 쉬운 말로 쓴 결과가 있다
  Updates.news()            알릴 새 버전("0.3.0")이나 None
  UpdateLine.allow(ok)      검색 창 아래의 한 줄을 지금 보여도 되는가. 같은 자리에 먼저 보일 것이 있으면 False
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
from datetime import date
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEventLoop, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxyFactory, QNetworkReply, QNetworkRequest, QSslSocket
from PySide6.QtWidgets import QApplication, QBoxLayout, QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import fetch, look, runtime_setup, stats

log = logging.getLogger("noseout")

ADDRESS = "https://api.github.com/repos/hyun003/NoseOut/releases/latest"
PAGE = "https://github.com/hyun003/NoseOut/releases/tag/"
HEADERS = {**fetch.HEADERS, b"Accept": b"application/vnd.github+json"}
VERSION_FILE = Path(__file__).resolve().parents[2] / "VERSION"

DAY = 24 * 60 * 60
FIRST_MS = 60_000          # 앱을 켠 뒤 이만큼 지나서 처음 본다
EVERY_MS = 30 * 60_000     # 그 뒤로 하루가 지났는지 보는 간격 (접속하는 간격이 아니다)
LONGEST = 15.0             # 요청 하나에 쓰는 시간(초). 조금씩 오고 있어도 여기서 그만둔다
LARGEST = 1 << 20          # 응답의 크기. 릴리스 설명이 가장 길어도(125,000자) 들어간다
WAIT_DAYS = 3              # 새로 쓰는 사람에게는 처음 쓴 날부터 이만큼 지나서 묻는다
ASKS = 2                   # 답하지 않고 창을 닫으면 한 번만 더 묻는다
LATEST_STAMP = 32_000_000_000   # Windows가 날짜로 바꿀 수 있는 가장 늦은 때(3000년쯤)보다 앞

_Error = QNetworkReply.NetworkError
_Attribute = QNetworkRequest.Attribute
OFFLINE = (*fetch.PROXY, _Error.HostNotFoundError, _Error.ConnectionRefusedError, _Error.TimeoutError, _Error.TemporaryNetworkFailureError,
           _Error.NetworkSessionFailedError, _Error.UnknownNetworkError)

QUESTION = "새 버전이 나오면 알려 드릴까요? 하루 한 번 GitHub에서 버전 번호만 확인합니다"
NOT_SAVED = "저장하지 못했습니다. 다시 눌러 보세요."
# [지금 확인]이 실패했을 때의 글. 설정 창에서 한 줄에 들어가는 길이로 쓴다
ANSWERS = {"offline": "인터넷에 연결하지 못했습니다. 연결을 확인하고 다시 누르세요.",
           "login": "로그인이 필요한 와이파이일 수 있습니다. 로그인한 뒤 다시 누르세요.",
           "unsafe": "안전하게 연결하지 못했습니다. 와이파이 로그인과 PC의 날짜를 확인하고 다시 누르세요.",
           "later": "GitHub가 지금 답하지 않습니다. 잠시 뒤 다시 누르세요.",
           "trial": "시험 버전만 보여서, 새 정식 버전이 있는지 확인하지 못했습니다."}


# 버전 번호

_VERSION = re.compile(r"[vV]?((?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){0,3})")


def numbers(text) -> tuple[int, ...] | None:
    """"v0.10.0" → (0, 10, 0, 0). 숫자와 점으로 된 네 자리까지의 번호가 아니면 None."""
    found = _VERSION.fullmatch(text) if isinstance(text, str) and len(text) <= 32 else None
    if not found:
        return None
    parts = [int(part) for part in found[1].split(".")]
    return tuple(parts + [0] * (4 - len(parts)))


def newer(one, other) -> bool:
    """one이 other보다 새것인가. 어느 쪽이든 번호가 아니면 아니다."""
    first, second = numbers(one), numbers(other)
    return first is not None and second is not None and first > second


def plain(version: str) -> str:
    return version.lstrip("vV")


def page(tag: str) -> str:
    """릴리스 페이지의 주소. 번호가 아니면 만들지 않는다."""
    if numbers(tag) is None:
        raise ValueError("not a version number")
    return PAGE + tag


def came_out(version: str) -> str:
    """"새 버전 0.3.0이 나왔습니다". 조사는 마지막 숫자를 읽는 소리(이, 사, 오, 구)를 따른다."""
    return f"새 버전 {version}{'가' if version[-1] in '2459' else '이'} 나왔습니다"


def current_version() -> str:
    """지금 쓰는 버전. EXE에는 VERSION 파일이 없어 EXE의 버전 정보에서 읽는다(build_exe.py가 VERSION으로 만든다). 모르면 ""."""
    try:
        if getattr(sys, "frozen", False):
            found = runtime_setup.file_version(Path(sys.executable)) or ()
            return ".".join(map(str, found if any(found[3:]) else found[:3]))
        return VERSION_FILE.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return ""


# 설정 파일에 남는 값


def doubted(pairs: list[tuple[str, object]]) -> dict:
    """설정 파일의 JSON을 dict로 읽는다(object_pairs_hook). 켬·끔이 두 번 적혀 있고 서로 다르면 어느 쪽인지 알 수 없어 끔으로 본다.
    다른 칸은 json이 하던 대로 마지막 값이다."""
    data = dict(pairs)
    answers = [value for name, value in pairs if name == "update_check"]
    if any(answer != answers[0] for answer in answers):
        data["update_check"] = "off"
    return data


def stored(data: dict) -> dict:
    """settings.json에서 읽은 값을 확인한다. 알 수 없는 값을 '켬'으로 읽지 않는다."""
    def when(key: str) -> float:
        value = data.get(key)
        return float(value) if type(value) in (int, float) and 0 <= value < LATEST_STAMP else 0.0

    def version(key: str) -> str:
        return data[key] if numbers(data.get(key)) else ""

    def day(key: str) -> str:
        try:
            return date.fromisoformat(data.get(key)).isoformat()
        except (TypeError, ValueError):
            return ""

    asks = data.get("update_asks")
    return {"update_check": data.get("update_check") if data.get("update_check") in ("on", "off") else "ask",
            "update_tried": when("update_tried"), "update_checked": when("update_checked"),
            "update_latest": version("update_latest"), "update_skipped": version("update_skipped"),
            "update_asks": min(max(asks, 0), ASKS) if type(asks) is int else 0, "first_day": day("first_day")}


FIELDS = tuple(stored({}))                   # 이 기능의 칸


# 물어보기


def follow_system_proxy(_manager: QNetworkAccessManager) -> None:
    """Windows의 프록시 설정을 따르게 한다. 찾는 일을 Qt가 manager.get() 안에서 하게 둔다: 파이썬에서 부르는
    systemProxyForQuery는 파이썬 잠금을 놓지 않아(재서 확인했다), 자동 구성 스크립트를 찾는 동안 다른 스레드에서 불러도 화면이 멈출 수 있다."""
    QNetworkProxyFactory.setUseSystemConfiguration(True)


def _once(pairs: list[tuple[str, object]]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("a name is written twice")
    return data


def read_release(body: bytes) -> tuple[str, str]:
    """최신 릴리스의 응답에서 태그만 읽는다. 초안도 시험 버전도 아니라고 분명히 적혀 있을 때만 정식 버전이다."""
    try:
        data = json.loads(body, object_pairs_hook=_once)
    except (ValueError, RecursionError):
        return "login" if body.lstrip()[:1] == b"<" else "later", ""      # 글 대신 화면(HTML)이 왔다: 와이파이의 로그인 화면일 수 있다
    if not isinstance(data, dict):
        return "later", ""
    draft, trial = data.get("draft"), data.get("prerelease")
    if type(draft) is not bool or type(trial) is not bool:
        return "later", ""
    if draft or trial:
        return "trial", ""
    return ("found", data["tag_name"]) if numbers(data.get("tag_name")) else ("later", "")


def ask(address: str, stop: threading.Event, allowed: Callable[[QUrl], bool] = fetch.is_secure) -> tuple[str, str]:
    """한 번만 물어본다: ("found", 정식 버전의 태그), 아니면 (ANSWERS의 이름, ""). 화면 스레드에서 부르지 않는다.

    `allowed`는 테스트가 컴퓨터 안의 서버를 쓸 때만 바꾼다."""
    url, end = QUrl(address), time.monotonic() + LONGEST
    if not allowed(url):
        return "later", ""
    if "schannel" in QSslSocket.availableBackends():
        QSslSocket.setActiveBackend("schannel")
    loop = QEventLoop()
    manager = QNetworkAccessManager()
    manager.setAutoDeleteReplies(False)
    follow_system_proxy(manager)
    request = QNetworkRequest(url)
    for name, value in HEADERS.items():
        request.setRawHeader(name, value)
    request.setAttribute(_Attribute.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    request.setAttribute(_Attribute.Http2AllowedAttribute, False)
    for attribute in (_Attribute.CookieLoadControlAttribute, _Attribute.CookieSaveControlAttribute, _Attribute.AuthenticationReuseAttribute):
        request.setAttribute(attribute, QNetworkRequest.LoadControl.Manual.value)
    body, cut = bytearray(), False
    reply = manager.get(request)             # 자동 구성 스크립트를 찾느라 오래 걸릴 수 있고, 그동안은 그만두게 할 수 없다
    reply.setReadBufferSize(64 << 10)

    def give_up() -> None:
        nonlocal cut
        if not cut:
            cut = True
            reply.abort()

    def status() -> int:
        return int(reply.attribute(_Attribute.HttpStatusCodeAttribute) or 0)

    def read() -> None:
        if cut:
            return
        if status() != 200:                  # 넘겨지거나 거절된 응답의 글은 읽지 않는다
            give_up()
            return
        body.extend(bytes(reply.readAll()))
        if len(body) > LARGEST or int(reply.header(QNetworkRequest.KnownHeaders.ContentLengthHeader) or 0) > LARGEST:
            give_up()

    sent = [0]

    def sending() -> None:                   # Qt는 답 없이 끊기면 그 자리에서 몇 번 더 연결해 보낸다. 거기서 멈춘다
        sent[0] += 1
        if sent[0] > 1:
            give_up()

    reply.requestSent.connect(sending)
    reply.socketStartedConnecting.connect(lambda: give_up() if sent[0] else None)
    watch = QTimer()
    watch.setInterval(50)
    watch.timeout.connect(lambda: give_up() if stop.is_set() or time.monotonic() > end else None)
    reply.readyRead.connect(read)
    reply.finished.connect(loop.quit)
    watch.start()
    if not reply.isFinished():
        loop.exec()
    watch.stop()
    answered, error = status(), reply.error()
    target = reply.attribute(_Attribute.RedirectionTargetAttribute)
    if answered == 200 and error == _Error.NoError:
        read()                               # 끝난 뒤에 남은 것
    reply.close()
    # 파이썬이 지우면 연결을 정리하는 동안 화면 스레드까지 기다릴 수 있다. 이벤트 루프 안에서 지우게 한다.
    manager.destroyed.connect(loop.quit)
    reply.deleteLater()
    manager.deleteLater()
    loop.exec()
    if answered == 200 and error == _Error.NoError and not cut:
        return read_release(bytes(body))
    log.info("update check: status %d, %s%s", answered, error.name, ", stopped here" if cut else "")
    if answered == 407:
        return "offline", ""
    if answered == 511 or answered == 200 and bytes(body).lstrip()[:1] == b"<" or (
            300 <= answered < 400 and target and url.resolved(target).host() != url.host()):
        return "login", ""                   # 다른 곳으로 넘기거나 화면을 준다
    if answered or sent[0]:
        return "later", ""
    return "unsafe" if error in fetch.TLS else "offline" if cut or error in OFFLINE else "later", ""


class Updates(QObject):
    """언제 확인하고 무엇을 알릴지.

    settings()         지금 설정
    reload()           설정 파일에서 켬·끔을 다시 읽어 지금 설정에 넣는다. 읽지 못했으면 False
    save(keep, **값)   이 기능의 칸을 파일에 쓰고, 썼으면 지금 설정에도 넣는다. 못 썼으면 False이고 지금 설정도 그대로다. keep은 이미 일어난
                       일(확인한 때 등)이라 못 썼어도 지금 설정에 남겨 두었다가 다음에 함께 쓴다는 뜻이다"""

    changed = Signal()                       # 상태, 알릴 것, 확인한 결과 가운데 무엇이 바뀌었다
    _came = Signal(int, str, str)

    def __init__(self, settings: Callable[[], object], save: Callable[..., bool], reload: Callable[[], bool], newcomer: bool = False,
                 asker: Callable = ask, parent: QObject | None = None):
        """newcomer: 고른 폴더가 아직 없다. 처음 쓴 날을 적어 두고 며칠 뒤에 묻는다."""
        super().__init__(parent)
        self.settings, self.save, self.reload, self.asker = settings, save, reload, asker
        self.version = current_version()
        self.result = ""                     # [지금 확인]의 결과
        self.found = ""                      # 그 결과가 새 버전이면 그 태그: [받으러 가기]를 함께 보인다
        self.open_url = lambda url: QDesktopServices.openUrl(QUrl(url))
        self._asking = False                 # 검색 창에서 묻는 중이다. 창을 닫을 때까지 한 번으로 친다
        self._hold = False                   # 물은 횟수를 적지 못했거나 설정을 되살리는 중이다: 지금은 묻지 않는다
        self._refused: str | None = None     # 저장하지 못한 답: ""(알리지 않기)이나 건너뛰려던 태그. 줄이 사라지면 아래 둘로 옮긴다
        self._declined, self._passed = False, ""      # 이번 실행 동안 묻지 않는다, 이 태그까지는 알리지 않는다
        self._newcomer = newcomer
        self._number, self._busy, self._manual, self._closed = 0, False, False, False
        self._last: float | None = None      # 이번 실행에서 마지막으로 접속한 때(켜진 시간). 시계를 바꿔도 하루를 지킨다
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._came.connect(self._answer)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._look)
        self._limit = QTimer(self)           # 그만두게 할 수 없는 곳에서 멈춘 확인은 버린다
        self._limit.setSingleShot(True)
        self._limit.timeout.connect(lambda: self._answer(self._number, "later", ""))

    # 켜고 끄기

    def state(self) -> str:
        return self.settings().update_check

    def turn(self, on: bool) -> bool:
        if not self.save(update_check="on" if on else "off"):
            self._refused = None if on else ""
            return False
        self._refused = None
        self.settled()
        return True

    def settled(self) -> None:
        """설정이 바뀌었다(설정 창의 적용 포함). 켰으면 바로 보고, 껐으면 하던 확인을 그만둔다."""
        if self.state() != "ask":
            self._asking = False
        if self.state() == "on":
            self.tick()
        elif self._busy and not self._manual:
            self._abandon()
        self.changed.emit()

    def regained(self, newcomer: bool) -> None:
        """켤 때 읽지 못한 설정을 되살렸다. 알릴 것은 바로 보이고, 묻기와 접속은 부른 쪽이 하던 일(적용, 저장)을 마친 뒤에 한다."""
        self._newcomer, self._hold = newcomer, True
        self.changed.emit()
        QTimer.singleShot(0, self, self._resume)

    def _resume(self) -> None:
        if not self._closed:
            self._hold = False
            self._note_day()
            self.settled()

    def _touch(self, act: Callable[[], bool]) -> bool:
        """설정 파일을 읽거나 쓴다. 그러면서 파일의 켬·끔을 따르므로, 앱 밖에서 바뀌어 있었으면 화면에도 알린다."""
        before, done = self.state(), act()
        if self.state() != before:
            self.changed.emit()
        return done

    def _note(self, keep: bool = False, **values) -> bool:
        return self._touch(lambda: self.save(keep=keep, **values))

    # 검색 창에서 묻기

    def question(self) -> bool:
        """지금 물을 때인가."""
        if self.state() != "ask" or self._declined:
            return False
        return self._asking or (self.settings().update_asks < ASKS and self._used_enough())

    def _used_enough(self) -> bool:
        """처음 쓴 날부터 며칠 지났는가. 적힌 날이 없으면 이 기능이 생기기 전부터 쓰던 사람이다."""
        first, now = self.settings().first_day, date.today()
        if not first:
            return not self._newcomer
        if date.fromisoformat(first) > now:      # 시계가 뒤로 갔거나 그날 틀려 있었다: 오늘부터 센다
            self._note(keep=True, first_day=now.isoformat())
            return False
        return (now - date.fromisoformat(first)).days >= WAIT_DAYS

    def begin_asking(self) -> bool:
        """물음을 화면에 보여도 되는가. 보이기 전에 횟수를 적어 두어, 앱이 갑자기 꺼져도 되풀이해서 묻지 않는다. 적지 못하면 묻지 않는다."""
        if self._asking or self._hold or not self.question():
            return self._asking and self.question()
        self._hold = True
        if self._touch(self.reload) and self.question() and self._note(update_asks=self.settings().update_asks + 1) and self.state() == "ask":
            self._asking, self._hold = True, False
        return self._asking

    def put_away(self) -> None:
        """창을 닫았다."""
        self.keep_word()
        self._asking = self._hold = False
        self.changed.emit()

    def keep_word(self) -> None:
        """저장하지 못한 거절과 건너뛰기를 이번 실행 동안 지킨다. 그것을 알리던 줄이 사라질 때 부른다."""
        if self._refused == "":
            self._declined = True
        elif self._refused:
            self._passed = self._refused
        self._refused = None

    # 알리기

    def news_tag(self) -> str:
        """알릴 새 버전의 태그나 ""."""
        latest = self.settings().update_latest
        if self.state() != "on" or not newer(latest, self.version):
            return ""
        return "" if any(one and not newer(latest, one) for one in (self.settings().update_skipped, self._passed)) else latest

    def news(self) -> str | None:
        return plain(self.news_tag()) or None

    def skip(self, tag: str) -> bool:
        saved = self._note(update_skipped=tag)
        self._refused = None if saved else tag
        if saved:
            self.changed.emit()
        return saved

    def open_page(self, tag: str) -> str:
        """그 버전의 릴리스 페이지를 기본 브라우저에서 연다. 열지 못했으면 알릴 말을 준다."""
        if numbers(tag) is None or self.open_url(page(tag)):
            return ""
        return f"브라우저를 열지 못했습니다. 주소: {page(tag)}"

    # 확인하기

    def start(self, note_day: bool = True) -> None:
        """note_day: 처음 쓰는 사람이면 오늘을 적는다. 설정 파일을 읽지 못했으면 적지 않는다(쓰던 사람일 수 있고, 이번에는 묻지 않는다)."""
        if note_day:
            self._note_day()
        self._timer.start(FIRST_MS)

    def _note_day(self) -> None:
        if self._newcomer and not self.settings().first_day:
            self._note(keep=True, first_day=date.today().isoformat())

    def _look(self) -> None:
        self._timer.setInterval(EVERY_MS)
        self.tick()
        if not self._asking and self.question():      # 창을 열어 둔 사이 물을 때가 됐다
            self._hold = False
            self.changed.emit()

    def tick(self) -> None:
        """켜져 있고 마지막 시도에서 하루가 지났으면 확인한다. 접속하기 직전에 설정 파일을 다시 보아 그 사이 꺼졌으면 그만둔다."""
        def ready() -> bool:
            return self.state() == "on" and not self._busy and not self._closed and self._due()

        if ready() and self._touch(self.reload) and ready():
            self._begin(manual=False)

    def _due(self) -> bool:
        if self._last is not None:           # 이번 실행에서 접속했으면 시계가 어떻게 바뀌든 켜진 시간으로 하루를 센다
            return time.monotonic() - self._last >= DAY
        now, tried = time.time(), self.settings().update_tried
        if tried > now:                      # 시계가 뒤로 갔다: 지금부터 하루를 센다
            self._note(keep=True, update_tried=now)
            return False
        return now - tried >= DAY

    def check_now(self) -> None:
        """사용자가 눌렀다. 누른 것이 이 한 번의 허락이라 꺼져 있어도 확인하고, 켜고 끄는 상태는 바꾸지 않는다."""
        if self._closed or (self._busy and self._manual):
            return
        self.result, self.found = "확인하는 중…", ""
        if self._busy:                       # 하루 한 번의 확인이 도는 중이면 그 답을 쓴다
            self._manual = True
        else:
            self._begin(manual=True)
        self.changed.emit()

    def checking(self) -> bool:
        return self._busy and self._manual

    def _begin(self, manual: bool) -> None:
        saved = self._note(keep=manual, update_tried=time.time())
        if not manual and not (saved and self.state() == "on"):
            return                           # 적지 못하면 켤 때마다 묻게 된다: 저절로는 접속하지 않고, 접속한 것으로 치지도 않는다
        self._last = time.monotonic()
        self._number += 1
        self._busy, self._manual, self._stop = True, manual, threading.Event()
        self._thread = threading.Thread(target=self._work, args=(self._number, self._stop), name="update-check", daemon=True)
        self._thread.start()
        self._limit.start(int((LONGEST + 5) * 1000))

    def _work(self, number: int, stop: threading.Event) -> None:
        try:
            kind, tag = self.asker(ADDRESS, stop)
        except Exception:  # noqa: BLE001 - 무엇이 잘못되어도 조용히 실패한다
            log.exception("update check failed")
            kind, tag = "later", ""
        if not stop.is_set():
            self._came.emit(number, kind, tag)

    def _abandon(self) -> None:
        self._stop.set()
        self._limit.stop()
        self._number += 1                    # 늦게 온 답은 버린다
        self._busy = self._manual = False

    def _answer(self, number: int, kind: str, tag: str) -> None:
        if number != self._number or not self._busy or self._closed:
            return
        manual = self._manual
        self._abandon()
        if kind == "found":                  # 정식 버전을 확인했을 때만. 그 밖에는 전에 확인한 것을 그대로 둔다
            self._note(keep=True, update_checked=time.time(), update_latest=tag)
        if manual or kind == "found" and self.result:      # 저절로 한 확인도 설정 창에 남아 있는 옛 결과는 바로잡는다
            self.found = tag if newer(tag, self.version) else ""
            self.result = ANSWERS.get(kind, ANSWERS["later"])
            if kind == "found":
                self.result = (f"{came_out(plain(tag))}." if self.found else f"최신 버전입니다({self.version})." if self.version
                               else "지금 쓰는 버전을 알 수 없어 비교하지 못했습니다.")
        self.changed.emit()

    def close(self) -> None:
        """앱을 끌 때. 하던 확인은 버린다. 그만두게 할 수 없는 곳에서 멈춰 있어도 잠깐만 기다린다."""
        self._closed = True
        self._timer.stop()
        self._abandon()
        if self._thread is not None:
            self._thread.join(0.5)


# 화면


class UpdateLine(QWidget):
    """검색 창 아래의 한 줄: 알려도 되는지 묻거나, 새 버전을 알린다. 검색 칸의 포커스를 가져가지 않는다."""

    left = Signal()                          # 줄에 있던 포커스를 검색 칸으로 돌려준다
    moving = Signal()                        # 이제 줄의 높이가 바뀔 수 있다
    moved = Signal()                         # 바꿨다

    def __init__(self, button: type[QPushButton]):
        """button: 검색 창의 글자 단추(app.FootButton)."""
        super().__init__()
        self.updates: Updates | None = None
        self._allowed = True
        self._showing: tuple = (False, "")   # 지금 보이는 것: (묻는 중인가, 알리는 태그)
        self._problem = ""                   # 방금 누른 것이 안 된 까닭. 보이는 것이 바뀌거나 창을 닫으면 지운다
        self.setObjectName("update")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.yes, self.no = button("", "켜기"), button("", "알리지 않기")
        self.go, self.skip = button("", "받으러 가기"), button("", "이 버전은 건너뛰기")
        self.buttons = (self.yes, self.no, self.go, self.skip)
        self.row = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.row.setContentsMargins(look.PAD, 5, look.PAD - 4, 5)
        self.row.setSpacing(8)
        self.row.addWidget(self.text, 1)
        beside = QHBoxLayout()
        beside.setSpacing(8)
        beside.addStretch(1)
        for one in self.buttons:
            one.setAutoDefault(True)         # Space뿐 아니라 Enter로도 누른다
            beside.addWidget(one, 0, Qt.AlignmentFlag.AlignTop)
        self.row.addLayout(beside)
        self.yes.clicked.connect(lambda: self._save(self.updates.turn(True)))
        self.no.clicked.connect(lambda: self._save(self.updates.turn(False)))
        self.skip.clicked.connect(lambda: self._save(self.updates.skip(self._showing[1])))
        self.go.clicked.connect(lambda: self._say(self.updates.open_page(self._showing[1])))
        self.hide()

    def attach(self, updates: Updates) -> None:
        self.updates = updates
        updates.changed.connect(self.refresh)
        self.refresh()

    def allow(self, ok: bool) -> None:
        """같은 자리에 먼저 보일 것이 있으면 False. 그동안은 묻지도 알리지도 않고, 물은 것으로 치지도 않는다."""
        self._allowed = ok
        if not ok and self.updates is not None:
            self.updates.keep_word()
        self.refresh()

    def refresh(self) -> None:
        if self.updates is None:
            return
        # 창이 보일 때만 묻는다: 물은 횟수를 그때 적는다
        asking = self._allowed and self.window().isVisible() and self.updates.begin_asking()
        tag = self.updates.news_tag() if self._allowed and not asking else ""
        if (asking, tag) != self._showing:
            self._showing, self._problem = (asking, tag), ""
        self._show()

    def put_away(self) -> None:
        """검색 창을 닫았다."""
        self._problem = ""
        if self.updates is not None:
            self.updates.put_away()

    def _save(self, saved: bool) -> None:
        self._say("" if saved else NOT_SAVED)

    def _say(self, problem: str) -> None:
        self._problem = problem
        self._show()

    def _show(self) -> None:
        asking, tag = self._showing
        text = QUESTION if asking else came_out(plain(tag)) if tag else ""
        text = f"{text}\n{self._problem}" if text and self._problem else text
        focused = self.isAncestorOf(QApplication.focusWidget() or self)
        self.moving.emit()
        for one, shown in ((self.yes, asking), (self.no, asking), (self.go, bool(tag)), (self.skip, bool(tag))):
            one.setVisible(shown)
        self.text.setText(text)
        # 브라우저를 열지 못했을 때 주소를 복사할 수 있게
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
                                          if PAGE in text else Qt.TextInteractionFlag.NoTextInteraction)
        self.setVisible(bool(text))
        self._arrange()
        self.moved.emit()
        if focused and not (QApplication.focusWidget() and self.isAncestorOf(QApplication.focusWidget()) and self.isVisible()):
            self.left.emit()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """글이 단추 옆에 한 줄로 들어가지 않으면 단추를 아래로 내린다."""
        words = max(map(self.text.fontMetrics().horizontalAdvance, self.text.text().split("\n")))
        shown = [one.sizeHint().width() for one in self.buttons if not one.isHidden()]
        margins = self.row.contentsMargins()
        beside = words + sum(shown) + 8 * len(shown) + margins.left() + margins.right() + 2 <= self.width()
        self.row.setDirection(QBoxLayout.Direction.LeftToRight if beside else QBoxLayout.Direction.TopToBottom)
        self.row.setSpacing(8 if beside else 2)


class CheckRow(QWidget):
    """설정 > 일반의 '새 버전'. 체크는 다른 일반 설정처럼 적용할 때 저장하고, [지금 확인]은 누르는 즉시 한다."""

    def __init__(self):
        super().__init__()
        self.updates: Updates | None = None
        self._state = "ask"
        self._problem = ("", "")             # 브라우저를 열지 못한 태그와 알릴 말. 다른 결과가 나오면 보이지 않는다
        self.box = QCheckBox("새 버전이 나오면 알리기")
        self.button = QPushButton("지금 확인")
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.linkActivated.connect(lambda _: self._go())
        self.result.hide()
        top = QHBoxLayout()
        top.addWidget(self.box)
        top.addStretch(1)
        top.addWidget(self.button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        layout.addWidget(self.result)
        layout.addWidget(self.note)
        self.button.clicked.connect(lambda: self.updates and self.updates.check_now())

    def attach(self, updates: Updates) -> None:
        self.updates = updates
        updates.changed.connect(self.refresh)
        self.load(updates.state())

    def load(self, state: str) -> None:
        """적용된 상태로 되돌린다(설정 창을 열 때, 취소, 적용한 뒤)."""
        self._state, self._problem = state, ("", "")
        self.box.setChecked(state == "on")
        if self.updates is not None and not self.updates.checking():
            self.updates.result = self.updates.found = ""
        self.refresh()

    def _go(self) -> None:
        self._problem = (self.updates.found, self.updates.open_page(self.updates.found))
        self.refresh()

    def value(self) -> str:
        """체크하지 않았으면 '아직 묻지 않음'을 '끔'으로 바꾸지 않는다."""
        return "on" if self.box.isChecked() else "off" if self._state == "on" else self._state

    def refresh(self) -> None:
        if self.updates is None:
            return
        state = self.updates.state()
        if state != self._state:             # 설정 창을 열어 둔 사이 검색 창의 줄에서 정했다: 여기서 고치던 중이 아니면 따라간다
            untouched = self.box.isChecked() == (self._state == "on")
            self._state = state
            if untouched:
                self.box.setChecked(state == "on")
        self.button.setEnabled(not self.updates.checking())
        found = self.updates.found
        link = f" <a href='page' style='color: {look.current().ink}'>받으러 가기</a>" if found else ""
        problem = self._problem[1] if found and self._problem[0] == found else ""
        flags = Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        self.result.setTextInteractionFlags(flags | Qt.TextInteractionFlag.TextSelectableByMouse if problem else flags)
        self.result.setText(self.updates.result + link + (f"<br>{problem}" if problem else ""))
        self.result.setFocusPolicy(Qt.FocusPolicy.StrongFocus if link else Qt.FocusPolicy.NoFocus)
        self.result.setVisible(bool(self.updates.result))
        self.note.setText("하루 한 번 GitHub에서 최신 버전 번호만 확인합니다. 저절로 받거나 설치하지 않습니다.\n"
                          f"마지막으로 확인한 때: {stats.time_text(self.updates.settings().update_checked)}")
