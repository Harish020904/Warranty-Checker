$ErrorActionPreference = "Stop"

$repo = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$msiPath = Join-Path $repo "releases\BulkWarrantyChecker-0.1.0.msi"
$exeSetupPath = Join-Path $repo "releases\BulkWarrantyChecker-0.1.0-Setup.exe"
$logsDir = Join-Path $repo "installer\qa_logs"
$sourceDir = Join-Path $repo "installer\qa_source"
$appDir = "C:\Program Files\Bulk Warranty Checker"
$smDir = "C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Bulk Warranty Checker"
$smLnk = Join-Path $smDir "Bulk Warranty Checker.lnk"
$deskLnk = "C:\Users\Public\Desktop\Bulk Warranty Checker.lnk"
$userDataDir = Join-Path $env:LOCALAPPDATA "Bulk Warranty Checker"

Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $logsDir, $sourceDir
New-Item -ItemType Directory -Force -Path $logsDir, $sourceDir | Out-Null

# Read ProductCode dynamically from MSI
$inst = New-Object -ComObject WindowsInstaller.Installer
$db = $inst.OpenDatabase($msiPath, 0)
$view = $db.OpenView("SELECT Value FROM Property WHERE Property='ProductCode'")
$view.Execute()
$productCode = $view.Fetch().StringData(1)
$view = $null
$db = $null
$inst = $null
[GC]::Collect()
Write-Output "MSI ProductCode=$productCode"

function Assert-True($cond, $msg) {
    if (-not $cond) { throw "ASSERTION FAILED: $msg" }
}

# Clean up any leftover previous test install if present
if (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$productCode" -ErrorAction SilentlyContinue) {
    Start-Process msiexec.exe -ArgumentList @("/x", $productCode, "/qn") -Wait | Out-Null
}
$innoUnins = Join-Path $appDir "unins000.exe"
if (Test-Path $innoUnins) {
    Start-Process $innoUnins -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") -Wait | Out-Null
}

# --- PART 1: MSI QA ---
Write-Output "`n=== PART 1: MSI Install / Repair / Launch / Uninstall ==="
$qaMsi = Join-Path $sourceDir (Split-Path $msiPath -Leaf)
Copy-Item -Force $msiPath $qaMsi

