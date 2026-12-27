WATERMARK REMOVER

Download WatermarkRemover-Setup.zip from the latest GitHub release. Extract it and double-click Start-Watermark-Remover.bat. Leave the window open while it downloads and installs the Windows app. The installer creates a Watermark Remover desktop shortcut.

Open the app from that desktop shortcut. It checks for updates when you start it while online and can open the installed version offline. If you previously downloaded the source ZIP or opened the EXE directly, run the setup once to switch to the shortcut.

To publish an app update, push changes to the main branch. GitHub Actions builds the Windows app and publishes a release, which installed copies pick up at their next launch.

If you already have Python, Start-Windows.bat opens the source version directly.

The app processes video locally. It supports SDR video with even dimensions. HDR and wide-gamut video are rejected. Source videos and existing outputs are preserved.
