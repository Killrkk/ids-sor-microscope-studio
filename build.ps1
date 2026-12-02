# Build IDS_SOR_Microscope.exe and IDS_SOR_Microscope_Setup.exe on Windows (64-bit)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== [1/2] Building standalone IDS_SOR_Microscope.exe ===" -ForegroundColor Cyan
pyinstaller --noconfirm --clean --onefile --windowed `
  --name "IDS_SOR_Microscope" `
  --icon "assets\icon.ico" `
  --add-data "ui\index.html;ui" `
  --add-data "assets\icon.png;assets" `
  --collect-submodules pyueye `
  --exclude-module matplotlib `
  --exclude-module scipy `
  --exclude-module skimage `
  --exclude-module onnxruntime `
  --exclude-module playwright `
  --exclude-module selenium `
  --exclude-module pygame `
  --exclude-module rembg `
  --exclude-module PyQt5 `
  --exclude-module PyQt6 `
  --exclude-module PySide6 `
  --exclude-module tkinter `
  --exclude-module IPython `
  --exclude-module numba `
  --exclude-module llvmlite `
  app.py

Write-Host "=== [2/2] Building Windows Installer IDS_SOR_Microscope_Setup.exe ===" -ForegroundColor Cyan
pyinstaller --noconfirm --clean --onefile --windowed `
  --name "IDS_SOR_Microscope_Setup" `
  --icon "assets\icon.ico" `
  --add-data "dist\IDS_SOR_Microscope.exe;payload" `
  --add-data "assets\icon.ico;assets" `
  --exclude-module numpy `
  --exclude-module cv2 `
  --exclude-module tifffile `
  --exclude-module pyueye `
  --exclude-module matplotlib `
  --exclude-module scipy `
  --exclude-module skimage `
  --exclude-module PIL `
  --exclude-module onnxruntime `
  --exclude-module playwright `
  --exclude-module selenium `
  --exclude-module pygame `
  --exclude-module rembg `
  --exclude-module numba `
  --exclude-module llvmlite `
  installer.py

Write-Host "Build complete! Executables are in .\dist\" -ForegroundColor Green
Get-ChildItem .\dist\*.exe | Select-Object Name, @{N='SizeMB';E={[math]::Round($_.Length/1MB,1)}} | Format-Table -AutoSize
