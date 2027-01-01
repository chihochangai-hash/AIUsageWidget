$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

python make_icon.py

pyinstaller `
  --noconfirm `
  --clean `
  --windowed `
  --onedir `
  --name AIUsageWidget `
  --icon assets\app.ico `
  --hidden-import PySide6.QtNetwork `
  --hidden-import uia_sender.profiles `
  --hidden-import uia_sender.sender `
  --hidden-import uia_sender.shortcut `
  --hidden-import win32gui `
  --hidden-import win32clipboard `
  --hidden-import pythoncom `
  --hidden-import psutil `
  main.py

Write-Output "BUILD_COMPLETE: $PSScriptRoot\dist\AIUsageWidget\AIUsageWidget.exe"
