@echo off
REM Installer entry point for Windows. Prefers Abaqus' own Python so the
REM environment matches, falls back to whatever python is on PATH.
REM
REM The release lives under <drive>:\SIMULIA\EstProducts\<year>\win_b64 and the
REM engine directory is named after the Python minor version: 2027 ships
REM python3.14, 2024 shipped python3.10. Neither the drive (often D:) nor the
REM release list is hardcoded -- every drive is scanned and the releases are
REM listed newest first with `dir /o-n`, so a new release needs no edit here.
REM Delayed expansion is deliberately NOT enabled: it would corrupt any path
REM containing "!".
setlocal
set HERE=%~dp0

set ABQPY=
for %%D in (C D E F G H I J K L M N O P Q R S T U V W X Y Z) do (
  if not defined ABQPY (
    if exist "%%D:\SIMULIA\EstProducts" (
      for /f "delims=" %%V in ('dir /b /o-n /ad "%%D:\SIMULIA\EstProducts" 2^>nul') do (
        if not defined ABQPY (
          for /d %%P in ("%%D:\SIMULIA\EstProducts\%%V\win_b64\tools\SMApy\python3*") do (
            if not defined ABQPY if exist "%%~P\python.exe" set ABQPY=%%~P\python.exe
          )
        )
      )
    )
  )
)

if defined ABQPY (
  echo Using Abaqus Python: %ABQPY%
  "%ABQPY%" "%HERE%install.py" %*
) else (
  echo Abaqus Python not found, using python from PATH.
  python "%HERE%install.py" %*
)
endlocal
