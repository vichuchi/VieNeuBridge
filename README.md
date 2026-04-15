# VieNeu pyVideoTrans Local Bridge (Windows)

This bridge exposes a pyVideoTrans-compatible Custom TTS endpoint:
- POST /tts
- Static audio URL /audio/<filename>.mp3
- Host 127.0.0.1, Port 8000

## 1) Folder structure

Recommended under D:\\TLeApp\\VieNeu-TTS\\pyvideotrans_bridge:
- server.py
- requirements.txt
- voice_map.json
- voices\\
- audio\\
- temp\\
- logs\\

## 2) Install

From a Windows PowerShell in the repo root:

```powershell
# Optional: activate your existing venv
& .\.venv\Scripts\Activate.ps1

# Bridge dependencies
pip install -r .\pyvideotrans_bridge\requirements.txt

# Ensure ffmpeg exists
ffmpeg -version
```

If ffmpeg is missing, install it and add its bin directory to PATH.

Alternative (no PATH change): set `BRIDGE_FFMPEG_EXE` to your `ffmpeg.exe` full path.
The bridge also auto-checks these Windows paths:
- `pyvideotrans_bridge\\ffmpeg\\bin\\ffmpeg.exe`
- `D:\\TLeApp\\ffmpeg\\bin\\ffmpeg.exe`
- `D:\\TLeApp\\pyVidsTrans\\ffmpeg\\ffmpeg.exe`

## 3) Prepare voices

Put reference WAV files in:
- .\\pyvideotrans_bridge\\voices\\narrator.wav
- .\\pyvideotrans_bridge\\voices\\male_1.wav
- .\\pyvideotrans_bridge\\voices\\female_1.wav

Edit voice_map.json if needed.

You can also point voice_map entries to VieNeu example files directly, for example:
- `../examples/audio_ref/example.wav`
- `../examples/audio_ref/example_ngoc_huyen.wav`

## 4) Run bridge

```powershell
cd .\pyvideotrans_bridge
uvicorn server:app --host 127.0.0.1 --port 8000
```

Or run:

```powershell
.\start_bridge.bat
```

## 5) pyVideoTrans Custom TTS settings

- Custom TTS API URL: http://127.0.0.1:8000/tts
- Voice Characters: narrator,male_1,female_1
- Secret Key: leave empty (or any local value if UI requires one)

If you want to use bundled examples, include roles like:
- `example,example_2,example_3,example_4,example_ngoc_huyen`

Voice value compatibility in requests:
- Preferred: role key from `voice_map.json` (for example `narrator`)
- Also accepted: mapped filename (for example `ProfJiang.wav`) or basename (`ProfJiang`)
- Unknown voice fallback is enabled by default and will use the first mapped role.
- Optional env vars:
  - `BRIDGE_FALLBACK_UNKNOWN_VOICE=1` (default) or `0`
  - `BRIDGE_DEFAULT_VOICE=<role>` to force a specific fallback role

## 6) Contract behavior

Input form fields (application/x-www-form-urlencoded):
- text
- language
- voice
- rate
- ostype
- extra

`rate` accepts these forms:
- `0`, `0%`, `+0`, `-0`
- `+10%`, `-10%`
- `+10`, `-10`, `10%`, `10` (treated as percentage delta)

Success response:

```json
{
  "code": 0,
  "msg": "ok",
  "data": "http://127.0.0.1:8000/audio/<file>.mp3"
}
```

Failure response:

```json
{
  "code": 1000,
  "msg": "error details",
  "data": ""
}
```

## 7) Language policy

This bridge currently accepts only language=vi.
Other languages return a clear error.

## 8) Manual test

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/tts" -ContentType "application/x-www-form-urlencoded" -Body @{
  text="Xin chao, day la thu nghiem."
  language="vi"
  voice="narrator"
  rate="0"
  ostype="win32"
  extra=""
}
```

Or run the included scripts:

```powershell
.\test_success.ps1
.\test_failure_non_vi.ps1
```
