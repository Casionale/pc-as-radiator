@echo off
rem Builds the embedded LibreHardwareMonitor bridge (C# helper).
rem Requires the .NET Framework 4.x compiler that ships with Windows.
setlocal
set ROOT=%~dp0..
set FW=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319
set OUT=%ROOT%\vendor\LibreHardwareMonitor\lhm_bridge.exe

if not exist "%FW%\csc.exe" (
  echo [ERROR] csc.exe not found in %FW%
  exit /b 1
)

"%FW%\csc.exe" /nologo /target:exe /optimize+ /out:"%OUT%" ^
 /r:"%FW%\mscorlib.dll" ^
 /r:"%FW%\System.dll" ^
 /r:"%FW%\System.Core.dll" ^
 /r:"%FW%\System.Runtime.dll" ^
 /r:"%FW%\System.Collections.dll" ^
 /r:"%FW%\System.Threading.Tasks.dll" ^
 /r:"%FW%\System.IO.dll" ^
 /r:"%FW%\System.Linq.dll" ^
 /r:"%FW%\System.ObjectModel.dll" ^
 /r:"%FW%\System.Text.Encoding.Extensions.dll" ^
 /r:"%FW%\System.Diagnostics.Debug.dll" ^
 /r:"%FW%\System.Reflection.dll" ^
 /r:"%FW%\System.Resources.ResourceManager.dll" ^
 /r:"%FW%\System.Globalization.dll" ^
 /r:"%FW%\System.Threading.dll" ^
 /r:"%FW%\System.Runtime.InteropServices.dll" ^
 /r:"%FW%\System.Runtime.Extensions.dll" ^
 /r:"%FW%\System.Net.Http.dll" ^
 /r:"%FW%\System.Management.dll" ^
 /r:"%FW%\System.Text.RegularExpressions.dll" ^
 /r:"%FW%\System.Threading.ThreadPool.dll" ^
 /r:"%FW%\System.Console.dll" ^
 /r:"%FW%\System.Threading.Thread.dll" ^
 /r:"%FW%\System.Resources.Reader.dll" ^
 /r:"%FW%\System.Text.Encoding.dll" ^
 /r:"%FW%\System.Diagnostics.Process.dll" ^
 /r:"%FW%\System.Threading.Timer.dll" ^
 /r:"%FW%\System.Xml.dll" ^
 /r:"%ROOT%\vendor\LibreHardwareMonitor\LibreHardwareMonitorLib.dll" ^
 "%ROOT%\app\hardware\lhm_bridge\Bridge.cs"

if errorlevel 1 (
  echo [ERROR] bridge build failed
  exit /b 1
)
echo [OK] built %OUT%
