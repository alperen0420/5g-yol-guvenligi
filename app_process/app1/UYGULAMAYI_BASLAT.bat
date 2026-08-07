@echo off
setlocal
cd /d "%~dp0"

where node >nul 2>nul
if errorlevel 1 (
  echo Node.js bulunamadi. Once Node.js 20.19.4 veya daha yeni bir surum kur.
  pause
  exit /b 1
)

if not exist node_modules (
  echo Ilk kurulum yapiliyor...
  call npm install
  if errorlevel 1 (
    echo Bagimliliklar kurulurken hata olustu.
    pause
    exit /b 1
  )
)

echo Trafik YZ baslatiliyor...
call npm start

if errorlevel 1 (
  echo Uygulama beklenmedik bicimde durdu.
  pause
)

endlocal