$msiInstLog = Join-Path $logsDir "msi_install.log"
$p = Start-Process msiexec.exe -ArgumentList @("/i", "`"$qaMsi`"", "/qn", "/l*v", "`"$msiInstLog`"") -Wait -PassThru
Write-Output "MSI Install ExitCode=$($p.ExitCode)"
Assert-True ($p.ExitCode -eq 0) "MSI install failed with $($p.ExitCode)"
$rv3 = Select-String -Path $msiInstLog -Pattern "Return value 3" -SimpleMatch
Assert-True ($rv3.Count -eq 0) "MSI install log had $($rv3.Count) 'Return value 3' hits"

Assert-True (Test-Path (Join-Path $appDir "WarrantyChecker.exe")) "MSI did not install WarrantyChecker.exe"
Assert-True (Test-Path $smLnk) "MSI Start Menu shortcut missing"
Assert-True (Test-Path $deskLnk) "MSI Desktop shortcut missing"
$arpMsi = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$productCode" -ErrorAction SilentlyContinue
Assert-True ($null -ne $arpMsi) "MSI ARP registry entry missing"
Write-Output "MSI Install verified: files, shortcuts, ARP DisplayName=$($arpMsi.DisplayName)"

# Repair: delete KeyPath WarrantyChecker.exe and restore via msiexec /fpecmsu
Remove-Item -Force (Join-Path $appDir "WarrantyChecker.exe")
Assert-True (-not (Test-Path (Join-Path $appDir "WarrantyChecker.exe"))) "Failed to delete KeyPath exe before repair test"

$msiRepairLog = Join-Path $logsDir "msi_repair.log"
$p = Start-Process msiexec.exe -ArgumentList @("/fpecmsu", $productCode, "/qn", "/l*v", "`"$msiRepairLog`"") -Wait -PassThru
Write-Output "MSI Repair ExitCode=$($p.ExitCode)"
Assert-True ($p.ExitCode -eq 0) "MSI repair failed with $($p.ExitCode)"
$rv3 = Select-String -Path $msiRepairLog -Pattern "Return value 3" -SimpleMatch
Assert-True ($rv3.Count -eq 0) "MSI repair log had $($rv3.Count) 'Return value 3' hits"
Assert-True (Test-Path (Join-Path $appDir "WarrantyChecker.exe")) "MSI repair did not restore WarrantyChecker.exe"
Write-Output "MSI Repair verified: WarrantyChecker.exe restored"

# Launch MSI-installed app and verify per-user LocalAppData log (NOT Program Files)
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $userDataDir
$appProc = Start-Process (Join-Path $appDir "WarrantyChecker.exe") -PassThru
Start-Sleep -Seconds 4
$alive = -not $appProc.HasExited
if ($alive) { Stop-Process -Id $appProc.Id -Force }
Assert-True $alive "MSI-installed WarrantyChecker.exe exited prematurely"
Assert-True (-not (Test-Path (Join-Path $appDir "warranty_checker.log"))) "Log written inside Program Files!"
Assert-True (Test-Path (Join-Path $userDataDir "warranty_checker.log")) "Log NOT created in LocalAppData"
Write-Output "MSI Runtime verified: alive=True, log at $userDataDir\warranty_checker.log"

# Uninstall WITHOUT source media present
Remove-Item -Recurse -Force $sourceDir
$msiUninstLog = Join-Path $logsDir "msi_uninstall.log"
$p = Start-Process msiexec.exe -ArgumentList @("/x", $productCode, "/qn", "/l*v", "`"$msiUninstLog`"") -Wait -PassThru
Write-Output "MSI Uninstall ExitCode=$($p.ExitCode)"
Assert-True ($p.ExitCode -eq 0) "MSI uninstall failed with $($p.ExitCode)"
$rv3 = Select-String -Path $msiUninstLog -Pattern "Return value 3" -SimpleMatch
Assert-True ($rv3.Count -eq 0) "MSI uninstall log had $($rv3.Count) 'Return value 3' hits"
Assert-True (-not (Test-Path $appDir)) "MSI uninstall left $appDir behind"
Assert-True (-not (Test-Path $smLnk)) "MSI uninstall left Start Menu shortcut behind"
Assert-True (-not (Test-Path $deskLnk)) "MSI uninstall left Desktop shortcut behind"
$arpMsiAfter = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$productCode" -ErrorAction SilentlyContinue
Assert-True ($null -eq $arpMsiAfter) "MSI uninstall left ARP entry behind"
Write-Output "MSI Clean Uninstall verified"

# --- PART 2: EXE Setup QA ---
Write-Output "`n=== PART 2: EXE Setup Install / Launch / Uninstall ==="
$exeInstLog = Join-Path $logsDir "exe_install.log"
$p = Start-Process -FilePath $exeSetupPath -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/TASKS=desktopicon", "/LOG=`"$exeInstLog`"") -Wait -PassThru
Write-Output "EXE Setup ExitCode=$($p.ExitCode)"
Assert-True ($p.ExitCode -eq 0) "EXE Setup failed with $($p.ExitCode)"
Assert-True (Test-Path (Join-Path $appDir "WarrantyChecker.exe")) "EXE Setup did not install WarrantyChecker.exe"
Assert-True (Test-Path (Join-Path $appDir "unins000.exe")) "EXE Setup uninstaller missing"
Assert-True (Test-Path $smLnk) "EXE Start Menu shortcut missing"
Assert-True (Test-Path $deskLnk) "EXE Desktop shortcut missing"

Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $userDataDir
$appProc = Start-Process (Join-Path $appDir "WarrantyChecker.exe") -PassThru
Start-Sleep -Seconds 4
$alive = -not $appProc.HasExited
if ($alive) { Stop-Process -Id $appProc.Id -Force }
Assert-True $alive "EXE-installed WarrantyChecker.exe exited prematurely"
Assert-True (-not (Test-Path (Join-Path $appDir "warranty_checker.log"))) "EXE install wrote log inside Program Files!"
Assert-True (Test-Path (Join-Path $userDataDir "warranty_checker.log")) "EXE install log NOT created in LocalAppData"
Write-Output "EXE Runtime verified: alive=True, log at $userDataDir\warranty_checker.log"

$exeUninstLog = Join-Path $logsDir "exe_uninstall.log"
$p = Start-Process -FilePath (Join-Path $appDir "unins000.exe") -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$exeUninstLog`"") -Wait -PassThru
Write-Output "EXE Uninstall ExitCode=$($p.ExitCode)"
Assert-True ($p.ExitCode -eq 0) "EXE Uninstall failed with $($p.ExitCode)"
for ($i = 0; $i -lt 10 -and (Test-Path $appDir); $i++) { Start-Sleep -Milliseconds 500 }
Assert-True (-not (Test-Path $appDir)) "EXE uninstall left $appDir behind"
Assert-True (-not (Test-Path $smLnk)) "EXE uninstall left Start Menu shortcut behind"
Assert-True (-not (Test-Path $deskLnk)) "EXE uninstall left Desktop shortcut behind"
Write-Output "EXE Clean Uninstall verified"

Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $userDataDir
Write-Output "`nALL MSI AND EXE QA CHECKS PASSED."
