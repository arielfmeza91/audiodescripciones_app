# Generador de Audiodescripciones (versión local para Windows)

Aplicación de escritorio en wxPython que reemplaza el flujo que usabas en
Colab: extrae el audio de un archivo, opcionalmente identifica hablantes
(diarización con pyannote) y transcribe con Whisper, generando un archivo
`.srt` listo para usar. Todo corre en tu computadora, sin depender de Colab.

Está construida solo con controles estándar de Windows (menú, botones,
listas desplegables, campos de texto, barra de progreso) para que NVDA la
lea correctamente: cada control tiene etiqueta, mnemónico (Alt+letra) y
nombre accesible.

## 1. Requisitos previos

1. **Python 3.10 u 11 de 64 bits** (recomendado, por compatibilidad con
   `torch` y `wxPython`). Descárgalo de python.org y marca "Add to PATH"
   durante la instalación.
2. **ffmpeg**: descarga el build de Windows desde
   https://www.gyan.dev/ffmpeg/builds/ (ej. "release essentials"), descomprime
   y agrega la carpeta `bin` al PATH del sistema. Verifica con:
   ```
   ffmpeg -version
   ```
3. **Cuenta de Hugging Face** (solo si vas a usar diarización de hablantes):
   - Crea una cuenta en https://huggingface.co
   - Genera un token en https://huggingface.co/settings/tokens (permiso de
     lectura basta)
   - Acepta las condiciones de los modelos:
     - https://huggingface.co/pyannote/speaker-diarization-3.1
     - https://huggingface.co/pyannote/segmentation-3.0

## 2. Instalación

Abre una consola (CMD o PowerShell) en la carpeta del proyecto y ejecuta:

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Notas:
- `torch` puede tardar varios minutos en instalarse porque es un paquete
  grande. Si tu equipo no tiene GPU NVIDIA, la instalación estándar de
  `pip install torch` ya trae la versión de CPU, que funciona bien.
- El primer uso de cada modelo de Whisper y del modelo de diarización
  descarga varios cientos de MB desde internet; después quedan en caché
  local (`%USERPROFILE%\.cache`).
- La app usa `soundfile` para precargar el audio antes de pasarlo a
  pyannote, en vez de dejar que pyannote lo cargue por su cuenta con
  TorchCodec (una librería adicional que en Windows suele fallar por
  DLLs de FFmpeg incompatibles). Con este enfoque no necesitas instalar
  ni configurar TorchCodec.
- El audio para la diarización se carga con `soundfile` en vez de dejar
  que pyannote lo decodifique internamente con TorchCodec, ya que
  TorchCodec suele fallar en Windows por incompatibilidades de versión
  entre PyTorch, TorchCodec y FFmpeg. Si `pip install soundfile` te da
  problemas, revisa que tengas una versión reciente de `pip` (`python -m
  pip install --upgrade pip`) antes de reintentar.

## 3. Ejecutar la aplicación

```
venv\Scripts\activate
python main.py
```

## 4. Uso

1. **Archivo**, **Abrir archivo...** (Ctrl+O) o el botón "Examinar": elige
   el audio o video de entrada.
2. Elige la **carpeta de salida** donde se guardará el `.srt`.
3. Selecciona el **modelo de Whisper** (Medium es un buen punto de partida;
   Large-v3 es más preciso pero más lento) y el **idioma** del audio.
4. Si quieres que el subtítulo indique quién habla, marca **"Identificar
   hablantes distintos"** y pega tu token de Hugging Face. Puedes marcar
   "Recordar token en este equipo" para guardarlo de forma segura en el
   Administrador de credenciales de Windows (requiere el paquete `keyring`,
   ya incluido en requirements.txt).
5. Presiona **Generar subtítulos**. El progreso y cada etapa se muestran en
   la barra de progreso y en el registro de texto (léelo con NVDA en
   cualquier momento, es un cuadro de texto normal). Puedes cancelar con el
   botón **Cancelar**.
6. Si se detectó más de un hablante, aparece un cuadro de diálogo
   **"Selecciona el narrador"** con la lista de hablantes detectados y un
   fragmento de ejemplo de lo que dice cada uno. Elige cuál es el narrador
   de la audiodescripción (el subtítulo final incluirá solo sus líneas), o
   marca "No filtrar" si prefieres guardar a todos los hablantes con
   etiquetas `[SPEAKER_XX]`.
7. Al terminar, se muestra un aviso con la ruta del archivo `.srt` generado.

## 5. Estructura del proyecto

```
main.py        Punto de entrada
gui.py         Interfaz gráfica (wxPython)
pipeline.py    Lógica de procesamiento (ffmpeg, pyannote, Whisper, SRT)
config.py      Preferencias persistentes y token opcional vía keyring
requirements.txt
```

`pipeline.py` no depende de wxPython, así que si más adelante quieres
reutilizar la misma lógica en otro contexto (por ejemplo, un script de línea
de comandos), puedes importarla directamente.

## 6. Empaquetar como .exe (opcional)

Si quieres un ejecutable independiente para no depender del entorno virtual:

```
pip install pyinstaller
pyinstaller --onefile --windowed --name Audiodescripciones main.py
```

El ejecutable quedará en `dist\Audiodescripciones.exe`. Ten en cuenta que
`torch` y los modelos de Whisper/pyannote son pesados, así que el `.exe`
resultante también lo será, y los modelos se seguirán descargando la
primera vez que se usen.
