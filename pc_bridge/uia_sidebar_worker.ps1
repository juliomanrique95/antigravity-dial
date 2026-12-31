$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom

$script:SidebarClass = 'relative w-full h-full overflow-y-auto overscroll-none outline-none px-2'
$script:cache = @{}

$script:CondDoc = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Document
)
$script:CondSidebar = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ClassNameProperty,
    $script:SidebarClass
)
$script:CondLink = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Hyperlink
)
$script:CondBtn = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Button
)
$script:CondLinkOrBtn = New-Object System.Windows.Automation.OrCondition($script:CondLink, $script:CondBtn)
$script:CondCombo = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::ComboBox
)
$script:CondComposerName = New-Object System.Windows.Automation.OrCondition(
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, 'Entrada de mensaje')),
    (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, 'Message input'))
)
$script:CondComposer = New-Object System.Windows.Automation.AndCondition($script:CondCombo, $script:CondComposerName)
$script:Walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker

function Emit-Json($obj) {
    $line = $obj | ConvertTo-Json -Compress -Depth 6
    [Console]::Out.WriteLine($line)
    [Console]::Out.Flush()
}

function Get-CachedContext([long]$hwndVal) {
    if ($script:cache.ContainsKey($hwndVal)) {
        $entry = $script:cache[$hwndVal]
        try {
            $null = $entry.root.Current.Name
            $null = $entry.doc.Current.Name
            if ($null -ne $entry.sidebar) {
                $null = $entry.sidebar.Current.ClassName
            } else {
                $sb = $entry.root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $script:CondSidebar)
                if ($null -ne $sb) { $entry.sidebar = $sb }
            }
            return $entry
        } catch {
            $script:cache.Remove($hwndVal)
        }
    }

    $root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$hwndVal)
    if ($null -eq $root) {
        throw "Window handle $hwndVal unavailable"
    }

    $doc = $null
    $docs = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $script:CondDoc)
    foreach ($d in $docs) {
        try {
            $dn = $d.Current.Name
            if ($dn -and $dn -like '* - Antigravity') {
                $doc = $d
                break
            }
        } catch {}
    }
    if ($null -eq $doc) {
        $doc = $root
    }

    $sidebar = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $script:CondSidebar)
    $ctx = @{
        root = $root
        doc = $doc
        sidebar = $sidebar
        composer = $null
    }
    $script:cache[$hwndVal] = $ctx
    return $ctx
}

function Get-Composer($ctx) {
    if ($null -ne $ctx.composer) {
        try {
            $null = $ctx.composer.Current.Name
            return $ctx.composer
        } catch {
            $ctx.composer = $null
        }
    }
    try {
        $comp = $ctx.doc.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $script:CondComposer)
        $ctx.composer = $comp
        return $comp
    } catch {
        $ctx.composer = $null
        return $null
    }
}

function Get-ComposerButtons($composer) {
    $btns = New-Object 'System.Collections.Generic.List[System.Windows.Automation.AutomationElement]'
    if ($null -eq $composer) {
        return $btns
    }
    $sib = $composer
    for ($step = 0; $step -lt 16; $step++) {
        try {
            $sib = $script:Walker.GetNextSibling($sib)
        } catch {
            break
        }
        if ($null -eq $sib) {
            break
        }
        try {
            if ($sib.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button) {
                $btns.Add($sib)
            } else {
                $inner = $sib.FindAll([System.Windows.Automation.TreeScope]::Descendants, $script:CondBtn)
                foreach ($b in $inner) {
                    $btns.Add($b)
                }
            }
        } catch {
            continue
        }
    }
    return $btns
}

function Test-StopButtonName([string]$bname) {
    if (-not $bname) { return $false }
    if ($bname -match 'grabaci|recording') { return $false }
    return ($bname -match '^(Cancelar|Cancel|Detener|Stop)')
}

