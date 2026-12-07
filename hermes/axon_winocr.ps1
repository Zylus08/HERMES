$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$engine = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { throw 'Install a Windows OCR language' }

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Wait-WinRT($Operation, [Type] $ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}

$memory = [System.IO.MemoryStream]::new()
$inputStream = [Console]::OpenStandardInput()
try {
    $buffer = [byte[]]::new(65536)
    while (($read = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
        if ($memory.Length + $read -gt 50000000) { throw 'OCR raster exceeds the supported size' }
        $memory.Write($buffer, 0, $read)
    }
    $memory.Position = 0
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($memory)
    try {
        $decoder = Wait-WinRT ($decoderType::CreateAsync($stream)) $decoderType
        $bitmap = Wait-WinRT ($decoder.GetSoftwareBitmapAsync()) $bitmapType
        try {
            $result = Wait-WinRT ($engine.RecognizeAsync($bitmap)) $resultType
        } finally {
            $bitmap.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
} finally {
    $inputStream.Dispose()
    $memory.Dispose()
}

$lines = @($result.Lines | ForEach-Object { $_.Text })
$regions = @($result.Lines | ForEach-Object {
    $line = $_
    $bounds = @($line.Words | ForEach-Object {
        $rect = $_.BoundingRect
        [ordered]@{ text = $_.Text; x = $rect.X; y = $rect.Y; width = $rect.Width; height = $rect.Height }
    })
    [ordered]@{ text = $line.Text; words = $bounds }
})
[ordered]@{ text = ($lines -join [Environment]::NewLine); regions = $regions } | ConvertTo-Json -Depth 6 -Compress
