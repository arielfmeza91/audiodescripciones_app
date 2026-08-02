"""
gui.py

Interfaz grafica en wxPython del Generador de Audiodescripciones.
Usa unicamente controles estandar de Windows (menu, botones, cuadros
de texto, listas desplegables, barra de progreso) organizados con
sizers, con etiquetas y nombres accesibles para que NVDA los lea
correctamente.
"""

import os
import shutil
import threading

import wx
import wx.adv

from pipeline import AudioDescriptionPipeline, ProcessCancelled
import config as cfg

APP_TITLE = "Generador de Audiodescripciones"

MODEL_CHOICES = [
    ("Tiny (más rápido, menor precisión)", "tiny"),
    ("Base", "base"),
    ("Small", "small"),
    ("Medium (recomendado)", "medium"),
    ("Large-v3 (más preciso, más lento)", "large-v3"),
]

LANGUAGE_CHOICES = [
    ("Detección automática", "auto"),
    ("Español", "es"),
    ("Inglés", "en"),
    ("Francés", "fr"),
    ("Portugués", "pt"),
    ("Alemán", "de"),
    ("Italiano", "it"),
]


class SpeakerSelectionDialog(wx.Dialog):
    """
    Dialogo modal para elegir cual de los hablantes detectados es el
    narrador de la audiodescripcion. El subtitulo final incluira solo
    las lineas de ese hablante, salvo que se marque la casilla para
    guardarlos a todos sin filtrar.
    """

    def __init__(self, parent, speaker_samples: dict):
        super().__init__(
            parent,
            title="Selecciona el narrador",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            size=(540, 440),
        )

        self.speaker_ids = sorted(speaker_samples.keys())

        sizer = wx.BoxSizer(wx.VERTICAL)

        lbl_intro = wx.StaticText(
            self,
            label=(
                "Se detectaron varios hablantes en el audio. Elige cual es "
                "el narrador de la audiodescripción: el subtítulo final "
                "incluirá solo sus líneas. Cada opción muestra un "
                "fragmento de ejemplo de lo que dice ese hablante."
            ),
        )
        lbl_intro.Wrap(500)
        sizer.Add(lbl_intro, 0, wx.ALL | wx.EXPAND, 12)

        lbl_list = wx.StaticText(self, label="&Hablantes detectados:")
        sizer.Add(lbl_list, 0, wx.LEFT | wx.RIGHT, 12)

        items = [
            f"{sid}: {speaker_samples.get(sid, '(sin texto de ejemplo)')}"
            for sid in self.speaker_ids
        ]
        self.list_box = wx.ListBox(self, choices=items, style=wx.LB_SINGLE)
        self.list_box.SetName("Lista de hablantes detectados; elige quien es el narrador")
        if items:
            self.list_box.SetSelection(0)
        sizer.Add(self.list_box, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 6)

        self.chk_todos = wx.CheckBox(
            self,
            label="&No filtrar: guardar todos los hablantes en el subtítulo",
        )
        self.chk_todos.Bind(wx.EVT_CHECKBOX, self._on_toggle_todos)
        sizer.Add(self.chk_todos, 0, wx.ALL, 12)

        btn_sizer = self.CreateButtonSizer(wx.OK | wx.CANCEL)
        sizer.Add(btn_sizer, 0, wx.EXPAND | wx.ALL, 12)

        self.SetSizer(sizer)
        self.Layout()

    def _on_toggle_todos(self, event):
        self.list_box.Enable(not self.chk_todos.GetValue())

    def get_selected_speakers(self):
        """
        Devuelve None si se debe incluir a todos los hablantes sin
        filtrar, o un conjunto con un unico elemento (el narrador
        elegido) en caso contrario.
        """
        if self.chk_todos.GetValue():
            return None
        sel = self.list_box.GetSelection()
        if sel == wx.NOT_FOUND:
            return None
        return {self.speaker_ids[sel]}


