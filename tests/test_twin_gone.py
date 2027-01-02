"""대소문자를 구별하는 폴더의 É와 é 가운데 É만 제외했다. 그 뒤에 É가 없어지거나 잠깐 볼 수 없어도, 살아 있는 é의 내용과 이름은 어느 길로도 지워지지
않는다. 정말 뺀 것은 전처럼 모두 지워지고, 디스크에서 없어진 뒤에도 남지 않는다 (spelling.Spelling.another, places.Range.verdict)."""

import os
import random
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from erase_lab import Words, traces
from noseout import names, places, scope, services, spelling
from test_case_sensitive_folders import case_sensitive, file_table
from test_erasing_by_case import Lab, lab  # noqa: F401
from test_same_path import listed
from test_ui import qt  # noqa: F401

TWINS = [("É", "é"), ("é", "É")]
WAYS = ["narrow", "read", "changes", "removed", "set_scope", "scan", "apply", "refresh", "mft"]


@pytest.fixture
def blocked(monkeypatch):
    """이 경로들의 정보는 지금 볼 수 없다(권한 오류)."""
    paths: set[str] = set()

    def look(path, real=spelling.Spelling._look):
        if path in paths:
            raise PermissionError(13, "Access is denied")
        return real(path)

    monkeypatch.setattr(spelling.Spelling, "_look", staticmethod(look))
    return paths


def settle(lab, way: str, hidden: list[Path], twins: list[Path]) -> None:  # noqa: F811
    """지울 수 있는 길 하나로 맞춘다. 내용의 길 셋과 이름의 길 다섯."""
    if way == "narrow":
        lab.narrow([lab.root], hidden)
    elif way == "read":
        lab.read([lab.root], hidden)
    elif way in ("changes", "removed"):
        told = [str(path) for folder in twins for path in (folder, folder / "a.txt", folder / "b.txt")]
        made = lab.service([lab.root], hidden)
        made.run_changes([str(lab.root)], told, [str(lab.root)] if way == "changes" else [])
    else:
        with names.NameIndex(lab.data / "names.sqlite") as index:
            index.set_scope([lab.root], hidden)
            if way == "scan":
                index.scan([lab.root], hidden)
            elif way == "apply":
                index.apply([str(folder) for folder in twins], [str(lab.root), *map(str, twins)])
            elif way == "refresh":
                index.refresh_folders([str(lab.root), str(twins[0].parent), *map(str, twins)], names.ScanReport())
            elif way == "mft":
                volume, records = file_table(lab.root)
                index.import_mft(volume, [str(lab.root)], [records], names.ScanReport(), listable=lambda path: True)


def settled(lab, folders, hidden: list[Path]) -> bool:  # noqa: F811
    """설정 창을 닫고 흔적까지 정리했다. 모두 판정했으면 True, 다음에 다시 볼 것이 남았으면 False."""
    made = lab.service(folders, hidden)
    made.narrow()
    made.erase(True)
    return not made._unsettled


def named(lab) -> set[str]:  # noqa: F811
    with names.NameIndex(lab.data / "names.sqlite") as index:
        return set(listed(index))


