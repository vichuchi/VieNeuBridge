import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Dict

from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

try:
    from vieneu import Vieneu
except Exception:  # Imported at startup again with detailed error handling.
    Vieneu = None


HOST = "127.0.0.1"
PORT = 8000
ALLOWED_LANGUAGES = {"vi"}
SUPPORTED_OSTYPES = {"win32", "mac", "linux"}
RETENTION_HOURS = int(os.getenv("BRIDGE_RETENTION_HOURS", "24"))
MP3_BITRATE = os.getenv("BRIDGE_MP3_BITRATE", "128k")

BASE_DIR = Path(__file__).resolve().parent
VOICES_DIR = Path(os.getenv("BRIDGE_VOICES_DIR", str(BASE_DIR / "voices"))).resolve()
AUDIO_DIR = Path(os.getenv("BRIDGE_AUDIO_DIR", str(BASE_DIR / "audio"))).resolve()
TEMP_DIR = Path(os.getenv("BRIDGE_TEMP_DIR", str(BASE_DIR / "temp"))).resolve()
LOG_DIR = Path(os.getenv("BRIDGE_LOG_DIR", str(BASE_DIR / "logs"))).resolve()
VOICE_MAP_FILE = Path(os.getenv("BRIDGE_VOICE_MAP", str(BASE_DIR / "voice_map.json"))).resolve()
VIENEU_MODE = os.getenv("BRIDGE_VIENEU_MODE", "turbo")
FALLBACK_UNKNOWN_VOICE = os.getenv("BRIDGE_FALLBACK_UNKNOWN_VOICE", "1").strip() == "1"
DEFAULT_VOICE_ROLE = os.getenv("BRIDGE_DEFAULT_VOICE", "").strip()

for folder in (VOICES_DIR, AUDIO_DIR, TEMP_DIR, LOG_DIR):
    folder.mkdir(parents=True, exist_ok=True)


def _setup_logger() -> logging.Logger:
    logger = logging.getLogger("vie_tts_bridge")
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    log_path = LOG_DIR / "bridge.log"

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    console_handler = logging.StreamHandler()

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s - %(message)s")
    file_handler.setFormatter(fmt)
    console_handler.setFormatter(fmt)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


logger = _setup_logger()


class BridgeState:
    def __init__(self) -> None:
        self.tts = None
        self.tts_lock = threading.Lock()
        self.voice_map: Dict[str, Path] = {}
        self.ffmpeg_exe: str = "ffmpeg"
        self.last_cleanup_ts = 0.0
        self.cleanup_lock = threading.Lock()


state = BridgeState()
app = FastAPI(title="VieNeu pyVideoTrans Bridge", version="1.0.0")
app.mount("/audio", StaticFiles(directory=str(AUDIO_DIR)), name="audio")


def success_response(audio_url: str) -> Dict[str, object]:
    return {"code": 0, "msg": "ok", "data": audio_url}


def error_response(code: int, msg: str) -> Dict[str, object]:
    return {"code": code, "msg": msg, "data": ""}


