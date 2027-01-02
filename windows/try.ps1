# Installs the setup file, starts the app, and checks that it answers and shows its window.
param([string]$Setup, [string]$Version)
$ErrorActionPreference = 'Stop'
$home_ = "$env:LOCALAPPDATA\Programs\Facebook Video Downloader"
$data = "$env:LOCALAPPDATA\FacebookVideoDownloader"

# shortcuts from before the app got its new name: the setup must replace them, not leave two
$links = [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')
foreach ($place in $links) {
  $link = (New-Object -ComObject WScript.Shell).CreateShortcut("$place\Facebook Video Downloader.lnk")
  $link.TargetPath = "$home_\Facebook Video Downloader.exe"
  $link.Save()
}
Start-Process (Resolve-Path $Setup) -ArgumentList '/S' -Wait
foreach ($place in $links) {
  if (Test-Path "$place\Facebook Video Downloader.lnk") { throw "the old shortcut is still in $place" }
  if (-not (Test-Path "$place\Facebook and Instagram Downloader.lnk")) { throw "no new shortcut in $place" }
}
$got = (Get-Content "$home_\app\update.json" | ConvertFrom-Json).version
if ($got -ne $Version) { throw "installed version is '$got', expected '$Version'" }

Start-Process "$home_\Facebook Video Downloader.exe"
$ok = $false
foreach ($i in 1..60) {
  Start-Sleep 1
  $py = Get-Process pythonw -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $py) { continue }
  $port = (Get-NetTCPConnection -OwningProcess $py.Id -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).LocalPort
  if (-not $port) { continue }
  try { $ping = Invoke-RestMethod "http://127.0.0.1:$port/api/ping" -TimeoutSec 5; $ok = $ping.app -eq 'facebook-video-downloader' } catch { }
  if ($ok) { break }
}
Get-Content "$data\launcher.txt", "$data\log.txt", "$data\crash.txt" -ErrorAction SilentlyContinue
if (-not $ok) { throw 'the app did not start' }
Start-Sleep 5
$app = Get-Process 'Facebook Video Downloader'
"window title: $($app.MainWindowTitle), engine: $($ping.engine)"
$page = Invoke-WebRequest "http://127.0.0.1:$port/" -UseBasicParsing
if ($page.Content -notmatch 'id="go"') { throw 'the page is not right' }

# a picture of the real window, to see that it looks right
Add-Type -AssemblyName System.Drawing
Add-Type -Namespace W -Name U -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out R r);
[DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, IntPtr l);
[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, int m, IntPtr w, IntPtr l);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string c, string t);
public struct R { public int L, T, Rt, B; }
'@
$h = [W.U]::FindWindow('FacebookVideoDownloaderWindow', 'Facebook and Instagram Downloader')  # $null would mean an empty title
$r = New-Object W.U+R
$null = [W.U]::GetWindowRect($h, [ref]$r)
if ($h -eq [IntPtr]::Zero) { throw "the app has no window" }
"window: $($r.Rt - $r.L) x $($r.B - $r.T)"
try {
  $bmp = New-Object Drawing.Bitmap ($r.Rt - $r.L), ($r.B - $r.T)
  [Drawing.Graphics]::FromImage($bmp).CopyFromScreen($r.L, $r.T, 0, 0, $bmp.Size)
  $bmp.Save("$PWD\window.png")
} catch { "no picture: $_" }

$web = -not (Select-String -Path "$data\launcher.txt" -Pattern "no WebView2" -Quiet)
if (-not $web) { "::warning::no WebView2 on this machine, the window itself was not tried" }

# closing the window must leave the app running beside the clock
$null = [W.U]::PostMessage($h, 0x10, 0, 0)
Start-Sleep 2
if ([W.U]::IsWindowVisible($h)) { throw 'the window did not close' }
if (-not (Get-Process pythonw -ErrorAction SilentlyContinue)) { throw 'the app did not keep running' }
Start-Process "$home_\Facebook Video Downloader.exe"   # a second start brings the window back
Start-Sleep 3
if ($web -and -not [W.U]::IsWindowVisible($h)) { throw 'the window did not come back' }

$null = [W.U]::SendMessage($h, 0x8032, 0, 0)            # quit
Start-Sleep 3
if (Get-Process pythonw, 'Facebook Video Downloader' -ErrorAction SilentlyContinue) { throw 'the app did not quit' }
Start-Process "$home_\Uninstall.exe" -ArgumentList '/S' -Wait
Start-Sleep 6
if (Test-Path "$home_\app") { throw 'uninstall left the app behind' }
foreach ($place in $links) { if (Test-Path "$place\Facebook and Instagram Downloader.lnk") { throw "uninstall left a shortcut in $place" } }
'All good.'
