"""받아쓰기 도우미: 표준 입력으로 받은 소리 조각을 글로 바꿔 표준 출력으로 돌려준다 (transcribe.cpp 0.6.0 + koasr-nano).

앱(speech.Recognizer)이 따로 띄운다. 엔진이 죽거나 멈춰도 앱과 색인은 그대로이고, 앱이 죽으면 입력이 끊겨 스스로 끝난다(작업 개체도
함께 끝낸다). 하는 일은 이것뿐이다:
1. 부품 확인: 고정한 이름·크기·SHA256과 모두 같고, 그 폴더에 다른 DLL이 없을 때만 연다.
   절대 경로로만 열고 CPU만 쓴다.
2. 소리 조각(16 kHz 모노 16비트) 하나를 받을 때마다 단어와 시각을 돌려준다.
파일이나 네트워크를 쓰지 않고, 말한 내용을 어디에도 남기지 않는다(엔진의 로그도 버린다).

주고받는 것: 4바이트 길이(리틀 엔디언) + 내용. 받는 것은 PCM, 보내는 것은 JSON. 첫 답은 준비 결과({"ready": true} 또는 {"error": …}).
표준 라이브러리만 쓴다(소스 실행에서는 이 파일만 `python -I`로 단독 실행).
"""

from __future__ import annotations

import array
import ctypes as c
import hashlib
import json
import os
import struct
import sys

RATE = 16_000
LONGEST = 60 * RATE * 2        # 한 조각의 상한(바이트). 앱은 30초까지만 보낸다
ENGINE_VERSION = "0.6.0"
# 공식 배포본(licenses/transcribe-download.json)의 파일. Vulkan용 DLL은 쓰지 않아 넣지 않는다(CPU로도 실시간보다 몇 배 빠르다).
LIBRARIES = {
    "ggml-base.dll": (712192, "1b654f23ed4e0a931966564eae842cbc592baa99ff186abf3c1f79faa472ba9c"),
    "ggml-cpu-alderlake.dll": (1114624, "7f403f19221aec401ac729d56b92a2e81ed349dc5cd85e155dd07b1fe5f7f269"),
    "ggml-cpu-cannonlake.dll": (1232896, "9213efa90456d00d7b638a19809ced43f1a0b3e2de76170a7483336e925e18d5"),
    "ggml-cpu-cascadelake.dll": (1235456, "fe92aafc4d3070afcb7e3880fafa746e8e2bbd309daddf27ae35e379b3feefc1"),
    "ggml-cpu-haswell.dll": (1116160, "45b56ae5547a86bb27ac4298fae6cb1a9444be6975fe99198192636b0ecd201e"),
    "ggml-cpu-icelake.dll": (1235456, "1c085e030e136b525521b595f98219a2704f9e93526b67de673016e2d40ae3ba"),
    "ggml-cpu-sandybridge.dll": (1094144, "5e9f9f9245db70a63aaf5fdfa7459ea66d46f7bb23083b871484e2fcdbe15858"),
    "ggml-cpu-skylakex.dll": (1232896, "f3742dd33d3546df7d54bf19202190dbf38d8269646bc0e840d7b655f5781cf8"),
    "ggml-cpu-sse42.dll": (861184, "db4ff45b3fd9fa8b8f371760cdb98aed53a3141c77e7b53b1938239979061a81"),
    "ggml-cpu-x64.dll": (862208, "c636957d6b10291e8af897e33328534d5ae39fef4abbf5629da22143aa8de3eb"),
    "ggml.dll": (61440, "c2e0953c4ec01f71a0dfb991382d8c2d240a63ade24ec390d36dfb3319fe495a"),
    "transcribe.dll": (2636288, "5b6e946a852b995b1e2454c105bc418a5af30628e203d83e57ab4e6a55b852e7"),
}
MODEL = ("koasr-nano-450m-v5.1.3-Q8_0.gguf", 527797280, "6d622caeccf1562ae0ba5a58f62c0210abed43f0be16b093015fbf25ab18c93d")

OK, TRUNCATED, REPETITION = 0, 18, 19      # transcribe_status. 뒤의 둘은 부분 결과가 남아 있다
BACKEND_CPU, BACKENDS_ONLY_CPU, TIMESTAMPS_WORD = 1, 1, 3


class BadParts(RuntimeError):
    """부품이 없거나 고정한 것과 다르다."""


