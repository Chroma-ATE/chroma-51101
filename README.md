# chroma-51101
Driver and logging program for the Chroma 51101-8 eight-channel thermocouple data logger

## TC Logger

Windows desktop software that records thermocouple data from a **Chroma 51101-8** 8-channel data logger over USB (virtual COM port).

## Features
- Live plot of all 8 channels; time axis as clock time or elapsed s/min/h
- CSV recording to a named file, with an Events column (alarms, comm loss/restore)
- Per-channel thermocouple type and logger filter setting (written to the logger after confirmation)
- High/Low/TC-open alarms per channel with deadband
- Software median spike filter and moving average; CSV keeps raw plus filtered values
- Auto-reconnect while recording; large "DEVICE DISCONNECTED" warning while only monitoring

## Download
Get the portable package from [Releases](../../releases): unzip, then run `TCLogger\TCLogger.exe`. No install needed. See the README inside the zip.

## Develop
Requires Python 3.13 on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py                              # run from source
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .  # tests
```

## Build a release
Bump `__version__` in `tclogger/__init__.py`, then:

```powershell
.\.venv\Scripts\python.exe build_release.py --local
```

This writes `..\Releases\TC Logger Release v<ver>\` (folder + zip) and, with `--local`, a copy for this PC. Existing release folders are never overwritten.

## Layout
- `tclogger/` – `protocol.py` (51101 serial protocol), `processing.py` (filters, alarms), `app.py` (GUI)
- `tests/` – unit tests
- `packaging/README.txt` – README shipped in the release zip
- `Reference/` – 51101 datasheet, user manuals and protocol notes