def ensure_ffmpeg_available() -> None:
    candidates: list[Path | str] = []

    env_ffmpeg = os.getenv("BRIDGE_FFMPEG_EXE", "").strip()
    if env_ffmpeg:
        candidates.append(Path(env_ffmpeg))

    if os.name == "nt":
        candidates.extend(
            [
                BASE_DIR / "ffmpeg" / "bin" / "ffmpeg.exe",
                BASE_DIR.parent / "ffmpeg" / "bin" / "ffmpeg.exe",
                Path(r"D:\TLeApp\ffmpeg\bin\ffmpeg.exe"),
                Path(r"D:\TLeApp\pyVidsTrans\ffmpeg\ffmpeg.exe"),
                Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
            ]
        )

    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg:
        candidates.append(which_ffmpeg)

    for candidate in candidates:
        ffmpeg_path = str(candidate)
        if isinstance(candidate, Path):
            if not candidate.exists():
                continue
            ffmpeg_path = str(candidate.resolve())

        try:
            proc = subprocess.run(
                [ffmpeg_path, "-version"],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                state.ffmpeg_exe = ffmpeg_path
                logger.info("Using ffmpeg at: %s", ffmpeg_path)
                return
        except Exception:
            continue

    raise RuntimeError(
        "ffmpeg was not found. Set BRIDGE_FFMPEG_EXE to ffmpeg.exe path, "
        "or install ffmpeg and add it to PATH"
    )


def load_voice_map() -> Dict[str, Path]:
    if not VOICE_MAP_FILE.exists():
        raise FileNotFoundError(f"voice map not found: {VOICE_MAP_FILE}")

    raw = json.loads(VOICE_MAP_FILE.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("voice_map.json must be a JSON object")

    voice_map: Dict[str, Path] = {}
    for role, path_value in raw.items():
        if not isinstance(role, str) or not isinstance(path_value, str):
            raise ValueError("voice map keys and values must be strings")

        candidate = Path(path_value)
        if not candidate.is_absolute():
            # Prefer project-relative paths (e.g. ../examples/audio_ref/example.wav),
            # then fall back to voices directory-relative paths.
            project_relative = (BASE_DIR / candidate).resolve()
            voices_relative = (VOICES_DIR / candidate).resolve()
            candidate = project_relative if project_relative.exists() else voices_relative
        voice_map[role] = candidate.resolve()

    logger.info("Loaded %d voice roles", len(voice_map))
    return voice_map


def normalize_voice_token(value: str) -> str:
    token = (value or "").strip().lower()
    token = Path(token).name
    token = Path(token).stem
    # Keep alnum only so values like "ProfJiang (1)" still map to "profjiang1".
    token = re.sub(r"[^a-z0-9]+", "", token)
    return token


def resolve_voice_role(input_voice: str) -> str:
    """Resolve incoming pyVideoTrans voice string to a configured role key.

    Supports:
    - Exact role key (e.g. narrator)
    - Case-insensitive role key
    - Filename values (e.g. ProfJiang.wav)
    - Basename values derived from mapped filenames
    """
    voice = (input_voice or "").strip()
    if not voice:
        raise ValueError("voice is required")

    # 1) Exact role key
    if voice in state.voice_map:
        return voice

    voice_l = voice.lower()

    # 2) Case-insensitive role key
    for role in state.voice_map:
        if role.lower() == voice_l:
            return role

    # 3) Match by mapped reference filename or stem
    voice_name = Path(voice).name
    voice_name_l = voice_name.lower()
    voice_stem_l = Path(voice_name).stem.lower()
    voice_norm = normalize_voice_token(voice)

    for role, ref_path in state.voice_map.items():
        ref_name_l = ref_path.name.lower()
        ref_stem_l = ref_path.stem.lower()
        role_l = role.lower()
        role_norm = normalize_voice_token(role)
        ref_name_norm = normalize_voice_token(ref_path.name)
        ref_stem_norm = normalize_voice_token(ref_path.stem)

        if voice_name_l == ref_name_l:
            return role
        if voice_stem_l and (voice_stem_l == ref_stem_l or voice_stem_l == role_l):
            return role
        if voice_norm and (voice_norm == role_norm or voice_norm == ref_name_norm or voice_norm == ref_stem_norm):
            return role

    # 4) Fuzzy contains fallback for UI-added decorations.
    for role, ref_path in state.voice_map.items():
        corpus = [role, ref_path.name, ref_path.stem]
        corpus_norm = [normalize_voice_token(item) for item in corpus]
        if voice_norm and any(voice_norm in item or item in voice_norm for item in corpus_norm if item):
            return role

    # 5) Optional fallback to default voice role instead of request failure.
    if FALLBACK_UNKNOWN_VOICE and state.voice_map:
        if DEFAULT_VOICE_ROLE and DEFAULT_VOICE_ROLE in state.voice_map:
            logger.warning(
                "Unknown voice '%s'; falling back to configured default '%s'",
                input_voice,
                DEFAULT_VOICE_ROLE,
            )
            return DEFAULT_VOICE_ROLE

        first_role = next(iter(state.voice_map))
        logger.warning(
            "Unknown voice '%s'; falling back to first configured role '%s'",
            input_voice,
            first_role,
        )
        return first_role

    raise ValueError(f"unknown voice role: {input_voice}")


def parse_rate_to_factor(rate: str) -> float:
    raw = (rate or "0").strip()
    if not raw:
        return 1.0

    # Normalize common unicode variants that may come from UI controls.
    normalized = raw.replace("％", "%")
    normalized = normalized.replace("−", "-").replace("–", "-").replace("—", "-")
    normalized = re.sub(r"\s+", "", normalized)
    lower = normalized.lower()

    # Fast path for exact zero forms.
    if lower in {"0", "+0", "-0", "0%", "+0%", "-0%", "0.0", "0.0%", "+0.0%", "-0.0%"}:
        return 1.0

    # Accept:
    #   +N%, -N%, +N, -N, N%, N, +N.N%, -N.N%, +N.N, -N.N
    # Unsuffixed unsigned values are treated as +N percent.
    match = re.fullmatch(r"([+-]?)(\d+(?:\.\d+)?)(%?)", lower)
    if not match:
        raise ValueError("rate must be 0, +N%, or -N%")

    sign, number_str, has_percent = match.groups()
    value = float(number_str)

    if value < 0:
        raise ValueError("rate must be 0, +N%, or -N%")

    delta = value / 100.0

    # If no explicit sign, treat non-zero as positive acceleration.
    if sign == "-":
        factor = 1.0 - delta
    else:
        factor = 1.0 + delta

    # Values like "0.5" from some clients are commonly intended as 0.5%.
    # We already interpret every numeric input as percentage delta by design.
    _ = has_percent

    if factor <= 0:
        raise ValueError("rate percentage results in non-positive speed")

    # Keep transformations in a practical quality range.
    if factor < 0.25 or factor > 4.0:
        raise ValueError("rate is out of allowed range (-75% to +300%)")

    return factor


def build_atempo_filter_chain(factor: float) -> str:
    if factor <= 0:
        raise ValueError("atempo factor must be > 0")

    parts = []
    remaining = factor

    while remaining > 2.0:
        parts.append("atempo=2.0")
        remaining /= 2.0

    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining /= 0.5

    parts.append(f"atempo={remaining:.6f}")
    return ",".join(parts)


def run_ffmpeg(cmd: list[str]) -> None:
    proc = subprocess.run([state.ffmpeg_exe, *cmd], capture_output=True, text=True)
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(f"ffmpeg failed: {stderr[:800]}")


def apply_rate_if_needed(input_wav: Path, output_wav: Path, factor: float) -> Path:
    if abs(factor - 1.0) < 1e-6:
        return input_wav

    chain = build_atempo_filter_chain(factor)
    cmd = [
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_wav),
        "-filter:a",
        chain,
        str(output_wav),
    ]
    run_ffmpeg(cmd)
    return output_wav


def convert_wav_to_mp3(input_wav: Path, output_mp3: Path) -> None:
    cmd = [
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_wav),
        "-codec:a",
        "libmp3lame",
        "-b:a",
        MP3_BITRATE,
        str(output_mp3),
    ]
    run_ffmpeg(cmd)


