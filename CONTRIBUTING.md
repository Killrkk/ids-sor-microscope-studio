# Contributing to IDS SOR Microscope Studio

Contributions, bug reports, optical analysis improvements, and support for additional industrial camera SDKs are warmly welcome!

## Development Setup (No Physical Camera Needed!)

You can develop and test every UI and reflectance analysis feature on any laptop using **Demo Simulator Mode**:

```powershell
git clone https://github.com/Killrkk/ids-sor-microscope-studio.git
cd ids-sor-microscope-studio
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Launch in offline Demo Simulator mode (includes synthetic ALD pulse generator)
python app.py --demo
```

If you have a physical **IDS uEye** camera connected (with **IDS Software Suite v4.96.1+** installed), simply run:

```powershell
python app.py
```

## Project Layout

- `app.py` — Camera backend (`IDSCameraSource`, `DemoCameraSource`), 12-bit/8-bit reflectance processing, 2D-SOR heatmap engine, CSV/TIFF exporter, and threaded local HTTP + MJPEG server.
- `ui/index.html` — Zero-dependency responsive HTML5/CSS/JS scientific dashboard (dark/light adaptive, native `<dialog>` modals, live canvas charts & dual-ROI drag overlay).
- `installer.py` — Zero-admin Windows Setup Wizard (Tkinter) that packages `IDS_SOR_Microscope.exe` into `IDS_SOR_Microscope_Setup.exe`.
- `build.ps1` — One-command PyInstaller build script for both Windows executables.
- `scripts/` — Helper utilities (`fix_camera_network.bat`, `configure_ids_camera.py`, standalone OpenCV `microscope_viewer.py`).
- `docs/` — Software User Manual PDF, Complete Operando ALD Setup Guide PDF, and editable LaTeX sources.

## Ideas for Community Contributions

- **Additional camera backends:** Add support for **IDS peak (GenICam/GenTL)**, Basler (`pypylon`), Allied Vision (`vmbpy`), or Thorlabs cameras by implementing the same interface as `IDSCameraSource`.
- **Live McIntyre–Aspnes thickness estimator:** Real-time conversion from $\Delta R/R$ to film thickness $d(t)$ given user-entered optical constants $(\hat{n}_2, \hat{n}_3, \lambda)$.
- **Multi-ROI spatial comparison:** Track 3+ ROIs simultaneously on patterned substrates.
- **Linux / macOS packaging:** Add PyInstaller / AppImage recipes alongside `build.ps1`.

## Submitting a Pull Request

1. Fork the repository and create a feature branch (`git checkout -b feature/my-improvement`).
2. Test both `--demo` mode (and live camera mode if available).
3. Open a Pull Request describing the scientific or usability improvement.
