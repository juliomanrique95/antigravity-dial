$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom

# Enable Per-Monitor V2 DPI awareness so BoundingRectangle matches SendInput pixels 1:1
try {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class AgyDpi {
    [DllImport("user32.dll")]
    public static extern bool SetProcessDpiAwarenessContext(IntPtr value);
}
"@ -ErrorAction Stop
    [void][AgyDpi]::SetProcessDpiAwarenessContext([IntPtr](-4))
} catch {}

$script:TargetTypes = @(
    @{ Type = [System.Windows.Automation.ControlType]::Button;      Code = 'B' },
    @{ Type = [System.Windows.Automation.ControlType]::Hyperlink;   Code = 'L' },
    @{ Type = [System.Windows.Automation.ControlType]::TabItem;     Code = 'T' },
    @{ Type = [System.Windows.Automation.ControlType]::MenuItem;    Code = 'M' },
    @{ Type = [System.Windows.Automation.ControlType]::ListItem;    Code = 'I' },
    @{ Type = [System.Windows.Automation.ControlType]::TreeItem;    Code = 'R' },
    @{ Type = [System.Windows.Automation.ControlType]::CheckBox;    Code = 'C' },
    @{ Type = [System.Windows.Automation.ControlType]::RadioButton; Code = 'O' },
    @{ Type = [System.Windows.Automation.ControlType]::ComboBox;    Code = 'X' },
    @{ Type = [System.Windows.Automation.ControlType]::Edit;        Code = 'E' },
    @{ Type = [System.Windows.Automation.ControlType]::SplitButton; Code = 'S' },
    @{ Type = [System.Windows.Automation.ControlType]::Slider;      Code = 'D' }
)

$script:TypeCodeMap = @{}
$conds = New-Object 'System.Collections.Generic.List[System.Windows.Automation.Condition]'
foreach ($entry in $script:TargetTypes) {
    $ct = $entry.Type
    $script:TypeCodeMap[$ct.Id] = $entry.Code
    $conds.Add((New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty, $ct
    )))
}
$script:OrInteractive = New-Object System.Windows.Automation.OrCondition($conds.ToArray())
$script:NotOffscreen = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::IsOffscreenProperty, $false
)
$script:IsEnabled = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::IsEnabledProperty, $true
)
$script:CondQuery = New-Object System.Windows.Automation.AndCondition(
    $script:OrInteractive,
    $script:NotOffscreen,
    $script:IsEnabled
)

function Emit-Json($obj) {
    $line = $obj | ConvertTo-Json -Compress -Depth 5
    [Console]::Out.WriteLine($line)
    [Console]::Out.Flush()
}

function Handle-Scan([long]$hwndVal) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$hwndVal)
    if ($null -eq $root) {
        Emit-Json @{ ok = $false; hwnd = $hwndVal; err = 'window unavailable'; targets = @() }
        return
    }

    $elems = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $script:CondQuery)
    $targets = New-Object 'System.Collections.Generic.List[object]'
    $seenBuckets = New-Object 'System.Collections.Generic.HashSet[string]'
    $maxScan = 600
    $maxTargets = 250
    $scanned = 0

    foreach ($el in $elems) {
        $scanned++
        if ($scanned -gt $maxScan -or $targets.Count -ge $maxTargets) {
            break
        }
        try {
            $r = $el.Current.BoundingRectangle
            if ([double]::IsInfinity($r.X) -or [double]::IsNaN($r.X) -or
                [double]::IsInfinity($r.Y) -or [double]::IsNaN($r.Y) -or
                $r.Width -lt 8 -or $r.Height -lt 8 -or
                $r.Width -gt 900 -or $r.Height -gt 260) {
                continue
            }

            $cx = [int][Math]::Round($r.X + ($r.Width * 0.5))
            $cy = [int][Math]::Round($r.Y + ($r.Height * 0.5))
            $bx = [int][Math]::Floor($cx / 8.0)
            $by = [int][Math]::Floor($cy / 8.0)
            $bucket = "$bx,$by"
            if (-not $seenBuckets.Add($bucket)) {
                continue
            }

            $ct = $el.Current.ControlType
            $code = 'B'
            if ($script:TypeCodeMap.ContainsKey($ct.Id)) {
                $code = $script:TypeCodeMap[$ct.Id]
            }

            $name = ''
            try { $name = [string]$el.Current.Name } catch {}
            if ($name) {
                $name = ($name -replace '\s+', ' ').Trim()
                if ($name.Length -gt 23) {
                    $name = $name.Substring(0, 23).Trim()
                }
            }

            $targets.Add(@{
                cx = $cx
                cy = $cy
                w  = [int][Math]::Round($r.Width)
                h  = [int][Math]::Round($r.Height)
                t  = $code
                n  = $name
            })
        } catch {
            continue
        }
    }

    Emit-Json @{
        ok      = $true
        hwnd    = $hwndVal
        targets = @($targets.ToArray())
    }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) {
        break
    }
    $line = $line.Trim()
    if (-not $line) {
        continue
    }
    if ($line -eq 'QUIT') {
        break
    }

    try {
        if ($line -match '^SCAN\s+(\d+)$') {
            Handle-Scan ([long]$matches[1])
        } else {
            Emit-Json @{ ok = $false; err = 'unknown command'; targets = @() }
        }
    } catch {
        Emit-Json @{ ok = $false; err = [string]$_.Exception.Message; targets = @() }
    }
}