def cleanup_old_files() -> None:
    cutoff = time.time() - RETENTION_HOURS * 3600
    removed = 0

    for folder in (AUDIO_DIR, TEMP_DIR):
        for path in folder.glob("*"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
            except Exception as exc:
                logger.warning("Failed to remove %s: %s", path, exc)

    if removed:
        logger.info("Cleanup removed %d stale files", removed)


def cleanup_periodically() -> None:
    now = time.time()
    if now - state.last_cleanup_ts < 600:
        return

    with state.cleanup_lock:
        now = time.time()
        if now - state.last_cleanup_ts < 600:
            return
        cleanup_old_files()
        state.last_cleanup_ts = now


def remove_temp_files(*paths: Path) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            logger.warning("Failed to remove temp file: %s", path)


def synthesize_to_wav(text: str, voice_role: str, output_wav: Path) -> None:
    ref_path = state.voice_map[voice_role]

    if not ref_path.exists():
        raise FileNotFoundError(f"reference audio missing: {ref_path}")

    if state.tts is None:
        raise RuntimeError("VieNeu engine is not initialized")

    # VieNeu inference can involve shared model state; lock to keep local stability.
    with state.tts_lock:
        ref_voice = state.tts.encode_reference(str(ref_path))
        audio = state.tts.infer(text=text, voice=ref_voice)
        state.tts.save(audio, str(output_wav))


@app.on_event("startup")
def on_startup() -> None:
    logger.info("Starting bridge at %s:%s", HOST, PORT)
    ensure_ffmpeg_available()

    state.voice_map = load_voice_map()
    for role, ref_path in state.voice_map.items():
        if not ref_path.exists():
            logger.warning("Voice role '%s' points to missing file: %s", role, ref_path)

    try:
        if Vieneu is None:
            from vieneu import Vieneu as _Vieneu
            state.tts = _Vieneu(mode=VIENEU_MODE)
        else:
            state.tts = Vieneu(mode=VIENEU_MODE)
    except Exception as exc:
        logger.exception("Failed to initialize VieNeu engine")
        raise RuntimeError(f"VieNeu initialization failed: {exc}") from exc

    logger.info("VieNeu initialized in mode=%s", VIENEU_MODE)


@app.on_event("shutdown")
def on_shutdown() -> None:
    tts = state.tts
    if tts is not None:
        try:
            tts.close()
        except Exception:
            logger.exception("Error while closing VieNeu engine")


@app.post("/tts")
async def tts_endpoint(
    request: Request,
    text: str = Form(...),
    language: str = Form(...),
    voice: str = Form(...),
    rate: str = Form("0"),
    ostype: str = Form("win32"),
    extra: str = Form(""),
) -> JSONResponse:
    _ = extra  # Reserved for future extension; required by pyVideoTrans contract.
    temp_raw_wav: Path | None = None
    temp_rate_wav: Path | None = None

    try:
        text = (text or "").strip()
        language = (language or "").strip().lower()
        voice = (voice or "").strip()
        ostype = (ostype or "").strip().lower()

        if not text:
            return JSONResponse(error_response(1001, "text is required"))

        if language not in ALLOWED_LANGUAGES:
            return JSONResponse(
                error_response(1003, f"language {language} is not supported; only vi is allowed")
            )

        try:
            resolved_voice = resolve_voice_role(voice)
        except ValueError as exc:
            return JSONResponse(error_response(1002, str(exc)))

        if ostype and ostype not in SUPPORTED_OSTYPES:
            return JSONResponse(error_response(1004, f"invalid ostype: {ostype}"))

        rate_factor = parse_rate_to_factor(rate)

        job_id = uuid.uuid4().hex
        temp_raw_wav = TEMP_DIR / f"{job_id}_raw.wav"
        temp_rate_wav = TEMP_DIR / f"{job_id}_rate.wav"
        final_mp3 = AUDIO_DIR / f"{job_id}.mp3"

        logger.info(
            "Request start job_id=%s voice=%s resolved_voice=%s language=%s rate=%s ostype=%s",
            job_id,
            voice,
            resolved_voice,
            language,
            rate,
            ostype,
        )

        await asyncio.to_thread(synthesize_to_wav, text, resolved_voice, temp_raw_wav)
        source_for_mp3 = await asyncio.to_thread(apply_rate_if_needed, temp_raw_wav, temp_rate_wav, rate_factor)
        await asyncio.to_thread(convert_wav_to_mp3, source_for_mp3, final_mp3)

        base = str(request.base_url).rstrip("/")
        audio_url = f"{base}/audio/{final_mp3.name}"

        logger.info("Request success job_id=%s output=%s", job_id, final_mp3)

        return JSONResponse(success_response(audio_url))

    except ValueError as exc:
        logger.warning("Validation error: %s", exc)
        return JSONResponse(error_response(1100, str(exc)))
    except FileNotFoundError as exc:
        logger.warning("File error: %s", exc)
        return JSONResponse(error_response(1200, str(exc)))
    except RuntimeError as exc:
        logger.error("Runtime error: %s", exc)
        return JSONResponse(error_response(1300, str(exc)))
    except Exception as exc:
        logger.exception("Unhandled bridge error")
        return JSONResponse(error_response(1500, f"internal error: {exc}"))
    finally:
        # Best-effort temp cleanup for this request only.
        if temp_raw_wav or temp_rate_wav:
            await asyncio.to_thread(remove_temp_files, *(p for p in (temp_raw_wav, temp_rate_wav) if p is not None))

        await asyncio.to_thread(cleanup_periodically)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server:app", host=HOST, port=PORT, reload=False)
