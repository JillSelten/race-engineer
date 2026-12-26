# Draws the app's tiles and the store's pictures, so there is one drawing of the logo. .\pictures.ps1 [folder for the store's pictures]
param([string]$Store)
Add-Type -AssemblyName System.Drawing
$blue = [Drawing.ColorTranslator]::FromHtml('#174A76'); $dark = [Drawing.ColorTranslator]::FromHtml('#101B26')
$yellow = New-Object Drawing.SolidBrush ([Drawing.ColorTranslator]::FromHtml('#FFD84A')); $chalk = New-Object Drawing.SolidBrush ([Drawing.ColorTranslator]::FromHtml('#F7FAFC'))
$fonts = New-Object Drawing.Text.PrivateFontCollection; $fonts.AddFontFile("$PSScriptRoot\Fonts\BarlowSemiCondensed-SemiBold.ttf")

# The P1 of the PC app, in a square of 256, its middle on ($x, $y).
function Add-Logo($g, $x, $y, $size) {
    $s = $size / 256; $path = New-Object Drawing.Drawing2D.GraphicsPath ([Drawing.Drawing2D.FillMode]::Alternate)
    $path.AddLine(39, 48, 104, 48); $path.AddArc(55, 48, 98, 98, -90, 180); $path.AddLine(104, 146, 69, 146); $path.AddLine(69, 207, 39, 207); $path.CloseFigure()
    $path.AddLine(69, 77, 101, 77); $path.AddArc(81, 77, 41, 41, -90, 180); $path.AddLine(101, 118, 69, 118); $path.CloseFigure()
    $path.AddPolygon([Drawing.PointF[]]@('186,48', '217,48', '217,207', '187,207', '187,82', '167,88', '167,57' | ForEach-Object { $p = $_.Split(','); New-Object Drawing.PointF $p[0], $p[1] }))
    $m = New-Object Drawing.Drawing2D.Matrix; $m.Translate($x - 128 * $s, $y - 128 * $s); $m.Scale($s, $s); $path.Transform($m); $g.FillPath($yellow, $path)
}

function Save-Picture($file, $w, $h, $back, $draw) {
    $b = New-Object Drawing.Bitmap $w, $h; $g = [Drawing.Graphics]::FromImage($b); $g.SmoothingMode = 'AntiAlias'; $g.TextRenderingHint = 'AntiAliasGridFit'
    $g.Clear($back); & $draw $g $w $h; $g.Dispose(); $b.Save($file, [Drawing.Imaging.ImageFormat]::Png); $b.Dispose()
}

function Add-Title($g, $text, $x, $y, $size) {
    $f = New-Object Drawing.Font $fonts.Families[0], $size, ([Drawing.FontStyle]::Regular), ([Drawing.GraphicsUnit]::Pixel)
    $c = New-Object Drawing.StringFormat; $c.Alignment = 'Center'; $g.DrawString($text, $f, $chalk, [single]$x, [single]$y, $c)
}

$to = "$PSScriptRoot\Assets"
$logo = { param($g, $w, $h) Add-Logo $g ($w / 2) ($h / 2) ([Math]::Min($w, $h) * 0.92) }
foreach ($t in @('StoreLogo', 50, 50), @('Square44x44Logo', 44, 44), @('Square71x71Logo', 71, 71), @('Square150x150Logo', 150, 150), @('Square310x310Logo', 310, 310), @('Wide310x150Logo', 310, 150)) {
    foreach ($s in 100, 200) { Save-Picture "$to\$($t[0]).scale-$s.png" ($t[1] * $s / 100) ($t[2] * $s / 100) $blue $logo }
}
foreach ($s in 24, 48, 256) { Save-Picture "$to\Square44x44Logo.targetsize-${s}_altform-unplated.png" $s $s $blue $logo }
foreach ($s in 100, 200) { Save-Picture "$to\SplashScreen.scale-$s.png" (620 * $s / 100) (300 * $s / 100) $dark $logo }

if ($Store) {
    New-Item -ItemType Directory -Force $Store | Out-Null
    $lights = { param($g, $w, $y) $d = $w / 24; for ($i = 0; $i -lt 15; $i++) {
        $c = @('#56CF9F', '#EB6263', '#338CED')[[Math]::Floor($i / 5)]; $br = New-Object Drawing.SolidBrush ([Drawing.ColorTranslator]::FromHtml($c)); $g.FillEllipse($br, [single]($w * 0.1 + $i * ($w * 0.8 - $d) / 14), [single]$y, [single]$d, [single]$d) } }
    Save-Picture "$Store\tile-300x300.png" 300 300 $blue $logo
    Save-Picture "$Store\box-art-2160x2160.png" 2160 2160 $dark { param($g, $w, $h) & $lights $g $w 260; Add-Logo $g ($w / 2) 860 900; Add-Title $g 'Race Engineer Radio' ($w / 2) 1290 230 }
    Save-Picture "$Store\poster-1440x2160.png" 1440 2160 $dark { param($g, $w, $h) & $lights $g $w 260; Add-Logo $g ($w / 2) 720 760; Add-Title $g "Race Engineer`nRadio" ($w / 2) 1040 220 }
}
