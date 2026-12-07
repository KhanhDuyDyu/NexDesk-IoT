# NexDesk IoT - Windows System Tray Launcher (Zero external dependencies)
param(
    [string]$ProjectDir = (Split-Path -Parent $PSScriptRoot)
)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

# Launch NexDesk Python Agent hidden in background
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = "python"
$psi.Arguments = "-m agent.server"
$psi.WorkingDirectory = $ProjectDir
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$agentProc = [System.Diagnostics.Process]::Start($psi)

# Startup shortcut helper
$startupDir = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startupDir "NexDeskIoT.lnk"

function Set-AutoStart([bool]$enable) {
    if ($enable) {
        $ws = New-Object -ComObject WScript.Shell
        $sc = $ws.CreateShortcut($shortcutPath)
        $sc.TargetPath = Join-Path $ProjectDir "start_nexdesk_tray.bat"
        $sc.WorkingDirectory = $ProjectDir
        $sc.WindowStyle = 7
        $sc.Save()
    } else {
        if (Test-Path $shortcutPath) { Remove-Item $shortcutPath -Force }
    }
}

# Build Tray Icon & Context Menu
$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.Icon = [System.Drawing.SystemIcons]::Application
$notify.Text = "NexDesk IoT Agent (http://localhost:8765)"
$notify.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip

$itemOpen = $menu.Items.Add("Mở NexDesk Web App (localhost:8765)")
$itemOpen.Add_Click({ Start-Process "http://localhost:8765" })

$itemShared = $menu.Items.Add("Mở thư mục File chia sẻ")
$itemShared.Add_Click({
    $dir = Join-Path $ProjectDir "shared_files"
    if (!(Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    Start-Process explorer.exe $dir
})

$itemAuto = $menu.Items.Add("Tự khởi động cùng Windows")
$itemAuto.CheckOnClick = $true
$itemAuto.Checked = (Test-Path $shortcutPath)
$itemAuto.Add_Click({ Set-AutoStart $itemAuto.Checked })

$menu.Items.Add("-") | Out-Null

$itemExit = $menu.Items.Add("Thoát NexDesk Agent")
$itemExit.Add_Click({
    try {
        if ($agentProc -and !$agentProc.HasExited) {
            Stop-Process -Id $agentProc.Id -Force -ErrorAction SilentlyContinue
        }
    } catch {}
    $notify.Visible = $false
    $notify.Dispose()
    [System.Windows.Forms.Application]::Exit()
})

$notify.ContextMenuStrip = $menu
$notify.Add_DoubleClick({ Start-Process "http://localhost:8765" })
$notify.ShowBalloonTip(3000, "NexDesk IoT đã khởi động", "Đang chạy ẩn ở khay hệ thống (http://localhost:8765)", [System.Windows.Forms.ToolTipIcon]::Info)

[System.Windows.Forms.Application]::Run()