def pair(lab, gone: str, left: str) -> tuple[Path, Path]:  # noqa: F811
    case_sensitive(lab.root / "둘")
    lab.write(f"둘/{gone}/a.txt", "qgonegonegone1")
    lab.write(f"둘/{left}/b.txt", "qkeepkeepkeep2")
    lab.read([lab.root])
    lab.names([lab.root])
    return lab.root / "둘" / gone, lab.root / "둘" / left


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("how", ["moved", "deleted"])
@pytest.mark.parametrize("gone, left", TWINS)
def test_the_living_twin_stays_when_the_excluded_one_is_gone(lab, tmp_path, way, how, gone, left):  # noqa: F811
    out, kept = pair(lab, gone, left)
    hidden = [out]
    lab.narrow([lab.root], hidden)
    lab.names([lab.root], hidden)
    both, sent = {str(kept), str(kept / "b.txt")}, len(lab.engine.sent)
    out.rename(tmp_path / "옮김") if how == "moved" else shutil.rmtree(out)
    settle(lab, way, hidden, [out, kept])
    assert lab.stored() == {str(kept / "b.txt")} and both <= named(lab)
    assert not [path for path in named(lab) if (path + "\\").startswith(f"{out}\\")]
    assert not traces(lab.data, ["qgonegonegone1"]) and traces(lab.data, ["qkeepkeepkeep2"])
    lab.read([lab.root])                                  # 제외를 풀면 다시 읽지 않고 나온다
    assert lab.stored() == {str(kept / "b.txt")} and len(lab.engine.sent) == sent


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("unseen", ["excluded", "living"])
@pytest.mark.parametrize("gone, left", TWINS)
def test_nothing_is_erased_while_it_cannot_be_told(lab, blocked, way, unseen, gone, left):  # noqa: F811
    """한쪽의 정보를 볼 수 없으면 가려 둔 채 둔다. 다시 볼 수 있게 되면 뺀 것만 지운다."""
    out, kept = pair(lab, gone, left)
    hidden = [out]
    blocked.add(str(out if unseen == "excluded" else kept))
    settle(lab, way, hidden, [out, kept])
    assert str(kept / "b.txt") in lab.stored() and {str(kept), str(kept / "b.txt")} <= named(lab)
    here = places.Range([lab.root], hidden)
    assert here.verdict(str(kept / "b.txt")) == places.LATER and not here.allows(str(kept / "b.txt"))
    assert here.verdict(str(out / "a.txt")) == places.ERASE       # 표기가 그대로면 물을 것이 없다
    blocked.clear()
    assert settled(lab, [lab.root], hidden)
    assert lab.stored() == {str(kept / "b.txt")} == lab.names([lab.root], hidden)
    assert not traces(lab.data, ["qgonegonegone1"]) and traces(lab.data, ["qkeepkeepkeep2"])


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("disk", ["there", "gone"])
def test_what_is_excluded_in_an_ordinary_folder_is_all_erased(lab, way, disk):  # noqa: F811
    """보통 폴더에서는 어느 표기로 제외해도, 그 폴더가 디스크에서 없어진 뒤에도 모두 지운다."""
    lab.write("남김/b.txt", "qkeepkeepkeep2")
    out = lab.write("École/qnamenamename3.txt", "qgonegonegone1").parent
    for hidden in ([out], [out.with_name("école")]):
        lab.write("École/qnamenamename3.txt", "qgonegonegone1")
        lab.read([lab.root])
        lab.names([lab.root])
        assert traces(lab.data, ["qgonegonegone1", "qnamenamename3"])
        if disk == "gone":
            shutil.rmtree(out)
        settle(lab, way, hidden, [out, hidden[0]])
        assert settled(lab, [lab.root], hidden)
        lab.names([lab.root], hidden)
        assert lab.stored() == {str(lab.root / "남김" / "b.txt")} and not [path for path in named(lab) if "cole" in path]
        assert not traces(lab.data, ["qgonegonegone1", "qnamenamename3"])


@pytest.mark.parametrize("gone, left", TWINS)
def test_nothing_is_left_when_both_twins_are_gone(lab, gone, left):  # noqa: F811
    """표기만 다른 것까지 디스크에 없으면 지킬 것이 없다. 뺀 것과 함께 지운다."""
    out, kept = pair(lab, gone, left)
    lab.narrow([lab.root], [out])
    shutil.rmtree(out)
    shutil.rmtree(kept)
    lab.narrow([lab.root], [out])
    assert not lab.stored() and not lab.names([lab.root], [out])
    assert not traces(lab.data, ["qgonegonegone1", "qkeepkeepkeep2"])


def test_a_folder_inside_an_excluded_one_is_told_apart_by_what_is_above(lab, tmp_path):  # noqa: F811
    """둘/É/안을 제외하고 É를 통째로 옮겼다. 둘/é/안은 남는다."""
    case_sensitive(lab.root / "둘")
    lab.write("둘/É/안/a.txt", "qgonegonegone1")
    kept = lab.write("둘/é/안/b.txt", "qkeepkeepkeep2")
    lab.read([lab.root])
    lab.names([lab.root])
    hidden = [lab.root / "둘" / "É" / "안"]
    (lab.root / "둘" / "É").rename(tmp_path / "옮김")
    lab.narrow([lab.root], hidden)
    assert lab.stored() == {str(kept)} == lab.names([lab.root], hidden)
    assert not traces(lab.data, ["qgonegonegone1"])


