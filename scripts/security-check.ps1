<#
.SYNOPSIS
    Executable fail-closed security verification runner for Bulk Warranty Checker.

.DESCRIPTION
    Implements every check defined in checks.md against requirements.md and
    security/config.json, writing machine-readable and human-readable reports
    to security/evidence/<version>/.

    Rules:
    - Never swallow exceptions: caught errors produce FAIL with message.
    - Never mark unrun checks PASS: missing tools/prereqs produce NOT RUN.
    - NOT RUN counts as FAIL for release gating.
    - MANUAL never auto-passes.
    - Exit code 0 ONLY if all applicable Tier 1 checks are PASS (and when -Tier 2,
      no unwaived Tier 2 FAIL/NOT RUN). Otherwise exit 1.
#>
[CmdletBinding()]
param(
    [string]$Version = "0.1.0",
    [string]$ArtifactDir = "releases",
    [ValidateSet('1', '2', 'all')]
    [string]$Tier = "all"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# ---------------------------------------------------------------------------
# Workspace & Context Setup
# ---------------------------------------------------------------------------
$Script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Script:EvidenceRelDir = "security/evidence/$Version"
$Script:EvidenceDir = Join-Path $Script:RepoRoot ($Script:EvidenceRelDir -replace '/', '\')
New-Item -ItemType Directory -Force -Path $Script:EvidenceDir | Out-Null

$Script:ConfigPath = Join-Path $Script:RepoRoot "security\config.json"
$Script:WaiversPath = Join-Path $Script:RepoRoot "security\waivers.md"
$Script:ProductFactsPath = Join-Path $Script:RepoRoot "security\product-facts.md"
$Script:DefaultWorkflowRel = ".github/workflows/security.yml"

$Script:ArtifactDirFull = if ([System.IO.Path]::IsPathRooted($ArtifactDir)) {
    $ArtifactDir
} else {
    Join-Path $Script:RepoRoot $ArtifactDir
}

$Script:Config = $null
$Script:ConfigError = $null
if (Test-Path $Script:ConfigPath) {
    try {
        $Script:Config = Get-Content -Path $Script:ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        $Script:ConfigError = "Failed to parse security/config.json: $($_.Exception.Message)"
    }
} else {
    $Script:ConfigError = "Missing security/config.json"
}

$Script:PeCheckCache = $null
$Script:WorkflowCache = $null

# ---------------------------------------------------------------------------
# Utility Helpers
# ---------------------------------------------------------------------------
function Get-JsonProp {
    param(
        [object]$Object,
        [Parameter(Mandatory = $true)][string]$Name,
        [object]$Default = $null
    )
    if ($null -eq $Object) { return $Default }
    $prop = $Object.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $Default }
    return $prop.Value
}

function Get-RepoRelativePath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return "" }
    try {
        $full = (Resolve-Path $Path -ErrorAction Stop).Path
        $rootWithSep = $Script:RepoRoot.TrimEnd('\') + '\'
        if ($full.StartsWith($rootWithSep, [System.StringComparison]::OrdinalIgnoreCase)) {
            return ($full.Substring($rootWithSep.Length) -replace '\\', '/')
        }
        return ($full -replace '\\', '/')
    } catch {
        return ($Path -replace '\\', '/')
    }
}

function Invoke-ExternalCommand {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$ArgumentList = @()
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $outputLines = & $FilePath @ArgumentList 2>&1 | ForEach-Object { $_.ToString() }
        $exitCode = if ($null -ne $LASTEXITCODE) { [int]$LASTEXITCODE } else { 0 }
        return [pscustomobject]@{
            ExitCode = $exitCode
            Output   = ($outputLines -join "`n")
        }
    } finally {
        $ErrorActionPreference = $prevPref
    }
}

function Find-SecurityTool {
    param([Parameter(Mandatory = $true)][string]$Name)

    $cmd = Get-Command -Name $Name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and (Test-Path $cmd.Source)) {
        return $cmd.Source
    }

    $candidates = @()
    switch ($Name.ToLowerInvariant()) {
        "signtool" {
            $candidates += Get-ChildItem "C:\Program Files (x86)\Windows Kits\*\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue
            $candidates += Get-ChildItem "C:\Program Files\Windows Kits\*\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue
        }
        "msival2" {
            $candidates += Get-ChildItem "C:\Program Files (x86)\Windows Kits\*\bin\*\x86\msival2.exe" -ErrorAction SilentlyContinue
            $candidates += Get-ChildItem "C:\Program Files (x86)\Windows Kits\*\bin\*\x64\msival2.exe" -ErrorAction SilentlyContinue
            $candidates += Get-ChildItem "C:\Program Files (x86)\Microsoft SDKs\Windows\*\Bin\msival2.exe" -ErrorAction SilentlyContinue
        }
        "mpcmdrun" {
            $candidates += Get-Item "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" -ErrorAction SilentlyContinue
        }
        default {
            $exeName = if ($Name -match '\.exe$') { $Name } else { "$Name.exe" }
            $dirs = @(
                "$env:LOCALAPPDATA\Programs",
                "$env:USERPROFILE\.dotnet\tools",
                "$env:ProgramFiles\$Name",
                "${env:ProgramFiles(x86)}\$Name",
                "C:\ProgramData\chocolatey\bin",
                "$env:USERPROFILE\scoop\shims"
            )
            $pyCmd = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($pyCmd -and $pyCmd.Source) {
                $dirs += (Join-Path (Split-Path $pyCmd.Source -Parent) "Scripts")
            }
            foreach ($d in $dirs) {
                if ($d -and (Test-Path $d)) {
                    $p1 = Join-Path $d $exeName
                    if (Test-Path $p1) { $candidates += Get-Item $p1 }
                    $p2 = Join-Path $d $Name
                    if (Test-Path $p2) { $candidates += Get-Item $p2 }
                }
            }
        }
    }

    $first = $candidates | Sort-Object FullName -Descending | Select-Object -First 1
    if ($first) { return $first.FullName }
    return $null
}

function Find-DariceCub {
    $candidates = @()
    $candidates += Get-ChildItem "C:\Program Files (x86)\Windows Kits\*\bin\*\*\darice.cub" -ErrorAction SilentlyContinue
    $candidates += Get-ChildItem "C:\Program Files (x86)\Microsoft SDKs\Windows\*\Bin\darice.cub" -ErrorAction SilentlyContinue
    $first = $candidates | Sort-Object FullName -Descending | Select-Object -First 1
    if ($first) { return $first.FullName }
    return $null
}