class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title=APP_TITLE, size=(640, 580))

        self.worker_thread = None
        self.cancel_event = threading.Event()
        self.input_path = ""
        self.output_dir = ""
        self.current_pipeline = None

        self._build_menu()
        self._build_ui()
        self._load_preferences()

        self.CreateStatusBar()
        self.SetStatusText("Listo.")
        self.Centre()

        self.Bind(wx.EVT_CLOSE, self.on_close)
        wx.CallAfter(self._check_ffmpeg)

    # ---------------- construccion de interfaz ----------------

    def _build_menu(self):
        menubar = wx.MenuBar()

        file_menu = wx.Menu()
        item_abrir = file_menu.Append(
            wx.ID_OPEN, "&Abrir archivo...\tCtrl+O",
            "Selecciona el audio o video de entrada",
        )
        file_menu.AppendSeparator()
        item_salir = file_menu.Append(wx.ID_EXIT, "&Salir\tAlt+F4", "Cerrar el programa")
        menubar.Append(file_menu, "&Archivo")

        help_menu = wx.Menu()
        item_acerca = help_menu.Append(
            wx.ID_ABOUT, "&Acerca de...", "Informacion del programa"
        )
        menubar.Append(help_menu, "A&yuda")

        self.SetMenuBar(menubar)

        self.Bind(wx.EVT_MENU, self.on_abrir_archivo, item_abrir)
        self.Bind(wx.EVT_MENU, self.on_salir, item_salir)
        self.Bind(wx.EVT_MENU, self.on_acerca_de, item_acerca)

    def _build_ui(self):
        panel = wx.Panel(self)
        main_sizer = wx.BoxSizer(wx.VERTICAL)

        # --- Archivo de entrada y carpeta de salida ---
        input_box = wx.StaticBoxSizer(wx.VERTICAL, panel, "Archivos")

        lbl_input = wx.StaticText(panel, label="&Archivo de audio o video:")
        input_row = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_input = wx.TextCtrl(panel, style=wx.TE_READONLY)
        self.txt_input.SetName("Archivo de audio o video seleccionado")
        btn_examinar_input = wx.Button(panel, label="E&xaminar archivo de entrada...")
        btn_examinar_input.SetName("Examinar y elegir archivo de audio o video de entrada")
        btn_examinar_input.Bind(wx.EVT_BUTTON, self.on_abrir_archivo)
        input_row.Add(self.txt_input, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
        input_row.Add(btn_examinar_input, 0, wx.ALIGN_CENTER_VERTICAL)

        input_box.Add(lbl_input, 0, wx.LEFT | wx.TOP, 6)
        input_box.Add(input_row, 0, wx.EXPAND | wx.ALL, 6)

        lbl_output = wx.StaticText(panel, label="&Carpeta de salida:")
        output_row = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_output = wx.TextCtrl(panel, style=wx.TE_READONLY)
        self.txt_output.SetName("Carpeta de salida seleccionada")
        btn_examinar_output = wx.Button(panel, label="Ex&aminar carpeta de salida...")
        btn_examinar_output.SetName("Examinar y elegir carpeta donde se guardará el subtítulo")
        btn_examinar_output.Bind(wx.EVT_BUTTON, self.on_elegir_salida)
        output_row.Add(self.txt_output, 1, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 6)
        output_row.Add(btn_examinar_output, 0, wx.ALIGN_CENTER_VERTICAL)

        input_box.Add(lbl_output, 0, wx.LEFT | wx.TOP, 6)
        input_box.Add(output_row, 0, wx.EXPAND | wx.ALL, 6)

        main_sizer.Add(input_box, 0, wx.EXPAND | wx.ALL, 10)

        # --- Opciones de transcripcion ---
        opts_box = wx.StaticBoxSizer(wx.VERTICAL, panel, "Opciones de transcripción")
        grid = wx.FlexGridSizer(rows=2, cols=2, hgap=10, vgap=8)
        grid.AddGrowableCol(1, 1)

        lbl_model = wx.StaticText(panel, label="&Modelo de Whisper:")
        self.choice_model = wx.Choice(panel, choices=[c[0] for c in MODEL_CHOICES])
        self.choice_model.SetSelection(3)  # medium
        self.choice_model.SetName("Modelo de Whisper")

        lbl_lang = wx.StaticText(panel, label="&Idioma del audio:")
        self.choice_lang = wx.Choice(panel, choices=[c[0] for c in LANGUAGE_CHOICES])
        self.choice_lang.SetSelection(0)  # automatico
        self.choice_lang.SetName("Idioma del audio")

        grid.Add(lbl_model, 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.choice_model, 1, wx.EXPAND)
        grid.Add(lbl_lang, 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.choice_lang, 1, wx.EXPAND)

        opts_box.Add(grid, 0, wx.EXPAND | wx.ALL, 6)

        self.chk_diarizacion = wx.CheckBox(
            panel, label="&Identificar hablantes distintos (diarización)"
        )
        self.chk_diarizacion.Bind(wx.EVT_CHECKBOX, self.on_toggle_diarizacion)
        opts_box.Add(self.chk_diarizacion, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 6)

        self.lbl_token = wx.StaticText(panel, label="&Token de Hugging Face:")
        self.lbl_token.Enable(False)
        token_row = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_token = wx.TextCtrl(panel)
        self.txt_token.SetName("Token de Hugging Face para diarización")
        self.txt_token.Enable(False)
        token_row.Add(self.txt_token, 1, wx.ALIGN_CENTER_VERTICAL)

        opts_box.Add(self.lbl_token, 0, wx.LEFT | wx.TOP, 6)
        opts_box.Add(token_row, 0, wx.EXPAND | wx.ALL, 6)

        self.chk_recordar_token = wx.CheckBox(panel, label="&Recordar token en este equipo")
        self.chk_recordar_token.Enable(False)
        opts_box.Add(self.chk_recordar_token, 0, wx.LEFT | wx.BOTTOM, 6)

        main_sizer.Add(opts_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # --- Botones de accion ---
        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_generar = wx.Button(panel, label="&Generar subtitulos")
        self.btn_generar.Bind(wx.EVT_BUTTON, self.on_generar)
        self.btn_cancelar = wx.Button(panel, label="Cancela&r")
        self.btn_cancelar.Bind(wx.EVT_BUTTON, self.on_cancelar)
        self.btn_cancelar.Enable(False)

        btn_row.Add(self.btn_generar, 0, wx.RIGHT, 8)
        btn_row.Add(self.btn_cancelar, 0)
        main_sizer.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # --- Progreso y registro ---
        self.gauge = wx.Gauge(panel, range=100)
        self.gauge.SetName("Progreso del procesamiento")
        main_sizer.Add(self.gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        lbl_log = wx.StaticText(panel, label="Estado del proceso:")
        self.txt_log = wx.TextCtrl(
            panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP
        )
        self.txt_log.SetName("Registro del proceso")
        main_sizer.Add(lbl_log, 0, wx.LEFT, 10)
        main_sizer.Add(self.txt_log, 1, wx.EXPAND | wx.ALL, 10)

        panel.SetSizer(main_sizer)
        self.panel = panel
        self.btn_generar.SetDefault()

    # ---------------- preferencias ----------------

    def _load_preferences(self):
        prefs = cfg.load_preferences()

        model = prefs.get("model_size")
        if model:
            for i, (_, code) in enumerate(MODEL_CHOICES):
                if code == model:
                    self.choice_model.SetSelection(i)
                    break

        lang = prefs.get("language")
        if lang:
            for i, (_, code) in enumerate(LANGUAGE_CHOICES):
                if code == lang:
                    self.choice_lang.SetSelection(i)
                    break

        out_dir = prefs.get("output_dir")
        if out_dir and os.path.isdir(out_dir):
            self.output_dir = out_dir
            self.txt_output.SetValue(self.output_dir)

        if cfg.keyring_available():
            saved_token = cfg.load_token()
            if saved_token:
                self.txt_token.SetValue(saved_token)
                self.chk_recordar_token.SetValue(True)

        if prefs.get("use_diarization"):
            self.chk_diarizacion.SetValue(True)
        self._apply_diarizacion_state()

    def _save_preferences(self):
        prefs = {
            "model_size": MODEL_CHOICES[self.choice_model.GetSelection()][1],
            "language": LANGUAGE_CHOICES[self.choice_lang.GetSelection()][1],
            "output_dir": self.output_dir,
            "use_diarization": self.chk_diarizacion.GetValue(),
        }
        cfg.save_preferences(prefs)

        if not cfg.keyring_available():
            pass
        elif self.chk_recordar_token.GetValue() and self.txt_token.GetValue().strip():
            cfg.save_token(self.txt_token.GetValue().strip())
        elif not self.chk_recordar_token.GetValue():
            cfg.clear_token()

    # ---------------- utilidades ----------------

    def _check_ffmpeg(self):
        if shutil.which("ffmpeg") is None:
            wx.MessageBox(
                "No se encontro ffmpeg en el sistema. Es necesario para "
                "extraer el audio de los archivos. Instalalo y agregalo "
                "al PATH antes de generar subtitulos.",
                "ffmpeg no encontrado",
                wx.OK | wx.ICON_WARNING,
            )

    def _append_log(self, message: str):
        self.txt_log.AppendText(message + "\n")

    # ---------------- manejadores de eventos ----------------

    def on_abrir_archivo(self, event):
        wildcard = (
            "Archivos multimedia (*.mp3;*.wav;*.m4a;*.mp4;*.mkv;*.avi;*.mov)|"
            "*.mp3;*.wav;*.m4a;*.mp4;*.mkv;*.avi;*.mov|"
            "Todos los archivos (*.*)|*.*"
        )
        with wx.FileDialog(
            self, "Selecciona un archivo de audio o video",
            wildcard=wildcard, style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.input_path = dlg.GetPath()
                self.txt_input.SetValue(self.input_path)
                self.SetStatusText(
                    f"Archivo seleccionado: {os.path.basename(self.input_path)}"
                )

    def on_elegir_salida(self, event):
        with wx.DirDialog(
            self, "Selecciona la carpeta donde se guardará el subtítulo",
            style=wx.DD_DEFAULT_STYLE,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.output_dir = dlg.GetPath()
                self.txt_output.SetValue(self.output_dir)

    def on_toggle_diarizacion(self, event):
        self._apply_diarizacion_state()

    def _apply_diarizacion_state(self):
        activo = self.chk_diarizacion.GetValue()
        self.txt_token.Enable(activo)
        self.lbl_token.Enable(activo)
        self.chk_recordar_token.Enable(activo and cfg.keyring_available())

    def on_generar(self, event):
        if not self.input_path:
            wx.MessageBox(
                "Primero selecciona un archivo de entrada.",
                "Falta información", wx.OK | wx.ICON_WARNING,
            )
            return
        if not self.output_dir:
            wx.MessageBox(
                "Selecciona una carpeta de salida.",
                "Falta información", wx.OK | wx.ICON_WARNING,
            )
            return
        if self.chk_diarizacion.GetValue() and not self.txt_token.GetValue().strip():
            wx.MessageBox(
                "Para usar la diarización de hablantes necesitas un token de "
                "Hugging Face con acceso al modelo "
                "pyannote/speaker-diarization-3.1.",
                "Falta el token", wx.OK | wx.ICON_WARNING,
            )
            return

        self._save_preferences()

        self.txt_log.Clear()
        self.gauge.SetValue(0)
        self.btn_generar.Enable(False)
        self.btn_cancelar.Enable(True)
        self.SetStatusText("Procesando...")

        self.cancel_event = threading.Event()

        model_size = MODEL_CHOICES[self.choice_model.GetSelection()][1]
        language = LANGUAGE_CHOICES[self.choice_lang.GetSelection()][1]
        use_diarization = self.chk_diarizacion.GetValue()
        hf_token = self.txt_token.GetValue().strip() if use_diarization else None

        pipeline = AudioDescriptionPipeline(
            input_path=self.input_path,
            output_dir=self.output_dir,
            model_size=model_size,
            language=language,
            use_diarization=use_diarization,
            hf_token=hf_token,
            on_status=lambda msg: wx.CallAfter(self._append_log, msg),
            on_progress=lambda pct: wx.CallAfter(self.gauge.SetValue, pct),
            cancel_event=self.cancel_event,
        )

        self.worker_thread = threading.Thread(
            target=self._run_pipeline, args=(pipeline,), daemon=True
        )
        self.current_pipeline = pipeline
        self.worker_thread.start()

    def _run_pipeline(self, pipeline: AudioDescriptionPipeline):
        try:
            segments, speakers = pipeline.process()
        except ProcessCancelled:
            wx.CallAfter(self._on_process_finish, None, None, None, True)
        except Exception as exc:
            wx.CallAfter(self._on_process_finish, None, None, str(exc), False)
        else:
            wx.CallAfter(self._on_process_finish, segments, speakers, None, False)

    def _on_process_finish(self, segments, speakers, error, cancelled):
        self.btn_cancelar.Enable(False)

        if cancelled:
            self.btn_generar.Enable(True)
            self.SetStatusText("Proceso cancelado.")
            return

        if error:
            self.btn_generar.Enable(True)
            self.SetStatusText("Ocurrió un error.")
            self._append_log(f"Error: {error}")
            wx.MessageBox(
                f"Ocurrió un error durante el procesamiento:\n\n{error}",
                "Error", wx.OK | wx.ICON_ERROR,
            )
            return

        if not segments:
            self.btn_generar.Enable(True)
            self.SetStatusText("No se detectó texto en el audio.")
            wx.MessageBox(
                "No se detectó ningún texto en el audio.",
                "Sin resultados", wx.OK | wx.ICON_WARNING,
            )
            return

        speakers_to_include = None

        if len(speakers) > 1:
            samples = self.current_pipeline.speaker_samples(segments)
            dlg = SpeakerSelectionDialog(self, samples)
            resultado = dlg.ShowModal()
            if resultado != wx.ID_OK:
                dlg.Destroy()
                self.btn_generar.Enable(True)
                self.SetStatusText("Proceso cancelado: no se guardó el archivo.")
                self._append_log(
                    "Se canceló la selección del narrador; no se guardó el archivo."
                )
                return
            speakers_to_include = dlg.get_selected_speakers()
            dlg.Destroy()
        elif len(speakers) == 1:
            # Un unico hablante: no hay nada que distinguir, asi que se
            # incluye completo sin agregar la etiqueta [SPEAKER_XX].
            speakers_to_include = {speakers[0]}
            self._append_log(
                f"Se detectó un solo hablante ({speakers[0]}); se incluye "
                "completo, sin etiquetas."
            )

        try:
            srt_path = self.current_pipeline.save_srt(segments, speakers_to_include)
        except Exception as exc:
            self.btn_generar.Enable(True)
            self.SetStatusText("Ocurrió un error al guardar.")
            self._append_log(f"Error al guardar: {exc}")
            wx.MessageBox(
                f"Ocurrió un error al guardar el archivo:\n\n{exc}",
                "Error", wx.OK | wx.ICON_ERROR,
            )
            return

        self.btn_generar.Enable(True)
        self.SetStatusText("Proceso completado.")
        self._append_log(f"Archivo generado: {srt_path}")
        wx.MessageBox(
            f"El archivo de subtítulos se generó correctamente en:\n{srt_path}",
            "Proceso completado", wx.OK | wx.ICON_INFORMATION,
        )

    def on_cancelar(self, event):
        if self.worker_thread and self.worker_thread.is_alive():
            self.cancel_event.set()
            self.SetStatusText(
                "Cancelando... (puede tardar unos segundos, hasta que "
                "termine la etapa actual)"
            )
            self.btn_cancelar.Enable(False)

    def on_salir(self, event):
        self.Close()

    def on_close(self, event):
        if self.worker_thread and self.worker_thread.is_alive():
            respuesta = wx.MessageBox(
                "Hay un proceso en curso. ¿Deseas cancelarlo y salir?",
                "Proceso en curso",
                wx.YES_NO | wx.ICON_QUESTION,
            )
            if respuesta != wx.YES:
                return
            self.cancel_event.set()
            self.SetStatusText("Cancelando y cerrando...")
            self.Disable()
            # El hilo en segundo plano puede tardar en notar la cancelacion
            # (por ejemplo, en medio de la transcripcion con Whisper). Si
            # destruimos la ventana ya mismo, ese hilo puede seguir
            # llamando wx.CallAfter sobre controles que ya no existen. En
            # vez de eso, esperamos a que termine y recien ahi cerramos.
            event.Veto()
            threading.Thread(target=self._wait_for_worker_then_close, daemon=True).start()
            return
        self.Destroy()

    def _wait_for_worker_then_close(self):
        if self.worker_thread:
            self.worker_thread.join()
        wx.CallAfter(self.Destroy)

    def on_acerca_de(self, event):
        info = wx.adv.AboutDialogInfo()
        info.SetName(APP_TITLE)
        info.SetVersion("1.0")
        info.SetDescription(
            "Genera subtitulos SRT con audiodescripcion a partir de "
            "archivos de audio o video, usando Whisper para la "
            "transcripción y, opcionalmente, pyannote.audio para "
            "identificar hablantes."
        )
        wx.adv.AboutBox(info)
