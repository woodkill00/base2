# Offline only. Run from a private local extraction directory on 64-bit Windows.
$ErrorActionPreference = 'Stop'
$Distro = 'Ubuntu-24.04'
$Token = 'AP-' + [guid]::NewGuid().ToString('N')
$Pins = [ordered]@{
    'publication_replay.py' = '673a5b9612cf7a7262548d0b56d7b3bbfdca9a138bafb95cb76ad799e77b449c'
    'publication_supervisor.py' = 'fe2b4fbca3205d694e0a141f508bab87605825bfac8094c62c035f74e272bb57'
    'publication_launcher.py' = 'c91deff8c93f9d83324fcdf3e1e6d8891f0c90e1013addd6a51aeca35872cb31'
}
function Write-Receipt($Stage,$State,$Code,$Cause,$Detail) {
    $event = [ordered]@{attempt=$Token; distribution=$Distro; mode='fixture'; stage=$Stage
        state=$State; exit=$Code; cause=$Cause; detail=$Detail}
    $line = ConvertTo-Json -InputObject $event -Compress -Depth 6
    [Console]::Out.WriteLine($line)
    [Console]::Out.Flush()
}
function Invoke-Bridge([string[]]$Tail,[bool]$Simulate) {
    $p = New-Object System.Diagnostics.Process
    $info = $p.StartInfo
    $info.FileName = [IO.Path]::Combine([Environment]::SystemDirectory,'wsl.exe')
    $info.WorkingDirectory = $PSScriptRoot
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.RedirectStandardInput = $true
    $vector = @('--distribution',$Distro,'--exec') + $Tail
    foreach ($atom in $vector) {
        if ($atom -cnotmatch '\A[A-Za-z0-9_./-]+\z') { throw 'argv' }
    }
    if ($info.PSObject.Properties['ArgumentList']) {
        foreach ($atom in $vector) { [void]$info.ArgumentList.Add($atom) }
    } else {
        # Windows PowerShell 5.1. Only fixed, space-free atoms reach CreateProcess.
        $info.Arguments = $vector -join ' '
    }
    try {
        try {
            if ($Simulate) { throw [ComponentModel.Win32Exception]::new(2) }
            if (!$p.Start()) { throw 'start' }
        } catch { return @{State='command-not-started'; Code=$null; Cause='Local launcher could not start.'} }
        $outTask = $p.StandardOutput.ReadToEndAsync()
        $errTask = $p.StandardError.ReadToEndAsync()
        $p.StandardInput.Close()
        if (!$p.WaitForExit(45000)) {
            try { $p.Kill() } catch {}
            return @{State='timeout'; Code=$null; Cause='Bridge timed out. Linux cleanup unverified.'}
        }
        $code = $p.ExitCode
        if (!$outTask.Wait(2000) -or !$errTask.Wait(2000)) {
            return @{State='missing'; Code=$code; Cause='Bridge output incomplete.'}
        }
        return @{State='exited'; Code=$code; Out=$outTask.Result; Err=$errTask.Result}
    } finally { $p.Dispose() }
}
$stage = 'local-source'
$code = $null
try {
    if ($args.Count -or ![Environment]::Is64BitProcess -or $PSScriptRoot -cnotmatch '\A[A-Za-z]:\\') { throw 'unsupported' }
    if ([IO.DriveInfo]::new($PSScriptRoot.Substring(0,1)).DriveType -ne 'Fixed') { throw 'drive' }
    $dir = Get-Item -LiteralPath $PSScriptRoot -Force
    while ($dir) {
        if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'link' }
        $dir = $dir.Parent
    }
    foreach ($file in @($PSCommandPath) + @($Pins.Keys | ForEach-Object { Join-Path $PSScriptRoot $_ })) {
        if ((Get-Item -LiteralPath $file -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'link' }
    }
    $expected = @()
    foreach ($name in $Pins.Keys) {
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $PSScriptRoot $name)).Hash -ne $Pins[$name]) { throw 'pin' }
        $expected += $Pins[$name] + '  ' + $name
    }
    $fixture = @('/usr/bin/python3','-I','-B','publication_replay.py','linux',$Token)
    foreach ($stage in 'simulated-launch','wsl-source','linux-fixture') {
        $code = $null
        Write-Receipt $stage 'not-started' $null $null $null
        $tail = $fixture
        if ($stage -eq 'wsl-source') { $tail = @('/usr/bin/sha256sum') + @($Pins.Keys) }
        $result = Invoke-Bridge -Tail $tail -Simulate ($stage -eq 'simulated-launch')
        $code = $result.Code
        if ($result.State -ne 'exited') {
            Write-Receipt $stage $result.State $code $result.Cause $null
            if ($stage -eq 'simulated-launch' -and $result.State -eq 'command-not-started' -and $null -eq $code) { continue }
            exit 2
        }
        $cause = 'Unexpected output withheld.'
        if (!$result.Out -and !$result.Err) { $cause = 'No output from bridge.' }
        if ($stage -eq 'wsl-source') {
            if ($code -ne 0 -or $result.Err -or $result.Out.Replace([string][char]13,'') -cne (($expected -join [char]10) + [char]10)) {
                Write-Receipt $stage 'blocked' $code "WSL source verification failed. $cause" $null
                exit 2
            }
            Write-Receipt $stage 'verified' $code $null $null
            continue
        }
        # Accept exactly the pinned emitter's one-line negative fixture, with bounded variable fields.
        $template = '{"schemaVersion":1,"distribution":null,"approval":null,"attempt":"TOKEN","at":"TIME","bridge":"exited","bridgeExit":1,"inner":"recorded","push":"invoked","first":{"stage":"push","reason":"unexpected-exit","exit":1},"storage":"ok","mode":"fixture","stdout":"empty","stderr":"empty","lookupExit":2,"issue":{"id":"workflow-permission","cause":"GitHub refused workflow creation or update with this credential.","sourceClass":"git","stdout":"empty","stderr":"present"},"elapsedMs":ELAPSED,"disposition":"blocked"}'
        $pattern = '\A' + [regex]::Escape($template.Replace('TOKEN',$Token)).Replace('TIME','[0-9T:.+-]{20,36}').Replace('ELAPSED','[0-9]{1,6}') + '\r?\n\z'
        if ($stage -ne 'linux-fixture' -or $code -ne 1 -or $result.Out -or $result.Err.Length -gt 2048 -or $result.Err -cnotmatch $pattern) {
            Write-Receipt $stage 'unverified' $code $cause $null
            exit 2
        }
        $receipt = ConvertFrom-Json -InputObject $result.Err
        Write-Receipt $stage 'expected-rejection' $code $receipt.issue.cause $receipt
    }
    exit 0
} catch {
    [Console]::Error.WriteLine(('{"mode":"fixture","stage":"' + $stage + '","state":"blocked","cause":"Local validation or recording failed. Details withheld."}'))
    exit 2
}