function Get-ConfiguredArtifacts {
    $list = New-Object System.Collections.Generic.List[string]
    if ($Script:Config -and $Script:Config.artifacts) {
        foreach ($rel in $Script:Config.artifacts) {
            $relStr = [string]$rel
            $candidate = if ([System.IO.Path]::IsPathRooted($relStr)) {
                $relStr
            } elseif ($relStr -like "releases/*" -or $relStr -like "releases\*") {
                $leaf = Split-Path $relStr -Leaf
                Join-Path $Script:ArtifactDirFull $leaf
            } else {
                Join-Path $Script:RepoRoot ($relStr -replace '/', '\')
            }
            if (-not $list.Contains($candidate)) {
                $list.Add($candidate)
            }
        }
    } elseif (Test-Path $Script:ArtifactDirFull) {
        Get-ChildItem -Path $Script:ArtifactDirFull -File | ForEach-Object {
            $list.Add($_.FullName)
        }
    }
    return $list.ToArray()
}

function Get-SignableArtifacts {
    $signableExts = @('.exe', '.msi', '.dll', '.sys', '.cab', '.msix', '.ps1')
    $all = Get-ConfiguredArtifacts
    return @($all | Where-Object {
        $ext = [System.IO.Path]::GetExtension($_).ToLowerInvariant()
        $signableExts -contains $ext
    })
}

function Get-ActiveWaivers {
    $waivers = @()
    if (-not (Test-Path $Script:WaiversPath)) {
        return $waivers
    }
    $lines = Get-Content -Path $Script:WaiversPath -Encoding UTF8
    $inActive = $false
    $today = (Get-Date).Date
    foreach ($line in $lines) {
        if ($line -match '^##\s+Active Waivers') {
            $inActive = $true
            continue
        }
        if ($inActive -and $line -match '^##\s+') {
            break
        }
        if (-not $inActive) { continue }
        if ($line -notmatch '^\|') { continue }
        if ($line -match '^\|\s*Check ID\s*\|' -or $line -match '^\|\s*---') { continue }

        $cols = $line.Trim('|') -split '\|' | ForEach-Object { $_.Trim() }
        if ($cols.Count -lt 8) { continue }
        $checkId = $cols[0]
        if ([string]::IsNullOrWhiteSpace($checkId) -or $checkId -notmatch '^CHK-') { continue }
        $tierVal = 0
        [void][int]::TryParse($cols[2], [ref]$tierVal)
        $expiresStr = $cols[7]
        $isExpired = $true
        $parsedDate = [datetime]::MinValue
        if ([datetime]::TryParseExact($expiresStr, 'yyyy-MM-dd', [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::None, [ref]$parsedDate)) {
            $isExpired = ($parsedDate.Date -lt $today)
        }
        $waivers += [pscustomobject]@{
            CheckId    = $checkId
            ReqId      = $cols[1]
            Tier       = $tierVal
            Owner      = $cols[3]
            Reason     = $cols[4]
            Mitigation = $cols[5]
            Approved   = $cols[6]
            Expires    = $expiresStr
            IsExpired  = $isExpired
        }
    }
    return $waivers
}

function Get-WorkflowAnalysis {
    if ($null -ne $Script:WorkflowCache) {
        return $Script:WorkflowCache
    }
    $wfRel = if ($Script:Config -and $Script:Config.ci -and $Script:Config.ci.workflow) {
        [string]$Script:Config.ci.workflow
    } else {
        $Script:DefaultWorkflowRel
    }
    $wfPath = Join-Path $Script:RepoRoot ($wfRel -replace '/', '\')
    if (-not (Test-Path $wfPath)) {
        $Script:WorkflowCache = [pscustomobject]@{
            Exists = $false
            Path   = $wfPath
            Rel    = $wfRel
        }
        return $Script:WorkflowCache
    }

    $raw = Get-Content -Path $wfPath -Raw -Encoding UTF8
    $lines = $raw -split "`r?`n"

    $hasPushTags = $false
    $hasWorkflowDispatch = $false
    $usesEntries = @()
    $floatingInstalls = @()
    $jobs = @{}
    $inJobs = $false
    $currentJob = $null

    foreach ($line in $lines) {
        if ($line -match '^\s*#') { continue }
        if ($line -match '^\s*workflow_dispatch\s*:') { $hasWorkflowDispatch = $true }
        if ($line -match '^\s*tags\s*:') { $hasPushTags = $true }

        if ($line -match '^\s*-?\s*uses\s*:\s*([^\s#]+)') {
            $ref = $matches[1].Trim("'`"")
            $isPinned = ($ref -match '@[0-9a-fA-F]{40}$') -or ($ref -match '^\./')
            $usesEntries += [pscustomobject]@{ Ref = $ref; Pinned = $isPinned }
        }
        if ($line -match 'pip\s+install\s+([^\r\n]+)') {
            $pipArgs = $matches[1].Trim()
            if ($pipArgs -notmatch '(-r\s+\S+|==|@|\-\-version)') {
                $floatingInstalls += $pipArgs
            }
        }

        if ($line -match '^jobs\s*:') {
            $inJobs = $true
            $currentJob = $null
            continue
        }
        if ($inJobs -and $line -match '^[^\s]') {
            $inJobs = $false
            $currentJob = $null
        }
        if ($inJobs -and $line -match '^  ([A-Za-z0-9_-]+)\s*:') {
            $currentJob = $matches[1]
            $jobs[$currentJob] = [pscustomobject]@{
                Name         = $currentJob
                RunsOn       = ""
                IfExpr       = ""
                Environment  = ""
                Needs        = @()
                RawLines     = New-Object System.Collections.Generic.List[string]
            }
            continue
        }
        if ($inJobs -and $currentJob) {
            $jobObj = $jobs[$currentJob]
            $jobObj.RawLines.Add($line)
            if ($line -match '^\s+runs-on\s*:\s*([^\s#]+)') {
                $jobObj.RunsOn = $matches[1].Trim("'`"")
            }
            if ($line -match '^\s+if\s*:\s*(.+)$') {
                $jobObj.IfExpr = $matches[1].Trim()
            }
            if ($line -match '^\s+environment\s*:\s*([^\s#]+)') {
                $jobObj.Environment = $matches[1].Trim("'`"")
            }
            if ($line -match '^\s+needs\s*:\s*\[([^\]]+)\]') {
                $jobObj.Needs += ($matches[1] -split ',' | ForEach-Object { $_.Trim().Trim("'`"") } | Where-Object { $_ })
            } elseif ($line -match '^\s+needs\s*:\s*([A-Za-z0-9_-]+)\s*$') {
                $jobObj.Needs += $matches[1]
            } elseif ($line -match '^\s+-\s+([A-Za-z0-9_-]+)\s*$' -and $jobObj.RawLines.Count -ge 2 -and $jobObj.RawLines[$jobObj.RawLines.Count - 2] -match '^\s+needs\s*:') {
                $jobObj.Needs += $matches[1]
            }
        }
    }

    # Handle multiline YAML `needs:` list items
    foreach ($k in $jobs.Keys) {
        $jobObj = $jobs[$k]
        $inNeeds = $false
        $needsList = New-Object System.Collections.Generic.List[string]
        foreach ($n in $jobObj.Needs) { if (-not $needsList.Contains($n)) { $needsList.Add($n) } }
        foreach ($jl in $jobObj.RawLines) {
            if ($jl -match '^    needs\s*:\s*$') {
                $inNeeds = $true
                continue
            }
            if ($inNeeds) {
                if ($jl -match '^\s+-\s+([A-Za-z0-9_-]+)') {
                    $dep = $matches[1]
                    if (-not $needsList.Contains($dep)) { $needsList.Add($dep) }
                } elseif ($jl -match '^    [A-Za-z0-9_-]+\s*:') {
                    $inNeeds = $false
                }
            }
        }
        $jobObj.Needs = $needsList.ToArray()
    }

    $Script:WorkflowCache = [pscustomobject]@{
        Exists              = $true
        Path                = $wfPath
        Rel                 = $wfRel
        Raw                 = $raw
        HasPushTags         = $hasPushTags
        HasWorkflowDispatch = $hasWorkflowDispatch
        Uses                = $usesEntries
        FloatingInstalls    = $floatingInstalls
        Jobs                = $jobs
    }
    return $Script:WorkflowCache
}

function Get-PeCheckResult {
    if ($null -ne $Script:PeCheckCache) {
        return $Script:PeCheckCache
    }
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $pyCmd) {
        $Script:PeCheckCache = [pscustomobject]@{
            Available = $false
            Error     = "python not found in PATH"
            Data      = $null
        }
        return $Script:PeCheckCache
    }

    $peScript = Join-Path $PSScriptRoot "pe_check.py"
    $outJson = Join-Path $Script:EvidenceDir "pe-check.json"
    $argsList = @($peScript, "--repo-root", $Script:RepoRoot, "--output", $outJson)

    $setupExe = Get-ConfiguredArtifacts | Where-Object { $_ -like "*-Setup.exe" } | Select-Object -First 1
    if ($setupExe) {
        $argsList += @("--setup-exe", $setupExe)
    }

    $res = Invoke-ExternalCommand -FilePath $pyCmd.Source -ArgumentList $argsList
    if (-not (Test-Path $outJson)) {
        $Script:PeCheckCache = [pscustomobject]@{
            Available = $false
            Error     = "pe_check.py did not produce $outJson (exit $($res.ExitCode)): $($res.Output)"
            Data      = $null
        }
        return $Script:PeCheckCache
    }

    $parsed = Get-Content -Path $outJson -Raw -Encoding UTF8 | ConvertFrom-Json
    $Script:PeCheckCache = [pscustomobject]@{
        Available    = $true
        ExitCode     = $res.ExitCode
        EvidenceFile = "$($Script:EvidenceRelDir)/pe-check.json"
        Data         = $parsed
    }
    return $Script:PeCheckCache
}

function New-CheckResult {
    param(
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][string]$Req,
        [Parameter(Mandatory = $true)][int]$Tier,
        [Parameter(Mandatory = $true)][ValidateSet('PASS', 'FAIL', 'NOT RUN', 'MANUAL', 'N/A')][string]$Status,
        [string]$Evidence = "",
        [string]$Notes = ""
    )
    return [ordered]@{
        id       = $Id
        req      = $Req
        tier     = $Tier
        status   = $Status
        evidence = $Evidence
        notes    = $Notes
    }
}

function Invoke-SecurityCheck {
    param(
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][string]$Req,
        [Parameter(Mandatory = $true)][int]$Tier,
        [Parameter(Mandatory = $true)][scriptblock]$Body
    )
    try {
        $res = & $Body
        if ($null -eq $res) {
            return (New-CheckResult -Id $Id -Req $Req -Tier $Tier -Status 'FAIL' -Notes "Check function returned null")
        }
        return $res
    } catch {
        return (New-CheckResult -Id $Id -Req $Req -Tier $Tier -Status 'FAIL' -Notes "Exception: $($_.Exception.Message)")
    }
}

# ---------------------------------------------------------------------------
# 2.1 Signing Checks (CHK-SIGN-01..07)
# ---------------------------------------------------------------------------
function Test-ChkSign01 {
    $artifacts = Get-SignableArtifacts
    if ($artifacts.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-SIGN-01' -Req 'SIGN-01' -Tier 1 -Status 'FAIL' -Notes 'No signable artifacts found in config/ArtifactDir')
    }
    $signtool = Find-SecurityTool -Name 'signtool'
    $failures = @()
    $missingFiles = @()
    $notRunReason = $null

    foreach ($f in $artifacts) {
        $rel = Get-RepoRelativePath $f
        if (-not (Test-Path $f)) {
            $missingFiles += $rel
            continue
        }
        $sig = Get-AuthenticodeSignature -FilePath $f
        if ($sig.Status -ne 'Valid') {
            $failures += "${rel}: Authenticode Status=$($sig.Status)"
            continue
        }
        if ($signtool) {
            $stRes = Invoke-ExternalCommand -FilePath $signtool -ArgumentList @('verify', '/pa', '/v', '/all', $f)
            if ($stRes.ExitCode -ne 0) {
                $failures += "${rel}: signtool exit $($stRes.ExitCode)"
            } elseif ($stRes.Output -notmatch '(?i)Hash of file \(sha(256|384|512)\)') {
                $failures += "${rel}: digest algorithm is not SHA-256 or stronger"
            }
        } else {
            $notRunReason = "signtool.exe not found (Windows SDK) to verify /pa /v /all SHA-256 digest"
        }
    }

    if ($missingFiles.Count -gt 0) {
        $failures += "Missing files: $($missingFiles -join ', ')"
    }
    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SIGN-01' -Req 'SIGN-01' -Tier 1 -Status 'FAIL' -Evidence (Get-RepoRelativePath $Script:ConfigPath) -Notes ($failures -join '; '))
    }
    if ($notRunReason) {
        return (New-CheckResult -Id 'CHK-SIGN-01' -Req 'SIGN-01' -Tier 1 -Status 'NOT RUN' -Notes $notRunReason)
    }
    return (New-CheckResult -Id 'CHK-SIGN-01' -Req 'SIGN-01' -Tier 1 -Status 'PASS' -Notes "All $($artifacts.Count) signable artifact(s) have valid SHA-256+ Authenticode signatures")
}

function Test-ChkSign02 {
    $artifacts = Get-SignableArtifacts
    if ($artifacts.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-SIGN-02' -Req 'SIGN-02' -Tier 1 -Status 'FAIL' -Notes 'No signable artifacts found')
    }
    $signtool = Find-SecurityTool -Name 'signtool'
    $failures = @()
    $needSigntool = $false

    foreach ($f in $artifacts) {
        $rel = Get-RepoRelativePath $f
        if (-not (Test-Path $f)) {
            $failures += "${rel}: missing"
            continue
        }
        $sig = Get-AuthenticodeSignature -FilePath $f
        if ($null -eq $sig.TimeStamperCertificate) {
            $failures += "${rel}: no RFC 3161 TimeStamperCertificate ($($sig.Status))"
            continue
        }
        if ($signtool) {
            $stRes = Invoke-ExternalCommand -FilePath $signtool -ArgumentList @('verify', '/pa', '/tw', $f)
            if ($stRes.ExitCode -ne 0) {
                $failures += "${rel}: signtool /tw exit $($stRes.ExitCode)"
            }
        } else {
            $needSigntool = $true
        }
    }

    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SIGN-02' -Req 'SIGN-02' -Tier 1 -Status 'FAIL' -Notes ($failures -join '; '))
    }
    if ($needSigntool) {
        return (New-CheckResult -Id 'CHK-SIGN-02' -Req 'SIGN-02' -Tier 1 -Status 'NOT RUN' -Notes 'signtool.exe not found to verify /pa /tw timestamp')
    }
    return (New-CheckResult -Id 'CHK-SIGN-02' -Req 'SIGN-02' -Tier 1 -Status 'PASS' -Notes "All $($artifacts.Count) signable artifact(s) have valid RFC 3161 timestamps")
}

function Test-ChkSign03 {
    $publisher = if ($Script:Config -and $Script:Config.publisher) { [string]$Script:Config.publisher } else { "UNKNOWN" }
    $artifacts = Get-SignableArtifacts
    $failures = @()
    if ([string]::IsNullOrWhiteSpace($publisher) -or $publisher -match '^(UNKNOWN|TBD)$') {
        $failures += "security/config.json publisher is '$publisher' (legal publisher name not configured)"
    }

    foreach ($f in $artifacts) {
        $rel = Get-RepoRelativePath $f
        if (-not (Test-Path $f)) {
            $failures += "${rel}: missing"
            continue
        }
        $sig = Get-AuthenticodeSignature -FilePath $f
        $cert = $sig.SignerCertificate
        if ($null -eq $cert) {
            $failures += "${rel}: no SignerCertificate ($($sig.Status))"
            continue
        }
        $chain = [System.Security.Cryptography.X509Certificates.X509Chain]::new()
        try {
            $built = $chain.Build($cert)
            if (-not $built) {
                $statusFlags = ($chain.ChainStatus | ForEach-Object { $_.Status.ToString() }) -join ','
                $failures += "${rel}: X509Chain failed ($statusFlags)"
            }
            if ($publisher -notmatch '^(UNKNOWN|TBD)$' -and $cert.Subject -notmatch [regex]::Escape($publisher)) {
                $failures += "${rel}: Subject '$($cert.Subject)' does not match expected publisher '$publisher'"
            }
        } finally {
            $chain.Dispose()
        }
    }

    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SIGN-03' -Req 'SIGN-03' -Tier 1 -Status 'FAIL' -Evidence (Get-RepoRelativePath $Script:ConfigPath) -Notes ($failures -join '; '))
    }
    return (New-CheckResult -Id 'CHK-SIGN-03' -Req 'SIGN-03' -Tier 1 -Status 'PASS' -Notes "All certificates chain to trusted root and match publisher '$publisher'")
}

function Test-ChkSign04 {
    $excludedDirs = @('.git', 'dist', 'build', 'releases', 'security\evidence', '__pycache__', 'Books', '.pytest_cache', 'installer\build', 'installer\qa_logs')
    $keyFiles = @()
    $keyPatternHits = @()

    $allFiles = Get-ChildItem -Path $Script:RepoRoot -Recurse -File -ErrorAction SilentlyContinue | Where-Object {
        $full = $_.FullName
        $skip = $false
        foreach ($ex in $excludedDirs) {
            if ($full -like "*\$ex\*" -or $full -like "*\$ex") { $skip = $true; break }
        }
        -not $skip
    }

    $privKeyRegex = '-----BEGIN\s+(RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----'
    foreach ($file in $allFiles) {
        $ext = $file.Extension.ToLowerInvariant()
        $rel = Get-RepoRelativePath $file.FullName
        if ($ext -in @('.pfx', '.p12', '.snk', '.key')) {
            $keyFiles += $rel
            continue
        }
        if ($rel -eq 'scripts/security-check.ps1') { continue }
        if ($ext -in @('.py', '.ps1', '.yml', '.yaml', '.json', '.txt', '.md', '.wxs', '.iss', '.pem', '.env', '.cfg', '.ini')) {
            $hits = Select-String -Path $file.FullName -Pattern $privKeyRegex -ErrorAction SilentlyContinue
            if ($hits) {
                $keyPatternHits += "${rel}:$($hits[0].LineNumber)"
            }
        }
    }

    # Scan workflow specifically for .pfx / .p12 / PRIVATE KEY references in steps
    $wf = Get-WorkflowAnalysis
    if ($wf.Exists) {
        $wfLines = @(Get-Content -Path $wf.Path -Encoding UTF8)
        for ($i = 0; $i -lt $wfLines.Count; $i++) {
            $ln = $wfLines[$i]
            if ($ln -match '^\s*#') { continue }
            if ($ln -match '\.(pfx|p12)\b') {
                $keyPatternHits += "$($wf.Rel):$($i+1) references .pfx/.p12"
            }
        }
    }

    if ($keyFiles.Count -gt 0 -or $keyPatternHits.Count -gt 0) {
        $allHits = ($keyFiles + $keyPatternHits) -join '; '
        return (New-CheckResult -Id 'CHK-SIGN-04' -Req 'SIGN-04' -Tier 1 -Status 'FAIL' -Notes "Key material reference found: $allHits")
    }

    if (-not $wf.Exists) {
        return (New-CheckResult -Id 'CHK-SIGN-04' -Req 'SIGN-04' -Tier 1 -Status 'MANUAL' -Notes 'No key material in repo; CI workflow missing so HSM/cloud custody cannot be verified')
    }

    $nonCommentWf = (($wf.Raw -split "`r?`n") | Where-Object { $_ -notmatch '^\s*#' }) -join "`n"
    $hasApprovedAction = ($nonCommentWf -match '(?i)(uses:\s*(azure/trusted-signing-action|digicert|aws-actions|signpath)|signtool\.exe\s+sign\s+.*(/fd|/tr))')
    $hasPlaceholder = ($wf.Raw -match '(?i)(TBD|TODO|placeholder|not yet configured|not configured yet|SIGNING_NOT_CONFIGURED)')
    if ($hasApprovedAction -and -not $hasPlaceholder) {
        return (New-CheckResult -Id 'CHK-SIGN-04' -Req 'SIGN-04' -Tier 1 -Status 'PASS' -Evidence $wf.Rel -Notes 'No key material in repo; CI uses approved cloud/HSM signing action')
    }
    return (New-CheckResult -Id 'CHK-SIGN-04' -Req 'SIGN-04' -Tier 1 -Status 'MANUAL' -Evidence $wf.Rel -Notes 'No .pfx/.p12/PRIVATE KEY in repo or workflows; release signing HSM/cloud custody is placeholder/TBD and requires custody proof')
}

function Test-ChkSign05 {
    $wf = Get-WorkflowAnalysis
    if (-not $wf.Exists) {
        return (New-CheckResult -Id 'CHK-SIGN-05' -Req 'SIGN-05' -Tier 1 -Status 'FAIL' -Notes "Workflow file not found: $($wf.Rel)")
    }
    $signJob = $null
    foreach ($k in $wf.Jobs.Keys) {
        if ($k -match '(?i)sign') {
            $signJob = $wf.Jobs[$k]
            break
        }
    }
    if ($null -eq $signJob) {
        return (New-CheckResult -Id 'CHK-SIGN-05' -Req 'SIGN-05' -Tier 1 -Status 'FAIL' -Evidence $wf.Rel -Notes 'No signing job found in workflow')
    }

    $missing = @()
    $tagGated = ($signJob.IfExpr -match "refs/tags/") -or ($wf.HasPushTags -and $signJob.IfExpr -match "tag")
    if (-not $tagGated) {
        $missing += "signing job '$($signJob.Name)' is not gated to release tags"
    }
    $otherJobs = @($wf.Jobs.Keys | Where-Object { $_ -ne $signJob.Name })
    $missingNeeds = @($otherJobs | Where-Object { $signJob.Needs -notcontains $_ })
    if ($otherJobs.Count -eq 0 -or $missingNeeds.Count -gt 0) {
        $missing += "signing job needs [$($signJob.Needs -join ', ')] missing upstream job(s): $($missingNeeds -join ', ')"
    }
    if ([string]::IsNullOrWhiteSpace($signJob.Environment)) {
        $missing += "signing job '$($signJob.Name)' has no protected environment"
    }

    if ($missing.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SIGN-05' -Req 'SIGN-05' -Tier 1 -Status 'FAIL' -Evidence $wf.Rel -Notes ($missing -join '; '))
    }
    return (New-CheckResult -Id 'CHK-SIGN-05' -Req 'SIGN-05' -Tier 1 -Status 'PASS' -Evidence $wf.Rel -Notes "Job '$($signJob.Name)' is tag-gated, depends on [$($signJob.Needs -join ', ')], and targets environment '$($signJob.Environment)'")
}

function Test-ChkSign06 {
    $artifacts = Get-SignableArtifacts
    $msiFiles = @($artifacts | Where-Object { $_ -like "*.msi" })
    $setupFiles = @($artifacts | Where-Object { $_ -like "*-Setup.exe" })
    $failures = @()

    foreach ($inst in ($msiFiles + $setupFiles)) {
        $rel = Get-RepoRelativePath $inst
        if (-not (Test-Path $inst)) {
            $failures += "${rel}: missing"
            continue
        }
        $sig = Get-AuthenticodeSignature -FilePath $inst
        if ($sig.Status -ne 'Valid') {
            $failures += "${rel}: installer signature Status=$($sig.Status)"
        }
    }

    # Check unpacked dist/WarrantyChecker PEs that feed both MSI and Setup.exe
    $distDir = Join-Path $Script:RepoRoot "dist\WarrantyChecker"
    if (Test-Path $distDir) {
        $innerPes = Get-ChildItem -Path $distDir -Recurse -File | Where-Object {
            $_.Extension.ToLowerInvariant() -in @('.exe', '.dll', '.pyd', '.sys')
        }
        $unsignedFirstParty = @()
        $unsignedThirdParty = 0
        foreach ($pe in $innerPes) {
            $s = Get-AuthenticodeSignature -FilePath $pe.FullName
            if ($s.Status -ne 'Valid') {
                if ($pe.FullName -notlike "*\_internal\*") {
                    $unsignedFirstParty += (Get-RepoRelativePath $pe.FullName)
                } else {
                    $unsignedThirdParty++
                }
            }
        }
        if ($unsignedFirstParty.Count -gt 0) {
            $failures += "Unsigned 1st-party inner PEs: $($unsignedFirstParty -join ', ')"
        }
        if ($unsignedThirdParty -gt 0) {
            $failures += "$unsignedThirdParty inner _internal/ PEs are unsigned/invalid"
        }
    }

    # If MSI is valid, also extract via msiexec /a and verify extracted inner PEs
    if ($failures.Count -eq 0 -and $msiFiles.Count -gt 0) {
        foreach ($msi in $msiFiles) {
            $extractDir = Join-Path $env:TEMP ("wc_msi_extract_" + [guid]::NewGuid().ToString("N"))
            try {
                New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
                $mRes = Invoke-ExternalCommand -FilePath "msiexec.exe" -ArgumentList @("/a", $msi, "/qn", "TARGETDIR=$extractDir")
                if ($mRes.ExitCode -ne 0) {
                    $failures += "$(Get-RepoRelativePath $msi): msiexec /a failed with exit $($mRes.ExitCode)"
                } else {
                    $extractedPes = Get-ChildItem -Path $extractDir -Recurse -File | Where-Object {
                        $_.Extension.ToLowerInvariant() -in @('.exe', '.dll', '.pyd', '.sys')
                    }
                    $badExtracted = @($extractedPes | Where-Object { (Get-AuthenticodeSignature $_.FullName).Status -ne 'Valid' })
                    if ($badExtracted.Count -gt 0) {
                        $failures += "$(Get-RepoRelativePath $msi): $($badExtracted.Count) extracted inner PE(s) not validly signed"
                    }
                }
            } finally {
                Remove-Item -Path $extractDir -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }

    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SIGN-06' -Req 'SIGN-06' -Tier 1 -Status 'FAIL' -Notes ($failures -join '; '))
    }
    return (New-CheckResult -Id 'CHK-SIGN-06' -Req 'SIGN-06' -Tier 1 -Status 'PASS' -Notes 'Installer and all inner PE binaries carry valid Authenticode signatures')
}

function Test-ChkSign07 {
    $minDays = 60
    $minRsa = 3072
    $minEcc = 256
    if ($Script:Config -and $Script:Config.thresholds) {
        if ($Script:Config.thresholds.cert_expiry_min_days) { $minDays = [int]$Script:Config.thresholds.cert_expiry_min_days }
        if ($Script:Config.thresholds.min_rsa_key_bits) { $minRsa = [int]$Script:Config.thresholds.min_rsa_key_bits }
        if ($Script:Config.thresholds.min_ecc_key_bits) { $minEcc = [int]$Script:Config.thresholds.min_ecc_key_bits }
    } elseif ($Script:Config -and $Script:Config.cert_expiry_min_days) {
        $minDays = [int]$Script:Config.cert_expiry_min_days
    }

    $artifacts = Get-SignableArtifacts
    $failures = @()
    $now = Get-Date
    foreach ($f in $artifacts) {
        $rel = Get-RepoRelativePath $f
        if (-not (Test-Path $f)) {
            $failures += "${rel}: missing"
            continue
        }
        $sig = Get-AuthenticodeSignature -FilePath $f
        $cert = $sig.SignerCertificate
        if ($null -eq $cert) {
            $failures += "${rel}: unsigned (no SignerCertificate)"
            continue
        }
        $rsa = [System.Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert)
        $ecdsa = [System.Security.Cryptography.X509Certificates.ECDsaCertificateExtensions]::GetECDsaPublicKey($cert)
        if ($rsa) {
            if ($rsa.KeySize -lt $minRsa) { $failures += "${rel}: RSA key size $($rsa.KeySize) < $minRsa" }
        } elseif ($ecdsa) {
            if ($ecdsa.KeySize -lt $minEcc) { $failures += "${rel}: ECC key size $($ecdsa.KeySize) < $minEcc" }
        } else {
            $failures += "${rel}: unsupported public key algorithm"
        }
        $daysLeft = [math]::Floor(($cert.NotAfter - $now).TotalDays)
        if ($daysLeft -lt $minDays) {
            $failures += "${rel}: expires in $daysLeft days (< $minDays)"
        }
    }

    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SIGN-07' -Req 'SIGN-07' -Tier 2 -Status 'FAIL' -Notes ($failures -join '; '))
    }
    return (New-CheckResult -Id 'CHK-SIGN-07' -Req 'SIGN-07' -Tier 2 -Status 'PASS' -Notes "All signing certificates meet key size and >= $minDays days expiry threshold")
}

# ---------------------------------------------------------------------------
# 2.2 Binary Hardening Checks (CHK-BIN-01..05)
# ---------------------------------------------------------------------------
function Test-ChkBin01 {
    $peRes = Get-PeCheckResult
    if (-not $peRes.Available) {
        return (New-CheckResult -Id 'CHK-BIN-01' -Req 'BIN-01' -Tier 1 -Status 'FAIL' -Notes $peRes.Error)
    }
    $chk = $peRes.Data.checks.'CHK-BIN-01'
    $counts = "1st-party $($chk.first_party_pass)/$($chk.first_party_pass + $chk.first_party_fail) PASS, 3rd-party $($chk.third_party_pass)/$($chk.third_party_pass + $chk.third_party_fail) PASS"
    if ($chk.status -eq 'PASS') {
        return (New-CheckResult -Id 'CHK-BIN-01' -Req 'BIN-01' -Tier 1 -Status 'PASS' -Evidence $peRes.EvidenceFile -Notes "All native PEs have DYNAMIC_BASE, NX_COMPAT, and x64 HIGH_ENTROPY_VA ($counts)")
    }
    $failPaths = ($chk.failures | Select-Object -First 5 | ForEach-Object { "$($_.path) missing [$($_.missing -join ',')]" }) -join '; '
    return (New-CheckResult -Id 'CHK-BIN-01' -Req 'BIN-01' -Tier 1 -Status 'FAIL' -Evidence $peRes.EvidenceFile -Notes "$counts. Failures: $failPaths")
}

function Test-ChkBin02 {
    $peRes = Get-PeCheckResult
    if (-not $peRes.Available) {
        return (New-CheckResult -Id 'CHK-BIN-02' -Req 'BIN-02' -Tier 1 -Status 'FAIL' -Notes $peRes.Error)
    }
    $chk = $peRes.Data.checks.'CHK-BIN-02'
    $counts = "1st-party $($chk.first_party_pass)/$($chk.first_party_total) PASS ($($chk.first_party_fail) FAIL); 3rd-party $($chk.third_party_pass)/$($chk.third_party_total) PASS ($($chk.third_party_fail) FAIL)"
    if ($chk.status -eq 'PASS') {
        return (New-CheckResult -Id 'CHK-BIN-02' -Req 'BIN-02' -Tier 1 -Status 'PASS' -Evidence $peRes.EvidenceFile -Notes "All shipped PEs enable GUARD_CF ($counts)")
    }
    $sample = ($chk.failures | Select-Object -First 6 | ForEach-Object { "$($_.path) ($($_.party)/$($_.arch))" }) -join ', '
    return (New-CheckResult -Id 'CHK-BIN-02' -Req 'BIN-02' -Tier 1 -Status 'FAIL' -Evidence $peRes.EvidenceFile -Notes "Missing GUARD_CF: $counts. Sample: $sample")
}

function Test-ChkBin03 {
    $peRes = Get-PeCheckResult
    if (-not $peRes.Available) {
        return (New-CheckResult -Id 'CHK-BIN-03' -Req 'BIN-03' -Tier 1 -Status 'FAIL' -Notes $peRes.Error)
    }
    $chk = $peRes.Data.checks.'CHK-BIN-03'
    if ($chk.status -eq 'PASS') {
        return (New-CheckResult -Id 'CHK-BIN-03' -Req 'BIN-03' -Tier 1 -Status 'PASS' -Evidence $peRes.EvidenceFile -Notes "0 W^X sections across $($peRes.Data.counts.total_pes) PE files")
    }
    $sample = ($chk.failures | ForEach-Object { "$($_.path): [$($_.wx_sections -join ',')]" }) -join '; '
    return (New-CheckResult -Id 'CHK-BIN-03' -Req 'BIN-03' -Tier 1 -Status 'FAIL' -Evidence $peRes.EvidenceFile -Notes "W^X sections found: $sample")
}

function Test-ChkBin04 {
    $binskim = Find-SecurityTool -Name 'binskim'
    if (-not $binskim) {
        return (New-CheckResult -Id 'CHK-BIN-04' -Req 'BIN-04' -Tier 2 -Status 'NOT RUN' -Notes 'binskim not installed in PATH or standard directories')
    }
    $sarifPath = Join-Path $Script:EvidenceDir "binskim.sarif"
    $sarifRel = "$($Script:EvidenceRelDir)/binskim.sarif"
    $targets = @()
    $appExe = Join-Path $Script:RepoRoot "dist\WarrantyChecker\WarrantyChecker.exe"
    if (Test-Path $appExe) { $targets += $appExe }
    $setupExe = Get-ConfiguredArtifacts | Where-Object { $_ -like "*-Setup.exe" -and (Test-Path $_) }
    $targets += $setupExe
    $internalDir = Join-Path $Script:RepoRoot "dist\WarrantyChecker\_internal"
    if (Test-Path $internalDir) { $targets += (Join-Path $internalDir "*.dll"); $targets += (Join-Path $internalDir "*.exe") }

    $res = Invoke-ExternalCommand -FilePath $binskim -ArgumentList (@('analyze') + $targets + @('--output', $sarifPath, '--sarif-output-version', 'Current'))
    if (-not (Test-Path $sarifPath)) {
        return (New-CheckResult -Id 'CHK-BIN-04' -Req 'BIN-04' -Tier 2 -Status 'FAIL' -Notes "binskim failed (exit $($res.ExitCode)) without SARIF output")
    }
    $sarif = Get-Content -Path $sarifPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $results = @($sarif.runs | ForEach-Object { $_.results } | Where-Object { $_ })
    $errors = @($results | Where-Object { $_.level -eq 'error' })
    $warnings = @($results | Where-Object { $_.level -eq 'warning' })
    if ($errors.Count -gt 0 -or $res.ExitCode -ne 0) {
        return (New-CheckResult -Id 'CHK-BIN-04' -Req 'BIN-04' -Tier 2 -Status 'FAIL' -Evidence $sarifRel -Notes "BinSkim reported $($errors.Count) error(s) and $($warnings.Count) warning(s)")
    }
    return (New-CheckResult -Id 'CHK-BIN-04' -Req 'BIN-04' -Tier 2 -Status 'PASS' -Evidence $sarifRel -Notes "0 BinSkim error(s), $($warnings.Count) warning(s)")
}

function Test-ChkBin05 {
    $peRes = Get-PeCheckResult
    if (-not $peRes.Available) {
        return (New-CheckResult -Id 'CHK-BIN-05' -Req 'BIN-05' -Tier 2 -Status 'FAIL' -Notes $peRes.Error)
    }
    $chk = $peRes.Data.checks.'CHK-BIN-05'
    if ($chk.status -eq 'PASS') {
        return (New-CheckResult -Id 'CHK-BIN-05' -Req 'BIN-05' -Tier 2 -Status 'PASS' -Evidence $peRes.EvidenceFile -Notes "0 personal/build-machine C:\Users\ path leaks across $($peRes.Data.counts.total_pes) PE files")
    }
    $sample = ($chk.failures | ForEach-Object { "$($_.path): $($_.leaks -join ', ')" }) -join '; '
    return (New-CheckResult -Id 'CHK-BIN-05' -Req 'BIN-05' -Tier 2 -Status 'FAIL' -Evidence $peRes.EvidenceFile -Notes "Path leakage detected: $sample")
}

# ---------------------------------------------------------------------------
# 2.3 Secure Development Checks (CHK-SDEV-01..06)
# ---------------------------------------------------------------------------
function Test-ChkSdev01 {
    $gitleaks = Find-SecurityTool -Name 'gitleaks'
    if (-not $gitleaks) {
        return (New-CheckResult -Id 'CHK-SDEV-01' -Req 'SDEV-01' -Tier 1 -Status 'NOT RUN' -Notes 'gitleaks not installed in PATH or standard directories')
    }
    $sarifPath = Join-Path $Script:EvidenceDir "secrets.sarif"
    $sarifRel = "$($Script:EvidenceRelDir)/secrets.sarif"
    $gitRes = Invoke-ExternalCommand -FilePath "git" -ArgumentList @("-C", $Script:RepoRoot, "rev-parse", "--verify", "HEAD")
    $glArgs = @("detect", "--source", $Script:RepoRoot, "--redact", "--report-format", "sarif", "--report-path", $sarifPath)
    $historyNote = "full git history"
    if ($gitRes.ExitCode -ne 0) {
        $glArgs += "--no-git"
        $historyNote = "working tree (--no-git because repository has 0 commits yet)"
    }
    $res = Invoke-ExternalCommand -FilePath $gitleaks -ArgumentList $glArgs
    if ($res.ExitCode -eq 0 -and $gitRes.ExitCode -eq 0) {
        return (New-CheckResult -Id 'CHK-SDEV-01' -Req 'SDEV-01' -Tier 1 -Status 'PASS' -Evidence $sarifRel -Notes "gitleaks exit 0, 0 findings ($historyNote)")
    }
    if ($res.ExitCode -ne 0) {
        return (New-CheckResult -Id 'CHK-SDEV-01' -Req 'SDEV-01' -Tier 1 -Status 'FAIL' -Evidence $sarifRel -Notes "gitleaks exit $($res.ExitCode) ($historyNote): $($res.Output)")
    }
    return (New-CheckResult -Id 'CHK-SDEV-01' -Req 'SDEV-01' -Tier 1 -Status 'NOT RUN' -Evidence $sarifRel -Notes "gitleaks ran on $historyNote; full-history scan requires at least 1 commit")
}

function Test-ChkSdev02 {
    $semgrep = Find-SecurityTool -Name 'semgrep'
    if (-not $semgrep) {
        return (New-CheckResult -Id 'CHK-SDEV-02' -Req 'SDEV-02' -Tier 1 -Status 'NOT RUN' -Notes 'semgrep not installed in PATH or standard directories')
    }
    $sarifPath = Join-Path $Script:EvidenceDir "sast.sarif"
    $sarifRel = "$($Script:EvidenceRelDir)/sast.sarif"
    $res = Invoke-ExternalCommand -FilePath $semgrep -ArgumentList @(
        "scan", "--config", "p/security-audit", "--config", "p/owasp-top-ten",
        "--sarif", "--output", $sarifPath, "--error", $Script:RepoRoot
    )
    if ($res.ExitCode -eq 0) {
        return (New-CheckResult -Id 'CHK-SDEV-02' -Req 'SDEV-02' -Tier 1 -Status 'PASS' -Evidence $sarifRel -Notes 'Semgrep scan passed with 0 unresolved high/critical findings')
    }
    return (New-CheckResult -Id 'CHK-SDEV-02' -Req 'SDEV-02' -Tier 1 -Status 'FAIL' -Evidence $sarifRel -Notes "Semgrep exit $($res.ExitCode): $($res.Output)")
}

function Test-ChkSdev03 {
    $gh = Find-SecurityTool -Name 'gh'
    if (-not $gh) {
        return (New-CheckResult -Id 'CHK-SDEV-03' -Req 'SDEV-03' -Tier 2 -Status 'NOT RUN' -Notes 'gh CLI not installed in PATH or standard directories')
    }
    $repoSlug = if ($Script:Config -and $Script:Config.repository -and $Script:Config.repository -notmatch '^(UNKNOWN|TBD)$') {
        [string]$Script:Config.repository
    } else {
        $remoteRes = Invoke-ExternalCommand -FilePath "git" -ArgumentList @("-C", $Script:RepoRoot, "remote", "get-url", "origin")
        if ($remoteRes.ExitCode -eq 0 -and $remoteRes.Output -match 'github\.com[:/]([^/\s]+/[^/\s\.]+)') {
            $matches[1]
        } else {
            $null
        }
    }
    if (-not $repoSlug) {
        return (New-CheckResult -Id 'CHK-SDEV-03' -Req 'SDEV-03' -Tier 2 -Status 'NOT RUN' -Notes 'Repository slug is UNKNOWN and no GitHub origin remote is configured')
    }
    $protRes = Invoke-ExternalCommand -FilePath $gh -ArgumentList @("api", "repos/$repoSlug/branches/main/protection")
    if ($protRes.ExitCode -ne 0) {
        return (New-CheckResult -Id 'CHK-SDEV-03' -Req 'SDEV-03' -Tier 2 -Status 'FAIL' -Notes "gh api branch protection failed (exit $($protRes.ExitCode)): $($protRes.Output)")
    }
    $prot = $protRes.Output | ConvertFrom-Json
    $issues = @()
    if (-not $prot.required_pull_request_reviews) { $issues += "PR review not required" }
    if (-not $prot.required_status_checks) { $issues += "required status checks not enabled" }
    if ($prot.allow_force_pushes -and $prot.allow_force_pushes.enabled) { $issues += "force pushes allowed" }
    if ($issues.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SDEV-03' -Req 'SDEV-03' -Tier 2 -Status 'FAIL' -Notes ($issues -join '; '))
    }
    return (New-CheckResult -Id 'CHK-SDEV-03' -Req 'SDEV-03' -Tier 2 -Status 'PASS' -Notes "Branch protection verified on $repoSlug/main")
}

function Test-ChkSdev04 {
    $secMd = Join-Path $Script:RepoRoot "SECURITY.md"
    if (-not (Test-Path $secMd)) {
        return (New-CheckResult -Id 'CHK-SDEV-04' -Req 'SDEV-04' -Tier 2 -Status 'FAIL' -Notes 'SECURITY.md not found')
    }
    $content = Get-Content -Path $secMd -Raw -Encoding UTF8
    if ([string]::IsNullOrWhiteSpace($content)) {
        return (New-CheckResult -Id 'CHK-SDEV-04' -Req 'SDEV-04' -Tier 2 -Status 'FAIL' -Evidence 'SECURITY.md' -Notes 'SECURITY.md is empty')
    }
    $issues = @()
    $hasContact = ($content -match '(?i)(@[a-z0-9.-]+\.[a-z]{2,}|security/advisories/new|mailto:)')
    if (-not $hasContact -or $content -match '(?i)(contact.*(TBD|UNKNOWN)|TBD\s*/\s*UNKNOWN)') {
        $issues += 'private security contact channel is TBD/UNKNOWN or missing'
    }
    $hasSla = ($content -match '(?i)(acknowledg|response|triage|remediat)') -and ($content -match '\b\d+\s*(hour|h\b|day|d\b|business day)')
    if (-not $hasSla) {
        $issues += 'response SLA targets not found'
    }
    if ($issues.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SDEV-04' -Req 'SDEV-04' -Tier 2 -Status 'FAIL' -Evidence 'SECURITY.md' -Notes ($issues -join '; '))
    }
    return (New-CheckResult -Id 'CHK-SDEV-04' -Req 'SDEV-04' -Tier 2 -Status 'PASS' -Evidence 'SECURITY.md' -Notes 'SECURITY.md contains private contact channel and response targets')
}

function Test-ChkSdev05 {
    $tmPath = Join-Path $Script:RepoRoot "docs\security\THREAT_MODEL.md"
    if (-not (Test-Path $tmPath)) {
        return (New-CheckResult -Id 'CHK-SDEV-05' -Req 'SDEV-05' -Tier 2 -Status 'FAIL' -Notes 'docs/security/THREAT_MODEL.md not found')
    }
    $content = Get-Content -Path $tmPath -Raw -Encoding UTF8
    $requiredHeadings = @('Assets', 'Trust Boundaries', 'Threats', 'Mitigations')
    $missing = @()
    foreach ($h in $requiredHeadings) {
        if ($content -notmatch "(?im)^#{1,4}\s+.*$([regex]::Escape($h))") {
            $missing += $h
        }
    }
    if ($missing.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-SDEV-05' -Req 'SDEV-05' -Tier 2 -Status 'FAIL' -Evidence 'docs/security/THREAT_MODEL.md' -Notes "Missing required heading(s): $($missing -join ', ')")
    }
    return (New-CheckResult -Id 'CHK-SDEV-05' -Req 'SDEV-05' -Tier 2 -Status 'PASS' -Evidence 'docs/security/THREAT_MODEL.md' -Notes 'All 4 required threat model headings present (Assets, Trust Boundaries, Threats, Mitigations)')
}

function Test-ChkSdev06 {
    if (Test-Path $Script:WaiversPath) {
        $raw = Get-Content -Path $Script:WaiversPath -Raw -Encoding UTF8
        if ($raw -match 'CHK-SDEV-06[\s\S]*?\|\s*[^|\r\n]+\s*\|\s*[^|\r\n]+\s*\|\s*[^|\r\n]+\s*\|\s*(?i)(Approved|Signed\s*off)\s*\|') {
            return (New-CheckResult -Id 'CHK-SDEV-06' -Req 'SDEV-06' -Tier 2 -Status 'MANUAL' -Evidence 'security/waivers.md' -Notes 'Reviewer sign-off recorded in security/waivers.md (manual audit check)')
        }
    }
    return (New-CheckResult -Id 'CHK-SDEV-06' -Req 'SDEV-06' -Tier 2 -Status 'MANUAL' -Evidence 'security/waivers.md' -Notes 'Pending manual reviewer sign-off for external input validation (CSV, vendors.json, CLI args, env vars, vendor responses)')
}

# ---------------------------------------------------------------------------
# 2.4 Dependencies & Supply Chain Checks (CHK-DEP-01..05)
# ---------------------------------------------------------------------------
function Test-ChkDep01 {
    $reqPath = Join-Path $Script:RepoRoot "requirements.txt"
    if (-not (Test-Path $reqPath)) {
        return (New-CheckResult -Id 'CHK-DEP-01' -Req 'DEP-01' -Tier 1 -Status 'FAIL' -Notes 'requirements.txt lockfile not found')
    }
    $lines = Get-Content -Path $reqPath -Encoding UTF8
    $pkgLines = @($lines | Where-Object { $_ -and $_ -notmatch '^\s*(#|$|--hash=)' })
    if ($pkgLines.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-DEP-01' -Req 'DEP-01' -Tier 1 -Status 'FAIL' -Evidence 'requirements.txt' -Notes 'requirements.txt contains no pinned packages')
    }
    $rawReq = $lines -join "`n"
    if ($rawReq -notmatch '--hash=sha256:') {
        return (New-CheckResult -Id 'CHK-DEP-01' -Req 'DEP-01' -Tier 1 -Status 'FAIL' -Evidence 'requirements.txt' -Notes 'requirements.txt lacks --hash=sha256 entries')
    }

    $pyCmd = Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $pyCmd) {
        return (New-CheckResult -Id 'CHK-DEP-01' -Req 'DEP-01' -Tier 1 -Status 'NOT RUN' -Evidence 'requirements.txt' -Notes 'python not found to execute pip frozen dry-run')
    }

    $pipRes = Invoke-ExternalCommand -FilePath $pyCmd.Source -ArgumentList @(
        "-m", "pip", "install", "--dry-run", "--ignore-installed", "--require-hashes", "-r", $reqPath
    )
    if ($pipRes.ExitCode -ne 0) {
        $excerpt = ($pipRes.Output -split "`n" | Select-Object -Last 6) -join ' '
        return (New-CheckResult -Id 'CHK-DEP-01' -Req 'DEP-01' -Tier 1 -Status 'FAIL' -Evidence 'requirements.txt' -Notes "pip frozen dry-run failed (exit $($pipRes.ExitCode)): $excerpt")
    }

    $devReqPath = Join-Path $Script:RepoRoot "requirements-dev.txt"
    $devNote = ""
    if (Test-Path $devReqPath) {
        $devRes = Invoke-ExternalCommand -FilePath $pyCmd.Source -ArgumentList @(
            "-m", "pip", "install", "--dry-run", "--ignore-installed", "--require-hashes", "-r", $devReqPath
        )
        if ($devRes.ExitCode -ne 0) {
            return (New-CheckResult -Id 'CHK-DEP-01' -Req 'DEP-01' -Tier 1 -Status 'FAIL' -Evidence 'requirements-dev.txt' -Notes "requirements-dev.txt pip frozen dry-run failed (exit $($devRes.ExitCode))")
        }
        $devNote = " + requirements-dev.txt"
    }

    return (New-CheckResult -Id 'CHK-DEP-01' -Req 'DEP-01' -Tier 1 -Status 'PASS' -Evidence 'requirements.txt' -Notes "pip install --dry-run --ignore-installed --require-hashes succeeded for requirements.txt$devNote")
}

function Test-ChkDep02 {
    $osv = Find-SecurityTool -Name 'osv-scanner'
    $pipAudit = Find-SecurityTool -Name 'pip-audit'
    $missingTools = @()
    $failures = @()
    $evidences = @()

    if ($osv) {
        $osvPath = Join-Path $Script:EvidenceDir "osv.sarif"
        $osvRel = "$($Script:EvidenceRelDir)/osv.sarif"
        $evidences += $osvRel
        $res = Invoke-ExternalCommand -FilePath $osv -ArgumentList @("scan", "--recursive", $Script:RepoRoot, "--format", "sarif", "--output", $osvPath)
        if ($res.ExitCode -ne 0) {
            $failures += "osv-scanner exit $($res.ExitCode)"
        }
    } else {
        $missingTools += "osv-scanner"
    }

    if ($pipAudit) {
        $paPath = Join-Path $Script:EvidenceDir "pip-audit.json"
        $paRel = "$($Script:EvidenceRelDir)/pip-audit.json"
        $evidences += $paRel
        $reqPath = Join-Path $Script:RepoRoot "requirements.txt"
        $paArgs = if (Test-Path $reqPath) { @("-r", $reqPath, "-f", "json", "-o", $paPath) } else { @("-f", "json", "-o", $paPath) }
        $res = Invoke-ExternalCommand -FilePath $pipAudit -ArgumentList $paArgs
        if ($res.ExitCode -ne 0) {
            $failures += "pip-audit exit $($res.ExitCode)"
        }
    } else {
        $missingTools += "pip-audit"
    }

    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-DEP-02' -Req 'DEP-02' -Tier 1 -Status 'FAIL' -Evidence ($evidences -join ', ') -Notes ($failures -join '; '))
    }
    if ($missingTools.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-DEP-02' -Req 'DEP-02' -Tier 1 -Status 'NOT RUN' -Notes "Missing vulnerability scanner(s): $($missingTools -join ', ')")
    }
    return (New-CheckResult -Id 'CHK-DEP-02' -Req 'DEP-02' -Tier 1 -Status 'PASS' -Evidence ($evidences -join ', ') -Notes 'osv-scanner and pip-audit reported 0 unwaived vulnerabilities')
}

function Test-ChkDep03 {
    $syft = Find-SecurityTool -Name 'syft'
    $cyclonedx = Find-SecurityTool -Name 'cyclonedx'
    $missing = @()
    if (-not $syft) { $missing += 'syft' }
    if (-not $cyclonedx) { $missing += 'cyclonedx' }
    if ($missing.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-DEP-03' -Req 'DEP-03' -Tier 1 -Status 'NOT RUN' -Notes "Missing SBOM tool(s): $($missing -join ', ')")
    }

    $sbomPath = Join-Path $Script:EvidenceDir "sbom.cdx.json"
    $sbomRel = "$($Script:EvidenceRelDir)/sbom.cdx.json"
    $syftRes = Invoke-ExternalCommand -FilePath $syft -ArgumentList @("dir:$($Script:RepoRoot)", "-o", "cyclonedx-json=$sbomPath")
    if ($syftRes.ExitCode -ne 0 -or -not (Test-Path $sbomPath)) {
        return (New-CheckResult -Id 'CHK-DEP-03' -Req 'DEP-03' -Tier 1 -Status 'FAIL' -Notes "syft failed (exit $($syftRes.ExitCode)): $($syftRes.Output)")
    }
    $valRes = Invoke-ExternalCommand -FilePath $cyclonedx -ArgumentList @("validate", "--input-file", $sbomPath)
    if ($valRes.ExitCode -ne 0) {
        return (New-CheckResult -Id 'CHK-DEP-03' -Req 'DEP-03' -Tier 1 -Status 'FAIL' -Evidence $sbomRel -Notes "cyclonedx validate failed (exit $($valRes.ExitCode)): $($valRes.Output)")
    }
    return (New-CheckResult -Id 'CHK-DEP-03' -Req 'DEP-03' -Tier 1 -Status 'PASS' -Evidence $sbomRel -Notes 'CycloneDX SBOM generated with syft and validated with cyclonedx CLI')
}

function Test-ChkDep04 {
    $trivy = Find-SecurityTool -Name 'trivy'
    $licenseFile = Test-Path (Join-Path $Script:RepoRoot "LICENSE")
    $cfgLicense = if ($Script:Config -and $Script:Config.license) { [string]$Script:Config.license } else { "UNKNOWN" }

    if (-not $trivy) {
        $licNote = if (-not $licenseFile -or $cfgLicense -match '^(UNKNOWN|TBD)$') { " (also note: repo LICENSE file missing / product license is '$cfgLicense')" } else { "" }
        return (New-CheckResult -Id 'CHK-DEP-04' -Req 'DEP-04' -Tier 2 -Status 'NOT RUN' -Notes "trivy not installed in PATH or standard directories$licNote")
    }
    $outPath = Join-Path $Script:EvidenceDir "trivy-license.json"
    $outRel = "$($Script:EvidenceRelDir)/trivy-license.json"
    $res = Invoke-ExternalCommand -FilePath $trivy -ArgumentList @("fs", "--scanners", "license", "--format", "json", "--output", $outPath, $Script:RepoRoot)
    if ($res.ExitCode -ne 0) {
        return (New-CheckResult -Id 'CHK-DEP-04' -Req 'DEP-04' -Tier 2 -Status 'FAIL' -Evidence $outRel -Notes "trivy license scan exit $($res.ExitCode)")
    }
    if (-not $licenseFile -or $cfgLicense -match '^(UNKNOWN|TBD)$') {
        return (New-CheckResult -Id 'CHK-DEP-04' -Req 'DEP-04' -Tier 2 -Status 'FAIL' -Evidence $outRel -Notes "Trivy ran, but product LICENSE is missing / config.license='$cfgLicense' so compatibility cannot be established")
    }
    return (New-CheckResult -Id 'CHK-DEP-04' -Req 'DEP-04' -Tier 2 -Status 'PASS' -Evidence $outRel -Notes "License inventory generated with Trivy against '$cfgLicense'")
}

function Test-ChkDep05 {
    $wf = Get-WorkflowAnalysis
    if (-not $wf.Exists) {
        return (New-CheckResult -Id 'CHK-DEP-05' -Req 'DEP-05' -Tier 2 -Status 'FAIL' -Notes "Workflow file not found: $($wf.Rel)")
    }
    if ($wf.Uses.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-DEP-05' -Req 'DEP-05' -Tier 2 -Status 'FAIL' -Evidence $wf.Rel -Notes 'No uses: actions found in workflow')
    }
    $unpinned = @($wf.Uses | Where-Object { -not $_.Pinned } | ForEach-Object { $_.Ref })
    if ($unpinned.Count -gt 0 -or $wf.FloatingInstalls.Count -gt 0) {
        $msg = @()
        if ($unpinned.Count -gt 0) { $msg += "Unpinned uses: [$($unpinned -join ', ')]" }
        if ($wf.FloatingInstalls.Count -gt 0) { $msg += "Unpinned pip install(s): [$($wf.FloatingInstalls -join ', ')]" }
        return (New-CheckResult -Id 'CHK-DEP-05' -Req 'DEP-05' -Tier 2 -Status 'FAIL' -Evidence $wf.Rel -Notes ($msg -join '; '))
    }
    return (New-CheckResult -Id 'CHK-DEP-05' -Req 'DEP-05' -Tier 2 -Status 'PASS' -Evidence $wf.Rel -Notes "All $($wf.Uses.Count) workflow uses: references are pinned to 40-char commit SHAs")
}

# ---------------------------------------------------------------------------
# 2.5 Build Integrity Checks (CHK-BLD-01..04)
# ---------------------------------------------------------------------------
function Test-ChkBld01 {
    $wf = Get-WorkflowAnalysis
    if (-not $wf.Exists) {
        return (New-CheckResult -Id 'CHK-BLD-01' -Req 'BLD-01' -Tier 1 -Status 'FAIL' -Notes "Workflow file not found: $($wf.Rel)")
    }
    $issues = @()
    if (-not $wf.HasPushTags) {
        $issues += "workflow does not define push.tags trigger"
    }
    if ($wf.HasWorkflowDispatch -and $wf.Raw -match '(?i)upload.*local|local.*binary') {
        $issues += "workflow appears to accept local binary uploads"
    }
    $releaseJobs = @($wf.Jobs.Values | Where-Object { $_.Name -match '(?i)(build|sign|release)' })
    if ($releaseJobs.Count -eq 0) {
        $issues += "no build/release jobs defined"
    } else {
        foreach ($j in $releaseJobs) {
            if ($j.RunsOn -match '(?i)self-hosted') {
                $issues += "job '$($j.Name)' uses self-hosted runner instead of hosted clean runner"
            } elseif ([string]::IsNullOrWhiteSpace($j.RunsOn)) {
                $issues += "job '$($j.Name)' missing runs-on"
            }
        }
        $signOrReleaseJob = $releaseJobs | Where-Object { $_.Name -match '(?i)(sign|release)' } | Select-Object -First 1
        if ($signOrReleaseJob -and $signOrReleaseJob.IfExpr -notmatch 'refs/tags/') {
            $issues += "release job '$($signOrReleaseJob.Name)' is not tag-gated (refs/tags/)"
        }
    }

    if ($issues.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-BLD-01' -Req 'BLD-01' -Tier 1 -Status 'FAIL' -Evidence $wf.Rel -Notes ($issues -join '; '))
    }

    if (($env:GITHUB_ACTIONS -eq 'true' -and $env:GITHUB_REF -like 'refs/tags/*') -or ($env:GITLAB_CI -eq 'true' -and $env:CI_COMMIT_TAG -like 'v*')) {
        $tagRef = if ($env:GITHUB_REF) { $env:GITHUB_REF } else { $env:CI_COMMIT_TAG }
        return (New-CheckResult -Id 'CHK-BLD-01' -Req 'BLD-01' -Tier 1 -Status 'PASS' -Evidence $wf.Rel -Notes "Verified workflow rules in CI tag build ($tagRef)")
    }
    return (New-CheckResult -Id 'CHK-BLD-01' -Req 'BLD-01' -Tier 1 -Status 'FAIL' -Evidence $wf.Rel -Notes 'Workflow rules verified, but current run/artifacts are local (not a CI tagged build on refs/tags/*)')
}

function Test-ChkBld02 {
    $gh = Find-SecurityTool -Name 'gh'
    if (-not $gh) {
        return (New-CheckResult -Id 'CHK-BLD-02' -Req 'BLD-02' -Tier 1 -Status 'NOT RUN' -Notes 'gh CLI not installed for attestation verification')
    }
    $repoSlug = if ($Script:Config -and $Script:Config.repository -and $Script:Config.repository -notmatch '^(UNKNOWN|TBD)$') {
        [string]$Script:Config.repository
    } else {
        $null
    }
    $bundlePath = Join-Path $Script:EvidenceDir "provenance.intoto.jsonl"
    if (-not $repoSlug -and -not (Test-Path $bundlePath)) {
        return (New-CheckResult -Id 'CHK-BLD-02' -Req 'BLD-02' -Tier 1 -Status 'NOT RUN' -Notes 'Repository slug is UNKNOWN and no provenance.intoto.jsonl bundle is present')
    }
    $artifacts = Get-ConfiguredArtifacts
    $failures = @()
    foreach ($f in $artifacts) {
        if (-not (Test-Path $f)) { $failures += "$(Get-RepoRelativePath $f): missing"; continue }
        $ghArgs = @("attestation", "verify", $f)
        if ($repoSlug) { $ghArgs += @("--repo", $repoSlug) }
        if (Test-Path $bundlePath) { $ghArgs += @("--bundle", $bundlePath) }
        $res = Invoke-ExternalCommand -FilePath $gh -ArgumentList $ghArgs
        if ($res.ExitCode -ne 0) {
            $failures += "$(Get-RepoRelativePath $f): gh attestation verify exit $($res.ExitCode)"
        }
    }
    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-BLD-02' -Req 'BLD-02' -Tier 1 -Status 'FAIL' -Notes ($failures -join '; '))
    }
    return (New-CheckResult -Id 'CHK-BLD-02' -Req 'BLD-02' -Tier 1 -Status 'PASS' -Notes "gh attestation verify passed for all $($artifacts.Count) artifact(s)")
}

