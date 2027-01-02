"""파일 하나를 HTTPS로 받는다 (parts.get이 쓴다). 사용자가 [받기]를 눌렀을 때만 불린다.

Qt의 네트워크를 쓰는 까닭: Windows의 프록시 설정(자동 구성 스크립트 포함)과 인증서 저장소를 그대로 따른다. 회사·학교 PC에서는 이 둘이
있어야 받을 수 있다. 재생에 쓰는 QtMultimedia와 함께 이미 들어 있어 새로 넣는 것도 없다.

- 처음 주소도, 넘겨진 주소도 https일 때만 연다. 넘겨지는 것은 직접 따라가며 하나씩 본다.
- 보내는 것은 정해 둔 머리글뿐이다. Qt가 저절로 넣는 언어와 쿠키도 보내지 않는다.
- 끊기면 받은 데까지 두고 그 뒤부터 이어 받는다. 이어 붙인 파일이 맞는지는 부른 쪽이 SHA-256으로 확인한다.
"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import BinaryIO, Callable

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtNetwork import (QNetworkAccessManager, QNetworkProxy, QNetworkProxyFactory, QNetworkProxyQuery, QNetworkReply,
                               QNetworkRequest, QSslSocket)

from .parts import Stopped, Trouble
from .sweep import delete_here

log = logging.getLogger("noseout")

HEADERS = {b"User-Agent": b"NoseOut", b"Accept": b"*/*", b"Accept-Encoding": b"identity", b"Accept-Language": b"*"}
STALL = 30.0               # 이만큼(초) 한 바이트도 오지 않으면 끊긴 것으로 본다. 느려도 오고 있으면 끝까지 받는다
WAITS = (1.0, 3.0)         # 서버가 잠깐 바쁘거나 연결이 끊겼을 때 다시 해 보기 전에 쉬는 시간
HOPS = 8
BUFFER = 4 << 20

_Error = QNetworkReply.NetworkError
_Attribute = QNetworkRequest.Attribute
TLS = (_Error.SslHandshakeFailedError,)
PROXY = (_Error.ProxyConnectionRefusedError, _Error.ProxyConnectionClosedError, _Error.ProxyNotFoundError, _Error.ProxyTimeoutError,
         _Error.ProxyAuthenticationRequiredError, _Error.UnknownProxyError)


class _Broken(Exception):
    """다시 해 볼 만한 실패. 거듭되면 `trouble`을 알린다."""

    def __init__(self, trouble: Trouble):
        self.trouble = trouble


def is_secure(url: QUrl) -> bool:
    return url.isValid() and url.scheme() == "https" and bool(url.host()) and not url.userInfo()


def system_proxy(url: QUrl) -> QNetworkProxy:
    """Windows 설정의 프록시(자동 구성 스크립트 포함). 없으면 직접 연결."""
    found = QNetworkProxyFactory.systemProxyForQuery(QNetworkProxyQuery(url))
    return found[0] if found else QNetworkProxy(QNetworkProxy.ProxyType.NoProxy)


def fetch(url: str, target: BinaryIO, size: int, stop: Callable[[], object], progress: Callable[[int], None],
          allowed: Callable[[QUrl], bool] = is_secure) -> None:
    """`url`을 열려 있는 `target`에 받는다(부른 쪽이 앱이 만든 파일인지 확인하고 연 것). 받던 것이 있으면 이어 받는다. `allowed`는 테스트가 컴퓨터 안의 서버를 쓸 때만 바꾼다."""
    if "schannel" in QSslSocket.availableBackends():
        QSslSocket.setActiveBackend("schannel")       # PATH에 있는 다른 OpenSSL이 아니라 Windows의 것을 쓴다
    manager = QNetworkAccessManager()
    manager.setAutoDeleteReplies(False)
    try:
        _keep_trying(manager, url, target, size, stop, progress, allowed)
    finally:
        delete_here(manager)           # 던진 예외가 이 함수의 변수를 붙들고 있다: 두면 나중에 다른 스레드가 지운다


def _keep_trying(manager: QNetworkAccessManager, url: str, target: BinaryIO, size: int, stop, progress, allowed) -> None:
    failures = 0
    while True:
        before = _length(target)
        try:
            _attempt(manager, QUrl(url), target, size, stop, progress, allowed)
            return
        except _Broken as broken:
            failures = 1 if _length(target) > before else failures + 1       # 조금이라도 더 받았으면 처음부터 센다
            if failures > len(WAITS):
                raise broken.trouble from None
            log.info("a download will be tried again (%s)", broken.trouble.kind)
            until = time.monotonic() + WAITS[failures - 1]
            while time.monotonic() < until:
                if stop():
                    raise Stopped from None
                time.sleep(0.05)


def _length(target: BinaryIO) -> int:
    return target.seek(0, os.SEEK_END)


def _attempt(manager: QNetworkAccessManager, url: QUrl, target: BinaryIO, size: int, stop, progress, allowed) -> None:
    if _length(target) >= size:            # 크기가 넘친 것은 틀린 것이다
        target.truncate(0)
    for _ in range(HOPS):
        if not allowed(url):
            log.warning("a download was sent to an address that is not https")
            raise Trouble("unsafe", "받는 곳이 안전하지 않은 주소로 넘겨서 멈췄습니다. 다른 인터넷에서 다시 해 보세요.")
        manager.setProxy(system_proxy(url))
        target.seek(0, os.SEEK_END)
        following = _Transfer(manager, url, target, size, stop, progress).run()
        if following is None:
            return
        url = url.resolved(following)
    raise _Broken(_server_trouble(0))


class _Transfer:
    """요청 하나. run()은 다 받으면 None, 다른 곳으로 넘겨지면 그 주소를 준다."""

    def __init__(self, manager: QNetworkAccessManager, url: QUrl, out: BinaryIO, size: int, stop, progress):
        self.out, self.size, self.stop, self.progress = out, size, stop, progress
        self.start = out.tell()
        self.have = self.start
        self.problem: BaseException | None = None      # 여기서 그만두게 한 까닭. 콜백의 예외는 Qt를 거치며 사라져 따로 둔다
        self.begun = False
        self.heard, self.told = time.monotonic(), self.have
        request = QNetworkRequest(url)
        for name, value in HEADERS.items():
            request.setRawHeader(name, value)
        if self.start:
            request.setRawHeader(b"Range", f"bytes={self.start}-".encode())
        request.setAttribute(_Attribute.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setAttribute(_Attribute.Http2AllowedAttribute, False)
        for attribute in (_Attribute.CookieLoadControlAttribute, _Attribute.CookieSaveControlAttribute,
                          _Attribute.AuthenticationReuseAttribute):
            request.setAttribute(attribute, QNetworkRequest.LoadControl.Manual.value)
        self.reply = manager.get(request)
        self.reply.setReadBufferSize(BUFFER)

    def run(self) -> QUrl | None:
        loop = QEventLoop()
        watch = QTimer()
        watch.setInterval(100)
        watch.timeout.connect(self._watch)
        self.reply.readyRead.connect(self._read)
        self.reply.finished.connect(loop.quit)
        watch.start()
        if not self.reply.isFinished():
            loop.exec()
        watch.stop()
        try:
            return self._ended()
        finally:
            self.reply.close()
            delete_here(self.reply, watch, loop)

    def _status(self) -> int:
        return int(self.reply.attribute(_Attribute.HttpStatusCodeAttribute) or 0)

    def _give_up(self, problem: BaseException) -> None:
        if self.problem is None:
            self.problem = problem
            self.reply.abort()

    def _watch(self) -> None:
        if self.have != self.told:
            self.told = self.have
            self.progress(self.have)
        if self.stop():
            self._give_up(Stopped())
        elif time.monotonic() - self.heard > STALL:
            self._give_up(_Broken(Trouble("slow", "받는 곳에서 응답이 없습니다. 인터넷이 아주 느리거나 막혔을 수 있습니다. 잠시 뒤 다시 누르면 "
                                          "받던 곳부터 이어집니다.")))

    def _read(self) -> None:
        self.heard = time.monotonic()
        data = bytes(self.reply.readAll())
        if self.problem is not None or self._status() not in (200, 206):
            return                          # 넘겨지거나 실패한 응답의 글은 쓰지 않는다
        try:
            if not self.begun:
                self._begin()
            self.have += len(data)
            if self.have > self.size:
                raise _odd_size()
            self.out.write(data)
            self.out.flush()                # 앱이 강제로 끝나도 여기까지는 남는다
        except Exception as problem:  # noqa: BLE001
            self._give_up(problem)

    def _begin(self) -> None:
        """이 응답이 이어지는 것인지, 처음부터인지, 크기가 맞는지 본다."""
        self.begun = True
        length = bytes(self.reply.rawHeader("Content-Length")).strip()
        if self._status() == 206:
            span = re.match(rb"bytes (\d+)-\d+/(\d+|\*)", bytes(self.reply.rawHeader("Content-Range")).strip())
            if not span or int(span[1]) != self.start or span[2] not in (b"*", str(self.size).encode()):
                self.out.truncate(0)        # 이어 붙일 수 없다: 다음에 처음부터 받는다
                raise _Broken(_odd_size())
            return
        if length and int(length) != self.size:
            raise _odd_size()
        if self.start:                      # 이어 주지 않는 서버다: 처음부터 온다
            self.out.seek(0)
            self.out.truncate()
            self.start = self.have = 0

    def _ended(self) -> QUrl | None:
        if self.problem is None and self._status() in (200, 206):
            self._read()                    # 끝난 뒤에 남은 것
        if self.problem is not None:
            raise self.problem
        status, error = self._status(), self.reply.error()
        if status in (301, 302, 303, 307, 308):
            where = self.reply.attribute(_Attribute.RedirectionTargetAttribute)
            if not isinstance(where, QUrl) or where.isEmpty():
                raise _Broken(_server_trouble(status))
            return where
        if status == 416:                   # 받던 것이 서버의 파일보다 길다
            self.out.truncate(0)
            raise _Broken(_odd_size())
        if status and status not in (200, 206):
            raise _refused(status)
        if error == _Error.NoError and self.have == self.size:
            self.progress(self.have)
            return None
        raise _unreachable(error, bool(status) or self.have > self.start)


def _server_trouble(status: int) -> Trouble:
    return Trouble("server", "받는 곳의 서버에 문제가 있습니다" + (f"({status})" if status else "") + ". 잠시 뒤 다시 누르세요.")


def _refused(status: int) -> Trouble | _Broken:
    log.warning("the download server answered %d", status)
    if status in (404, 410):
        return Trouble("gone", "배포처에서 이 파일이 없어졌습니다. NoseOut을 새 버전으로 바꾸면 다시 받을 수 있습니다.")
    if status == 407:
        return _proxy_trouble()
    if status in (408, 425, 429) or status >= 500:
        return _Broken(_server_trouble(status))
    return Trouble("refused", f"받는 곳에서 거절했습니다({status}). 회사나 학교의 인터넷이 막았을 수 있으니 다른 인터넷에서 다시 해 보세요.")


def _proxy_trouble() -> Trouble:
    return Trouble("proxy", "이 PC의 프록시 설정으로 연결하지 못했습니다. 회사나 학교라면 인터넷 담당자에게 묻거나, 다른 인터넷에서 다시 "
                   "해 보세요.")


def _odd_size() -> Trouble:
    return Trouble("different", "받는 곳의 파일이 정해 둔 것과 크기가 다릅니다. 잠시 뒤 다시 누르세요. 되풀이되면 다른 인터넷에서 받아 보세요.")


def _unreachable(error: QNetworkReply.NetworkError, answered: bool) -> Trouble | _Broken:
    log.warning("a download stopped: %s", error.name)
    if error in TLS:
        return Trouble("tls", "받는 곳과 안전하게 연결하지 못했습니다. PC의 날짜와 시간이 맞는지 보고, 회사나 학교라면 다른 인터넷에서 다시 "
                       "해 보세요.")
    if error in PROXY:
        return _proxy_trouble()
    if answered:
        return _Broken(Trouble("cut", "받는 도중에 연결이 끊겼습니다. 인터넷을 확인하고 다시 누르면 받던 곳부터 이어집니다."))
    return _Broken(Trouble("offline", "인터넷에 연결하지 못했습니다. 연결을 확인하고 다시 누르세요."))
