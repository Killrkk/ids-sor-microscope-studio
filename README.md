# IDS SOR Microscope Studio v2.0

**Open-source *operando* Atomic Layer Deposition (ALD) & 2D Surface Optical Reflectometry (2D-SOR) acquisition suite for IDS uEye industrial cameras.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11%20(64--bit)-0d5bd9.svg)](#download--install-windows)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3fb950.svg)](#run-or-edit-from-source)

Built and commissioned for real-time optical thin-film growth monitoring on an **IDS UI-5260CP-M-GL Rev. 2.2** (Sony IMX249 2.35 MP global-shutter monochrome CMOS, 12-bit, clear glass `-GL`) coupled to **Navitar** zoom microscope optics (`1-62136`) over a dedicated 1 Gbps GigE link — and usable on **any PC** in built-in **Demo Simulator Mode** without hardware!

---

## Documentation (PDF Manuals)

- **[Software User Manual (PDF)](docs/IDS_SOR_Microscope_User_Manual.pdf)** — Installation, GigE network setup, UI walkthrough, 12-bit & 2D-SOR workflows, CSV schema, and troubleshooting.
- **[Complete Operando ALD Setup Reference Guide (PDF)](docs/Operando_ALD_SOR_Setup_Guide.pdf)** — Vacuum chamber & oil-free pumping architecture, critical UHV gate-valve safety interlocks, Fresnel/Airy & McIntyre–Aspnes physics, optical alignment, SOPs, and printable pre-run checklist.

---

## Key Features

- **True 12-Bit & 8-Bit Acquisition (`0–4095` / `0–255`):** Switch live between 8-bit and 12-bit ADC modes to resolve monolayer reflectance steps ($|\Delta R/R| \sim 10^{-4}\text{--}10^{-3}$) without quantization noise.
- **High-SNR Signal Conditioning:** Rolling **frame averaging** ($1\times\text{–}32\times$), **8-frame dark-frame subtraction** ($I_{\text{dark}}$), **one-shot auto-exposure**, and **dual interactive ROIs** (**Sample ROI** + optional **Reference ROI** for $R_{\text{sample}} / R_{\text{ref}}$ lamp-drift cancellation).
- **6 Live View Modes:** Raw Grayscale, Auto-Contrast Preview, **Live 2D-SOR $\Delta R/R$ Differential Heatmap** (with colorbar and selectable $\pm 0.25\%\text{–}10\%$ scale), Saturation/Clipping Check, Inferno, and Viridis.
- **Optical Alignment & Focus Assist:** Combined Tenengrad + Laplacian **Focus Sharpness meter with Peak-Hold**, 64-bin intensity histogram with saturation alert, horizontal ROI line profile, crosshair, and calibrated $\mu\text{m/px}$ scale bar (`5.86 / M` for Sony IMX249).
- **Operando ALD Logging & Export:** Rolling baseline noise floor $\sigma_{60}(\Delta R/R)$, 1-click **ALD Event Markers** (`Pulse A`, `Purge`, `Pulse B`, `GV Closed`, or custom labels) stamped on both the live trace and CSV log, lossless **16-bit TIFF** + PNG snapshots, companion `sor_meta_*.json` provenance files, automated **Time-Lapse Stack Recorder**, and a built-in download gallery.
- **Graceful Offline Demo Mode:** Runs cleanly on any laptop without an IDS camera or driver (including a synthetic ALD monolayer pulse generator) for testing, teaching, and contributing.

---

## Download & Install (Windows)

Download the prebuilt executables from the **[GitHub Releases](../../releases)** page:

1. **`IDS_SOR_Microscope_Setup.exe`** *(Recommended)* — Zero-admin Windows Setup Wizard (installs to `%LOCALAPPDATA%\IDS_SOR_Microscope`, adds Desktop & Start Menu shortcuts, registers Windows Apps & Features uninstaller, and checks for the IDS uEye driver).
2. **`IDS_SOR_Microscope.exe`** — Portable single-file app (double-click once and wait 4–5 s for the browser UI to open at `http://127.0.0.1:8765`).

> **Camera Driver Note:** To connect to a physical IDS `UI-` (uEye) camera, install **IDS Software Suite v4.96.1+** (Windows 64-bit) from [en.ids-imaging.com/download-ueye.html](https://en.ids-imaging.com/download-ueye.html). For direct laptop-to-camera Ethernet adapters, see [scripts/fix_camera_network.bat](scripts/fix_camera_network.bat) or Section 2.3 of the User Manual.

---

## Run or Edit from Source

Anyone can run, edit, improve, and rebuild the executables from source:

```powershell
git clone https://github.com/Killrkk/ids-sor-microscope-studio.git
cd ids-sor-microscope-studio
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Run with a connected IDS uEye camera (or auto-fallback to Demo Mode)
python app.py

# Or force offline Demo Simulator Mode on any PC
python app.py --demo
```

### Rebuild Standalone `.exe` & Installer
```powershell
.\build.ps1
```
Outputs `dist\IDS_SOR_Microscope.exe` and `dist\IDS_SOR_Microscope_Setup.exe`.

---

## Contributing & License

Contributions, forks, and pull requests are welcome! See **[CONTRIBUTING.md](CONTRIBUTING.md)** for architecture details and ideas (e.g., IDS peak / Basler / Allied Vision camera backends, live McIntyre–Aspnes thickness calculation, multi-ROI tracking).

Released under the **[MIT License](LICENSE)** — free to use, modify, share, and improve.
