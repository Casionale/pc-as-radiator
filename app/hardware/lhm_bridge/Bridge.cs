// Embedded bridge to LibreHardwareMonitorLib.dll (no GUI, no web server) plus
// Acer gaming WMI fan control (AcerGamingFunction, same interface NitroSense uses).
// Compiled with csc.exe from the .NET Framework, shipped next to LibreHardwareMonitorLib.dll.
//
// Writes a JSON snapshot (same shape family as LHM /data.json) to <status> and reads
// fan commands from <command> file:
//   "<sensor-id>|70.0;<sensor-id>|default"
// Sensor ids are LHM ids (e.g. /lpc/it8620e/control/0) or Acer ones (/acer/control/1).
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Management;
using System.Text;
using System.Threading;

namespace LibreHardwareMonitor.Hardware
{
    internal sealed class UpdateVisitor : IVisitor
    {
        public void VisitComputer(IComputer computer) { }
        public void VisitHardware(IHardware hardware)
        {
            hardware.Update();
            foreach (IHardware sub in hardware.SubHardware)
                sub.Accept(this);
        }
        public void VisitSensor(ISensor sensor) { }
        public void VisitParameter(IParameter parameter) { }
    }

    // Acer Nitro/Predator fan control through root\wmi AcerGamingFunction.
    internal sealed class AcerWmi
    {
        private ManagementClass _cls;
        private ManagementObject _inst;

        public bool Available { get; private set; }
        public string LastError { get; private set; }

        public AcerWmi()
        {
            LastError = "";
            try
            {
                _cls = new ManagementClass("root\\wmi", "AcerGamingFunction", null);
                foreach (ManagementObject mo in _cls.GetInstances())
                {
                    _inst = mo;
                    break;
                }
                Available = _inst != null;
                if (!Available) LastError = "no instances";
            }
            catch (Exception ex)
            {
                Available = false;
                LastError = ex.ToString();
            }
        }

        private ulong Call(string method, ulong input, out bool ok)
        {
            ok = false;
            if (_inst == null) return 0;
            try
            {
                ManagementBaseObject inParams = _inst.GetMethodParameters(method);
                inParams["gmInput"] = input;
                ManagementBaseObject outParams = _inst.InvokeMethod(method, inParams, null);
                ok = true;
                return Convert.ToUInt64(outParams["gmOutput"], CultureInfo.InvariantCulture);
            }
            catch
            {
                return 0;
            }
        }

        // sensor: 1 = CPU temperature, 2 = CPU fan RPM, 3 = external temp,
        //         6 = GPU fan RPM, 10 = GPU temperature
        public int GetSysInfo(int sensor)
        {
            bool ok;
            ulong v = Call("GetGamingSysInfo", 1UL | ((ulong)(uint)sensor << 8), out ok);
            if (!ok || (v & 0xFF) != 0) return -1;
            return (int)((v >> 8) & 0xFFFF);
        }

        // fan: 1 = CPU fan, 4 = GPU fan
        public int GetFanPercent(int fan)
        {
            bool ok;
            ulong v = Call("GetGamingFanSpeed", (ulong)fan, out ok);
            if (!ok || (v & 0xFF) != 0) return -1;
            return (int)((v >> 8) & 0xFF);
        }

        // mode: 1 = automatic (firmware curve), 3 = custom (software speed)
        public bool SetMode(int mode)
        {
            bool ok;
            ulong input = 5UL | ((ulong)mode << 16) | ((ulong)mode << 22);
            ulong v = Call("SetGamingFanBehavior", input, out ok);
            return ok && (v & 0xFF) == 0;
        }

        public bool SetFanSpeed(int fan, int percent)
        {
            if (percent < 0) percent = 0;
            if (percent > 100) percent = 100;
            bool ok;
            ulong input = (ulong)(uint)fan | ((ulong)(uint)percent << 8);
            ulong v = Call("SetGamingFanSpeed", input, out ok);
            return ok && (v & 0xFF) == 0;
        }
    }

    internal static class Bridge
    {
        private const int IntervalMs = 1000;

