# Software Architecture

- .NET 6 WinForms GUI (`Titan_gui.dll`) owns protocol decode + UI.
- Native `TitanWrapper.dll` owns libusb + FW update state machines + PD pretty-print helpers.
- Producer/Consumer BackgroundWorkers + 300ms measurement chart timer.
- Temp log `%USERPROFILE%\Documents\TitanTemp\tempTitanLog.pda`.
- Engineering menus gated by `titanpass.txt` / search-box unlock strings.
