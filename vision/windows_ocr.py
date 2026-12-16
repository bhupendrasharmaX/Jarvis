"""One Windows Runtime OCR request over anonymous pipes. Image pixels stay in memory."""

import ctypes
import subprocess
from pathlib import Path

from ai.providers import AIError

# Only this fixed script is interpreted. The entire image is supplied on standard input.
_RECOGNIZE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bmp = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$adapter = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Length -eq 1 -and
    $_.GetParameters().Length -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function AwaitResult($operation, $type) {
    $task = $adapter.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$memory = [IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($memory)
$memory.Position = 0
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder]
$decoder = AwaitResult ($decoderType::CreateAsync($stream)) $decoderType
$bitmap = AwaitResult ($decoder.GetSoftwareBitmapAsync()) $bmp
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { throw 'OCR language unavailable' }
$result = AwaitResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::Write(($result.Lines | ForEach-Object { $_.Text }) -join [Environment]::NewLine)
"""


def recognize(png: bytes) -> str:
    system = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system))
    if not 0 < size < len(system):
        raise AIError("Unable to locate Windows OCR.")
    shell = Path(system.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _RECOGNIZE],
            cwd=shell.parent,
            input=png,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=20,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        raise AIError(
            "Windows OCR could not read this image. Check the Windows OCR language pack "
            "or install Tesseract with English language data."
        ) from None
    return result.stdout.decode("utf-8", errors="replace").strip()