function Test-ChkBld03 {
    $artifacts = Get-ConfiguredArtifacts
    if ($artifacts.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-BLD-03' -Req 'BLD-03' -Tier 1 -Status 'FAIL' -Notes 'No artifacts configured/found to hash')
    }
    $missing = @($artifacts | Where-Object { -not (Test-Path $_) })
    if ($missing.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-BLD-03' -Req 'BLD-03' -Tier 1 -Status 'FAIL' -Notes "Missing artifact(s): $(($missing | ForEach-Object { Get-RepoRelativePath $_ }) -join ', ')")
    }

    $sumsPath = Join-Path $Script:EvidenceDir "SHA256SUMS.txt"
    $sumsRel = "$($Script:EvidenceRelDir)/SHA256SUMS.txt"
    $lines = New-Object System.Collections.Generic.List[string]
    $expectedMap = @{}
    foreach ($f in $artifacts) {
        $rel = Get-RepoRelativePath $f
        $hash = (Get-FileHash -Path $f -Algorithm SHA256).Hash.ToLowerInvariant()
        $lines.Add("$hash  $rel")
        $expectedMap[$rel] = $hash
    }
    [System.IO.File]::WriteAllLines($sumsPath, $lines, [System.Text.UTF8Encoding]::new($false))

    # Re-verify by reading SHA256SUMS.txt back and recomputing SHA-256
    $readBack = Get-Content -Path $sumsPath -Encoding UTF8
    $verifiedCount = 0
    foreach ($line in $readBack) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -notmatch '^([0-9a-f]{64})\s{2}(.+)$') {
            return (New-CheckResult -Id 'CHK-BLD-03' -Req 'BLD-03' -Tier 1 -Status 'FAIL' -Evidence $sumsRel -Notes "Malformed SHA256SUMS.txt line: $line")
        }
        $listedHash = $matches[1]
        $relFile = $matches[2].Trim()
        $fullPath = Join-Path $Script:RepoRoot ($relFile -replace '/', '\')
        if (-not (Test-Path $fullPath)) {
            return (New-CheckResult -Id 'CHK-BLD-03' -Req 'BLD-03' -Tier 1 -Status 'FAIL' -Evidence $sumsRel -Notes "File missing on re-verify: $relFile")
        }
        $recomputed = (Get-FileHash -Path $fullPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($recomputed -ne $listedHash) {
            return (New-CheckResult -Id 'CHK-BLD-03' -Req 'BLD-03' -Tier 1 -Status 'FAIL' -Evidence $sumsRel -Notes "Hash mismatch on re-verify for $relFile")
        }
        $verifiedCount++
    }

    if ($verifiedCount -ne $artifacts.Count) {
        return (New-CheckResult -Id 'CHK-BLD-03' -Req 'BLD-03' -Tier 1 -Status 'FAIL' -Evidence $sumsRel -Notes "Verified $verifiedCount of $($artifacts.Count) artifacts")
    }
    return (New-CheckResult -Id 'CHK-BLD-03' -Req 'BLD-03' -Tier 1 -Status 'PASS' -Evidence $sumsRel -Notes "Generated and re-verified SHA-256 for $verifiedCount artifact(s)")
}