def test_a_chosen_folder_that_is_away_says_nothing(lab, tmp_path):  # noqa: F811
    """고른 폴더째 옮겨 두 쪽 모두 보이지 않는다: 드라이브가 끊긴 것과 같다. 고른 것을 아예 빼면 기다리지 않고 지운다."""
    out, kept = pair(lab, "É", "é")
    away = tmp_path / "옮김"
    lab.root.rename(away)
    assert not settled(lab, [lab.root], [out]) and lab.stored() == {str(kept / "b.txt")} and str(kept / "b.txt") in named(lab)
    away.rename(lab.root)
    assert settled(lab, [lab.root], [out]) and lab.stored() == {str(kept / "b.txt")}
    lab.root.rename(away)
    assert settled(lab, [], [out]) and not lab.stored()


def test_the_name_list_looks_again_at_what_it_could_not_tell(lab, blocked, qt):  # noqa: F811
    """보통 폴더를 다른 표기로 제외했는데 그때 볼 수 없었다. 이름 목록도 스스로 다시 보고, 그제야 지운다."""
    out = lab.write("École/a.txt", "qgonegonegone1").parent
    lab.names([lab.root])
    service, done = services.NameService(lab.data / "names.sqlite"), []
    service.finished.connect(done.append)
    hidden = [str(out.with_name("école"))]
    blocked.update({str(out), *hidden})
    try:
        service.scan_with([str(lab.root)], hidden, [], [], {"method": "walk"})
        assert str(out / "a.txt") in listed(service.index) and service.index.unsure and service._again.isActive()
        service._look_again()
        assert str(out / "a.txt") in listed(service.index) and service._again.isActive()
        blocked.clear()
        service._look_again()
        assert len(done) == 2 and not [path for path in listed(service.index) if "cole" in path]
        assert not service.index.unsure and not service._again.isActive()
    finally:
        service.index.close()


def test_the_question_about_one_renamed_file_is_unchanged(tmp_path):
    """이름을 바꾼 한 파일을 잇는 물음(apart)은 전과 같다: 한쪽만 있으면 이름을 바꾼 것이다. 지울 때의 물음(another)만 다르다."""
    root = case_sensitive((tmp_path / "data").resolve())
    (root / "é").mkdir()
    disk, one, other = spelling.Spelling(), str(root / "É"), str(root / "é")
    assert disk.apart(one, other) is False and disk.apart(other, one) is False
    assert disk.another(other, one) is True and disk.another(one, other) is False
    (root / "É").mkdir()
    assert disk.another(other, one) is True and disk.another(one, other) is True
    plain = tmp_path / "plain"
    (plain / "École").mkdir(parents=True)
    assert disk.another(str(plain / "École"), str(plain / "école")) is False
    assert disk.another(str(plain / "École" / "안"), str(plain / "école" / "안")) is False


class Shelf:
    """앱과 따로 헤아리는 모형. 대소문자를 구별하는 폴더의 É와 é, 보통 폴더의 École, 그 밖의 것 하나."""

    def __init__(self, lab, tmp_path, seed: int):  # noqa: F811
        self.lab, self.away, self.rng, words = lab, tmp_path / "치움", random.Random(seed), Words(seed)
        self.away.mkdir()
        case_sensitive(lab.root / "둘")
        self.word = {name: words.english() for name in ("둘/É/안/a.txt", "둘/é/안/b.txt", "겉/École/m.txt", "겉/x.txt")}
        for name, word in self.word.items():
            lab.write(name, word)
        self.gone: set[str] = set()          # 지금 디스크에 없는 폴더
        lab.read([lab.root])
        lab.names([lab.root])
        self.kept = set(self.word)           # 남아 있어야 하는 파일

    def toggle(self, folder: str) -> str:
        """폴더 하나를 옮기거나 지우고, 이미 없으면 되돌려 놓는다."""
        at, put = self.lab.root / folder, self.away / str(["둘/É", "둘/é", "겉/École"].index(folder))
        if folder in self.gone:
            shutil.copytree(put, at)
            self.gone.discard(folder)
            return f"되돌림 {folder}"
        if not put.exists():
            shutil.copytree(at, put)
        shutil.rmtree(at)
        self.gone.add(folder)
        return f"없앰 {folder}"

    def there(self, name: str) -> bool:
        return not any(name.startswith(folder + "/") for folder in self.gone)


