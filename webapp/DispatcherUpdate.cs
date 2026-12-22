using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Threading;
using Microsoft.Win32;

internal static class DispatcherUpdate
{
    private const string TaskName = "Dispatcher1C-Update";
    private const string FolderPrefix = "Dispatcher1C-Update-";

    // The service can request a run, but cannot modify the task, command,
    // interpreter, download location or the installer executed as SYSTEM.
    internal static void ConfigureTask(string app)
    {
        dynamic scheduler = Activator.CreateInstance(Type.GetTypeFromProgID("Schedule.Service", true));
        scheduler.Connect();
        dynamic root = scheduler.GetFolder(@"\");
        if (app == null)
        {
            try { root.DeleteTask(TaskName, 0); }
            catch (FileNotFoundException) { }
            return;
        }
        dynamic task = scheduler.NewTask(0);
        task.RegistrationInfo.Description = "Установка проверенного выпуска Диспетчера 1С по запросу службы.";
        task.Settings.DisallowStartIfOnBatteries = false;
        task.Settings.StopIfGoingOnBatteries = false;
        task.Settings.ExecutionTimeLimit = "PT10M";
        task.Settings.MultipleInstances = 2; // IgnoreNew
        dynamic action = task.Actions.Create(0);
        action.Path = Path.Combine(app, "runtime", "python.exe");
        action.WorkingDirectory = app;
        action.Arguments = "-I -B " + Launcher.Quote(Path.Combine(app, "release_update.py")) + " --prepare-service-update";
        root.RegisterTaskDefinition(TaskName, task, 6, "SYSTEM", null, 5,
            "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGX;;;LS)");
    }

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool QueryServiceStatusEx(IntPtr service, int level, [Out] int[] status,
                                                     int size, out int needed);

    private static int ServicePid(ServiceController service)
    {
        var status = new int[9];
        int needed;
        using (var handle = service.ServiceHandle)
        {
            if (!QueryServiceStatusEx(handle.DangerousGetHandle(), 0, status, status.Length * 4, out needed))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        if (status[0] != 16) throw new InvalidOperationException("Служба работает в общем процессе.");
        return status[1] == (int)ServiceControllerStatus.Stopped ? 0 : status[7];
    }

    internal static void KillHungService(Func<int> currentPid, int pid, string folder)
    {
        if (pid <= 0 || currentPid() != pid)
            throw new InvalidOperationException("Процесс службы изменился во время остановки.");
        using (var host = Process.GetProcessById(pid))
        {
            // Hold the original process handle throughout the last identity checks.
            var handle = host.Handle;
            if (!String.Equals(host.MainModule.FileName, Path.Combine(folder, "Dispatcher1C.exe"),
                               StringComparison.OrdinalIgnoreCase) || currentPid() != pid)
                throw new InvalidOperationException("Не удалось подтвердить путь процесса службы.");
            string python = Path.Combine(folder, "runtime", "pythonw.exe");
            string script = Launcher.Quote(Path.Combine(folder, "app.py"));
            using (var query = new ManagementObjectSearcher("SELECT ProcessId, CommandLine FROM Win32_Process " +
                "WHERE ParentProcessId=" + pid + " AND Name='pythonw.exe'"))
            {
                query.Options.Timeout = TimeSpan.FromSeconds(5);
                using (var children = query.Get())
                foreach (ManagementObject row in children)
                {
                    string command = row["CommandLine"] as string ?? "";
                    if (command.IndexOf(script, StringComparison.OrdinalIgnoreCase) < 0 ||
                        !command.Contains(" --service-stop-file ")) continue;
                    using (var child = Process.GetProcessById(Convert.ToInt32(row["ProcessId"])))
                    using (var pinned = new ManagementObject("Win32_Process.Handle='" + child.Id + "'"))
                    {
                        var childHandle = child.Handle;
                        pinned.Get();
                        if (!String.Equals(child.MainModule.FileName, python, StringComparison.OrdinalIgnoreCase)
                            || child.StartTime < host.StartTime || currentPid() != pid || host.HasExited ||
                            Convert.ToInt32(pinned["ParentProcessId"]) != pid || command != (string)pinned["CommandLine"])
                            throw new InvalidOperationException("Не удалось подтвердить рабочий процесс службы.");
                        child.Kill();
                        if (!child.WaitForExit(5000)) throw new System.TimeoutException("Рабочий процесс не завершился.");
                    }
                }
            }
            if (!host.WaitForExit(2000) && currentPid() == pid)
            {
                host.Kill();
                if (!host.WaitForExit(5000)) throw new System.TimeoutException("Процесс службы не завершился.");
            }
        }
    }

    internal static string InstalledFolder()
    {
        using (var key = Registry.LocalMachine.OpenSubKey(@"Software\Dispatcher1C\Installer"))
            return key == null ? Launcher.ServiceProgram : (string)key.GetValue("InstallLocation");
    }

    internal static bool Stop(string folder)
    {
        using (var service = Launcher.Installed())
        {
            if (service == null || service.Status == ServiceControllerStatus.Stopped) return false;
            int pid = ServicePid(service);
            if (service.Status != ServiceControllerStatus.StopPending)
            {
                try { service.Stop(); }
                catch (InvalidOperationException)
                {
                    service.Refresh();
                    if (service.Status == ServiceControllerStatus.Stopped) return true;
                    if (ServicePid(service) != pid) throw;
                }
            }
            try { service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(25)); }
            catch (System.ServiceProcess.TimeoutException)
            {
                service.Refresh();
                if (service.Status != ServiceControllerStatus.Stopped)
                    KillHungService(delegate { return ServicePid(service); }, pid, folder);
                service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(10));
            }
            return true;
        }
    }