function Test-ChkBld04 {
    $b1 = Join-Path $Script:EvidenceDir "repro-build-1.sha256"
    $b2 = Join-Path $Script:EvidenceDir "repro-build-2.sha256"
    if (-not (Test-Path $b1) -or -not (Test-Path $b2)) {
        return (New-CheckResult -Id 'CHK-BLD-04' -Req 'BLD-04' -Tier 2 -Status 'NOT RUN' -Notes 'Dual clean-runner unsigned build hash manifests (repro-build-1.sha256, repro-build-2.sha256) not present')
    }
    $c1 = (Get-Content -Path $b1 -Raw -Encoding UTF8).Trim()
    $c2 = (Get-Content -Path $b2 -Raw -Encoding UTF8).Trim()
    if ($c1 -eq $c2 -and -not [string]::IsNullOrWhiteSpace($c1)) {
        return (New-CheckResult -Id 'CHK-BLD-04' -Req 'BLD-04' -Tier 2 -Status 'PASS' -Evidence "$($Script:EvidenceRelDir)/repro-build-1.sha256" -Notes 'Two clean builds produced identical unsigned artifact hashes')
    }
    return (New-CheckResult -Id 'CHK-BLD-04' -Req 'BLD-04' -Tier 2 -Status 'FAIL' -Evidence "$($Script:EvidenceRelDir)/repro-build-1.sha256" -Notes 'Reproducible build hashes differ between build 1 and build 2')
}

