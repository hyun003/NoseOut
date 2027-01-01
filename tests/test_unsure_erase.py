"""Git이 무시하는지 확실하지 않은 문서와 지우기가 만나는 곳 (모델 없이). 다른 것을 지우면서 그 문서의 저장된 내용까지 지우면 안 되고, 사용자가
제외했거나 무시하는 것이 확실해지면 파일에도 남지 않아야 한다."""

import contextlib
import logging
import os
import subprocess

import pytest

from erase_lab import Embedder, Words, traces, vectors_of, write
from noseout import crawler, erase, logs, services
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_git_ignored_documents import alone, git, needs_git, put
from test_unsure_rules import locked, windows

RULES = "*.txt\n"            # 확실할 때 모든 txt가 걸린다


@pytest.fixture(params=["unclear line without git", pytest.param("broken repository", marks=needs_git), pytest.param("locked rules", marks=windows)])
def doubt(request, monkeypatch):
    """무시하는지 확실하지 않은 동안."""
    @contextlib.contextmanager
    def during(repo):
        rules, settings = repo / "docs" / ".gitignore", repo / ".git" / "config"
        rules.write_text(RULES, encoding="utf-8")
        if request.param == "unclear line without git":
            rules.write_text(RULES + "![[:alpha:]]*\n", encoding="utf-8")
            monkeypatch.setattr(crawler, "GIT", None)
            yield
            rules.write_text(RULES, encoding="utf-8")
        elif request.param == "broken repository":
            before = settings.read_bytes()
            settings.write_bytes(before + b"\n[bad\n")
            yield
            settings.write_bytes(before)
        else:
            with locked(rules):
                yield

    return during


class Place:
    """저장소의 일부인 `docs`. `keep`과 `out`에 드문 낱말이 든 문서가 있고, `data`에는 앱이 저장하는 것만 있다."""

    def __init__(self, tmp_path, how):
        words, self.how = Words(21), how
        self.repo = put(tmp_path / "저장소", {"docs/.gitignore": "*.log\n"})
        if crawler.GIT:
            git(self.repo, "init", "-q")
        else:
            put(self.repo, {".git/HEAD": "", ".git/config": ""})
        self.root, self.data = self.repo / "docs", tmp_path / "data"
        self.keep, self.out, self.db = self.root / "keep", self.root / "out", self.data / "index.sqlite"
        self.rare = {}
        for folder in (self.keep, self.out, self.data):
            folder.mkdir()
        for folder in (self.keep, self.out):
            self.rare[folder] = [word for _ in range(4) for word in write(folder, "txt", words)[1]]
        self.sync()

    def sync(self, exclusions=()):
        options = {"exclusions": list(exclusions)}
        with IndexStore(self.db) as store:
            work = Indexer(store, Embedder())
            if self.how == "changed files":
                work.sync_paths([self.root], [self.root], **options)
            else:
                work.sync([self.root], **options)
            store.empty_log()

    def exclude(self, folder):
        """설정에서는 제외한 것을 바로 지운 뒤, 앱을 다시 켜고 다시 색인한다."""
        if self.how == "settings":
            made = services.IndexService(self.db, Embedder)
            made.set_scope([str(self.root)], [str(folder)], [], [])
            for first in (False, True):
                made.narrow()
                made.erase(first)
        self.sync([folder])

    def stored(self, folder):
        """색인에 저장된 그 폴더의 것: 글과 벡터까지."""
        with IndexStore(self.db) as store:
            store.db.execute("INSERT INTO fts(fts) VALUES('integrity-check')")
            return store.db.execute("SELECT f.path, f.state, s.kind, s.loc, s.vec, t.name, t.body FROM files f JOIN segments s ON s.file = f.id "
                                    "JOIN fts t ON t.rowid = s.id WHERE f.path LIKE ? ORDER BY s.id", (f"{folder.resolve()}%",)).fetchall()

    def vectors(self, folder):
        with IndexStore(self.db) as store:
            return vectors_of(store.db, f"path LIKE '{folder.resolve()}%'")

    def wipe(self):
        with IndexStore(self.db) as store:
            assert erase.wipe(store.db, self.db) == ""


@pytest.fixture(params=["whole", "changed files", "settings"])
def place(request, tmp_path, monkeypatch):
    alone(monkeypatch, tmp_path)
    return Place(tmp_path, request.param)


def test_excluding_a_folder_leaves_doubtful_documents_alone(place, doubt):
    kept, gone = place.stored(place.keep), place.vectors(place.out)
    assert len({row[0] for row in kept}) == 4 and gone and traces(place.data, place.rare[place.out], gone)
    with doubt(place.repo):
        place.sync()
        assert place.stored(place.keep) == kept and place.stored(place.out)          # 확실하지 않다: 아무것도 지우지 않는다
        place.exclude(place.out)
        assert place.stored(place.keep) == kept                # 다른 폴더를 제외해도 글과 벡터까지 그대로다
        assert place.stored(place.out) == []                   # 확실하지 않아도 사용자가 제외한 것은 지운다
        place.wipe()
        assert traces(place.data, place.rare[place.out], gone) == {} and place.stored(place.keep) == kept
    last = place.vectors(place.keep)
    place.sync([place.out])                                    # 이제 무시하는 것이 확실하다
    assert place.stored(place.keep) == []
    place.wipe()
    assert traces(place.data, place.rare[place.keep] + place.rare[place.out], gone + last) == {}


@needs_git
def test_unread_rules_are_logged_without_the_folder(tmp_path, monkeypatch):
    """git이 규칙을 읽지 못했다는 기록에 폴더와 파일의 이름을 적지 않는다."""
    alone(monkeypatch, tmp_path)
    secret = Words(22).english()
    repo = put(tmp_path / secret, {".gitignore": "*.log\n", f"{secret}.md": ""})
    git(repo, "init", "-q")
    real, handler, logger = subprocess.run, logs.LogFile(tmp_path), logging.getLogger("noseout")
    warning = f"warning: unable to access '{secret}/.gitignore': Permission denied\n".encode()

    def run(args, **more):
        reply = real(args, **more)
        return subprocess.CompletedProcess(args, reply.returncode, reply.stdout, warning)

    monkeypatch.setattr(crawler.subprocess, "run", run)
    logger.addHandler(handler)
    try:
        crawler.crawl([repo])
    finally:
        logger.removeHandler(handler)
        handler.close()
    text = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert "could not read some ignore rules" in text and secret not in text and str(tmp_path) not in text and os.sep not in text
