param(
    [string]$Mode = "find",
    [string]$Query = "",
    [int]$Max = 40
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$root = [System.Windows.Automation.AutomationElement]::RootElement

function Get-Info($element, $depth) {
    try {
        $current = $element.Current
        $rect = $current.BoundingRectangle
        if ($rect.IsEmpty -or $rect.Width -le 0 -or $rect.Height -le 0) {
            return $null
        }
        $name = $current.Name
        if ($null -eq $name) { $name = "" }
        return [pscustomobject]@{
            name = $name
            control_type = ($current.ControlType.ProgrammaticName -replace "^ControlType\.", "")
            automation_id = $current.AutomationId
            class_name = $current.ClassName
            x = [int]$rect.X
            y = [int]$rect.Y
            width = [int]$rect.Width
            height = [int]$rect.Height
            enabled = [bool]$current.IsEnabled
            offscreen = [bool]$current.IsOffscreen
            depth = $depth
        }
    } catch {
        return $null
    }
}

$out = New-Object System.Collections.ArrayList

if ($Mode -eq "find") {
    if ([string]::IsNullOrWhiteSpace($Query)) {
        Write-Output "[]"
        exit 0
    }
    $condition = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::NameProperty, $Query)
    $found = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $condition)
    foreach ($element in $found) {
        if ($out.Count -ge $Max) { break }
        $info = Get-Info $element 0
        if ($null -ne $info) { [void]$out.Add($info) }
    }
    if ($out.Count -eq 0) {
        $all = $root.FindAll(
            [System.Windows.Automation.TreeScope]::Descendants,
            [System.Windows.Automation.Condition]::TrueCondition)
        foreach ($element in $all) {
            if ($out.Count -ge $Max) { break }
            try {
                $name = $element.Current.Name
                if ($name -and $name.IndexOf($Query, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
                    $info = Get-Info $element 0
                    if ($null -ne $info) { [void]$out.Add($info) }
                }
            } catch { }
        }
    }
} else {
    $queue = New-Object System.Collections.Queue
    $queue.Enqueue(@($root, 0))
    while ($queue.Count -gt 0 -and $out.Count -lt $Max) {
        $pair = $queue.Dequeue()
        $element = $pair[0]
        $depth = [int]$pair[1]
        $info = Get-Info $element $depth
        if ($null -ne $info -and $depth -gt 0) { [void]$out.Add($info) }
        if ($depth -ge 4) { continue }
        try {
            $children = $element.FindAll(
                [System.Windows.Automation.TreeScope]::Children,
                [System.Windows.Automation.Condition]::TrueCondition)
            foreach ($child in $children) {
                $queue.Enqueue(@($child, ($depth + 1)))
            }
        } catch { }
    }
}

Write-Output ($out | ConvertTo-Json -Compress -Depth 5)
