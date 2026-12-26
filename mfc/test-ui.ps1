$ErrorActionPreference = "Stop"
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class DialogTest {
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr h,int cmd);
    [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h,int msg,int w,int l);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h,int msg,int w,System.Text.StringBuilder l);
    [DllImport("user32.dll")] public static extern IntPtr GetDlgItem(IntPtr h,int id);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h,int msg,int w,int l);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h,int msg,int w,string l);
}
"@
$p = Start-Process -FilePath "$PSScriptRoot\build\DBMigrationTool-MFC.exe" -ArgumentList "/ui-test" -PassThru
try {
    if (!$p.WaitForInputIdle(10000)) { throw "Dialog timeout" }
    $p.Refresh()
    $window = $p.MainWindowHandle
    if ($window -eq [IntPtr]::Zero) { throw "Missing migration window" }
    function Set-TestField([int]$id, [string]$value) {
        $field = [DialogTest]::GetDlgItem($window,$id)
        if ([DialogTest]::SendMessage($field,12,0,$value) -eq [IntPtr]::Zero) { throw "Cannot fill $id" }
    }
    Set-TestField 120 "127.0.0.1"
    Set-TestField 121 $env:DBMT_TEST_SOURCE_PORT
    Set-TestField 122 "dbmt_source"
    Set-TestField 123 "dbmt"
    Set-TestField 124 $env:DBMT_TEST_PASSWORD
    Set-TestField 143 "2024-01-01"
    Set-TestField 144 "2024-01-02"
    [void][DialogTest]::SendMessage([DialogTest]::GetDlgItem($window,125),241,0,0)
    foreach ($id in 150..154) {
        [void][DialogTest]::SendMessage([DialogTest]::GetDlgItem($window,$id),241,1,0)
    }
    [void][DialogTest]::SendMessage([DialogTest]::GetDlgItem($window,155),245,0,0)
    $list = [DialogTest]::GetDlgItem($window,156)
    for ($i=0; $i -lt 80; $i++) {
        Start-Sleep -Milliseconds 250
        if ([DialogTest]::SendMessage($list,4100,0,0).ToInt32() -eq 5) {
            Write-Output "MFC scan ok (5 partitions)"
            Set-TestField 143 "2024-02-30"
            [void][DialogTest]::SendMessage([DialogTest]::GetDlgItem($window,155),245,0,0)
            $button = [DialogTest]::GetDlgItem($window,168)
            for ($j=0; $j -lt 40 -and ![DialogTest]::IsWindowEnabled($button); $j++) {
                Start-Sleep -Milliseconds 100
            }
            [void][DialogTest]::PostMessage($button,245,0,0)
            for ($j=0; $j -lt 40; $j++) {
                Start-Sleep -Milliseconds 100
                $popup = [DialogTest]::GetWindow($window,6)
                $detail = [DialogTest]::GetDlgItem($popup,203)
                if ($detail -ne [IntPtr]::Zero) { break }
            }
            if (!$detail.ToInt64() -or [DialogTest]::IsWindowEnabled($window)) { throw "Missing modal log" }
            try {
                $text = New-Object System.Text.StringBuilder 2048
                [void][DialogTest]::SendMessage($detail,13,2048,$text)
                $expected = "탐색 · 기간 확인"
                if (!$text.ToString().Contains($expected) -or $text.ToString().Contains($env:DBMT_TEST_PASSWORD)) {
                    throw "Unexpected log detail"
                }
                Write-Output "MFC error dialog ok"
            } finally {
                [void][DialogTest]::PostMessage($popup,16,0,0)
                Start-Sleep -Milliseconds 250
            }
            return
        }
    }
    throw "MFC scan did not list five partitions"
} finally {
    if (!$p.HasExited) {
        [void]$p.CloseMainWindow()
        if (!$p.WaitForExit(5000)) { $p.Kill() }
    }
}