        public static int Main(string[] args)
        {
            if (args.Length < 2) return 2;
            string statusPath = args[0];
            string commandPath = args[1];
            int parentPid = 0;
            if (args.Length >= 3) int.TryParse(args[2], out parentPid);
            string reportPath = args.Length >= 4 ? args[3] : null;

            Computer computer = new Computer
            {
                IsCpuEnabled = true,
                IsGpuEnabled = true,
                IsMotherboardEnabled = true,
                IsControllerEnabled = true,
                IsMemoryEnabled = true,
                IsStorageEnabled = false,
                IsNetworkEnabled = false,
            };
            computer.Open();
            UpdateVisitor visitor = new UpdateVisitor();
            AcerWmi acer = new AcerWmi();

            try
            {
                bool wroteReport = false;
                while (true)
                {
                    if (parentPid > 0 && !ProcessAlive(parentPid))
                        break;

                    try { computer.Traverse(visitor); }
                    catch { /* keep the loop alive even if a sensor read fails */ }

                    if (reportPath != null && !wroteReport)
                    {
                        try { File.WriteAllText(reportPath, computer.GetReport(), new System.Text.UTF8Encoding(false)); }
                        catch { }
                        wroteReport = true;
                    }

                    StringBuilder json = new StringBuilder();
                    json.Append("{\"id\":0,\"Text\":\"Computer\",\"Children\":[");
                    bool firstHw = true;
                    foreach (IHardware hardware in computer.Hardware)
                    {
                        if (!firstHw) json.Append(',');
                        firstHw = false;
                        try { AppendHardware(hardware, json); }
                        catch { AppendEmptyHardware(hardware, json); }
                    }
                    if (acer.Available)
                    {
                        if (!firstHw) json.Append(',');
                        firstHw = false;
                        try { AppendAcer(acer, json); }
                        catch { AppendEmptyNode("/acer/ec", "Acer EC (WMI)", json); }
                    }
                    json.Append("]}");

                    WriteStatus(statusPath, json.ToString());

                    if (File.Exists(commandPath))
                    {
                        string commands = null;
                        try
                        {
                            commands = File.ReadAllText(commandPath);
                            File.Delete(commandPath);
                        }
                        catch
                        {
                            commands = null;
                        }
                        if (commands != null)
                        {
                            foreach (string pair in commands.Split(';'))
                            {
                                if (string.IsNullOrEmpty(pair)) continue;
                                int bar = pair.IndexOf('|');
                                if (bar < 0) continue;
                                string id = pair.Substring(0, bar);
                                string valueStr = pair.Substring(bar + 1);

                                try
                                {
                                    if (id.StartsWith("/acer/", StringComparison.OrdinalIgnoreCase))
                                    {
                                        ApplyAcerCommand(acer, id, valueStr);
                                        continue;
                                    }

                                    ISensor sensor = FindSensor(computer.Hardware, id);
                                    if (sensor == null) continue;
                                    if (string.Equals(valueStr, "default", StringComparison.OrdinalIgnoreCase))
                                        sensor.Control.SetDefault();
                                    else
                                        sensor.Control.SetSoftware(float.Parse(valueStr, CultureInfo.InvariantCulture));
                                }
                                catch { /* unsupported control - ignore */ }
                            }
                        }
                    }
                    Thread.Sleep(IntervalMs);
                }
            }
            finally
            {
                try { if (acer.Available) acer.SetMode(1); }
                catch { }
                computer.Close();
            }

            return 0;
        }

        private static bool ProcessAlive(int pid)
        {
            try
            {
                using (System.Diagnostics.Process proc = System.Diagnostics.Process.GetProcessById(pid))
                    return !proc.HasExited;
            }
            catch
            {
                return false;
            }
        }

        private static void WriteStatus(string statusPath, string content)
        {
            string tmp = statusPath + ".tmp";
            try
            {
                File.WriteAllText(tmp, content, new System.Text.UTF8Encoding(false));
                if (File.Exists(statusPath))
                {
                    try
                    {
                        File.Replace(tmp, statusPath, null);
                    }
                    catch
                    {
                        File.Copy(tmp, statusPath, true);
                        try { File.Delete(tmp); } catch { }
                    }
                }
                else
                {
                    File.Move(tmp, statusPath);
                }
            }
            catch
            {
                // Another process briefly holds the file - retry on the next cycle.
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
            }
        }

        private static void AppendEmptyHardware(IHardware hardware, StringBuilder json)
        {
            json.Append("{\"HardwareId\":").Append(JsonString(hardware.Identifier.ToString()));
            json.Append(",\"Text\":").Append(JsonString(hardware.Name));
            json.Append(",\"Children\":[]}");
        }

