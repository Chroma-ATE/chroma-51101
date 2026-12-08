TC Logger v{VERSION} - Chroma 51101-8 Thermocouple Data Logger
==========================================================

A standalone Windows program. Python does not need to be installed.

!!! Recordings are saved inside this folder. Updating or reinstalling can
!!! DELETE them. Read "WARNING - RISK OF DATA LOSS" below before any update.


FOLDER LAYOUT
-------------
TCLogger\
  TCLogger.exe          the program: double-click to run
  README.txt            this file
  _internal\            program libraries
    Data\               DEFAULT LOCATION FOR RECORDINGS
    Reference\          51101 data sheet, 51101 user manuals
                        (51101-1, 51101-8 / 51101C-8, 51101-64) and
                        51101-8 protocol notes


INSTALL ON THE LAB PC
---------------------
1. Copy TCLogger_v{VERSION}.zip to the lab PC and unzip it, for example to
   C:\TCLogger or Documents\TCLogger. Keep every file together.
   Avoid "C:\Program Files": recordings are saved inside this folder, and
   Program Files is normally read-only.
2. Plug the 51101-8 into USB. Windows should install the Prolific USB-to-Serial
   driver automatically, and it will appear as a "COM" port in Device Manager.
   If it doesn't, install the USB driver from the 51101-8 CD, or ask IT.
3. Double-click TCLogger.exe. A desktop shortcut is optional:
   right-click TCLogger.exe > Send to > Desktop (create shortcut).

If Windows SmartScreen or the company's security software blocks
TCLogger.exe, ask IT to allow it. It is an unsigned in-house tool.


!!! WARNING - RISK OF DATA LOSS WITH UPDATES OR REINSTALLATION !!!
------------------------------------------------------------------
Recordings are stored INSIDE the program folder, in _internal\Data.

Any of the following PERMANENTLY DELETES every recording in _internal\Data:
  - Installing a new version over this folder (replacing, overwriting or
    unzipping a new TCLogger folder on top of it)
  - Deleting, uninstalling or reinstalling the TCLogger folder
  - Unzipping a fresh copy to the same location

BEFORE you update, reinstall or remove TC Logger:
  1. Close TC Logger.
  2. Copy the whole _internal\Data folder to a safe place, for example a
     network drive or Documents\TC Logger Data Backup.
  3. Install the new version.
  4. Copy your saved recordings back into the new _internal\Data folder,
     or keep them in the backup location.

For important or long tests, consider recording straight to a safe folder
(use the "..." button next to Folder) and back up regularly. Only the
_internal\Reference documents are restored by a new installation.


QUICK START
-----------
1. Choose the logger's COM port and click Connect.
2. Click "Start monitoring" for a live view, or type a file name and click
   "Start recording" to save to CSV.
3. Recordings go to TCLogger\_internal\Data. You can pick another folder
   with "..." for the current session. Each time the program opens, it
   starts again at _internal\Data.


RECORDING FILE
--------------
Each recording is one CSV file:
  Timestamp, Elapsed_s   when the sample was taken
  <channel> [type, unit] raw value of each channel
                         (OPEN = thermocouple open)
  <channel> filt ...     filtered value; only present when software
                         filtering is on
  Events                 anything that happened at that time, for example:
                           CH2 (Inlet) HIGH ALARM 101.20 °C (limit 100.0)
                           CH2 (Inlet) HIGH CLEAR 98.90 °C (limit 100.0)
                           CH1 LOW ALARM ACTIVE AT START
                           SYSTEM COMM LOST: <reason>
                           SYSTEM COMM RESTORED: outage 15 s
                         Channel events share the row of their sample.
                         SYSTEM events get their own row with blank
                         channel values.
Events that happen while you are only monitoring (not recording) are shown
in the Events tab only. No file is written for them.


LONG / OVERNIGHT RUNS
---------------------
- Set Windows to never sleep while plugged in:
  Settings > System > Power > Screen and sleep.
  If the PC is a laptop, also set "When I close the lid" to "Do nothing" on AC.
- If the USB link drops during a recording, TC Logger reconnects
  automatically. The recording continues in the same file, and no rows are
  written during the outage.
- During monitoring only, a communication break shows
  "DEVICE DISCONNECTED". Check the cable, then click Connect.
- Turn off USB selective suspend and pause Windows Update restarts for the
  duration of the run (or ask IT).


NOTES
-----
- "Write types & hardware filter to logger" stores those settings
  permanently in the logger's memory. You are asked to confirm first.
- Channel names, alarm limits, filters, units and COM port are remembered
  per Windows user. The data folder is not remembered.
- Common-mode noise is rejected by the logger hardware (isolated,
  differential inputs). The software median and moving-average filters
  reduce spikes and ripple.
