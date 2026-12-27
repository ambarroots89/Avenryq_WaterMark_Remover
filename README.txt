WATERMARK REMOVER

For a normal install, download this repository ZIP and extract it. Double-click Start-Watermark-Remover.bat. The first run downloads the current Windows app and installs it under your local AppData folder. Later launches check GitHub for a newer release, install it, and then open the app.

To publish an app update, push changes to the main branch. GitHub Actions builds the Windows app and publishes the newest release. Existing installs receive that release the next time Start-Watermark-Remover.bat runs.

If you already have Python, Start-Windows.bat opens the source version directly.

The app processes video locally. It supports SDR video with even dimensions. HDR and wide-gamut video are rejected. Source videos and existing outputs are preserved.
