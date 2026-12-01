#requires -Version 5.1
# Dependency-free harness. All PAC/native CLI boundaries are replaced in unit
# cases; integration uses a copied repository with a fake CLI, never Redmine.
param([switch] $AllowPowerShell7)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0
if (-not $AllowPowerShell7 -and
    ($PSVersionTable.PSEdition -ne 'Desktop' -or $PSVersionTable.PSVersion.Major -ne 5 -or
     $PSVersionTable.PSVersion.Minor -ne 1)) { throw 'Windows PowerShell 5.1 required' }
Write-Host ('PowerShell under test: ' + $PSVersionTable.PSVersion + '; ' + $PSVersionTable.PSEdition)
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
Import-Module (Join-Path $repo 'scripts\RedmineReadonly.Launcher.psm1') -Force
$module = Get-Module RedmineReadonly.Launcher
$temporary = Join-Path ([IO.Path]::GetTempPath()) ('launcher-' + [Guid]::NewGuid().ToString('N'))
$fixture = Join-Path $temporary 'fixture'
$null = New-Item -ItemType Directory -Path (Join-Path $fixture '.venv\Scripts') -Force
$null = New-Item -ItemType Directory -Path (Join-Path $fixture 'src\redmine_readonly') -Force
Set-Content -LiteralPath (Join-Path $fixture '.venv\Scripts\python.exe') -Value 'placeholder'
Set-Content -LiteralPath (Join-Path $fixture 'src\redmine_readonly\windows_launcher.py') -Value 'placeholder'
Set-Content -LiteralPath (Join-Path $fixture 'config.toml') -Value 'placeholder'
$originals = & $module {
    $saved = @{}
    foreach ($name in @('Invoke-ReadonlyHelper', 'Get-ReadonlySystemProxy', 'Invoke-ReadonlyCli',
        'Get-ReadonlyEnvironment', 'Set-ReadonlyEnvironment', 'Restore-ReadonlyEnvironment',
        'Test-ReadonlyContainedOutput', 'Resolve-ReadonlyFinalDirectory')) {
        $saved[$name] = (Get-Item ('Function:' + $name)).ScriptBlock
    }
    return $saved
}
$script:count = 0
$script:testLinks = @()
function Assert-True {
    param($Condition, [string] $Description = 'assertion')
    if (-not $Condition) { throw ('FAILED: ' + $Description) }
}
function Test-Case {
    param([string] $Name, [scriptblock] $Body)
    & $module {
        param($Saved)
        foreach ($name in $Saved.Keys) { Set-Item ('Function:script:' + $name) $Saved[$name] }
        $script:state = @{ pac = 0; cli = 0; helper = 0; code = 0; failCli = $false;
            failHelper = $false; failRestore = $false; failPac = $false; nullPac = $false;
            snapshot = @{ Exists = $true; Value = 'http://original.example.invalid:8080' };
            environment = 'http://original.example.invalid:8080'; selected = 'http://chosen.example.invalid:8080';
            target = 'https://redmine.example.invalid/redmine/users/current.json';
            requestsConflict = $false; restore = 0; args = @(); python = ''; message = $null;
            helperCalls = @(); targets = @{}; routes = @{}; pacTargets = @() }
        function script:Invoke-ReadonlyHelper {
            param($Python, $Message)
            $script:state.helper++
            $script:state.message = $Message.Clone()
            $script:state.helperCalls += $script:state.message
            if ($Message.stage -eq 'target') {
                if ($script:state.targets.ContainsKey($Message.command)) {
                    return @{ url = $script:state.targets[$Message.command] }
                }
                return @{ url = $script:state.target }
            }
            if ($script:state.failHelper -or $script:state.requestsConflict) { throw 'FAKE-SECRET internal-url' }
            return @{ ok = $true }
        }
        function script:Get-ReadonlySystemProxy {
            param($Target)
            $script:state.pac++
            $script:state.pacTarget = $Target.AbsoluteUri
            $script:state.pacTargets += $Target.AbsoluteUri
            if ($script:state.routes.ContainsKey($Target.AbsoluteUri)) {
                return [Uri] $script:state.routes[$Target.AbsoluteUri]
            }
            if ($script:state.failPac) { throw 'FAKE-SECRET internal-url' }
            if ($script:state.nullPac) { return $null }
            return [Uri] $script:state.selected
        }
        function script:Invoke-ReadonlyCli {
            param($Python, $Arguments)
            $script:state.cli++
            $script:state.python = $Python
            $script:state.args = $Arguments
            $script:state.cliEnvironment = $script:state.environment
            if ($script:state.failCli) { throw 'FAKE-SECRET simulated interruption' }
            return $script:state.code
        }
        # String-only unit cases must never touch fictional drives/shares.
        function script:Resolve-ReadonlyFinalDirectory { param($Path, $AllowMissing) return $Path }
        function script:Get-ReadonlyEnvironment { return $script:state.snapshot.Clone() }
        function script:Set-ReadonlyEnvironment { param($Value) $script:state.environment = $Value }
        function script:Restore-ReadonlyEnvironment {
            param($Snapshot)
            $script:state.restore++
            if ($script:state.failRestore) { throw 'FAKE-SECRET cleanup' }
            if ($Snapshot.Exists) { $script:state.environment = $Snapshot.Value }
            else { $script:state.environment = $null }
        }
    } $originals
    & $Body
    $script:count++
    Write-Host ('PASS: ' + $Name)
}
function State { return (& $module { return $script:state }) }
function Launch { param([hashtable] $Options) return (Invoke-ReadonlyLauncher $fixture $Options) }
try {
    Test-Case 'Inherit defaults preserve settings without PAC' {
        Assert-True ((Launch @{ Command = 'check' }) -eq 0)
        $s = State
        Assert-True ($s.pac -eq 0 -and $s.restore -eq 0 -and $s.cli -eq 1)
        Assert-True ($s.environment -eq $s.snapshot.Value)
        Assert-True ($s.python -eq (Join-Path $fixture '.venv\Scripts\python.exe'))
        Assert-True ($s.args[4] -eq (Join-Path $fixture 'config.toml'))
    }
    Test-Case 'different cwd and explicit relative config use repository' {
        $before = Get-Location
        try {
            Set-Location -LiteralPath $temporary
            Assert-True ((Launch @{ Command = 'check'; ConfigPath = 'config.toml' }) -eq 0)
            Assert-True ((Get-Location).Path -eq $temporary)
            Assert-True ((State).args[4] -eq (Join-Path $fixture 'config.toml'))
        } finally { Set-Location -LiteralPath $before.Path }
    }
    Test-Case 'followup fixed arguments use repository from different cwd' {
        $rules = Join-Path $fixture '架空 rules (sample).toml'
        Set-Content -LiteralPath $rules -Value 'placeholder'
        $before = Get-Location
        try {
            Set-Location -LiteralPath $temporary
            Assert-True ((Launch @{Command='export'; Project='42'; OutputDir='C:\Exports';
                FollowupConfig='架空 rules (sample).toml'; AsOf='2026-10-23';
                Fields='extended'; IncludeJstColumns=$true}) -eq 0)
            $actual = (State).args
            Assert-True ($actual[-4] -ceq '--followup-config' -and $actual[-3] -ceq $rules)
            Assert-True ($actual[-2] -ceq '--as-of' -and $actual[-1] -ceq '2026-10-23')
            Assert-True ((Get-Location).Path -eq $temporary)
        } finally { Set-Location -LiteralPath $before.Path }
    }
    foreach ($mode in @('Inherit', 'System')) {
        Test-Case ('followup absolute path and default date in ' + $mode) {
            $rules = Join-Path $fixture '架空 rules (sample).toml'
            Assert-True ((Launch @{Command='export'; Project='42'; OutputDir='C:\Exports';
                ProxyMode=$mode; FollowupConfig=$rules}) -eq 0)
            Assert-True ((State).args[-1] -ceq $rules)
            Assert-True ((State).args -notcontains '--as-of')
            if ($mode -eq 'System') { Assert-True ((State).restore -eq 1) }
        }
    }
    foreach ($bad in @(
        @{Command='check'; FollowupConfig='rules.toml'},
        @{Command='resolve-project'; Project='42'; AsOf='2026-10-23'},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; AsOf='2026-10-23'},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; FollowupConfig=''},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; FollowupConfig='missing.toml'},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; FollowupConfig='架空 rules (sample).toml'; Status='open'},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; FollowupConfig='架空 rules (sample).toml'; AsOf='2026-02-30'},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; FollowupConfig='架空 rules (sample).toml'; AsOf='20261023'},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; FollowupConfig='架空 rules (sample).toml'; AsOf='2026-10-23 --status=5'}
    )) {
        Test-Case 'invalid followup stops before helper PAC environment and CLI' {
            $bad.ProxyMode = 'System'
            Assert-True ((Launch $bad) -eq 3)
            $s = State
            Assert-True ($s.helper -eq 0 -and $s.pac -eq 0 -and $s.cli -eq 0 -and $s.restore -eq 0)
        }
    }
    foreach ($kind in @('check', 'export', 'resolve-project')) {
        Test-Case ('System PROXY uses target for ' + $kind) {
            $s = State
            $endpoint = '/users/current.json'
            $o = @{ Command = $kind; ProxyMode = 'System' }
            if ($kind -ne 'check') { $o.Project = 'sample-project' }
            if ($kind -eq 'export') { $o.OutputDir = 'C:\Exports'; $endpoint = '/issues.json' }
            if ($kind -eq 'resolve-project') { $endpoint = '/projects/sample-project.json' }
            $s.target = 'https://redmine.example.invalid/redmine' + $endpoint
            Assert-True ((Launch $o) -eq 0)
            Assert-True ($s.pacTarget -eq $s.target -and $s.pac -eq 1 -and $s.cli -eq 1)
            Assert-True ($s.cliEnvironment -eq $s.selected -and $s.environment -eq $s.snapshot.Value)
            Assert-True ($s.message.command -eq $kind -and $s.message.decision -eq 'PROXY')
        }
    }
    foreach ($action in @('init', 'scan', 'status')) {
        foreach ($include in @($false, $true)) {
            Test-Case ('detect ' + $action + ' checks all required System URLs; include=' + $include) {
                $s = State
                $s.targets = @{
                    check = 'https://redmine.example.invalid/redmine/users/current.json'
                    'resolve-project' = 'https://redmine.example.invalid/redmine/projects/42.json'
                    export = 'https://redmine.example.invalid/redmine/issues.json'
                    'project-list' = 'https://redmine.example.invalid/redmine/projects.json'
                }
                $db = Join-Path $temporary '検出 状態.db'
                $options = @{Command='detect'; Action=$action; Project='42'; StateDb=$db; ProxyMode='System'}
                if ($action -eq 'scan') { $options.HoldThreshold = '5' }
                if ($include) { $options.IncludeSubprojects = $true }
                Assert-True ((Launch $options) -eq 0)
                $expected = @('check', 'resolve-project')
                if ($include) { $expected += 'project-list' }
                if ($action -ne 'status') { $expected += 'export' }
                $targets = @($s.helperCalls | Where-Object { $_.stage -eq 'target' })
                $verifies = @($s.helperCalls | Where-Object { $_.stage -eq 'verify' })
                Assert-True (($targets.command -join ',') -ceq ($expected -join ','))
                Assert-True (($verifies.command -join ',') -ceq ($expected -join ','))
                Assert-True (($s.pacTargets -join ',') -ceq (($expected | ForEach-Object { $s.targets[$_] }) -join ','))
                Assert-True ($s.args[5] -ceq 'detect' -and $s.args[6] -ceq $action -and $s.args[8] -ceq $db)
                Assert-True ($s.restore -eq 1 -and $s.cli -eq 1 -and $s.environment -eq $s.snapshot.Value)
                Assert-True (($s.args -contains '--include-subprojects') -eq $include)
                if ($include) { Assert-True ($s.args[-1] -ceq '--include-subprojects') }
                if ($action -eq 'scan') { Assert-True ($s.args[9] -ceq '--hold-threshold' -and $s.args[10] -ceq '5') }
            }
        }
    }
    Test-Case 'detect Inherit preflights fixed URLs with no PAC or environment change' {
        $db = Join-Path $temporary '検出 状態.db'
        Assert-True ((Launch @{Command='detect'; Action='scan'; Project='42'; StateDb=$db}) -eq 0)
        $s = State
        Assert-True ($s.pac -eq 0 -and $s.restore -eq 0 -and $s.helper -eq 3 -and $s.cli -eq 1)
    }
    Test-Case 'detect refuses conflicting System PAC decisions between endpoints' {
        $s = State
        $projectUrl = 'https://redmine.example.invalid/redmine/projects/42.json'
        $s.targets['resolve-project'] = $projectUrl
        $s.routes[$projectUrl] = $projectUrl
        $db = Join-Path $temporary '検出 状態.db'
        Assert-True ((Launch @{Command='detect'; Action='scan'; Project='42'; StateDb=$db; ProxyMode='System'}) -eq 3)
        Assert-True ($s.pac -eq 3 -and $s.cli -eq 0 -and $s.restore -eq 0 -and $s.environment -eq $s.snapshot.Value)
    }
    Test-Case 'detect status with descendants refuses a conflicting System route for the project list' {
        $s = State
        $projectsUrl = 'https://redmine.example.invalid/redmine/projects.json'
        $s.targets['project-list'] = $projectsUrl
        $s.routes[$projectsUrl] = $projectsUrl
        $db = Join-Path $temporary '検出 状態.db'
        Assert-True ((Launch @{Command='detect'; Action='status'; Project='42'; StateDb=$db;
            IncludeSubprojects=$true; ProxyMode='System'}) -eq 3)
        Assert-True ($s.pac -eq 3 -and $s.cli -eq 0 -and $s.restore -eq 0)
    }
    foreach ($bad in @(
        @{Command='check'; IncludeSubprojects=$true},
        @{Command='resolve-project'; Project='42'; IncludeSubprojects=$true},
        @{Command='detect'; Action='unknown'; Project='42'; StateDb='C:\Private\state.db'},
        @{Command='detect'; Action='scan'; Project='sample-project'; StateDb='C:\Private\state.db'},
        @{Command='detect'; Action='status'; Project='42'; StateDb='state.db'},
        @{Command='detect'; Action='init'; Project='42'; StateDb='C:\Private\state.db'; HoldThreshold='5'},
        @{Command='detect'; Action='scan'; Project='42'; StateDb='C:\Private\state.db'; HoldThreshold='0'},
        @{Command='detect'; Action='scan'; Project='42'; StateDb=(Join-Path $fixture 'inside.db')},
        @{Command='check'; Action='status'}
    )) {
        Test-Case 'invalid detect input stops before preflight' {
            Assert-True ((Launch $bad) -eq 3)
            $s = State
            Assert-True ($s.helper -eq 0 -and $s.pac -eq 0 -and $s.cli -eq 0)
        }
    }
    Test-Case 'DIRECT verifies Requests and does not change environment' {
        $s = State; $s.selected = $s.target
        Assert-True ((Launch @{ Command = 'check'; ProxyMode = 'System' }) -eq 0)
        Assert-True ($s.message.decision -eq 'DIRECT' -and $s.restore -eq 0 -and $s.cli -eq 1)
    }
    Test-Case 'target helper failure stops before PAC and environment change' {
        & $module { function script:Invoke-ReadonlyHelper { throw 'FAKE-SECRET internal-url' } }
        Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq 3)
        Assert-True ((State).cli -eq 0 -and (State).pac -eq 0 -and (State).restore -eq 0)
    }
    Test-Case 'opaque system result is rejected' {
        & $module { function script:Get-ReadonlySystemProxy { return 'not a URI' } }
        Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq 3)
        Assert-True ((State).cli -eq 0)
    }
    Test-Case 'temporary setting failure still attempts restoration' {
        & $module { function script:Set-ReadonlyEnvironment { throw 'FAKE-SECRET setter' } }
        Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq 3)
        Assert-True ((State).restore -eq 1 -and (State).cli -eq 0)
    }
    Test-Case 'simulated cancellation restores environment' {
        & $module { function script:Invoke-ReadonlyCli { throw (New-Object OperationCanceledException('FAKE-SECRET')) } }
        Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq 3)
        Assert-True ((State).restore -eq 1 -and (State).environment -eq (State).snapshot.Value)
    }
    Test-Case 'exception details and internal URL are never forwarded' {
        $writer = New-Object IO.StringWriter
        $previous = [Console]::Error
        try {
            [Console]::SetError($writer)
            (State).failHelper = $true
            Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq 3)
        } finally { [Console]::SetError($previous) }
        Assert-True ($writer.ToString() -eq ('ERROR: launcher proxy-conflict-or-preflight failed' + [Environment]::NewLine))
    }
    foreach ($mode in @('PROXY', 'DIRECT')) {
        Test-Case ($mode + ' Requests conflict stops before CLI') {
            $s = State; $s.requestsConflict = $true
            if ($mode -eq 'DIRECT') { $s.selected = $s.target }
            Assert-True ((Launch @{ Command = 'check'; ProxyMode = 'System' }) -eq 3)
            Assert-True ($s.cli -eq 0 -and $s.pac -eq 1 -and $s.environment -eq $s.snapshot.Value)
        }
    }
    foreach ($bad in @(@{Command='unknown'}, @{Command='export'; Fields='unknown'},
        @{Command='check'; ProxyMode='unknown'}, @{Command='check'; Project='42'},
        @{Command='check'; Fields='basic'}, @{Command='resolve-project'; Project='../users'},
        @{Command='resolve-project'; Project='x; command'}, @{Command='resolve-project'; Project='x?y'},
        @{Command='export'; Project='42'}, @{Command='export'; Project='42'; OutputDir='relative'},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; Tracker=0},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; Status=''},
        @{Command='export'; Project='42'; OutputDir='C:\Exports'; Status='x"y'},
        @{Command='check'; Url='https://arbitrary.example.invalid'})) {
        Test-Case 'invalid fixed input stops before helper/PAC/CLI' {
            Assert-True ((Launch $bad) -eq 3)
            $s = State; Assert-True ($s.helper -eq 0 -and $s.cli -eq 0 -and $s.pac -eq 0)
        }
    }
    Test-Case 'repository output is refused' {
        Assert-True ((Launch @{Command='export'; Project='42'; OutputDir=$fixture}) -eq 3)
        Assert-True ((State).cli -eq 0)
    }
    # GetFullPath/GetPathRoot and the comparison operate only on fictional
    # strings. No directory at a drive root or on a UNC share is accessed.
    $containmentCases = @(
        @{Name='drive root equal'; Root='C:\'; Output='C:\'; Inside=$true},
        @{Name='drive root child'; Root='C:\'; Output='C:\Exports'; Inside=$true},
        @{Name='drive root dots'; Root='C:\.\'; Output='C:\Exports\..'; Inside=$true},
        @{Name='different drive'; Root='C:\'; Output='D:\Exports'; Inside=$false},
        @{Name='UNC root equal without separator'; Root='\\files.example.invalid\share'; Output='\\files.example.invalid\share\'; Inside=$true},
        @{Name='UNC root equal with separator'; Root='\\files.example.invalid\share\'; Output='\\files.example.invalid\share'; Inside=$true},
        @{Name='UNC root child'; Root='\\files.example.invalid\share\'; Output='\\files.example.invalid\share\Exports'; Inside=$true},
        @{Name='UNC child without root separator'; Root='\\files.example.invalid\share'; Output='\\files.example.invalid\share\Exports\'; Inside=$true},
        @{Name='different UNC share'; Root='\\files.example.invalid\share\'; Output='\\files.example.invalid\share-other\Exports'; Inside=$false},
        @{Name='different UNC server'; Root='\\files.example.invalid\share\'; Output='\\other.example.invalid\share\Exports'; Inside=$false},
        @{Name='normal repository equal'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine'; Inside=$true},
        @{Name='normal repository child'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine\Exports'; Inside=$true},
        @{Name='sibling folder'; Root='C:\Tools\redmine'; Output='C:\Tools\other'; Inside=$false},
        @{Name='similar repository prefix'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine-other\Exports'; Inside=$false},
        @{Name='repository trailing separator'; Root='C:\Tools\redmine\'; Output='C:\Tools\redmine'; Inside=$true},
        @{Name='output trailing separator'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine\Exports\'; Inside=$true},
        @{Name='drive case insensitive'; Root='C:\TOOLS\Redmine'; Output='c:\tools\REDMINE\Exports'; Inside=$true},
        @{Name='UNC case insensitive'; Root='\\FILES.example.invalid\Share\'; Output='\\files.example.invalid\share\Exports'; Inside=$true},
        @{Name='dot segments'; Root='C:\Tools\.\redmine'; Output='C:\Tools\redmine\.\Exports'; Inside=$true},
        @{Name='parent segments inside'; Root='C:\Tools\archive\..\redmine'; Output='C:\Tools\redmine\temp\..\Exports'; Inside=$true},
        @{Name='parent segment outside'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine\..\other'; Inside=$false},
        @{Name='drive forward separators'; Root='C:/'; Output='C:/temp/../Exports/'; Inside=$true},
        @{Name='UNC dot segments'; Root='\\files.example.invalid\share\.'; Output='\\files.example.invalid\share\temp\..'; Inside=$true},
        @{Name='UNC parent segment outside'; Root='\\files.example.invalid\share\Tools\redmine'; Output='\\files.example.invalid\share\Tools\redmine\..\other'; Inside=$false}
    )
    foreach ($case in $containmentCases) {
        Test-Case ('normalized containment: ' + $case.Name) {
            $result = & $module {
                param($Case)
                $root = Resolve-ReadonlyPath $Case.Root $Case.Root
                $output = Resolve-ReadonlyPath $Case.Output $root
                return @{ Inside=(Test-ReadonlyContainedOutput $root $output); Root=$root; Output=$output }
            } $case
            Assert-True ($result.Inside -eq $case.Inside) $case.Name
            if ($case.Root -eq 'C:\') { Assert-True ($result.Root -ceq 'C:\') 'drive root preserved' }
            if ($case.Root.StartsWith('\\')) { Assert-True ($result.Root.StartsWith('\\')) 'UNC leading separators preserved' }
        }
    }
    # Exercise the real launcher and containment function, while replacing all
    # filesystem access/native boundaries. Rejection must happen at containment,
    # before any venv/config checks, helper, PAC, CLI or output publication.
    $launcherCases = @(
        @{Name='drive root equal'; Root='C:\'; Output='C:\'; Inside=$true},
        @{Name='drive root child'; Root='C:\'; Output='C:\Exports'; Inside=$true},
        @{Name='UNC root equal'; Root='\\files.example.invalid\share\'; Output='\\files.example.invalid\share\'; Inside=$true},
        @{Name='UNC root child'; Root='\\files.example.invalid\share\'; Output='\\files.example.invalid\share\Exports'; Inside=$true},
        @{Name='normal repository equal'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine'; Inside=$true},
        @{Name='normal repository child'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine\Exports'; Inside=$true},
        @{Name='different drive'; Root='C:\'; Output='D:\Exports'; Inside=$false},
        @{Name='different UNC share'; Root='\\files.example.invalid\share\'; Output='\\files.example.invalid\other\Exports'; Inside=$false},
        @{Name='sibling folder'; Root='C:\Tools\redmine'; Output='C:\Tools\other'; Inside=$false},
        @{Name='similar repository prefix'; Root='C:\Tools\redmine'; Output='C:\Tools\redmine-other\Exports'; Inside=$false}
    )
    foreach ($case in $launcherCases) {
        Test-Case ('launcher containment boundary: ' + $case.Name) {
            $marker = Join-Path $temporary 'mock-output.txt'
            & $module {
                param($Marker, $Compare)
                $script:state.containment = 0
                $script:state.filesystem = 0
                $script:state.marker = $Marker
                $script:actualContainment = $Compare
                function script:Test-ReadonlyContainedOutput {
                    param($Root, $Output)
                    $script:state.containment++
                    $script:state.rootAtContainment = $Root
                    $script:state.inside = & $script:actualContainment $Root $Output
                    return $script:state.inside
                }
                function script:Join-Path { param($Path, $ChildPath) return [IO.Path]::Combine($Path, $ChildPath) }
                function script:Test-Path {
                    param($LiteralPath, $PathType)
                    $script:state.filesystem++
                    return $true
                }
                function script:Invoke-ReadonlyCli {
                    param($Python, $Arguments)
                    $script:state.cli++
                    $script:state.python = $Python
                    [IO.File]::WriteAllText($script:state.marker, 'mock CLI output')
                    return 0
                }
            } $marker $originals['Test-ReadonlyContainedOutput']
            $writer = New-Object IO.StringWriter
            $previous = [Console]::Error
            try {
                [Console]::SetError($writer)
                $code = Invoke-ReadonlyLauncher $case.Root @{Command='export'; ProxyMode='System'; Project='42'; OutputDir=$case.Output}
                $s = State
                $expectedComparisons = 1; if (-not $case.Inside) { $expectedComparisons = 3 }
                Assert-True ($s.containment -eq $expectedComparisons -and $s.inside -eq $case.Inside) 'real containment decision reached'
                if ($case.Inside) {
                    Assert-True ($code -eq 3 -and $writer.ToString() -eq ('ERROR: launcher input failed' + [Environment]::NewLine)) 'containment input rejection'
                    Assert-True ($s.filesystem -eq 0 -and $s.helper -eq 0 -and $s.pac -eq 0 -and $s.cli -eq 0) 'no later boundaries called'
                    Assert-True (-not (Test-Path -LiteralPath $marker)) 'no output file created'
                } else {
                    Assert-True ($code -eq 0 -and $s.filesystem -eq 3 -and $s.helper -eq 2 -and $s.pac -eq 1 -and $s.cli -eq 1) 'external output still runs CLI'
                    Assert-True (Test-Path -LiteralPath $marker) 'mock CLI output reached'
                    Assert-True ($s.python -ceq [IO.Path]::Combine($s.rootAtContainment, '.venv\Scripts\python.exe')) 'real root path retained'
                }
                if ($case.Root -eq 'C:\') { Assert-True ($s.rootAtContainment -ceq 'C:\') 'launcher drive root preserved' }
                if ($case.Root.StartsWith('\\')) { Assert-True ($s.rootAtContainment.StartsWith('\\')) 'launcher UNC root preserved' }
            } finally {
                [Console]::SetError($previous)
                & $module {
                    Remove-Item Function:Join-Path, Function:Test-Path -ErrorAction Stop
                    if ((Get-Command Join-Path).CommandType -ne 'Cmdlet' -or
                        (Get-Command Test-Path).CommandType -ne 'Cmdlet') { throw 'filesystem mock cleanup failed' }
                }
                if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $marker -Force }
            }
        }
    }
    foreach ($file in @('config.toml', '.venv\Scripts\python.exe', 'src\redmine_readonly\windows_launcher.py')) {
        Test-Case ('missing ' + $file) {
            $path = Join-Path $fixture $file
            Move-Item -LiteralPath $path -Destination ($path + '.saved')
            try {
                Assert-True ((Launch @{Command='check'}) -eq 3)
                Assert-True ((State).cli -eq 0)
            } finally { Move-Item -LiteralPath ($path + '.saved') -Destination $path }
        }
    }
    foreach ($bad in @('socks5://proxy.example.invalid:8080', 'http://user:FAKE-SECRET@proxy.example.invalid',
        'http://proxy.example.invalid/path', 'http://proxy.example.invalid?query',
        'http://proxy.example.invalid#fragment', 'http://proxy.example.invalid:0',
        'http://proxy.example.invalid:65536', 'http://proxy.example.invalid/a/..',
        "http://proxy.example.invalid`n", 'relative')) {
        Test-Case 'invalid system proxy stops without fallback' {
            (State).selected = $bad
            Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq 3)
            Assert-True ((State).cli -eq 0 -and (State).pac -eq 1)
        }
    }
    foreach ($failure in @('nullPac', 'failPac')) {
        Test-Case ($failure + ' does not become DIRECT') {
            (State)[$failure] = $true
            Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq 3)
            Assert-True ((State).cli -eq 0 -and (State).helper -eq 1)
        }
    }
    foreach ($exists in @($false, $true)) {
        foreach ($failure in @('success', 'cli-error', 'failCli', 'failHelper')) {
            Test-Case ('restore existence=' + $exists + ' after ' + $failure) {
                $s = State; $s.snapshot.Exists = $exists
                if (-not $exists) { $s.snapshot.Value = $null; $s.environment = $null }
                $expected = 0
                if ($failure -eq 'cli-error') { $s.code = 17; $expected = 17 }
                elseif ($failure -ne 'success') { $s[$failure] = $true; $expected = 3 }
                Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq $expected)
                Assert-True ($s.restore -eq 1 -and $s.environment -eq $s.snapshot.Value)
            }
        }
    }
    foreach ($cliCode in @(0, 3, 17)) {
        Test-Case ('cleanup failure retains nonzero state, CLI=' + $cliCode) {
            $s = State; $s.failRestore = $true; $s.code = $cliCode
            $expected = 4; if ($cliCode -ne 0) { $expected = $cliCode }
            Assert-True ((Launch @{Command='check'; ProxyMode='System'}) -eq $expected)
        }
    }
    Test-Case 'export argument contract and trailing separator' {
        $o = @{Command='export'; Project='42'; OutputDir='C:\架空 (exports)\';
            Fields='extended'; Status='*'; Tracker=2; IncludeSubprojects=$true; IncludeJstColumns=$true}
        Assert-True ((Launch $o) -eq 0)
        $actual = (State).args
        $expected = @('-I','-m','redmine_readonly.cli','--config',(Join-Path $fixture 'config.toml'),
            'export','--project','42','--output-dir','C:\架空 (exports)','--fields','extended',
            '--status=*','--tracker','2','--include-subprojects','--include-jst-columns')
        Assert-True (($actual | ConvertTo-Json -Compress) -eq ($expected | ConvertTo-Json -Compress))
    }

    if (-not $AllowPowerShell7) {
        # Actual filesystem aliases exist only below this test's temp directory.
        # Helpers/PAC/CLI stay mocked; no API, share, real repository output.
        $insideData = Join-Path $fixture 'existing data (架空)'
        $outsideData = Join-Path $temporary 'external data (架空)'
        $null = New-Item -ItemType Directory -Path $insideData, $outsideData
        $insideAlias = Join-Path $temporary 'repository junction'
        $childAlias = Join-Path $temporary 'child junction'
        $outsideAlias = Join-Path $temporary 'external junction'
        foreach ($pair in @(@($insideAlias, $fixture), @($childAlias, $insideData), @($outsideAlias, $outsideData))) {
            $null = New-Item -ItemType Junction -Path $pair[0] -Target $pair[1]
            $script:testLinks += $pair[0]
        }
        function Use-RealFinalResolver {
            & $module { param($Resolver) Set-Item Function:script:Resolve-ReadonlyFinalDirectory $Resolver } $originals['Resolve-ReadonlyFinalDirectory']
        }
        function Assert-OutputRejected {
            param([string] $Root, [string] $Output, [switch] $AllowLexical)
            $writer = New-Object IO.StringWriter
            $previous = [Console]::Error
            try {
                [Console]::SetError($writer)
                $code = Invoke-ReadonlyLauncher $Root @{Command='export'; ProxyMode='System'; Project='42'; OutputDir=$Output}
            } finally { [Console]::SetError($previous) }
            $expected = 'ERROR: launcher output-path failed' + [Environment]::NewLine
            if ($AllowLexical) {
                # .NET Framework can already expand existing short names in
                # GetFullPath. Accept input rejection only after proving that
                # this exact normalized pair is lexically contained.
                $inside = & $module {
                    param($Root, $Output)
                    Test-ReadonlyContainedOutput (Resolve-ReadonlyPath $Root $Root) (Resolve-ReadonlyPath $Output $Root)
                } $Root $Output
                if ($inside) { $expected = 'ERROR: launcher input failed' + [Environment]::NewLine }
                Write-Host ('SHORT-NAME: normalized_containment=' + $inside)
            }
            Assert-True ($code -eq 3 -and $writer.ToString() -eq $expected) 'containment/resolution rejects before setup'
            $s = State
            Assert-True ($s.helper -eq 0 -and $s.pac -eq 0 -and $s.cli -eq 0 -and $s.restore -eq 0) 'no helper PAC CLI or environment change'
        }
        Test-Case 'junction bypass reproduction now refused' {
            Use-RealFinalResolver
            $output = Join-Path $insideAlias 'alias-repro'
            $lexicalInside = & $module { param($Root, $Output) Test-ReadonlyContainedOutput $Root ([IO.Path]::GetFullPath($Output)) } $fixture $output
            $resolvedInside = & $module { param($Root, $Output) Test-ReadonlyContainedOutput $Root $Output } $fixture (Resolve-Path -LiteralPath $insideAlias).ProviderPath
            Assert-True (-not $lexicalInside -and -not $resolvedInside) 'GetFullPath and Resolve-Path retain the alias'
            Assert-OutputRejected $fixture $output
            Assert-True (-not (Test-Path -LiteralPath (Join-Path $fixture 'alias-repro'))) 'no output directory or files created'
        }
        $aliasCases = @(
            @{Name='junction equal'; Root=$fixture; Output=$insideAlias},
            @{Name='junction existing child'; Root=$fixture; Output=(Join-Path $insideAlias 'existing data (架空)')},
            @{Name='junction missing descendants'; Root=$fixture; Output=(Join-Path $insideAlias 'missing\nested')},
            @{Name='repository alias equal'; Root=$insideAlias; Output=$fixture},
            @{Name='repository alias existing child'; Root=$insideAlias; Output=$insideData},
            @{Name='repository alias missing child'; Root=$insideAlias; Output=(Join-Path $fixture 'missing\nested')},
            @{Name='both paths aliases'; Root=$insideAlias; Output=(Join-Path $childAlias 'missing\nested')},
            @{Name='case dots and trailing separator'; Root=$insideAlias.ToUpperInvariant(); Output=($childAlias + '\.\missing\..\new\')}
        )
        foreach ($case in $aliasCases) {
            Test-Case ('physical containment: ' + $case.Name) {
                Use-RealFinalResolver
                Assert-OutputRejected $case.Root $case.Output
                Assert-True (-not (Test-Path -LiteralPath (Join-Path $fixture 'missing'))) 'missing descendants remain absent'
                Assert-True (-not (Test-Path -LiteralPath (Join-Path $insideData 'new'))) 'dot path did not create output'
            }
        }
        foreach ($output in @($outsideData, $outsideAlias, (Join-Path $outsideAlias 'missing\nested'), ($fixture + '-other\new'))) {
            Test-Case 'real external output still accepted without creating it' {
                Use-RealFinalResolver
                $existed = Test-Path -LiteralPath $output
                Assert-True ((Invoke-ReadonlyLauncher $insideAlias @{Command='export'; ProxyMode='System'; Project='42'; OutputDir=$output}) -eq 0)
                $s = State
                Assert-True ($s.helper -eq 2 -and $s.pac -eq 1 -and $s.cli -eq 1 -and $s.restore -eq 1)
                Assert-True ($s.args[9] -ceq $output) 'original normalized CLI output argument retained'
                Assert-True ((Test-Path -LiteralPath $output) -eq $existed) 'validation never creates output'
            }
        }
        Test-Case 'dangling junction is unresolved rather than absent' {
            Use-RealFinalResolver
            $gone = Join-Path $temporary 'target to remove'
            $broken = Join-Path $temporary 'dangling junction'
            $null = New-Item -ItemType Directory -Path $gone
            $null = New-Item -ItemType Junction -Path $broken -Target $gone
            $script:testLinks += $broken
            [IO.Directory]::Delete($gone)
            Assert-OutputRejected $fixture (Join-Path $broken 'missing\nested')
            Assert-True (-not (Test-Path -LiteralPath $gone)) 'broken target not recreated'
        }
        Test-Case 'existing file is not an output directory' {
            Use-RealFinalResolver
            $file = Join-Path $temporary 'not a directory'
            [IO.File]::WriteAllText($file, 'fictional')
            Assert-OutputRejected $fixture $file
            Assert-True ([IO.File]::ReadAllText($file) -eq 'fictional')
        }
        Test-Case 'missing repository cannot be assumed external' {
            Use-RealFinalResolver
            Assert-OutputRejected (Join-Path $temporary 'absent repository') $outsideData
        }
        foreach ($failure in @('root', 'output')) {
            Test-Case ('resolution failure is closed and redacted: ' + $failure) {
                (State).resolveCalls = 0
                (State).failResolveAt = 1; if ($failure -eq 'output') { (State).failResolveAt = 2 }
                & $module {
                    function script:Resolve-ReadonlyFinalDirectory {
                        param($Path, $AllowMissing)
                        $script:state.resolveCalls++
                        if ($script:state.resolveCalls -eq $script:state.failResolveAt) { throw 'FAKE-SECRET inaccessible path' }
                        return $Path
                    }
                }
                Assert-OutputRejected $fixture $outsideData
            }
        }
        Test-Case 'retarget observed after preflight stops CLI and restores environment' {
            Use-RealFinalResolver
            $changing = Join-Path $temporary 'changing junction'
            $null = New-Item -ItemType Junction -Path $changing -Target $outsideData
            $script:testLinks += $changing
            (State).changing = $changing
            (State).newTarget = $fixture
            & $module {
                function script:Invoke-ReadonlyHelper {
                    param($Python, $Message)
                    $script:state.helper++
                    if ($Message.stage -eq 'target') {
                        [IO.Directory]::Delete($script:state.changing)
                        $null = New-Item -ItemType Junction -Path $script:state.changing -Target $script:state.newTarget
                        return @{url=$script:state.target}
                    }
                    return @{ok=$true}
                }
            }
            $writer = New-Object IO.StringWriter; $previous = [Console]::Error
            try {
                [Console]::SetError($writer)
                $code = Launch @{Command='export'; ProxyMode='System'; Project='42'; OutputDir=(Join-Path $changing 'race-output')}
            } finally { [Console]::SetError($previous) }
            $s = State
            Assert-True ($code -eq 3 -and $writer.ToString() -eq ('ERROR: launcher output-path failed' + [Environment]::NewLine))
            Assert-True ($s.helper -eq 2 -and $s.pac -eq 1 -and $s.cli -eq 0 -and $s.restore -eq 1 -and $s.environment -eq $s.snapshot.Value)
            Assert-True (-not (Test-Path -LiteralPath (Join-Path $fixture 'race-output'))) 'no raced output'
        }
        # Optional capability: never change 8.3 policy or symlink privileges.
        if (-not ('LauncherTestShortPath' -as [type])) {
            Add-Type -TypeDefinition @'
using System.Text;
using System.Runtime.InteropServices;
public static class LauncherTestShortPath {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern uint GetShortPathNameW(string path, StringBuilder result, uint size);
}
'@
        }
        $longRoot = Join-Path $temporary 'long repository name for short path'
        $null = New-Item -ItemType Directory -Path $longRoot
        $shortBuffer = New-Object Text.StringBuilder(32768)
        $shortLength = [LauncherTestShortPath]::GetShortPathNameW($longRoot, $shortBuffer, 32768)
        $shortRoot = $shortBuffer.ToString()
        if ($shortLength -gt 0 -and $shortLength -lt 32768 -and -not $shortRoot.Equals($longRoot, [StringComparison]::OrdinalIgnoreCase)) {
            foreach ($pair in @(@($longRoot, $shortRoot), @($longRoot, ($shortRoot + '\missing\nested')), @($shortRoot, ($longRoot + '\missing')))) {
                Test-Case 'real 8.3 alias rejected' {
                    Use-RealFinalResolver
                    Assert-OutputRejected $pair[0] $pair[1] -AllowLexical
                    # Also exercise final-handle resolution directly, even if
                    # GetFullPath expanded this alias before launcher checks.
                    $inside = & $module {
                        param($Root, $Output)
                        Test-ReadonlyContainedOutput (Resolve-ReadonlyFinalDirectory $Root $false) (Resolve-ReadonlyFinalDirectory $Output $true)
                    } $pair[0] $pair[1]
                    Assert-True $inside 'native resolver equates real 8.3 alias'
                    Assert-True (-not (Test-Path -LiteralPath (Join-Path $longRoot 'missing'))) 'no short-name output created'
                }
            }
            Write-Host 'CAPABILITY: distinct 8.3 alias tested'
        } else { Write-Host 'UNVERIFIED: distinct 8.3 short names unavailable; no policy changes made' }
        $symbolic = Join-Path $temporary 'optional symbolic link'
        $symbolicCreated = $false
        try { $null = New-Item -ItemType SymbolicLink -Path $symbolic -Target $fixture; $symbolicCreated = $true } catch { }
        if ($symbolicCreated) {
            $script:testLinks += $symbolic
            Test-Case 'real symbolic link missing child rejected' {
                Use-RealFinalResolver
                Assert-OutputRejected $fixture (Join-Path $symbolic 'symbolic-output')
                Assert-True (-not (Test-Path -LiteralPath (Join-Path $fixture 'symbolic-output')))
            }
            Write-Host 'CAPABILITY: symbolic link tested'
        } else { Write-Host 'UNVERIFIED: symbolic link creation unavailable; no privilege changes made' }
    }
    # Restore actual boundaries for child-process integration.
    & $module { param($Saved) foreach ($name in $Saved.Keys) { Set-Item ('Function:script:' + $name) $Saved[$name] } } $originals
    if (-not $AllowPowerShell7) {
        $integration = Join-Path $temporary '架空 repository (integration)'
        $null = New-Item -ItemType Directory -Path $integration
        Copy-Item -LiteralPath (Join-Path $repo 'scripts') -Destination $integration -Recurse
        Copy-Item -LiteralPath (Join-Path $repo 'src') -Destination $integration -Recurse
        Copy-Item -LiteralPath (Join-Path $repo 'pyproject.toml'), (Join-Path $repo 'README.md') -Destination $integration
        $python = Join-Path $repo '.venv\Scripts\python.exe'
        # A nested --system-site-packages venv sees the base Python's packages,
        # not the calling venv's packages. Discover the calling venv's package
        # directories explicitly, then add them after the copied fixture source.
        $parentSitesPath = Join-Path $temporary 'parent-sites.py'
        [IO.File]::WriteAllText($parentSitesPath, 'import json,site; print(json.dumps(site.getsitepackages(),ensure_ascii=True))', [Text.Encoding]::ASCII)
        $parentSitesText = & $python -I $parentSitesPath
        if ($LASTEXITCODE -ne 0) { throw 'parent package directory discovery failed' }
        # PS 5.1 emits a JSON array as one pipeline object. An outer @(...)
        # would nest that array, producing a non-string sys.path entry.
        [string[]] $parentSites = $parentSitesText | ConvertFrom-Json -ErrorAction Stop
        if ($parentSites.Count -eq 0) { throw 'parent package directories missing' }
        & $python -m venv --without-pip (Join-Path $integration '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'integration venv setup failed' }
        $childPython = Join-Path $integration '.venv\Scripts\python.exe'
        # The dedicated fixture shadows only the source modules. Reuse installed
        # Requests without installing packages or processing the parent's .pth
        # files, which could point editable source back to the real repository.
        # ASCII JSON string literals work on 5.1/3.11/3.12 with Unicode paths.
        $importPaths = @((Join-Path $integration 'src')) + $parentSites
        $source = ConvertTo-Json -InputObject $importPaths -Compress
        $source = [regex]::Replace($source, '[^\x00-\x7f]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
        $pth = Join-Path $integration '.venv\Lib\site-packages\launcher-fixture.pth'
        [IO.File]::WriteAllText($pth, ('import sys; sys.path[:0] = ' + $source + [Environment]::NewLine), [Text.Encoding]::ASCII)
        # This probe prints only fixed flags from the synthetic fixture. It
        # does not import the helper (which imports Requests before main).
        $probeCode = 'import importlib.util,json,pathlib,sys; root=pathlib.Path(sys.argv[1]).resolve(); spec=importlib.util.find_spec("redmine_readonly.windows_launcher"); print(json.dumps(dict(requests_available=importlib.util.find_spec("requests") is not None, prefix_matches=pathlib.Path(sys.prefix).resolve()==root/".venv", source_matches=spec is not None and pathlib.Path(spec.origin).resolve()==root/"src/redmine_readonly/windows_launcher.py")))'
        # Keep Python source in a fixture file: PowerShell 5.1's native -c
        # quoting can otherwise strip Python string-literal double quotes.
        $probePath = Join-Path $temporary 'fixture-probe.py'
        [IO.File]::WriteAllText($probePath, $probeCode, [Text.Encoding]::ASCII)
        $probeText = & $childPython -I $probePath $integration
        if ($LASTEXITCODE -ne 0) { throw 'fixture probe failed' }
        $probe = $probeText | ConvertFrom-Json -ErrorAction Stop
        Write-Host ('TEST-FIXTURE: requests_available=' + $probe.requests_available + '; prefix_matches=' + $probe.prefix_matches + '; source_matches=' + $probe.source_matches)
        Assert-True ($probe.requests_available -and $probe.prefix_matches -and $probe.source_matches) 'isolated fixture dependencies and source reference'
        $script:count++
        Write-Host 'PASS: isolated fixture imports parent dependencies with -I and matching root/source'
        $config = Join-Path $integration '設定 (sample).toml'
        Set-Content -LiteralPath $config -Value 'base_url="https://redmine.example.invalid/redmine"' -Encoding UTF8
        # Windows PS UTF8 writes BOM; TOML fixture must be UTF8 without BOM.
        [IO.File]::WriteAllText($config, 'base_url="https://redmine.example.invalid/redmine"', (New-Object Text.UTF8Encoding($false)))
        Copy-Item -LiteralPath (Join-Path $repo 'followup-rules.example.toml') -Destination (Join-Path $integration '架空 rules (sample).toml')
        $cli = @'
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert args[0] == '--config'
assert Path(args[1]).name == '設定 (sample).toml'
assert args[2:-4] == ['export', '--project', '42', '--output-dir', os.environ['TEST_OUTPUT'], '--fields', 'extended', '--status=*', '--tracker', '2', '--include-subprojects', '--include-jst-columns']
assert args[-4] == '--followup-config'
assert Path(args[-3]).is_absolute() and Path(args[-3]).name == '架空 rules (sample).toml'
assert Path(args[-3]).parent == Path(args[1]).parent
assert args[-2:] == ['--as-of', '2026-10-23']
assert os.environ.get('HTTPS_PROXY') == 'http://chosen.example.invalid:8080'
assert os.environ.get('NO_PROXY') == 'localhost'
assert os.environ.get('REQUESTS_CA_BUNDLE') == 'fictional-ca.pem'
assert not any('proxy.example.invalid' in a for a in args)
print('FAKE-CLI-STDOUT')
print('FAKE-CLI-STDERR', file=sys.stderr)
raise SystemExit(17)
'@
        [IO.File]::WriteAllText((Join-Path $integration 'src\redmine_readonly\cli.py'), $cli, (New-Object Text.UTF8Encoding($false)))
        # Only the fixture's PAC boundary is replaced; real helper and real
        # native invocation run in a dedicated child PowerShell process.
        $mPath = Join-Path $integration 'scripts\RedmineReadonly.Launcher.psm1'
        Add-Content -LiteralPath $mPath -Value @'
function Get-ReadonlySystemProxy { param($Target) return [Uri] 'http://chosen.example.invalid:8080' }
'@
        $caller = Join-Path $temporary 'caller.ps1'
        $callerText = @'
param($Repo, $Output)
$ErrorActionPreference = 'Stop'
$env:HTTPS_PROXY = 'http://original.example.invalid:8080'
if ($env:TEST_SNAPSHOT -eq 'absent') { Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue }
if ($env:TEST_SNAPSHOT -eq 'lowercase') {
    Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue
    $env:https_proxy = 'http://original.example.invalid:8080'
}
$env:HTTP_PROXY = 'http://other.example.invalid:8080'
$env:ALL_PROXY = 'http://other.example.invalid:8080'
$env:NO_PROXY = 'localhost'
$env:REQUESTS_CA_BUNDLE = 'fictional-ca.pem'
$env:TEST_OUTPUT = $Output.TrimEnd('\')
$env:REDMINE_API_KEY = 'FAKE-SECRET-KEY'
$initialLocation = (Get-Location).Path
$options = @{ Command='export'; ProxyMode='System'; ConfigPath='設定 (sample).toml'; Project='42'; OutputDir=$Output; Fields='extended'; Status='*'; Tracker=2; IncludeSubprojects=$true; IncludeJstColumns=$true; FollowupConfig='架空 rules (sample).toml'; AsOf='2026-10-23' }
& (Join-Path $Repo 'scripts\Invoke-RedmineReadonly.ps1') @options
$code = $LASTEXITCODE
if ($env:TEST_SNAPSHOT -eq 'absent') {
    if (Test-Path Env:HTTPS_PROXY) { throw 'absence restore failed' }
} elseif ($env:HTTPS_PROXY -ne 'http://original.example.invalid:8080') { throw 'restore failed' }
if ((Get-Location).Path -ne $initialLocation) { throw 'cwd changed' }
Write-Output 'CALLER-SURVIVED'
exit $code
'@
        [IO.File]::WriteAllText($caller, $callerText, (New-Object Text.UTF8Encoding($true)))
        $out = Join-Path $temporary '架空 output (exports)'
        function Invoke-TestChild {
            param([string] $Snapshot = 'value')
            $start = New-Object Diagnostics.ProcessStartInfo
            $start.FileName = Join-Path $PSHOME 'powershell.exe'
            $start.Arguments = '-NoProfile -File "' + $caller + '" "' + $integration + '" "' + $out + '\\"'
            $start.UseShellExecute = $false
            $start.EnvironmentVariables['TEST_SNAPSHOT'] = $Snapshot
            $start.RedirectStandardOutput = $true
            $start.RedirectStandardError = $true
            $process = New-Object Diagnostics.Process
            $process.StartInfo = $start
            try {
                $null = $process.Start()
                $stdout = $process.StandardOutput.ReadToEndAsync()
                $stderr = $process.StandardError.ReadToEndAsync()
                $process.WaitForExit()
                return @{ Code = $process.ExitCode; Text = ($stdout.Result + $stderr.Result) }
            } finally { $process.Dispose() }
        }
        $result = Invoke-TestChild
        $code = $result.Code
        if ($code -ne 17) {
            # Only fixed launcher classifications, never exception values.
            $result.Text -split '\r?\n' | Where-Object { $_ -match '^(ERROR|WARNING): launcher [a-z-]+ failed$' } | Write-Host
        }
        Assert-True ($code -eq 17) ('child-process exit: ' + $code)
        $combined = $result.Text
        Assert-True ($combined.Contains('FAKE-CLI-STDOUT') -and $combined.Contains('FAKE-CLI-STDERR') -and $combined.Contains('CALLER-SURVIVED'))
        Assert-True (-not $combined.Contains('FAKE-SECRET') -and -not $combined.Contains('proxy.example.invalid'))
        Assert-True (-not (Test-Path -LiteralPath $out)) 'launcher must not create output runs'
        $script:count++
        Write-Host 'PASS: real child environment, UTF8 helper, native arguments, stdout/stderr, exit and caller survival'
        foreach ($snapshot in @('absent', 'lowercase')) {
            $result = Invoke-TestChild -Snapshot $snapshot
            Assert-True ($result.Code -eq 17 -and $result.Text.Contains('CALLER-SURVIVED'))
            $script:count++
            Write-Host ('PASS: real Process environment restoration with snapshot=' + $snapshot)
        }
        # Real successful CLI exit, including stderr, must remain success.
        [IO.File]::WriteAllText((Join-Path $integration 'src\redmine_readonly\cli.py'), $cli.Replace('SystemExit(17)', 'SystemExit(0)'), (New-Object Text.UTF8Encoding($false)))
        $result = Invoke-TestChild
        Assert-True ($result.Code -eq 0 -and $result.Text.Contains('FAKE-CLI-STDERR') -and $result.Text.Contains('CALLER-SURVIVED'))
        $script:count++
        Write-Host 'PASS: real CLI success preserves zero exit even with stderr'
        [IO.File]::WriteAllText((Join-Path $integration 'src\redmine_readonly\cli.py'), $cli, (New-Object Text.UTF8Encoding($false)))
        # Real Requests NO_PROXY disagreement: no CLI and no API fallback.
        [IO.File]::WriteAllText($caller, $callerText.Replace("'localhost'", "'*'"), (New-Object Text.UTF8Encoding($true)))
        $result = Invoke-TestChild
        Assert-True ($result.Code -eq 3 -and -not $result.Text.Contains('FAKE-CLI'))
        Assert-True (-not $result.Text.Contains('FAKE-SECRET') -and -not $result.Text.Contains('proxy.example.invalid'))
        $script:count++
        Write-Host 'PASS: real Requests NO_PROXY conflict stops before CLI and restores environment'
        [IO.File]::WriteAllText($caller, $callerText, (New-Object Text.UTF8Encoding($true)))
        # Helper failure must be opaque before fake CLI execution.
        [IO.File]::WriteAllText($config, 'base_url="http://FAKE-SECRET.example.invalid"')
        $result = Invoke-TestChild
        $code = $result.Code
        $combined = $result.Text
        Assert-True ($code -eq 3 -and -not $combined.Contains('FAKE-CLI') -and -not $combined.Contains('FAKE-SECRET'))
        $script:count++
        Write-Host 'PASS: real helper failure is safe and prevents CLI'
    }
    if ($script:count -lt 50) { throw 'too few tests; refusing empty/skip success' }
    Write-Host ('Windows launcher tests: ' + $script:count + ' passed; 0 required cases skipped; optional capabilities reported separately')
} finally {
    # Remove links non-recursively before recursive fixture cleanup.
    foreach ($link in $script:testLinks) { [IO.Directory]::Delete($link) }
    Remove-Module RedmineReadonly.Launcher -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $temporary -Recurse -Force -ErrorAction Stop
}