# ---------------------------------------------------------------------------
# 2.6 Installer Hygiene Checks (CHK-PKG-01..09)
# ---------------------------------------------------------------------------
function Test-ChkPkg01 {
    $vmLog = Join-Path $Script:EvidenceDir "pkg-vm\install.log"
    if (-not (Test-Path $vmLog)) {
        $qaHint = if (Test-Path (Join-Path $Script:RepoRoot "installer\qa_logs\msi_install.log")) { " (local dev-host installer/qa_logs exist, but clean VM/Sandbox evidence is required)" } else { "" }
        return (New-CheckResult -Id 'CHK-PKG-01' -Req 'PKG-01' -Tier 1 -Status 'NOT RUN' -Notes "Clean VM/Sandbox silent install evidence not present at $($Script:EvidenceRelDir)/pkg-vm/install.log$qaHint")
    }
    $raw = Get-Content -Path $vmLog -Raw -Encoding UTF8
    if ($raw -match 'ExitCode\s*=\s*(0|3010)' -and $raw -notmatch 'Return value 3') {
        return (New-CheckResult -Id 'CHK-PKG-01' -Req 'PKG-01' -Tier 1 -Status 'PASS' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/install.log" -Notes 'Clean VM silent install succeeded (exit 0/3010)')
    }
    return (New-CheckResult -Id 'CHK-PKG-01' -Req 'PKG-01' -Tier 1 -Status 'FAIL' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/install.log" -Notes 'Clean VM install log indicates failure')
}

function Test-ChkPkg02 {
    $diffFile = Join-Path $Script:EvidenceDir "pkg-vm\uninstall-diff.txt"
    if (-not (Test-Path $diffFile)) {
        return (New-CheckResult -Id 'CHK-PKG-02' -Req 'PKG-02' -Tier 1 -Status 'NOT RUN' -Notes "Clean VM/Sandbox pre/post-uninstall snapshot diff not present at $($Script:EvidenceRelDir)/pkg-vm/uninstall-diff.txt")
    }
    $content = (Get-Content -Path $diffFile -Raw -Encoding UTF8).Trim()
    if ($content -match '^DIFF:\s*EMPTY') {
        return (New-CheckResult -Id 'CHK-PKG-02' -Req 'PKG-02' -Tier 1 -Status 'PASS' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/uninstall-diff.txt" -Notes 'Pre/post-uninstall snapshot diff is clean')
    }
    return (New-CheckResult -Id 'CHK-PKG-02' -Req 'PKG-02' -Tier 1 -Status 'FAIL' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/uninstall-diff.txt" -Notes 'Uninstall snapshot diff shows leftover artifacts/registry keys')
}

function Test-ChkPkg03 {
    $capFile = Join-Path $Script:EvidenceDir "pkg-vm\install-network-and-files.txt"
    if (-not (Test-Path $capFile)) {
        return (New-CheckResult -Id 'CHK-PKG-03' -Req 'PKG-03' -Tier 1 -Status 'NOT RUN' -Notes "Installer file-manifest diff & outbound network capture not present at $($Script:EvidenceRelDir)/pkg-vm/install-network-and-files.txt")
    }
    $content = (Get-Content -Path $capFile -Raw -Encoding UTF8)
    if ($content -match 'UNDECLARED_FILES:\s*0' -and $content -match 'UNDECLARED_NETWORK:\s*0') {
        return (New-CheckResult -Id 'CHK-PKG-03' -Req 'PKG-03' -Tier 1 -Status 'PASS' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/install-network-and-files.txt" -Notes 'Only declared components installed; zero undeclared network endpoints')
    }
    return (New-CheckResult -Id 'CHK-PKG-03' -Req 'PKG-03' -Tier 1 -Status 'FAIL' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/install-network-and-files.txt" -Notes 'Undeclared files or outbound installer connections detected')
}

function Test-ChkPkg04 {
    $vmAclFile = Join-Path $Script:EvidenceDir "pkg-vm\icacls-install.txt"
    $installDir = "C:\Program Files\Bulk Warranty Checker"
    $aclText = $null
    $evPath = ""
    if (Test-Path $vmAclFile) {
        $aclText = Get-Content -Path $vmAclFile -Raw -Encoding UTF8
        $evPath = "$($Script:EvidenceRelDir)/pkg-vm/icacls-install.txt"
    } elseif (Test-Path $installDir) {
        $res = Invoke-ExternalCommand -FilePath "icacls.exe" -ArgumentList @($installDir, "/t")
        if ($res.ExitCode -ne 0) {
            return (New-CheckResult -Id 'CHK-PKG-04' -Req 'PKG-04' -Tier 1 -Status 'FAIL' -Notes "icacls failed (exit $($res.ExitCode)): $($res.Output)")
        }
        $aclText = $res.Output
        $outAcl = Join-Path $Script:EvidenceDir "icacls-install.txt"
        [System.IO.File]::WriteAllText($outAcl, $aclText)
        $evPath = "$($Script:EvidenceRelDir)/icacls-install.txt"
    } else {
        return (New-CheckResult -Id 'CHK-PKG-04' -Req 'PKG-04' -Tier 1 -Status 'NOT RUN' -Notes "App not currently installed at '$installDir' and no clean-VM icacls capture present")
    }

    $weakHits = @()
    foreach ($line in ($aclText -split "`r?`n")) {
        if ($line -match '(?i)(BUILTIN\\Users|Everyone|Authenticated Users):.*(\((W|M|F|WDAC|WO|GA|GW)\)|[^R]W)') {
            $weakHits += $line.Trim()
        }
    }
    if ($weakHits.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-PKG-04' -Req 'PKG-04' -Tier 1 -Status 'FAIL' -Evidence $evPath -Notes "Weak ACL(s) allowing non-admin write: $(($weakHits | Select-Object -First 3) -join '; ')")
    }
    return (New-CheckResult -Id 'CHK-PKG-04' -Req 'PKG-04' -Tier 1 -Status 'PASS' -Evidence $evPath -Notes 'Install directory ACLs deny Write/Modify/Full to standard users')
}

function Test-ChkPkg05 {
    $reason = if ($Script:Config -and $Script:Config.na_checks -and $Script:Config.na_checks.'CHK-PKG-05') {
        [string]$Script:Config.na_checks.'CHK-PKG-05'
    } else {
        "Bulk Warranty Checker installs no Windows service, kernel driver, or scheduled task."
    }
    return (New-CheckResult -Id 'CHK-PKG-05' -Req 'PKG-05' -Tier 1 -Status 'N/A' -Evidence 'security/product-facts.md' -Notes $reason)
}

function Test-ChkPkg06 {
    $msival = Find-SecurityTool -Name 'msival2'
    $darice = Find-DariceCub
    if (-not $msival -or -not $darice) {
        return (New-CheckResult -Id 'CHK-PKG-06' -Req 'PKG-06' -Tier 2 -Status 'NOT RUN' -Notes 'msival2.exe / darice.cub (Windows SDK) not installed')
    }
    $msiFiles = @(Get-ConfiguredArtifacts | Where-Object { $_ -like "*.msi" -and (Test-Path $_) })
    if ($msiFiles.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-PKG-06' -Req 'PKG-06' -Tier 2 -Status 'FAIL' -Notes 'No .msi artifact found for ICE validation')
    }
    $iceLog = Join-Path $Script:EvidenceDir "msival2.log"
    $iceRel = "$($Script:EvidenceRelDir)/msival2.log"
    $failures = @()
    foreach ($msi in $msiFiles) {
        $res = Invoke-ExternalCommand -FilePath $msival -ArgumentList @($msi, $darice, "-f", "-l", $iceLog)
        if ($res.ExitCode -ne 0 -or $res.Output -match '\bERROR\b') {
            $failures += "$(Get-RepoRelativePath $msi): ICE error(s) detected (exit $($res.ExitCode))"
        }
    }
    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-PKG-06' -Req 'PKG-06' -Tier 2 -Status 'FAIL' -Evidence $iceRel -Notes ($failures -join '; '))
    }
    return (New-CheckResult -Id 'CHK-PKG-06' -Req 'PKG-06' -Tier 2 -Status 'PASS' -Evidence $iceRel -Notes 'msival2 ICE validation passed with 0 errors')
}

function Test-ChkPkg07 {
    $peRes = Get-PeCheckResult
    if (-not $peRes.Available) {
        return (New-CheckResult -Id 'CHK-PKG-07' -Req 'PKG-07' -Tier 2 -Status 'FAIL' -Notes $peRes.Error)
    }
    $manifests = $peRes.Data.manifests
    $issues = @()
    $appRel = "dist/WarrantyChecker/WarrantyChecker.exe"
    if ($manifests.$appRel -ne 'asInvoker') {
        $issues += "WarrantyChecker.exe requestedExecutionLevel='$($manifests.$appRel)' (expected 'asInvoker')"
    }
    $wxsPath = Join-Path $Script:RepoRoot "installer\Package.wxs"
    $issPath = Join-Path $Script:RepoRoot "installer\WarrantyChecker.iss"
    if (-not (Test-Path $wxsPath) -or (Get-Content $wxsPath -Raw) -notmatch 'Scope\s*=\s*"perMachine"') {
        $issues += "Package.wxs missing Scope='perMachine'"
    }
    if (-not (Test-Path $issPath) -or (Get-Content $issPath -Raw) -notmatch 'PrivilegesRequired\s*=\s*admin') {
        $issues += "WarrantyChecker.iss missing PrivilegesRequired=admin"
    }
    if ($issues.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-PKG-07' -Req 'PKG-07' -Tier 2 -Status 'FAIL' -Evidence $peRes.EvidenceFile -Notes ($issues -join '; '))
    }
    return (New-CheckResult -Id 'CHK-PKG-07' -Req 'PKG-07' -Tier 2 -Status 'PASS' -Evidence $peRes.EvidenceFile -Notes 'App runs asInvoker; MSI (perMachine) & Setup.exe (PrivilegesRequired=admin) elevate only for Program Files install')
}

function Test-ChkPkg08 {
    $upgLog = Join-Path $Script:EvidenceDir "pkg-vm\upgrade-n-to-n1.log"
    if (-not (Test-Path $upgLog)) {
        return (New-CheckResult -Id 'CHK-PKG-08' -Req 'PKG-08' -Tier 2 -Status 'NOT RUN' -Notes "Upgrade N -> N+1 test evidence not present at $($Script:EvidenceRelDir)/pkg-vm/upgrade-n-to-n1.log")
    }
    $raw = Get-Content -Path $upgLog -Raw -Encoding UTF8
    if ($raw -match 'UPGRADE_PASS:\s*True') {
        return (New-CheckResult -Id 'CHK-PKG-08' -Req 'PKG-08' -Tier 2 -Status 'PASS' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/upgrade-n-to-n1.log" -Notes 'Upgrade N -> N+1 and uninstall verified')
    }
    return (New-CheckResult -Id 'CHK-PKG-08' -Req 'PKG-08' -Tier 2 -Status 'FAIL' -Evidence "$($Script:EvidenceRelDir)/pkg-vm/upgrade-n-to-n1.log" -Notes 'Upgrade verification log indicates failure')
}

function Test-ChkPkg09 {
    $reason = if ($Script:Config -and $Script:Config.na_checks -and $Script:Config.na_checks.'CHK-PKG-09') {
        [string]$Script:Config.na_checks.'CHK-PKG-09'
    } else {
        "Bulk Warranty Checker has no auto-update mechanism in the application or installers."
    }
    return (New-CheckResult -Id 'CHK-PKG-09' -Req 'PKG-09' -Tier 2 -Status 'N/A' -Evidence 'security/product-facts.md' -Notes $reason)
}

# ---------------------------------------------------------------------------
# 2.7 Runtime Security Checks (CHK-RUN-01..05)
# ---------------------------------------------------------------------------
function Test-ChkRun01 {
    $gitleaks = Find-SecurityTool -Name 'gitleaks'
    if (-not $gitleaks) {
        return (New-CheckResult -Id 'CHK-RUN-01' -Req 'RUN-01' -Tier 1 -Status 'NOT RUN' -Notes 'gitleaks not installed to scan extracted build payload')
    }
    $payloadDir = Join-Path $Script:RepoRoot "dist\WarrantyChecker"
    if (-not (Test-Path $payloadDir)) {
        return (New-CheckResult -Id 'CHK-RUN-01' -Req 'RUN-01' -Tier 1 -Status 'FAIL' -Notes 'Built payload directory dist/WarrantyChecker not found')
    }
    $sarifPath = Join-Path $Script:EvidenceDir "runtime-secrets.sarif"
    $sarifRel = "$($Script:EvidenceRelDir)/runtime-secrets.sarif"
    $res = Invoke-ExternalCommand -FilePath $gitleaks -ArgumentList @(
        "detect", "--no-git", "--source", $payloadDir, "--redact", "--report-format", "sarif", "--report-path", $sarifPath
    )
    if ($res.ExitCode -eq 0) {
        return (New-CheckResult -Id 'CHK-RUN-01' -Req 'RUN-01' -Tier 1 -Status 'PASS' -Evidence $sarifRel -Notes 'gitleaks --no-git scan on dist/WarrantyChecker passed with 0 credential findings')
    }
    return (New-CheckResult -Id 'CHK-RUN-01' -Req 'RUN-01' -Tier 1 -Status 'FAIL' -Evidence $sarifRel -Notes "gitleaks --no-git exit $($res.ExitCode): $($res.Output)")
}

function Test-ChkRun02 {
    $scanDirs = @('main.py', 'core', 'vendors', 'runner', 'ui', 'config', 'installer')
    $filesToScan = @()
    foreach ($entry in $scanDirs) {
        $p = Join-Path $Script:RepoRoot $entry
        if (Test-Path $p -PathType Leaf) {
            $filesToScan += Get-Item $p
        } elseif (Test-Path $p -PathType Container) {
            $filesToScan += Get-ChildItem -Path $p -Recurse -File | Where-Object {
                $_.FullName -notmatch '\\(__pycache__|qa_logs|build)\\' -and
                $_.Extension.ToLowerInvariant() -in @('.py', '.ps1', '.js', '.json', '.wxs', '.iss')
            }
        }
    }

    $bypassPatterns = @(
        'verify\s*=\s*False',
        'ignore_https_errors\s*[:=]\s*True',
        '--ignore-certificate-errors',
        'CERT_NONE',
        'PROTOCOL_TLSv1',
        'SSLv[23]',
        'ServerCertificateValidationCallback',
        'InsecureSkipVerify',
        'CURLOPT_SSL_VERIFYPEER\s*,?\s*0'
    )
    $hits = @()
    foreach ($file in $filesToScan) {
        $rel = Get-RepoRelativePath $file.FullName
        $lines = @(Get-Content -Path $file.FullName -Encoding UTF8)
        for ($i = 0; $i -lt $lines.Count; $i++) {
            $ln = $lines[$i]
            foreach ($pat in $bypassPatterns) {
                if ($ln -match $pat) {
                    $hits += "${rel}:$($i+1) matches '$pat'"
                }
            }
            if ($ln -match 'http://[^\s"''`]+') {
                $url = $matches[0]
                if ($url -notmatch '^http://(schemas\.microsoft\.com|www\.w3\.org|wixtoolset\.org|localhost|127\.0\.0\.1)') {
                    $hits += "${rel}:$($i+1) insecure http:// reference ($url)"
                }
            }
        }
    }

    $nmapNote = "Dynamic nmap ssl-enum-ciphers N/A (app opens 0 inbound listening ports per product-facts.md)"
    if ($hits.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-RUN-02' -Req 'RUN-02' -Tier 1 -Status 'FAIL' -Notes "TLS bypass or insecure http:// found: $($hits -join '; '). $nmapNote")
    }
    return (New-CheckResult -Id 'CHK-RUN-02' -Req 'RUN-02' -Tier 1 -Status 'PASS' -Notes "Static TLS validation scan clean (0 cert-bypass or http:// fallbacks across $($filesToScan.Count) files). $nmapNote")
}

function Test-ChkRun03 {
    $logCandidates = @()
    $evLogDir = Join-Path $Script:EvidenceDir "run-03-logs"
    if (Test-Path $evLogDir) {
        $logCandidates += Get-ChildItem -Path $evLogDir -Filter "*.log" -File -ErrorAction SilentlyContinue
    }
    $localLog = Join-Path $env:LOCALAPPDATA "Bulk Warranty Checker\warranty_checker.log"
    if (Test-Path $localLog) {
        $logCandidates += Get-Item $localLog
    }
    $distLog = Join-Path $Script:RepoRoot "dist\WarrantyChecker\warranty_checker.log"
    if (Test-Path $distLog) {
        $logCandidates += Get-Item $distLog
    }

    if ($logCandidates.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-RUN-03' -Req 'RUN-03' -Tier 2 -Status 'NOT RUN' -Notes 'No runtime warranty_checker.log found (run app main flows with debug logging off and on, then capture logs)')
    }

    $secretPatterns = @(
        '(?i)Authorization\s*:\s*Bearer',
        '(?i)Cookie\s*:\s*\S+',
        '(?i)(password|passwd|api_key|secret_key|access_token)\s*[:=]\s*\S+',
        '-----BEGIN\s+[A-Z ]*PRIVATE KEY-----',
        '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    )
    $hits = @()
    $totalLines = 0
    foreach ($lf in $logCandidates) {
        $lines = @(Get-Content -Path $lf.FullName -Encoding UTF8 -ErrorAction SilentlyContinue)
        $totalLines += $lines.Count
        for ($i = 0; $i -lt $lines.Count; $i++) {
            foreach ($pat in $secretPatterns) {
                if ($lines[$i] -match $pat) {
                    $hits += "$($lf.Name):$($i+1) matches $pat"
                }
            }
        }
    }

    if ($hits.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-RUN-03' -Req 'RUN-03' -Tier 2 -Status 'FAIL' -Notes "Sensitive pattern(s) in log: $(($hits | Select-Object -First 5) -join '; ')")
    }
    return (New-CheckResult -Id 'CHK-RUN-03' -Req 'RUN-03' -Tier 2 -Status 'PASS' -Notes "Scanned $($logCandidates.Count) log file(s) ($totalLines lines): 0 secret/PII patterns found")
}

function Test-ChkRun04 {
    $dataDir = Join-Path $env:LOCALAPPDATA "Bulk Warranty Checker"
    if (-not (Test-Path $dataDir)) {
        return (New-CheckResult -Id 'CHK-RUN-04' -Req 'RUN-04' -Tier 2 -Status 'NOT RUN' -Notes "Per-user runtime data directory '$dataDir' does not exist yet")
    }
    $res = Invoke-ExternalCommand -FilePath "icacls.exe" -ArgumentList @($dataDir, "/t")
    if ($res.ExitCode -ne 0) {
        return (New-CheckResult -Id 'CHK-RUN-04' -Req 'RUN-04' -Tier 2 -Status 'FAIL' -Notes "icacls failed (exit $($res.ExitCode)): $($res.Output)")
    }
    $outPath = Join-Path $Script:EvidenceDir "icacls-appdata.txt"
    [System.IO.File]::WriteAllText($outPath, $res.Output)
    $weak = @()
    foreach ($line in ($res.Output -split "`r?`n")) {
        if ($line -match '(?i)(BUILTIN\\Users|Everyone|Authenticated Users):.*(\((W|M|F|WDAC|WO|GA|GW)\)|[^R]W)') {
            $weak += $line.Trim()
        }
    }
    if ($weak.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-RUN-04' -Req 'RUN-04' -Tier 2 -Status 'FAIL' -Evidence "$($Script:EvidenceRelDir)/icacls-appdata.txt" -Notes "Broad write ACLs on per-user path: $($weak -join '; ')")
    }
    return (New-CheckResult -Id 'CHK-RUN-04' -Req 'RUN-04' -Tier 2 -Status 'PASS' -Evidence "$($Script:EvidenceRelDir)/icacls-appdata.txt" -Notes "Per-user directory '$dataDir' restricts write access to owning user / SYSTEM")
}

function Test-ChkRun05 {
    $evFile = Join-Path $Script:EvidenceDir "run-05-standard-user.json"
    if (-not (Test-Path $evFile)) {
        return (New-CheckResult -Id 'CHK-RUN-05' -Req 'RUN-05' -Tier 2 -Status 'NOT RUN' -Notes "Standard (non-admin) user runtime execution test not recorded at $($Script:EvidenceRelDir)/run-05-standard-user.json")
    }
    $data = Get-Content -Path $evFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($data.is_admin -eq $false -and $data.passed -eq $true) {
        return (New-CheckResult -Id 'CHK-RUN-05' -Req 'RUN-05' -Tier 2 -Status 'PASS' -Evidence "$($Script:EvidenceRelDir)/run-05-standard-user.json" -Notes 'Verified running main app flows as non-admin standard user')
    }
    return (New-CheckResult -Id 'CHK-RUN-05' -Req 'RUN-05' -Tier 2 -Status 'FAIL' -Evidence "$($Script:EvidenceRelDir)/run-05-standard-user.json" -Notes 'Standard-user runtime evidence failed or recorded elevated execution')
}

# ---------------------------------------------------------------------------
# 2.8 Malware & Reputation Checks (CHK-MAL-01..03)
# ---------------------------------------------------------------------------
function Test-ChkMal01 {
    $mpCmd = Find-SecurityTool -Name 'mpcmdrun'
    if (-not $mpCmd) {
        return (New-CheckResult -Id 'CHK-MAL-01' -Req 'MAL-01' -Tier 1 -Status 'NOT RUN' -Notes 'Windows Defender MpCmdRun.exe not found')
    }
    $artifacts = @(Get-ConfiguredArtifacts)
    if ($artifacts.Count -eq 0) {
        return (New-CheckResult -Id 'CHK-MAL-01' -Req 'MAL-01' -Tier 1 -Status 'FAIL' -Notes 'No release artifacts found to scan')
    }

    $logPath = Join-Path $Script:EvidenceDir "defender-scan.log"
    $logRel = "$($Script:EvidenceRelDir)/defender-scan.log"
    $logParts = New-Object System.Collections.Generic.List[string]
    $failures = @()
    $disabledCount = 0

    foreach ($f in $artifacts) {
        $rel = Get-RepoRelativePath $f
        if (-not (Test-Path $f)) {
            $failures += "${rel}: missing"
            continue
        }
        $res = Invoke-ExternalCommand -FilePath $mpCmd -ArgumentList @("-Scan", "-ScanType", "3", "-File", $f, "-DisableRemediation")
        $logParts.Add("=== $rel (exit=$($res.ExitCode)) ===`n$($res.Output)`n")
        if ($res.ExitCode -ne 0) {
            if ($res.Output -match '0x80004005') {
                $disabledCount++
            } else {
                $failures += "${rel}: MpCmdRun exit $($res.ExitCode)"
            }
        }
    }
    [System.IO.File]::WriteAllText($logPath, ($logParts -join "`n"))

    if ($failures.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-MAL-01' -Req 'MAL-01' -Tier 1 -Status 'FAIL' -Evidence $logRel -Notes ($failures -join '; '))
    }
    if ($disabledCount -gt 0) {
        $winDefSvc = Get-Service -Name 'WinDefend' -ErrorAction SilentlyContinue
        $svcState = if ($winDefSvc) { [string]$winDefSvc.Status } else { 'NotFound' }
        return (New-CheckResult -Id 'CHK-MAL-01' -Req 'MAL-01' -Tier 1 -Status 'NOT RUN' -Evidence $logRel -Notes "MpCmdRun.exe failed with hr=0x80004005 (WinDefend service is $svcState; Defender scanning disabled on host)")
    }
    return (New-CheckResult -Id 'CHK-MAL-01' -Req 'MAL-01' -Tier 1 -Status 'PASS' -Evidence $logRel -Notes "Microsoft Defender MpCmdRun scan clean (0 threats) across $($artifacts.Count) artifact(s)")
}

function Test-ChkMal02 {
    $ssDir = Join-Path $Script:EvidenceDir "smartscreen"
    $shots = @()
    if (Test-Path $ssDir) {
        $shots = @(Get-ChildItem -Path $ssDir -File -ErrorAction SilentlyContinue)
    }
    if ($shots.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-MAL-02' -Req 'MAL-02' -Tier 2 -Status 'MANUAL' -Evidence "$($Script:EvidenceRelDir)/smartscreen/" -Notes "$($shots.Count) SmartScreen/signature screenshot(s) attached; requires manual reviewer confirmation")
    }
    return (New-CheckResult -Id 'CHK-MAL-02' -Req 'MAL-02' -Tier 2 -Status 'MANUAL' -Notes 'Pending clean Windows VM download test with SmartScreen enabled and Digital Signatures screenshot')
}

function Test-ChkMal03 {
    return (New-CheckResult -Id 'CHK-MAL-03' -Req 'MAL-03' -Tier 2 -Status 'MANUAL' -Evidence 'security/waivers.md' -Notes 'Conditional manual portal submission if CHK-MAL-01 or users report Defender/SmartScreen false-positive flags')
}

# ---------------------------------------------------------------------------
# 2.9 Distribution Checks (CHK-DIST-01..03)
# ---------------------------------------------------------------------------
function Test-ChkDist01 {
    $dlUrl = [string](Get-JsonProp -Object $Script:Config -Name 'download_url' -Default 'UNKNOWN')
    if ([string]::IsNullOrWhiteSpace($dlUrl) -or $dlUrl -match '^(UNKNOWN|TBD)$') {
        return (New-CheckResult -Id 'CHK-DIST-01' -Req 'DIST-01' -Tier 1 -Status 'FAIL' -Evidence (Get-RepoRelativePath $Script:ConfigPath) -Notes "Official download_url is '$dlUrl' (must be configured HTTPS URL)")
    }
    $uri = $null
    if (-not [System.Uri]::TryCreate($dlUrl, [System.UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -ne 'https') {
        return (New-CheckResult -Id 'CHK-DIST-01' -Req 'DIST-01' -Tier 1 -Status 'FAIL' -Evidence (Get-RepoRelativePath $Script:ConfigPath) -Notes "download_url '$dlUrl' is not a valid https:// URL")
    }
    $resp = Invoke-WebRequest -Method Head -Uri $dlUrl -UseBasicParsing -TimeoutSec 15
    if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) {
        return (New-CheckResult -Id 'CHK-DIST-01' -Req 'DIST-01' -Tier 1 -Status 'PASS' -Notes "HTTPS HEAD $dlUrl returned HTTP $($resp.StatusCode)")
    }
    return (New-CheckResult -Id 'CHK-DIST-01' -Req 'DIST-01' -Tier 1 -Status 'FAIL' -Notes "HTTPS HEAD $dlUrl returned HTTP $($resp.StatusCode)")
}

function Test-ChkDist02 {
    $relUrl = [string](Get-JsonProp -Object $Script:Config -Name 'release_notes_url' -Default '')
    if ([string]::IsNullOrWhiteSpace($relUrl)) {
        $relUrl = [string](Get-JsonProp -Object $Script:Config -Name 'download_url' -Default 'UNKNOWN')
    }
    if ([string]::IsNullOrWhiteSpace($relUrl) -or $relUrl -match '^(UNKNOWN|TBD)$') {
        return (New-CheckResult -Id 'CHK-DIST-02' -Req 'DIST-02' -Tier 1 -Status 'FAIL' -Evidence (Get-RepoRelativePath $Script:ConfigPath) -Notes "Release page URL is '$relUrl' (cannot verify published SHA-256 hashes & instructions)")
    }
    $resp = Invoke-WebRequest -Uri $relUrl -UseBasicParsing -TimeoutSec 15
    $body = [string]$resp.Content
    $sumsPath = Join-Path $Script:EvidenceDir "SHA256SUMS.txt"
    if (-not (Test-Path $sumsPath)) {
        return (New-CheckResult -Id 'CHK-DIST-02' -Req 'DIST-02' -Tier 1 -Status 'FAIL' -Notes 'Local SHA256SUMS.txt missing for comparison against release page')
    }
    $missingHashes = @()
    foreach ($line in (Get-Content $sumsPath -Encoding UTF8)) {
        if ($line -match '^([0-9a-f]{64})\s+(.+)$') {
            if ($body -notmatch [regex]::Escape($matches[1])) {
                $missingHashes += $matches[2].Trim()
            }
        }
    }
    if ($missingHashes.Count -gt 0 -or $body -notmatch '(?i)SHA-?256|Get-FileHash') {
        return (New-CheckResult -Id 'CHK-DIST-02' -Req 'DIST-02' -Tier 1 -Status 'FAIL' -Notes "Release page missing verification instructions or SHA-256 hash(es) for: $($missingHashes -join ', ')")
    }
    return (New-CheckResult -Id 'CHK-DIST-02' -Req 'DIST-02' -Tier 1 -Status 'PASS' -Notes "Published release page $relUrl contains matching SHA-256 hashes and verification instructions")
}

function Test-ChkDist03 {
    $verifyMd = Join-Path $Script:RepoRoot "docs\security\VERIFY.md"
    if (-not (Test-Path $verifyMd)) {
        return (New-CheckResult -Id 'CHK-DIST-03' -Req 'DIST-03' -Tier 2 -Status 'FAIL' -Notes 'docs/security/VERIFY.md not found')
    }
    $content = Get-Content -Path $verifyMd -Raw -Encoding UTF8
    $missing = @()
    if ($content -notmatch '(?i)Digital Signatures') { $missing += 'Digital Signatures tab' }
    if ($content -notmatch '(?i)Signer name') { $missing += 'signer name' }
    if ($content -notmatch 'Get-FileHash') { $missing += 'Get-FileHash' }
    if ($content -notmatch 'gh attestation verify') { $missing += 'gh attestation verify' }
    if ($missing.Count -gt 0) {
        return (New-CheckResult -Id 'CHK-DIST-03' -Req 'DIST-03' -Tier 2 -Status 'FAIL' -Evidence 'docs/security/VERIFY.md' -Notes "Missing required topic(s): $($missing -join ', ')")
    }
    return (New-CheckResult -Id 'CHK-DIST-03' -Req 'DIST-03' -Tier 2 -Status 'PASS' -Evidence 'docs/security/VERIFY.md' -Notes 'All 4 verification topics present (Digital Signatures tab, signer name, Get-FileHash, gh attestation verify)')
}

# ---------------------------------------------------------------------------
# 2.10 External Certifications (CHK-EXT-01..05) — Always MANUAL
# ---------------------------------------------------------------------------
function Test-ChkExtGeneric {
    param([string]$CheckId, [string]$ReqId, [string]$Label)
    $extDir = Join-Path $Script:RepoRoot "security\evidence\external"
    if (Test-Path $extDir) {
        $matches = @(Get-ChildItem -Path $extDir -File -ErrorAction SilentlyContinue | Where-Object {
            $_.Name -match "^$([regex]::Escape($ReqId))\b" -or $_.Name -match "^$([regex]::Escape($CheckId))\b"
        })
        if ($matches.Count -gt 0) {
            $rel = Get-RepoRelativePath $matches[0].FullName
            return (New-CheckResult -Id $CheckId -Req $ReqId -Tier 3 -Status 'MANUAL' -Evidence $rel -Notes "Issued external document recorded for ${Label}: $rel")
        }
    }
    return (New-CheckResult -Id $CheckId -Req $ReqId -Tier 3 -Status 'MANUAL' -Notes "MANUAL (not obtained): no issued $Label certificate/report in security/evidence/external/")
}

function Test-ChkExt01 { return (Test-ChkExtGeneric -CheckId 'CHK-EXT-01' -ReqId 'EXT-01' -Label 'Common Criteria (ISO/IEC 15408) / IC3S') }
function Test-ChkExt02 { return (Test-ChkExtGeneric -CheckId 'CHK-EXT-02' -ReqId 'EXT-02' -Label 'STQC (MeitY)') }
function Test-ChkExt03 { return (Test-ChkExtGeneric -CheckId 'CHK-EXT-03' -ReqId 'EXT-03' -Label 'CERT-In empanelled VAPT') }
function Test-ChkExt04 { return (Test-ChkExtGeneric -CheckId 'CHK-EXT-04' -ReqId 'EXT-04' -Label 'Independent penetration test') }
function Test-ChkExt05 { return (Test-ChkExtGeneric -CheckId 'CHK-EXT-05' -ReqId 'EXT-05' -Label 'Microsoft Store / WACK certification') }

# ---------------------------------------------------------------------------
# Check Registry & Execution
# ---------------------------------------------------------------------------
$checkRegistry = @(
    @{ Id = 'CHK-SIGN-01'; Req = 'SIGN-01'; Tier = 1; Fn = { Test-ChkSign01 } },
    @{ Id = 'CHK-SIGN-02'; Req = 'SIGN-02'; Tier = 1; Fn = { Test-ChkSign02 } },
    @{ Id = 'CHK-SIGN-03'; Req = 'SIGN-03'; Tier = 1; Fn = { Test-ChkSign03 } },
    @{ Id = 'CHK-SIGN-04'; Req = 'SIGN-04'; Tier = 1; Fn = { Test-ChkSign04 } },
    @{ Id = 'CHK-SIGN-05'; Req = 'SIGN-05'; Tier = 1; Fn = { Test-ChkSign05 } },
    @{ Id = 'CHK-SIGN-06'; Req = 'SIGN-06'; Tier = 1; Fn = { Test-ChkSign06 } },
    @{ Id = 'CHK-SIGN-07'; Req = 'SIGN-07'; Tier = 2; Fn = { Test-ChkSign07 } },

    @{ Id = 'CHK-BIN-01'; Req = 'BIN-01'; Tier = 1; Fn = { Test-ChkBin01 } },
    @{ Id = 'CHK-BIN-02'; Req = 'BIN-02'; Tier = 1; Fn = { Test-ChkBin02 } },
    @{ Id = 'CHK-BIN-03'; Req = 'BIN-03'; Tier = 1; Fn = { Test-ChkBin03 } },
    @{ Id = 'CHK-BIN-04'; Req = 'BIN-04'; Tier = 2; Fn = { Test-ChkBin04 } },
    @{ Id = 'CHK-BIN-05'; Req = 'BIN-05'; Tier = 2; Fn = { Test-ChkBin05 } },

    @{ Id = 'CHK-SDEV-01'; Req = 'SDEV-01'; Tier = 1; Fn = { Test-ChkSdev01 } },
    @{ Id = 'CHK-SDEV-02'; Req = 'SDEV-02'; Tier = 1; Fn = { Test-ChkSdev02 } },
    @{ Id = 'CHK-SDEV-03'; Req = 'SDEV-03'; Tier = 2; Fn = { Test-ChkSdev03 } },
    @{ Id = 'CHK-SDEV-04'; Req = 'SDEV-04'; Tier = 2; Fn = { Test-ChkSdev04 } },
    @{ Id = 'CHK-SDEV-05'; Req = 'SDEV-05'; Tier = 2; Fn = { Test-ChkSdev05 } },
    @{ Id = 'CHK-SDEV-06'; Req = 'SDEV-06'; Tier = 2; Fn = { Test-ChkSdev06 } },

    @{ Id = 'CHK-DEP-01'; Req = 'DEP-01'; Tier = 1; Fn = { Test-ChkDep01 } },
    @{ Id = 'CHK-DEP-02'; Req = 'DEP-02'; Tier = 1; Fn = { Test-ChkDep02 } },
    @{ Id = 'CHK-DEP-03'; Req = 'DEP-03'; Tier = 1; Fn = { Test-ChkDep03 } },
    @{ Id = 'CHK-DEP-04'; Req = 'DEP-04'; Tier = 2; Fn = { Test-ChkDep04 } },
    @{ Id = 'CHK-DEP-05'; Req = 'DEP-05'; Tier = 2; Fn = { Test-ChkDep05 } },

    @{ Id = 'CHK-BLD-01'; Req = 'BLD-01'; Tier = 1; Fn = { Test-ChkBld01 } },
    @{ Id = 'CHK-BLD-02'; Req = 'BLD-02'; Tier = 1; Fn = { Test-ChkBld02 } },
    @{ Id = 'CHK-BLD-03'; Req = 'BLD-03'; Tier = 1; Fn = { Test-ChkBld03 } },
    @{ Id = 'CHK-BLD-04'; Req = 'BLD-04'; Tier = 2; Fn = { Test-ChkBld04 } },

    @{ Id = 'CHK-PKG-01'; Req = 'PKG-01'; Tier = 1; Fn = { Test-ChkPkg01 } },
    @{ Id = 'CHK-PKG-02'; Req = 'PKG-02'; Tier = 1; Fn = { Test-ChkPkg02 } },
    @{ Id = 'CHK-PKG-03'; Req = 'PKG-03'; Tier = 1; Fn = { Test-ChkPkg03 } },
    @{ Id = 'CHK-PKG-04'; Req = 'PKG-04'; Tier = 1; Fn = { Test-ChkPkg04 } },
    @{ Id = 'CHK-PKG-05'; Req = 'PKG-05'; Tier = 1; Fn = { Test-ChkPkg05 } },
    @{ Id = 'CHK-PKG-06'; Req = 'PKG-06'; Tier = 2; Fn = { Test-ChkPkg06 } },
    @{ Id = 'CHK-PKG-07'; Req = 'PKG-07'; Tier = 2; Fn = { Test-ChkPkg07 } },
    @{ Id = 'CHK-PKG-08'; Req = 'PKG-08'; Tier = 2; Fn = { Test-ChkPkg08 } },
    @{ Id = 'CHK-PKG-09'; Req = 'PKG-09'; Tier = 2; Fn = { Test-ChkPkg09 } },

    @{ Id = 'CHK-RUN-01'; Req = 'RUN-01'; Tier = 1; Fn = { Test-ChkRun01 } },
    @{ Id = 'CHK-RUN-02'; Req = 'RUN-02'; Tier = 1; Fn = { Test-ChkRun02 } },
    @{ Id = 'CHK-RUN-03'; Req = 'RUN-03'; Tier = 2; Fn = { Test-ChkRun03 } },
    @{ Id = 'CHK-RUN-04'; Req = 'RUN-04'; Tier = 2; Fn = { Test-ChkRun04 } },
    @{ Id = 'CHK-RUN-05'; Req = 'RUN-05'; Tier = 2; Fn = { Test-ChkRun05 } },

    @{ Id = 'CHK-MAL-01'; Req = 'MAL-01'; Tier = 1; Fn = { Test-ChkMal01 } },
    @{ Id = 'CHK-MAL-02'; Req = 'MAL-02'; Tier = 2; Fn = { Test-ChkMal02 } },
    @{ Id = 'CHK-MAL-03'; Req = 'MAL-03'; Tier = 2; Fn = { Test-ChkMal03 } },

    @{ Id = 'CHK-DIST-01'; Req = 'DIST-01'; Tier = 1; Fn = { Test-ChkDist01 } },
    @{ Id = 'CHK-DIST-02'; Req = 'DIST-02'; Tier = 1; Fn = { Test-ChkDist02 } },
    @{ Id = 'CHK-DIST-03'; Req = 'DIST-03'; Tier = 2; Fn = { Test-ChkDist03 } },

    @{ Id = 'CHK-EXT-01'; Req = 'EXT-01'; Tier = 3; Fn = { Test-ChkExt01 } },
    @{ Id = 'CHK-EXT-02'; Req = 'EXT-02'; Tier = 3; Fn = { Test-ChkExt02 } },
    @{ Id = 'CHK-EXT-03'; Req = 'EXT-03'; Tier = 3; Fn = { Test-ChkExt03 } },
    @{ Id = 'CHK-EXT-04'; Req = 'EXT-04'; Tier = 3; Fn = { Test-ChkExt04 } },
    @{ Id = 'CHK-EXT-05'; Req = 'EXT-05'; Tier = 3; Fn = { Test-ChkExt05 } }
)

$selectedChecks = switch ($Tier) {
    '1'   { @($checkRegistry | Where-Object { $_.Tier -eq 1 }) }
    '2'   { @($checkRegistry | Where-Object { $_.Tier -eq 2 }) }
    'all' { $checkRegistry }
}

$results = New-Object System.Collections.Generic.List[object]
foreach ($entry in $selectedChecks) {
    $r = Invoke-SecurityCheck -Id $entry.Id -Req $entry.Req -Tier $entry.Tier -Body $entry.Fn
    $results.Add($r)
}

$waivers = @(Get-ActiveWaivers)
$activeTier2WaiverMap = @{}
foreach ($w in $waivers) {
    if ($w.Tier -eq 2 -and -not $w.IsExpired) {
        $activeTier2WaiverMap[$w.CheckId] = $w
    }
}

$resultById = @{}
foreach ($r in $results) {
    $resultById[$r.id] = $r
}

# ---------------------------------------------------------------------------
# Standards Verdict & Claim Level Computation (checks.md §4, req §4)
# ---------------------------------------------------------------------------
$standardsSpec = @(
    @{ Name = 'Microsoft Authenticode'; Checks = @('CHK-SIGN-01', 'CHK-SIGN-02', 'CHK-SIGN-03', 'CHK-SIGN-06'); AlwaysManual = $false },
    @{ Name = 'CA/B Code Signing BR (key and cert rules)'; Checks = @('CHK-SIGN-03', 'CHK-SIGN-04', 'CHK-SIGN-07'); AlwaysManual = $false },
    @{ Name = 'RFC 3161 timestamping'; Checks = @('CHK-SIGN-02'); AlwaysManual = $false },
    @{ Name = 'Microsoft SDL (binary hardening)'; Checks = @('CHK-BIN-01', 'CHK-BIN-02', 'CHK-BIN-03', 'CHK-BIN-04', 'CHK-BIN-05'); AlwaysManual = $false },
    @{ Name = 'NIST SSDF (SP 800-218)'; Checks = @('CHK-SDEV-01', 'CHK-SDEV-02', 'CHK-SDEV-03', 'CHK-SDEV-04', 'CHK-SDEV-05', 'CHK-SDEV-06', 'CHK-DEP-01', 'CHK-DEP-02', 'CHK-DEP-03', 'CHK-DEP-04', 'CHK-DEP-05', 'CHK-BLD-01', 'CHK-BLD-02', 'CHK-BLD-03', 'CHK-BLD-04'); AlwaysManual = $false },
    @{ Name = 'SLSA Build L2'; Checks = @('CHK-BLD-01', 'CHK-BLD-02', 'CHK-BLD-03', 'CHK-SIGN-05'); AlwaysManual = $false },
    @{ Name = 'CWE Top 25 coverage'; Checks = @('CHK-SDEV-02'); AlwaysManual = $false },
    @{ Name = 'SBOM (CycloneDX)'; Checks = @('CHK-DEP-03'); AlwaysManual = $false },
    @{ Name = 'Installer hygiene baseline'; Checks = @('CHK-PKG-01', 'CHK-PKG-02', 'CHK-PKG-03', 'CHK-PKG-04', 'CHK-PKG-05', 'CHK-PKG-06', 'CHK-PKG-07', 'CHK-PKG-08', 'CHK-PKG-09'); AlwaysManual = $false },
    @{ Name = 'Malware / reputation baseline'; Checks = @('CHK-MAL-01', 'CHK-MAL-02'); AlwaysManual = $false },
    @{ Name = 'ISO/IEC 15408 / IC3S, STQC, CERT-In'; Checks = @('CHK-EXT-01', 'CHK-EXT-02', 'CHK-EXT-03'); AlwaysManual = $true }
)

$standardsVerdicts = @()
foreach ($std in $standardsSpec) {
    $applicable = @()
    $passed = 0
    $obtainedExt = 0
    foreach ($cid in $std.Checks) {
        if (-not $resultById.ContainsKey($cid)) { continue }
        $cr = $resultById[$cid]
        if ($cr.status -eq 'N/A') { continue }
        $applicable += $cid
        if ($cr.status -eq 'PASS') { $passed++ }
        if ($std.AlwaysManual -and $cr.notes -match '^Issued external document') { $obtainedExt++ }
    }
    $verdict = if ($std.AlwaysManual) {
        if ($obtainedExt -eq $std.Checks.Count -and $std.Checks.Count -gt 0) {
            "Certified (all $obtainedExt issued documents attached)"
        } elseif ($obtainedExt -gt 0) {
            "Partial ($obtainedExt of $($std.Checks.Count) issued; always manual)"
        } else {
            "Not met (always manual; 0 of $($std.Checks.Count) obtained)"
        }
    } elseif ($applicable.Count -eq 0) {
        "Not run (out of -Tier '$Tier' scope)"
    } elseif ($passed -eq $applicable.Count) {
        "Evidence complete"
    } elseif ($passed -gt 0) {
        "Partial ($passed of $($applicable.Count))"
    } else {
        "Not met"
    }
    $standardsVerdicts += [ordered]@{
        standard = $std.Name
        verdict  = $verdict
        checks   = ($std.Checks -join ', ')
    }
}

$t1Applicable = @($results | Where-Object { $_.tier -eq 1 -and $_.status -ne 'N/A' })
$t1Passed = @($t1Applicable | Where-Object { $_.status -eq 'PASS' })
$t2Applicable = @($results | Where-Object { $_.tier -eq 2 -and $_.status -ne 'N/A' })
$t2Passed = @($t2Applicable | Where-Object { $_.status -eq 'PASS' })
$t2Satisfied = @($t2Applicable | Where-Object { $_.status -eq 'PASS' -or $activeTier2WaiverMap.ContainsKey($_.id) })
$manualPending = @($results | Where-Object { $_.status -eq 'MANUAL' })
$extIssued = @($results | Where-Object { $_.tier -eq 3 -and $_.notes -match '^Issued external document' })

$claimLevel = if ($Tier -eq '2') {
    # Tier 1 was not run in -Tier 2 mode; fail closed to L0
    'L0'
} elseif ($t1Applicable.Count -gt 0 -and $t1Passed.Count -eq $t1Applicable.Count) {
    if ($Tier -eq 'all' -and $t2Satisfied.Count -eq $t2Applicable.Count) {
        if ($extIssued.Count -gt 0) { 'L3' } else { 'L2' }
    } else {
        'L1'
    }
} else {
    'L0'
}

# ---------------------------------------------------------------------------
# Artifact Inventory & Report Generation
# ---------------------------------------------------------------------------
$productName = if ($Script:Config -and $Script:Config.product_name) { [string]$Script:Config.product_name } else { "Bulk Warranty Checker" }
$utcNow = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
$gitShaRes = Invoke-ExternalCommand -FilePath "git" -ArgumentList @("-C", $Script:RepoRoot, "rev-parse", "--short", "HEAD")
$commitSha = if ($gitShaRes.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($gitShaRes.Output)) { $gitShaRes.Output.Trim() } else { "NO-COMMITS" }
$runnerId = if ($env:GITHUB_RUN_ID) { "github-actions/$env:GITHUB_RUN_ID" } else { "local/$env:COMPUTERNAME" }

$artifactSummary = @()
foreach ($f in (Get-ConfiguredArtifacts)) {
    $rel = Get-RepoRelativePath $f
    if (Test-Path $f) {
        try {
            $hash = (Get-FileHash -Path $f -Algorithm SHA256).Hash.ToLowerInvariant()
            $ext = [System.IO.Path]::GetExtension($f).ToLowerInvariant()
            if ($ext -in @('.exe', '.msi', '.dll', '.sys', '.msix')) {
                $sig = Get-AuthenticodeSignature -FilePath $f
                $signer = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { "NotSigned ($($sig.Status))" }
                $ts = if ($sig.TimeStamperCertificate) { $sig.TimeStamperCertificate.Subject } else { "None" }
            } else {
                $signer = "N/A (archive)"
                $ts = "N/A"
            }
            $artifactSummary += [ordered]@{
                name      = $rel
                sha256    = $hash
                signer    = $signer
                timestamp = $ts
            }
        } catch {
            $artifactSummary += [ordered]@{
                name      = $rel
                sha256    = "ERROR: $($_.Exception.Message)"
                signer    = "ERROR"
                timestamp = "ERROR"
            }
        }
    } else {
        $artifactSummary += [ordered]@{
            name      = $rel
            sha256    = "MISSING"
            signer    = "MISSING"
            timestamp = "MISSING"
        }
    }
}

$reportJson = [ordered]@{
    product            = $productName
    version            = $Version
    generated_utc      = $utcNow
    commit             = $commitSha
    runner             = $runnerId
    tier_scope         = $Tier
    config_error       = $Script:ConfigError
    claim_level        = $claimLevel
    summary            = [ordered]@{
        tier1_passed     = $t1Passed.Count
        tier1_applicable = $t1Applicable.Count
        tier2_passed     = $t2Passed.Count
        tier2_applicable = $t2Applicable.Count
        manual_pending   = $manualPending.Count
    }
    standards_verdicts = $standardsVerdicts
    checks             = $results.ToArray()
    waivers            = @($waivers | ForEach-Object {
        [ordered]@{
            id        = $_.CheckId
            tier      = $_.Tier
            owner     = $_.Owner
            reason    = $_.Reason
            expires   = $_.Expires
            expired   = $_.IsExpired
        }
    })
    artifacts          = $artifactSummary
}

$jsonOutPath = Join-Path $Script:EvidenceDir "security-report.json"
$mdOutPath = Join-Path $Script:EvidenceDir "SECURITY-REPORT.md"
[System.IO.File]::WriteAllText($jsonOutPath, ($reportJson | ConvertTo-Json -Depth 6), [System.Text.UTF8Encoding]::new($false))

# Build SECURITY-REPORT.md matching checks.md §5 format
$md = New-Object System.Text.StringBuilder
[void]$md.AppendLine("# Security Report — $productName $Version")
[void]$md.AppendLine("Generated: $utcNow | Commit: $commitSha | Runner: $runnerId")
[void]$md.AppendLine("")
[void]$md.AppendLine("## Result")
[void]$md.AppendLine("Claim level: $claimLevel")
[void]$md.AppendLine("Tier 1: $($t1Passed.Count)/$($t1Applicable.Count)   Tier 2: $($t2Passed.Count)/$($t2Applicable.Count)   Manual pending: $($manualPending.Count)")
if ($Script:ConfigError) {
    [void]$md.AppendLine("> Config error: $($Script:ConfigError)")
}
[void]$md.AppendLine("")
[void]$md.AppendLine("## Standards verdict")
[void]$md.AppendLine("| Standard | Verdict | Checks |")
[void]$md.AppendLine("|---|---|---|")
foreach ($sv in $standardsVerdicts) {
    [void]$md.AppendLine("| $($sv.standard) | $($sv.verdict) | $($sv.checks) |")
}
[void]$md.AppendLine("")
[void]$md.AppendLine("## Check results")
[void]$md.AppendLine("| ID | Tier | Status | Evidence file | Notes |")
[void]$md.AppendLine("|---|---|---|---|---|")
foreach ($cr in $results) {
    $evCol = if ($cr.evidence) { $cr.evidence } else { "-" }
    $noteCol = ($cr.notes -replace '\|', '\|' -replace "`r?`n", ' ')
    [void]$md.AppendLine("| $($cr.id) | $($cr.tier) | $($cr.status) | $evCol | $noteCol |")
}
[void]$md.AppendLine("")
[void]$md.AppendLine("## Failures and required actions")
$nonPassGating = @($results | Where-Object { $_.status -in @('FAIL', 'NOT RUN') })
if ($nonPassGating.Count -eq 0) {
    [void]$md.AppendLine("None.")
} else {
    foreach ($np in $nonPassGating) {
        $actionHint = if ($np.status -eq 'NOT RUN') { "Install required tool / supply required evidence and re-run." } else { "Resolve gap described in output and re-run." }
        $bt = [char]96
        [void]$md.AppendLine(("- **{0}** ({1}{2}{1}, Tier {3}, **{4}**): {5} *Fix:* {6}" -f $np.id, $bt, $np.req, $np.tier, $np.status, $np.notes, $actionHint))
    }
}
[void]$md.AppendLine("")
[void]$md.AppendLine("## Waivers in effect")
$activeWaiversList = @($waivers | Where-Object { -not $_.IsExpired -and $_.Tier -eq 2 })
if ($activeWaiversList.Count -eq 0) {
    [void]$md.AppendLine("None.")
} else {
    [void]$md.AppendLine("| ID | Owner | Reason | Expires |")
    [void]$md.AppendLine("|---|---|---|---|")
    foreach ($w in $activeWaiversList) {
        [void]$md.AppendLine("| $($w.CheckId) | $($w.Owner) | $($w.Reason) | $($w.Expires) |")
    }
}
[void]$md.AppendLine("")
[void]$md.AppendLine("## Artifacts and hashes")
[void]$md.AppendLine("| Name | SHA-256 | Signer | Timestamp |")
[void]$md.AppendLine("|---|---|---|---|")
foreach ($art in $artifactSummary) {
    [void]$md.AppendLine("| $($art.name) | ``$($art.sha256)`` | $($art.signer) | $($art.timestamp) |")
}

[System.IO.File]::WriteAllText($mdOutPath, $md.ToString(), [System.Text.UTF8Encoding]::new($false))

# ---------------------------------------------------------------------------
# Fail-Closed Exit Gate
# ---------------------------------------------------------------------------
Write-Host "Security report written to $($Script:EvidenceRelDir)/SECURITY-REPORT.md and security-report.json"
Write-Host "Claim Level: $claimLevel | Tier 1: $($t1Passed.Count)/$($t1Applicable.Count) PASS | Tier 2: $($t2Passed.Count)/$($t2Applicable.Count) PASS | Manual pending: $($manualPending.Count)"

if ($Script:ConfigError) {
    Write-Error $Script:ConfigError
    exit 1
}

if ($Tier -eq '2') {
    $t2UnwaivedFail = @($t2Applicable | Where-Object {
        $_.status -eq 'NOT RUN' -or ($_.status -eq 'FAIL' -and -not $activeTier2WaiverMap.ContainsKey($_.id))
    })
    if ($t2UnwaivedFail.Count -gt 0) {
        exit 1
    }
    exit 0
}

# For -Tier 1 or -Tier all: exit 0 ONLY if every applicable Tier 1 check is PASS
if ($t1Applicable.Count -gt 0 -and $t1Passed.Count -eq $t1Applicable.Count) {
    exit 0
}
exit 1
