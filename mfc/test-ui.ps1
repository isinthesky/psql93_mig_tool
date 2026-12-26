$ErrorActionPreference = "Stop"
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class DialogTest {
    [DllImport("user32.dll")] public static extern IntPtr GetDlgItem(IntPtr h,int id);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h,int msg,int w,int l);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h,int msg,int w,string l);
}
"@
$p = Start-Process -FilePath "$PSScriptRoot\build\DBMigrationTool-MFC.exe" -PassThru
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