    internal static void EnsureStarted()
    {
        using (var service = Launcher.Installed())
        {
            if (service == null) return;
            if (service.Status == ServiceControllerStatus.Stopped) service.Start();
            service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(25));
        }
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern bool MoveFileEx(string source, string destination, int flags);

    // This small independent copy survives replacement of the launcher and Python.
    internal static void Apply()
    {
        string folder = Launcher.Folder;
        string name = Path.GetFileName(folder);
        Guid id;
        if (!name.StartsWith(FolderPrefix, StringComparison.Ordinal) ||
            !Guid.TryParseExact(name.Substring(FolderPrefix.Length), "N", out id) ||
            !String.Equals(Path.GetDirectoryName(folder), Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                           StringComparison.OrdinalIgnoreCase))
            throw new IOException("Недопустимый каталог обновления.");
        string package = Path.Combine(folder, "release.msi");
        string stage = Path.Combine(DispatcherService.Data, "application-updates", id.ToString("N"));
        string result = Path.Combine(folder, "result.txt");
        string message = "OK";
        try
        {
            var timer = Stopwatch.StartNew();
            while (!File.Exists(Path.Combine(stage, "install")))
            {
                if (!Directory.Exists(stage) || timer.Elapsed > TimeSpan.FromSeconds(90))
                    throw new System.TimeoutException("Установка не была подтверждена вовремя.");
                Thread.Sleep(250);
            }
            File.WriteAllText(Path.Combine(folder, "accepted"), "");
            Thread.Sleep(1000);
            try
            {
                Stop(InstalledFolder());
                using (var installer = Launcher.Start(Path.Combine(Environment.SystemDirectory, "msiexec.exe"),
                    "/i " + Launcher.Quote(package) + " /qn /norestart", folder))
                {
                    installer.WaitForExit();
                    if (installer.ExitCode != 0 && installer.ExitCode != 3010)
                        throw new InvalidOperationException("Ошибка Windows Installer. Код " + installer.ExitCode + ".");
                }
            }
            finally { EnsureStarted(); }
        }
        catch (Exception error) { message = error.Message; }
        File.WriteAllText(result + ".partial", message);
        File.Move(result + ".partial", result);
        try { File.Delete(package); }
        catch (IOException) { MoveFileEx(package, null, 4); }
        foreach (string file in Directory.GetFiles(folder)) MoveFileEx(file, null, 4);
        MoveFileEx(folder, null, 4);
    }
}
