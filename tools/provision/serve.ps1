param([ValidateRange(1024,65535)][int]$Port = 8765)

$ErrorActionPreference = 'Stop'
$url = "http://127.0.0.1:$Port/"
$files = @{
    '/' = 'index.html'
    '/provision.mjs' = 'provision.mjs'
    '/config.mjs' = 'config.mjs'
    '/flash.mjs' = 'flash.mjs'
    '/esptool.js' = 'esptool.js'
    '/firmware/manifest.json' = 'firmware/manifest.json'
    '/firmware/bootloader.bin' = 'firmware/bootloader.bin'
    '/firmware/boot_app0.bin' = 'firmware/boot_app0.bin'
    '/firmware/partitions.bin' = 'firmware/partitions.bin'
    '/firmware/firmware.bin' = 'firmware/firmware.bin'
}
$types = @{
    '.html' = 'text/html; charset=utf-8'
    '.mjs' = 'text/javascript; charset=utf-8'
    '.js' = 'text/javascript; charset=utf-8'
    '.json' = 'application/json'
    '.bin' = 'application/octet-stream'
}
foreach ($file in $files.Values) {
    if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot $file) -PathType Leaf)) {
        throw "Incomplete provisioning bundle: $file"
    }
}

$server = [Net.HttpListener]::new()
$server.Prefixes.Add($url)
try {
    $server.Start()
    "Open in Chrome or Edge: $url"
    while ($server.IsListening) {
        $context = $server.GetContext()
        try {
            $request = $context.Request
            $response = $context.Response
            $file = $files[$request.Url.AbsolutePath]
            if (![Net.IPAddress]::IsLoopback($request.RemoteEndPoint.Address)) {
                $response.StatusCode = 403
            } elseif ($request.HttpMethod -notin 'GET','HEAD') {
                $response.StatusCode = 405
            } elseif (!$file) {
                $response.StatusCode = 404
            } else {
                $data = [IO.File]::ReadAllBytes((Join-Path $PSScriptRoot $file))
                $response.ContentType = $types[[IO.Path]::GetExtension($file)]
                $response.ContentLength64 = $data.Length
                $response.AddHeader('X-Content-Type-Options', 'nosniff')
                if ($request.HttpMethod -eq 'GET') { $response.OutputStream.Write($data, 0, $data.Length) }
            }
        } finally {
            $context.Response.Close()
        }
    }
} finally {
    $server.Close()
}
