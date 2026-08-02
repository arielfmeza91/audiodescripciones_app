"""
pipeline.py

Logica de procesamiento para el Generador de Audiodescripciones:
extraccion de audio, diarizacion de hablantes (pyannote.audio),
transcripcion (Whisper) y generacion del archivo de subtitulos SRT.

Este modulo no depende de wxPython: esta pensado para ejecutarse en un
hilo secundario y reportar avances mediante callbacks (on_status,
on_progress), para que la interfaz grafica se mantenga siempre
respondiendo (importante para lectores de pantalla como NVDA).
"""

import os
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple


@dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str
    speaker: Optional[str] = None


class ProcessCancelled(Exception):
    """Se lanza internamente cuando el usuario cancela el procesamiento."""


class AudioDescriptionPipeline:
    """
    Ejecuta el flujo completo: audio -> (opcional) diarizacion ->
    transcripcion -> SRT.
    """

    def __init__(
        self,
        input_path: str,
        output_dir: str,
        model_size: str = "medium",
        language: Optional[str] = None,
        use_diarization: bool = False,
        hf_token: Optional[str] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_progress: Optional[Callable[[int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ):
        self.input_path = input_path
        self.output_dir = output_dir
        self.model_size = model_size
        self.language = language if language and language != "auto" else None
        self.use_diarization = use_diarization
        self.hf_token = hf_token
        self.on_status = on_status or (lambda msg: None)
        self.on_progress = on_progress or (lambda pct: None)
        self.cancel_event = cancel_event or threading.Event()

    # ---------- utilidades internas ----------

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise ProcessCancelled()

    @staticmethod
    def _select_device() -> str:
        """Usa GPU (CUDA) automaticamente si esta disponible; si no, CPU."""
        try:
            import torch
        except ImportError:
            return "cpu"
        return "cuda" if torch.cuda.is_available() else "cpu"

    @staticmethod
    def _device_label(device: str) -> str:
        return "GPU (CUDA)" if device == "cuda" else "CPU"

    def _status(self, msg: str) -> None:
        self.on_status(msg)

    def _progress(self, pct: int) -> None:
        self.on_progress(max(0, min(100, pct)))

    # ---------- pasos del proceso ----------

    def _extract_audio(self) -> str:
        self._status("Extrayendo audio con ffmpeg...")
        base = os.path.splitext(os.path.basename(self.input_path))[0]
        wav_path = os.path.join(self.output_dir, f"{base}_temp16k.wav")

        cmd = [
            "ffmpeg", "-y", "-i", self.input_path,
            "-ac", "1", "-ar", "16000", "-vn", wav_path,
        ]
        kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        try:
            process = subprocess.Popen(cmd, **kwargs)
        except FileNotFoundError:
            raise RuntimeError(
                "No se encontró ffmpeg. Instálalo y agrégalo al PATH del "
                "sistema antes de generar subtítulos."
            )

        # A diferencia de subprocess.run(), sondeamos el proceso en vez de
        # bloquear por completo: si el usuario cancela mientras ffmpeg
        # todavia esta corriendo, lo terminamos de inmediato en vez de
        # esperar a que termine por su cuenta.
        while process.poll() is None:
            if self.cancel_event.is_set():
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                raise ProcessCancelled()
            time.sleep(0.2)

        _, stderr = process.communicate()
        if process.returncode != 0:
            raise RuntimeError(
                "ffmpeg no pudo procesar el archivo de entrada:\n"
                + stderr.decode(errors="ignore")
            )
        return wav_path

    def _load_waveform_dict(self, wav_path: str) -> dict:
        """
        Carga el audio con la libreria "soundfile" y lo entrega como un
        diccionario {"waveform": tensor, "sample_rate": int}. pyannote.audio
        4.x decodifica archivos usando TorchCodec por defecto, lo cual en
        Windows suele fallar por incompatibilidades de version con
        FFmpeg/PyTorch. Entregando el audio ya cargado evitamos ese paso
        por completo (es el metodo recomendado por la propia documentacion
        de pyannote para estos casos).
        """
        import soundfile as sf
        import torch

        data, sample_rate = sf.read(wav_path, dtype="float32", always_2d=True)
        # soundfile entrega (muestras, canales); pyannote espera (canales, muestras)
        waveform = torch.from_numpy(data.T).contiguous()
        return {"waveform": waveform, "sample_rate": sample_rate}

    def _run_diarization(self, wav_path: str) -> List[Tuple[float, float, str]]:
        self._status("Cargando modelo de diarización (pyannote)...")
        from pyannote.audio import Pipeline as PyannotePipeline

        if not self.hf_token:
            raise RuntimeError(
                "Se requiere un token de Hugging Face para usar la "
                "diarización de hablantes."
            )

        # pyannote.audio 4.x renombro el parametro "use_auth_token" a "token".
        # Probamos primero con el nombre nuevo y, si la version instalada es
        # anterior (3.x), caemos de vuelta al nombre antiguo.
        try:
            diar_pipeline = PyannotePipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                token=self.hf_token,
            )
        except TypeError:
            diar_pipeline = PyannotePipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                use_auth_token=self.hf_token,
            )

        device = self._select_device()
        if device == "cuda":
            import torch
            diar_pipeline.to(torch.device("cuda"))

        self._check_cancel()
        self._status(f"Detectando hablantes en el audio ({self._device_label(device)})...")
        audio_input = self._load_waveform_dict(wav_path)
        result = diar_pipeline(audio_input)

        # pyannote.audio 4.x devuelve un objeto "DiarizeOutput" cuyo
        # Annotation (con itertracks) esta en result.speaker_diarization.
        # En 3.x, el resultado ya es directamente el Annotation.
        diarization = getattr(result, "speaker_diarization", result)

        segments: List[Tuple[float, float, str]] = []
        for turn, _, speaker in diarization.itertracks(yield_label=True):
            segments.append((turn.start, turn.end, speaker))
        return segments

    def _run_transcription(self, wav_path: str) -> list:
        device = self._select_device()
        self._status(
            f"Cargando modelo Whisper ({self.model_size}, {self._device_label(device)})..."
        )
        import whisper
        import whisper.transcribe as whisper_transcribe_module
        import tqdm as tqdm_module

        model = whisper.load_model(self.model_size, device=device)
        self._check_cancel()
        self._status("Transcribiendo audio...")

        pipeline = self
        progress_start = 55 if self.use_diarization else 20
        progress_end = 90

        class _ProgressReportingTqdm(tqdm_module.tqdm):
            """
            whisper.transcribe() reporta su avance internamente con una
            barra tqdm (parametro verbose=False). Interceptandola podemos
            traducir ese avance por segmento a la barra de progreso de la
            interfaz, y de paso revisar la cancelacion mientras la
            transcripcion esta en curso (no solo al principio o al final).
            """

            def update(self, n=1):
                super().update(n)
                pipeline._check_cancel()
                if self.total:
                    fraction = min(1.0, self.n / self.total)
                    pct = progress_start + fraction * (progress_end - progress_start)
                    pipeline._progress(int(pct))

        original_tqdm = whisper_transcribe_module.tqdm.tqdm
        whisper_transcribe_module.tqdm.tqdm = _ProgressReportingTqdm
        try:
            result = model.transcribe(wav_path, language=self.language, verbose=False)
        finally:
            whisper_transcribe_module.tqdm.tqdm = original_tqdm
        return result.get("segments", [])

    @staticmethod
    def _assign_speaker(seg_start, seg_end, diar_segments):
        if not diar_segments:
            return None

        best_speaker = None
        best_overlap = 0.0
        for d_start, d_end, speaker in diar_segments:
            overlap = min(seg_end, d_end) - max(seg_start, d_start)
            if overlap > best_overlap:
                best_overlap = overlap
                best_speaker = speaker
        if best_speaker is not None:
            return best_speaker

        # Sin solapamiento (p. ej. el segmento cae en un hueco entre turnos
        # de la diarización): en vez de dejarlo sin hablante y perder la
        # linea al filtrar por narrador, se asigna el hablante mas cercano
        # en el tiempo.
        best_distance = None
        for d_start, d_end, speaker in diar_segments:
            distance = max(0.0, d_start - seg_end, seg_start - d_end)
            if best_distance is None or distance < best_distance:
                best_distance = distance
                best_speaker = speaker
        return best_speaker

    @staticmethod
    def _format_timestamp(seconds: float) -> str:
        total_ms = int(round(seconds * 1000))
        hours, total_ms = divmod(total_ms, 3600000)
        minutes, total_ms = divmod(total_ms, 60000)
        secs, ms = divmod(total_ms, 1000)
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"

    def _write_srt(
        self,
        segments: List[TranscriptSegment],
        speakers_to_include: Optional[set] = None,
        label_speakers: bool = False,
    ) -> str:
        if speakers_to_include is not None:
            segments = [s for s in segments if s.speaker in speakers_to_include]

        base = os.path.splitext(os.path.basename(self.input_path))[0]
        srt_path = os.path.join(self.output_dir, f"{base}.srt")
        # "utf-8-sig" agrega un BOM al inicio del archivo. Sin el, muchos
        # programas de Windows (incluido el Bloc de notas en versiones
        # antiguas y algunos reproductores de video) asumen la codificacion
        # local (cp1252) en vez de UTF-8, y las vocales acentuadas y la "n"
        # se ven o se leen mal. Con el BOM, Windows detecta UTF-8 correctamente.
        with open(srt_path, "w", encoding="utf-8-sig") as f:
            for i, seg in enumerate(segments, start=1):
                start_ts = self._format_timestamp(seg.start)
                end_ts = self._format_timestamp(seg.end)
                text = seg.text.strip()
                if label_speakers and seg.speaker:
                    text = f"[{seg.speaker}] {text}"
                f.write(f"{i}\n{start_ts} --> {end_ts}\n{text}\n\n")
        return srt_path

    @staticmethod
    def speaker_samples(segments: List[TranscriptSegment], max_chars: int = 160) -> dict:
        """
        Devuelve, para cada hablante detectado, un fragmento representativo
        de lo que dice (util para mostrarle al usuario y que elija cual es
        el narrador de la audiodescripcion).
        """
        samples: dict = {}
        for seg in segments:
            if not seg.speaker:
                continue
            current = samples.get(seg.speaker, "")
            if len(current) < max_chars:
                sep = " " if current else ""
                samples[seg.speaker] = (current + sep + seg.text.strip())[:max_chars]
        return samples

    # ---------- punto de entrada ----------

    def process(self) -> Tuple[List[TranscriptSegment], List[str]]:
        """
        Ejecuta extraccion de audio, diarizacion (si esta activada) y
        transcripcion. NO escribe el archivo SRT todavia: devuelve los
        segmentos con su hablante asignado y la lista de hablantes
        detectados, para que la interfaz le pregunte al usuario cual es
        el narrador antes de guardar.
        """
        wav_path = None
        try:
            self._progress(5)
            self._check_cancel()
            wav_path = self._extract_audio()
            self._progress(20)
            self._check_cancel()

            diar_segments: List[Tuple[float, float, str]] = []
            if self.use_diarization:
                diar_segments = self._run_diarization(wav_path)
                self._progress(55)
                self._check_cancel()

            whisper_segments = self._run_transcription(wav_path)
            self._progress(90)
            self._check_cancel()

            final_segments = []
            for seg in whisper_segments:
                speaker = None
                if diar_segments:
                    speaker = self._assign_speaker(
                        seg["start"], seg["end"], diar_segments
                    )
                final_segments.append(
                    TranscriptSegment(
                        start=seg["start"],
                        end=seg["end"],
                        text=seg["text"],
                        speaker=speaker,
                    )
                )

            speakers = sorted({s.speaker for s in final_segments if s.speaker})
            self._progress(100)
            if speakers:
                self._status("Transcripcion lista. Elige quien es el narrador.")
            else:
                self._status("Transcripcion lista.")
            return final_segments, speakers

        except ProcessCancelled:
            self._status("Proceso cancelado por el usuario.")
            raise
        except Exception:
            self._status("Ocurrió un error durante el procesamiento.")
            raise
        finally:
            if wav_path and os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except OSError:
                    pass

    def save_srt(
        self,
        segments: List[TranscriptSegment],
        speakers_to_include: Optional[set] = None,
    ) -> str:
        """
        Escribe el archivo SRT final.
        - speakers_to_include=None: incluye a todos los hablantes (se
          agregan etiquetas [SPEAKER_XX] para distinguirlos).
        - speakers_to_include={"SPEAKER_00"}: solo ese hablante (sin
          etiquetas, pensado para quedarte solo con el narrador).
        """
        label_speakers = speakers_to_include is None
        return self._write_srt(segments, speakers_to_include, label_speakers)