function Handle-Poll([long]$hwndVal) {
    $ctx = Get-CachedContext $hwndVal
    $docTitle = ''
    try {
        $docTitle = $ctx.doc.Current.Name
    } catch {
        $docTitle = $ctx.root.Current.Name
    }
    if (-not $docTitle) {
        try { $docTitle = $ctx.root.Current.Name } catch {}
    }

    $items = New-Object 'System.Collections.Generic.List[object]'
    $hasSidebar = ($null -ne $ctx.sidebar)

    if ($hasSidebar) {
        $rr = $ctx.root.Current.BoundingRectangle
        $elems = $ctx.sidebar.FindAll([System.Windows.Automation.TreeScope]::Descendants, $script:CondLinkOrBtn)
        $seenIds = New-Object 'System.Collections.Generic.HashSet[string]'
        $currentSection = '__PINNED__'

        foreach ($el in $elems) {
            try {
                $r = $el.Current.BoundingRectangle
                if ([double]::IsInfinity($r.X) -or [double]::IsNaN($r.X) -or $r.Width -lt 120) {
                    continue
                }
                $rx = [int]($r.X - $rr.X)
                if ($rx -lt 0 -or $rx -ge 270) {
                    continue
                }

                $ct = $el.Current.ControlType
                $name = $el.Current.Name
                if (-not $name) {
                    continue
                }

                if ($ct -eq [System.Windows.Automation.ControlType]::Button) {
                    $ecPat = $null
                    if ($el.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$ecPat)) {
                        $secName = ($name -replace ',\s*(Esta computadora|This computer|Local).*$', '').Trim()
                        if ($secName) {
                            $currentSection = $secName
                        }
                    }
                } elseif ($ct -eq [System.Windows.Automation.ControlType]::Hyperlink) {
                    $valPat = $null
                    if (-not $el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$valPat)) {
                        continue
                    }
                    $url = $valPat.Current.Value
                    if ($url -and ($url -match '/c/([0-9a-fA-F-]+)')) {
                        $cid = $matches[1]
                        if ($seenIds.Add($cid)) {
                            $isPinned = ($rx -lt 24)
                            $sec = if ($isPinned) { '__PINNED__' } else { $currentSection }
                            $items.Add(@{
                                id = $cid
                                title = $name
                                url = $url
                                section = $sec
                                pinned = $isPinned
                            })
                        }
                    }
                }
            } catch {
                continue
            }
        }
    }

    # Inspect composer for draft text and active agent cancel button
    $hasText = $false
    $uiWorking = $false
    $composer = Get-Composer $ctx
    if ($null -ne $composer) {
        try {
            $vp = $null
            if ($composer.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
                $val = [string]$vp.Current.Value
                if ($val -and $val.Trim().Length -gt 0) {
                    $hasText = $true
                }
            }
        } catch {}

        if (-not $hasText) {
            try {
                $tp = $null
                if ($composer.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
                    $txt = ([string]$tp.DocumentRange.GetText(120)).Trim()
                    $cname = ([string]$composer.Current.Name).Trim()
                    if ($txt.Length -gt 0 -and $txt -ne 'Entrada de mensaje' -and $txt -ne 'Message input' -and $txt -ne $cname) {
                        $hasText = $true
                    }
                }
            } catch {}
        }

        $compBtns = Get-ComposerButtons $composer
        foreach ($b in $compBtns) {
            try {
                $bname = [string]$b.Current.Name
                if (Test-StopButtonName $bname) {
                    $uiWorking = $true
                } elseif ($bname -match '^(Enviar mensaje|Send message)' -and $b.Current.IsEnabled) {
                    $hasText = $true
                }
            } catch {
                continue
            }
        }
    }

    Emit-Json @{
        ok = $true
        doc_title = [string]$docTitle
        sidebar = $hasSidebar
        has_text = $hasText
        ui_working = $uiWorking
        items = @($items.ToArray())
    }
}

function Handle-Invoke([long]$hwndVal, [string]$targetUrl) {
    $ctx = Get-CachedContext $hwndVal
    if ($null -eq $ctx.sidebar) {
        Emit-Json @{ ok = $false; err = 'sidebar not available' }
        return
    }

    $targetId = ''
    if ($targetUrl -match '/c/([0-9a-fA-F-]+)') {
        $targetId = $matches[1]
    }

    $links = $ctx.sidebar.FindAll([System.Windows.Automation.TreeScope]::Descendants, $script:CondLink)
    $targetEl = $null
    foreach ($el in $links) {
        try {
            $valPat = $null
            if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$valPat)) {
                $url = $valPat.Current.Value
                if ($url -eq $targetUrl -or ($targetId -and $url -like "*/c/$targetId")) {
                    $targetEl = $el
                    break
                }
            }
        } catch {
            continue
        }
    }

    if ($null -eq $targetEl) {
        Emit-Json @{ ok = $false; err = 'target link not found' }
        return
    }

    try {
        $scrollPat = $null
        if ($targetEl.TryGetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern, [ref]$scrollPat)) {
            $scrollPat.ScrollIntoView()
        }
    } catch {}

    $invPat = $null
    if (-not $targetEl.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invPat)) {
        Emit-Json @{ ok = $false; err = 'invoke pattern unsupported' }
        return
    }

    $invPat.Invoke()
    Emit-Json @{ ok = $true }
}

function Handle-Stop([long]$hwndVal) {
    $ctx = Get-CachedContext $hwndVal
    $targetEl = $null
    $composer = Get-Composer $ctx
    if ($null -ne $composer) {
        $compBtns = Get-ComposerButtons $composer
        foreach ($b in $compBtns) {
            try {
                if (Test-StopButtonName ([string]$b.Current.Name)) {
                    $targetEl = $b
                    break
                }
            } catch {
                continue
            }
        }
    }

    if ($null -eq $targetEl) {
        $allBtns = $ctx.doc.FindAll([System.Windows.Automation.TreeScope]::Descendants, $script:CondBtn)
        foreach ($b in $allBtns) {
            try {
                if (Test-StopButtonName ([string]$b.Current.Name)) {
                    $targetEl = $b
                    break
                }
            } catch {
                continue
            }
        }
    }

    if ($null -eq $targetEl) {
        Emit-Json @{ ok = $false; err = 'stop button not found' }
        return
    }

    $invPat = $null
    if (-not $targetEl.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invPat)) {
        Emit-Json @{ ok = $false; err = 'invoke pattern unsupported' }
        return
    }

    $invPat.Invoke()
    Emit-Json @{ ok = $true }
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

    $hwndVal = 0L
    try {
        if ($line -match '^POLL\s+(\d+)$') {
            $hwndVal = [long]$matches[1]
            Handle-Poll $hwndVal
        } elseif ($line -match '^INVOKE\s+(\d+)\s+(.+)$') {
            $hwndVal = [long]$matches[1]
            $url = $matches[2].Trim()
            Handle-Invoke $hwndVal $url
        } elseif ($line -match '^STOP\s+(\d+)$') {
            $hwndVal = [long]$matches[1]
            Handle-Stop $hwndVal
        } else {
            Emit-Json @{ ok = $false; err = 'unknown command' }
        }
    } catch {
        if ($hwndVal -ne 0L -and $script:cache.ContainsKey($hwndVal)) {
            $script:cache.Remove($hwndVal)
        }
        Emit-Json @{ ok = $false; err = [string]$_.Exception.Message }
    }
}