# transcribe.cpp 0.6.0의 include/transcribe.h와 같은 모양. 쓰지 않는 칸도 자리가 맞아야 하므로 모두 적는다.
class BackendParams(c.Structure):
    _fields_ = [("struct_size", c.c_uint64), ("artifact_dir", c.c_char_p), ("allowed_backends", c.c_uint32)]


class ModelParams(c.Structure):
    _fields_ = [("struct_size", c.c_uint64), ("backend", c.c_int), ("device", c.c_void_p), ("no_mmap", c.c_bool),
                ("metadata_only", c.c_bool)]


class SessionParams(c.Structure):
    _fields_ = [("struct_size", c.c_uint64), ("n_threads", c.c_int), ("kv_type", c.c_int), ("n_ctx", c.c_int32)]


class RunParams(c.Structure):
    _fields_ = [("struct_size", c.c_uint64), ("task", c.c_int), ("timestamps", c.c_int), ("pnc", c.c_int),
                ("itn", c.c_int), ("diarize", c.c_int), ("language", c.c_char_p), ("target_language", c.c_char_p),
                ("keep_special_tags", c.c_bool), ("family", c.c_void_p), ("spec_k_drafts", c.c_int32),
                ("vocabulary", c.c_void_p), ("n_vocabulary", c.c_int32), ("prompt", c.c_char_p),
                ("prefix", c.c_char_p), ("transcript_style", c.c_int)]


class Word(c.Structure):
    _fields_ = [("struct_size", c.c_uint64), ("t0_ms", c.c_int64), ("t1_ms", c.c_int64), ("seg_index", c.c_int),
                ("first_token", c.c_int), ("n_tokens", c.c_int), ("text", c.c_char_p)]


STRUCTS = {0: ModelParams, 1: SessionParams, 2: RunParams, 7: Word, 15: BackendParams}     # transcribe_abi_struct의 번호


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        while block := source.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def check_parts(folder: str, model: str) -> None:
    present = {name.lower() for name in os.listdir(folder) if name.lower().endswith((".dll", ".exe"))}
    if present != set(LIBRARIES):
        raise BadParts("the engine folder does not hold exactly the expected files")
    for name, (_, expected) in LIBRARIES.items():
        if sha256(os.path.join(folder, name)) != expected:
            raise BadParts(f"{name} is not the expected file")
    if sha256(model) != MODEL[2]:
        raise BadParts("the model is not the expected file")


