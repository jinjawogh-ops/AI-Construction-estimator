@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "PDF=%~1"
if not defined PDF goto pick_pdf
if exist "%PDF%" goto selected_pdf
echo 지정한 PDF를 찾을 수 없습니다. 탐색기에서 원문을 다시 선택하세요.

:pick_pdf
set "PDF="
for /f "usebackq delims=" %%F in (`powershell.exe -NoProfile -STA -Command "Add-Type -AssemblyName System.Windows.Forms; $pdfDialog = New-Object Windows.Forms.OpenFileDialog; $pdfDialog.Title = '2026 표준품셈 정오표 1차 반영 원문 선택'; $pdfDialog.Filter = 'PDF 파일|*.pdf'; $pdfDialog.CheckFileExists = $true; if ($pdfDialog.ShowDialog() -eq 'OK') { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false); [Console]::WriteLine($pdfDialog.FileName) }"`) do set "PDF=%%F"
if defined PDF if exist "%PDF%" goto selected_pdf
echo PDF를 선택하지 않았습니다.
choice /C RX /M "다시 선택 R, 종료 X"
if errorlevel 2 exit /b 0
goto pick_pdf

:selected_pdf
set "APP_PYTHON=.venv\Scripts\python.exe"
if not exist "%APP_PYTHON%" call :create_venv
if errorlevel 1 goto failed
"%APP_PYTHON%" -c "import sys, struct; raise SystemExit(sys.version_info[:2] != (3, 13) or struct.calcsize('P') != 8)" >nul 2>&1
if errorlevel 1 (
  echo 이 폴더의 가상환경이 Python 3.13 64비트가 아닙니다.
  echo 새 폴더에 프로그램을 압축 해제하고 기존 데이터와 백업을 보존하세요.
  goto failed
)
fc /b requirements.txt ".venv\installed-requirements.txt" >nul 2>&1
if errorlevel 1 goto install
"%APP_PYTHON%" -c "import fitz, pdfplumber, openpyxl, requests" >nul 2>&1
if errorlevel 1 goto install
goto launch

:install
echo 필요한 패키지를 설치합니다.
if defined ESTIMATE_WHEEL_DIR (
  "%APP_PYTHON%" -m pip --isolated --disable-pip-version-check install --no-index --only-binary=:all: --find-links "%ESTIMATE_WHEEL_DIR%" -r requirements.txt
) else (
  if not "%ESTIMATE_ALLOW_PYPI%"=="1" (
    choice /C YN /M "이 PC에서 승인된 공식 PyPI 설치를 진행할까요"
    if errorlevel 2 goto offline
  )
  "%APP_PYTHON%" -m pip --isolated --disable-pip-version-check install --index-url https://pypi.org/simple --only-binary=:all: --retries 0 --timeout 15 -r requirements.txt
)
if errorlevel 1 (
  echo 패키지 설치 실패. 위에 표시된 패키지 버전, 네트워크 또는 휠 오류를 확인하세요.
  goto offline
)
"%APP_PYTHON%" -m pip --disable-pip-version-check check
if errorlevel 1 goto failed
copy /y requirements.txt ".venv\installed-requirements.txt" >nul
if errorlevel 1 goto failed

:launch
if not defined ESTIMATE_PORT set "ESTIMATE_PORT=8765"
if defined ESTIMATE_DATA_DIR (
  "%APP_PYTHON%" local_app.py --pdf "%PDF%" --port "%ESTIMATE_PORT%" --data-dir "%ESTIMATE_DATA_DIR%"
) else (
  "%APP_PYTHON%" local_app.py --pdf "%PDF%" --port "%ESTIMATE_PORT%"
)
if errorlevel 1 goto failed
exit /b 0

:create_venv
py -3.13-64 -c "import sys" >nul 2>&1
if not errorlevel 1 (
  py -3.13-64 -m venv .venv
  exit /b
)
python -c "import sys, struct; raise SystemExit(sys.version_info[:2] != (3, 13) or struct.calcsize('P') != 8)" >nul 2>&1
if not errorlevel 1 (
  python -m venv .venv
  exit /b
)
echo Python 3.13 64비트를 찾지 못했습니다. 승인된 방식으로 사용자 계정에 설치하고 PATH 추가를 선택하세요.
echo 공식 Windows 설치 페이지 https://www.python.org/downloads/windows/
exit /b 1

:offline
echo 승인된 오프라인 설치는 ESTIMATE_WHEEL_DIR에 Windows x64/Python 3.13 휠 폴더를 지정하세요.
echo 설정 방법은 README.md의 설치와 실행을 참고하세요.

:failed
echo 위 오류와 README.md를 확인하세요. 기존 데이터 폴더는 그대로 사용합니다.
pause
exit /b 1
