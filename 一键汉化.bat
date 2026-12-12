@echo off
rem Antigravity One-Click Chinese Localization (Windows entry)
rem Run this file again after every official Antigravity update.
rem
rem IMPORTANT: keep this file pure ASCII, no CJK characters anywhere.
rem   cmd decodes .bat bytes using the *console code page*. On a non-CJK system
rem   (for example code page 437 on English Windows) the second byte of a GBK
rem   character can land on 0x7C or 0x5E, which cmd reads as a pipe or escape
rem   character. The line gets truncated and cmd tries to execute the rest.
rem   We measured exactly this: Chinese rem lines were reported as
rem   "xxx is not recognized as an internal or external command".
rem   Keeping the file ASCII removes the whole class of problems.
rem   All Chinese text is printed by localize.py, which goes through
rem   WriteConsoleW and is therefore independent of the console code page.
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || goto :NODIR

rem Exit code must be initialized explicitly: cmd inherits the parent
rem environment, and a leftover EXITCODE=0 would make every failure below
rem look like success, closing the window without any message.
set "EXITCODE=1"
set "TOOLVER="

rem Version in the banner comes from localize.py, never hard-coded here.
rem Lesson (v1.19.0): localize.py said v1.19.0 but the banner still printed
rem v1.18.1, so a user's bug report was filed against the wrong version.
rem tokens=3 splits  TOOL_VERSION = "vX.Y.Z"  into its third field, then the
rem next line strips the surrounding quotes.
for /f "tokens=3" %%v in ('findstr /b /c:"TOOL_VERSION" localize.py 2^>nul') do if not defined TOOLVER set "TOOLVER=%%v"
if defined TOOLVER set "TOOLVER=%TOOLVER:"=%"

echo.
echo  ==============================================================
if not defined TOOLVER goto :BANNER_PLAIN
echo    Antigravity YiJian HanHua %TOOLVER%
goto :BANNER_DONE
:BANNER_PLAIN
echo    Antigravity YiJian HanHua
:BANNER_DONE
echo  ==============================================================
echo.

rem ---- sanity check: are we really next to localize.py? ----
rem Common mistake: double-clicking the .bat straight from inside a ZIP.
rem Windows then extracts only the .bat to a temp folder, so localize.py is
rem simply not there and python would report a confusing "can't open file".
if not exist "localize.py" goto :NOLOC

rem ---- locate python ----
rem No if(...) blocks here on purpose: cmd block parsing is fragile and
rem breaks on unusual line endings. Plain single-line goto only.
rem Every python call uses call: pyenv-win and conda ship python as a .bat
rem shim, and calling a .bat without call never returns - the script would
rem just end on the spot, which looks exactly like a crash.
set "PYCMD="
call python -I -B -c "import sys; sys.exit(0 if sys.version_info[0]==3 and sys.version_info[1]>=8 else 1)" >nul 2>&1 && set "PYCMD=python"
if defined PYCMD goto :RUN
call py -3 -I -B -c "import sys; sys.exit(0 if sys.version_info[0]==3 and sys.version_info[1]>=8 else 1)" >nul 2>&1 && set "PYCMD=py -3"
if defined PYCMD goto :RUN
goto :NOPY

:NODIR
echo  [ERROR] Cannot open this directory. Extract the full ZIP to a local folder.
pause
exit /b 1

:NOLOC
echo  [ERROR] localize.py was not found next to this file.
echo.
echo  If you double-clicked this .bat from inside a ZIP archive, Windows
echo  only extracted the .bat to a temp folder. Please extract the WHOLE
echo  folder first, then run the .bat from there.
goto :END

:NOPY
echo  [ERROR] No working Python 3.8 or newer was found.
echo  Please check your Python installation and PATH.
echo  https://www.python.org/downloads/
goto :END

:RUN
call %PYCMD% -I -B localize.py
set "EXITCODE=%ERRORLEVEL%"
goto :END

:END
echo.
if "%EXITCODE%"=="0" goto :OK
if "%EXITCODE%"=="130" goto :CANCELLED
goto :FAILED

:OK
echo  [OK] Finished, exit code 0.
echo  Review the messages above or use menu option 3 to check status.
goto :PAUSE

:CANCELLED
rem Exit code 130 happens in two very different situations:
rem   a) Ctrl+C at the main menu, and nothing was done
rem   b) Ctrl+C at the "press Enter to return" prompt, where the work WAS done
rem So do not claim "nothing was changed" here; point at the log above instead.
rem Keep this note free of angle brackets: cmd treats them as redirection
rem even inside a rem line, which can truncate the script or create junk files.
echo  [CANCELLED] Interrupted, exit code 130.
echo  Scroll up to see what was actually done before the interruption.
goto :PAUSE

:FAILED
echo  [FAILED] Exit code %EXITCODE%.
echo  Remove sensitive details before sharing any errors or logs.
goto :PAUSE

:PAUSE
echo.
echo  ==============================================================
echo    This window stays open on purpose.
echo    Press any key to close it.
echo  ==============================================================
pause
popd
exit /b %EXITCODE%