@pytest.mark.parametrize("seed", range(int(os.environ.get("NOSEOUT_TWIN_SEEDS", "0:6").split(":")[0]),
                                       int(os.environ.get("NOSEOUT_TWIN_SEEDS", "0:6").split(":")[1])))
def test_any_order_of_moving_deleting_and_blocking(lab, tmp_path, blocked, seed):  # noqa: F811
    """제외, 한쪽 옮기기와 지우기와 되돌리기, 정보 조회 오류를 아무렇게나 섞는다.
    - 살아 있고 제외하지 않은 바로 그 폴더의 것은 어느 때에도 남는다.
    - 볼 수 있을 때 맞추면 제외한 바로 그 폴더의 것은 남지 않는다. 글도 이름도 파일에 없다."""
    model = Shelf(lab, tmp_path, seed)
    rng, root, log = model.rng, lab.root, []
    choices = {(): (), ("둘/É",): ("둘/É",), ("둘/é",): ("둘/é",), ("둘/É/안",): ("둘/É/안",), ("겉/éCOLE",): ("겉/École",),
               ("둘/É", "겉/école"): ("둘/É", "겉/École"), ("둘/É", "둘/é"): ("둘/É", "둘/é")}
    for step in range(8):
        log.append(model.toggle(rng.choice(["둘/É", "둘/é", "겉/École"]))) if rng.random() < 0.6 else None
        given = rng.choice([*choices][1:] if rng.random() < 0.8 else [()])
        out, hidden = choices[given], [root / folder for folder in given]
        blocked.clear()
        if rng.random() < 0.4:
            blocked.update(str(root / folder) for folder in rng.sample(["둘/É", "둘/é", "둘/É/안", "둘/é/안"], rng.choice((1, 2))))
        ways = rng.sample(WAYS, rng.choice((1, 2, 3)))
        log.append((given, sorted(Path(path).relative_to(root).as_posix() for path in blocked), ways))
        before, listed_before = lab.stored(), named(lab)
        for way in ways:
            settle(lab, way, hidden, [root / "둘" / "É", root / "둘" / "é"])
            safe = {str(root / name) for name in model.word if model.there(name) and not any(name.startswith(folder + "/") for folder in out)}
            assert before & safe <= lab.stored() and listed_before & safe <= named(lab), (step, way, log)
        blocked.clear()
        lab.read([root], hidden)                          # 다시 볼 수 있다: 이제 정확히 맞는다
        assert settled(lab, [root], hidden), (step, log)
        hides = {name for name in model.word for folder in given if scope.contains(root / folder, root / name)}
        fine = {name for name in model.word if model.there(name) and not any(name.startswith(folder + "/") for folder in out)}
        exact = {str(root / name) for name in fine}
        # 표기만 다른 폴더를 제외한 동안에는 가려져 새로 읽지 않으므로, 전에 읽어 둔 것만 남는다
        fresh = {str(root / name) for name in fine - hides}
        for now, had in ((lab.stored(), before), (lab.names([root], hidden), listed_before)):
            assert now == exact & (had | fresh), (step, log, sorted(now ^ (exact & (had | fresh))))
        stay = lab.stored()
        assert not traces(lab.data, [word for name, word in model.word.items() if str(root / name) not in stay]), (step, log)
        if rng.random() < 0.5:                            # 제외를 모두 풀면 디스크에 있는 것이 다 나온다
            lab.read([root])
            assert lab.stored() == {str(root / name) for name in model.word if model.there(name)} == lab.names([root]), (step, log)