        private static void AppendEmptyNode(string id, string text, StringBuilder json)
        {
            json.Append("{\"HardwareId\":").Append(JsonString(id));
            json.Append(",\"Text\":").Append(JsonString(text));
            json.Append(",\"Children\":[]}");
        }

        private static void ApplyAcerCommand(AcerWmi acer, string id, string valueStr)
        {
            if (!acer.Available) return;
            string tail = id.Substring(id.LastIndexOf('/') + 1);
            int fan;
            if (!int.TryParse(tail, NumberStyles.Integer, CultureInfo.InvariantCulture, out fan))
                return;

            if (string.Equals(valueStr, "default", StringComparison.OrdinalIgnoreCase))
            {
                acer.SetMode(1);
                return;
            }
            float percent;
            if (!float.TryParse(valueStr, NumberStyles.Float, CultureInfo.InvariantCulture, out percent))
                return;
            acer.SetMode(3);
            acer.SetFanSpeed(fan, (int)Math.Round(percent));
        }

        private static void AppendAcer(AcerWmi acer, StringBuilder json)
        {
            json.Append("{\"HardwareId\":\"/acer/ec\",\"Text\":\"Acer EC (WMI)\",\"Children\":[");
            bool first = true;
            AppendAcerSensor(json, ref first, "/acer/fan/1", "Fan", "CPU Fan", acer.GetSysInfo(2));
            AppendAcerSensor(json, ref first, "/acer/fan/4", "Fan", "GPU Fan", acer.GetSysInfo(6));
            AppendAcerSensor(json, ref first, "/acer/control/1", "Control", "CPU Fan Control", acer.GetFanPercent(1));
            AppendAcerSensor(json, ref first, "/acer/control/4", "Control", "GPU Fan Control", acer.GetFanPercent(4));
            json.Append("]}");
        }

        private static void AppendAcerSensor(StringBuilder json, ref bool first, string id,
                                             string type, string name, int value)
        {
            if (value < 0) return;
            if (!first) json.Append(',');
            first = false;
            json.Append("{\"SensorId\":").Append(JsonString(id));
            json.Append(",\"Type\":").Append(JsonString(type));
            json.Append(",\"Text\":").Append(JsonString(name));
            json.Append(",\"Value\":").Append(value.ToString(CultureInfo.InvariantCulture));
            json.Append(",\"Children\":[]}");
        }

        private static void AppendHardware(IHardware hardware, StringBuilder json)
        {
            json.Append("{\"HardwareId\":").Append(JsonString(hardware.Identifier.ToString()));
            json.Append(",\"Text\":").Append(JsonString(hardware.Name));
            json.Append(",\"Children\":[");
            bool first = true;
            foreach (ISensor sensor in hardware.Sensors)
            {
                if (!first) json.Append(',');
                first = false;
                AppendSensor(sensor, json);
            }
            foreach (IHardware sub in hardware.SubHardware)
            {
                if (!first) json.Append(',');
                first = false;
                AppendHardware(sub, json);
            }
            json.Append("]}");
        }

        private static void AppendSensor(ISensor sensor, StringBuilder json)
        {
            if (!sensor.Value.HasValue) return;
            json.Append("{\"SensorId\":").Append(JsonString(sensor.Identifier.ToString()));
            json.Append(",\"Type\":").Append(JsonString(sensor.SensorType.ToString()));
            json.Append(",\"Text\":").Append(JsonString(sensor.Name));
            json.Append(",\"Value\":").Append(sensor.Value.Value.ToString("R", CultureInfo.InvariantCulture));
            json.Append(",\"Children\":[]}");
        }

        private static ISensor FindSensor(IList<IHardware> hardwareList, string id)
        {
            foreach (IHardware h in hardwareList)
            {
                ISensor found = FindSensor(h, id);
                if (found != null) return found;
            }
            return null;
        }

        private static ISensor FindSensor(IHardware hardware, string id)
        {
            foreach (ISensor sensor in hardware.Sensors)
                if (sensor.Identifier.ToString() == id) return sensor;
            foreach (IHardware sub in hardware.SubHardware)
            {
                ISensor found = FindSensor(sub, id);
                if (found != null) return found;
            }
            return null;
        }

        private static string JsonString(string value)
        {
            return "\"" + value.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
        }
    }
}
