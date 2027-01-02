# -*- coding: utf-8 -*-
"""Tkinter interface.

The windows are currently Windows-oriented (Windows theme, native file dialog),
but all interface code calls only public functions of mp3standardizer.core.
To add another OS or toolkit, create a new module here (for example,
ui/gtk_app.py or ui/native_macos.py) and an entry point in cli.py;
the core does not need to change.

Contents:
  * theme           - palette and ttk styles (Windows: registry + DWM; light theme elsewhere);
  * file_picker     - files or a folder with one button (Windows GetOpenFileNameW + Tk fallback);
  * language        - interface language selector;
  * resume          - "continue the interrupted run?" question;
  * single_instance - start of a window or activation of the one already open;
  * window_state    - restoring a minimized window with its dialogs;
  * dialogs         - message boxes that show a minimized window first;
  * heal_dialog     - check and repair of an interrupted process;
  * export          - saving the report of a finished job;
  * update_dialog   - self-update dialog;
  * conflict_dialog - name conflict dialog;
  * standardizer_app, updater_app, pipeline_app - windows of the three tools.
"""