class Engine:
    def __init__(self, folder: str, model: str, threads: int):
        if os.name == "nt":
            # LOAD_LIBRARY_SEARCH_DEFAULT_DIRS
            c.WinDLL("kernel32").SetDefaultDllDirectories(0x1000)
            for near in runtime_folders():
                os.add_dll_directory(near)
        # LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS: 딸린 DLL은 같은 폴더와 시스템 폴더에서만
        self.lib = lib = c.CDLL(os.path.join(folder, "transcribe.dll"), winmode=0x100 | 0x1000)
        lib.transcribe_version.restype = c.c_char_p
        if lib.transcribe_version().decode() != ENGINE_VERSION:
            raise BadParts("unexpected engine version")
        lib.transcribe_abi_struct_size.restype = c.c_size_t
        for number, kind in STRUCTS.items():
            if lib.transcribe_abi_struct_size(number) != c.sizeof(kind):
                raise BadParts(f"unexpected layout of {kind.__name__}")
        self._quiet = c.CFUNCTYPE(None, c.c_int, c.c_char_p, c.c_void_p)(lambda *_: None)
        lib.transcribe_log_set.restype = None
        lib.transcribe_log_set.argtypes = [type(self._quiet), c.c_void_p]
        lib.transcribe_log_set(self._quiet, None)
        lib.transcribe_n_words.argtypes = [c.c_void_p]
        lib.transcribe_get_word.argtypes = [c.c_void_p, c.c_int, c.POINTER(Word)]
        lib.transcribe_run.argtypes = [c.c_void_p, c.POINTER(c.c_float), c.c_int, c.POINTER(RunParams)]
        lib.transcribe_model_load_file.argtypes = [c.c_char_p, c.POINTER(ModelParams), c.POINTER(c.c_void_p)]
        lib.transcribe_session_init.argtypes = [c.c_void_p, c.POINTER(SessionParams), c.POINTER(c.c_void_p)]

        backends = self._defaults(BackendParams, "transcribe_backend_init_params_init")
        backends.artifact_dir, backends.allowed_backends = folder.encode("utf-8"), BACKENDS_ONLY_CPU
        self._check(lib.transcribe_init_backends_ex(c.byref(backends)), "backends")
        params = self._defaults(ModelParams, "transcribe_model_load_params_init")
        params.backend = BACKEND_CPU
        self.model, self.session = c.c_void_p(), c.c_void_p()
        self._check(lib.transcribe_model_load_file(model.encode("utf-8"), c.byref(params), c.byref(self.model)), "model")
        options = self._defaults(SessionParams, "transcribe_session_params_init")
        options.n_threads = threads
        self._check(lib.transcribe_session_init(self.model, c.byref(options), c.byref(self.session)), "session")

    def _defaults(self, kind, init: str):
        value = kind()
        call = getattr(self.lib, init)
        call.restype, call.argtypes = None, [c.POINTER(kind)]
        call(c.byref(value))
        return value

    @staticmethod
    def _check(status: int, what: str) -> None:
        if status != OK:
            raise RuntimeError(f"transcribe.cpp could not prepare the {what} ({status})")

    def run(self, pcm: bytes) -> dict:
        samples = array.array("h", pcm)
        floats = (c.c_float * len(samples))(*[value / 32768 for value in samples])
        # 언어는 정하지 않는다: 자동으로 두면 한국어 속 영어 용어를 더 잘 받아썼다(results/transcripts.json)
        params = self._defaults(RunParams, "transcribe_run_params_init")
        params.timestamps = TIMESTAMPS_WORD
        status = self.lib.transcribe_run(self.session, floats, len(samples), c.byref(params))
        if status not in (OK, TRUNCATED, REPETITION):
            return {"status": status, "words": []}
        words, word = [], self._defaults(Word, "transcribe_word_init")
        for n in range(self.lib.transcribe_n_words(self.session)):
            if self.lib.transcribe_get_word(self.session, n, c.byref(word)) == OK and word.text:
                words.append([word.t0_ms / 1000, word.t1_ms / 1000, word.text.decode("utf-8", "replace")])
        return {"status": status, "words": words}


def runtime_folders() -> list[str]:
    """제작한 EXE: VC++ 런타임(MSVCP140.dll)이 Windows에 없을 때 EXE와 함께 묶인 것을 쓴다."""
    bundle = getattr(sys, "_MEIPASS", None)
    return [f for f in (bundle, bundle and os.path.join(bundle, "PySide6")) if f and os.path.isdir(f)]


def read_exactly(source, size: int) -> bytes | None:
    data = bytearray()
    while len(data) < size:
        part = source.read(size - len(data))
        if not part:
            return None
        data += part
    return bytes(data)


def serve(source, target, engine) -> None:
    while (head := read_exactly(source, 4)) is not None:
        size = struct.unpack("<I", head)[0]
        if size > LONGEST or size % 2:
            return
        pcm = read_exactly(source, size)
        if pcm is None:
            return
        send(target, engine.run(pcm))


def send(target, message: dict) -> None:
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    target.write(struct.pack("<I", len(body)) + body)
    target.flush()


def main(argv: list[str]) -> int:
    """--engine <폴더> --model <파일> --threads <수>, 이 셋만."""
    source = os.fdopen(os.dup(0), "rb", buffering=0)
    target = os.fdopen(os.dup(1), "wb")
    # 엔진이나 런타임이 표준 출력에 무엇을 써도 주고받는 자료에 섞이지 않게 한다
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 1)
    os.dup2(nowhere, 2)
    if len(argv) != 6 or argv[0::2] != ["--engine", "--model", "--threads"] or not argv[5].isdigit():
        return 2
    folder, model = argv[1], argv[3]
    try:
        if not (os.path.isabs(folder) and os.path.isabs(model)):
            raise BadParts("paths must be absolute")
        check_parts(folder, model)
        engine = Engine(folder, model, min(64, max(1, int(argv[5]))))
    except Exception as error:  # noqa: BLE001
        send(target, {"error": f"{type(error).__name__}: {error}", "parts": isinstance(error, (BadParts, FileNotFoundError))})
        return 1
    send(target, {"ready": True})
    serve(source, target, engine)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
