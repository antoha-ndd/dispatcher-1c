using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Security.AccessControl;
using System.Security.Principal;
using System.ServiceProcess;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal sealed class DispatcherService : ServiceBase
{
    internal const string Name = "Dispatcher1C";
    internal const int Port = 8792;
    internal static readonly string Data = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Dispatcher1C-Service");
    private readonly string dataDirectory;
    private readonly int port;
    private Process child;
    private volatile bool stopping;
    private string stopFile;

    internal DispatcherService(string dataDirectory, int port)
    {
        this.dataDirectory = dataDirectory;
        this.port = port;
        ServiceName = Name;
        CanStop = true;
        CanShutdown = true;
    }

    protected override void OnStart(string[] arguments)
    {
        string folder = Launcher.Folder;
        stopFile = Path.Combine(dataDirectory, "stop-" + Guid.NewGuid().ToString("N"));
        string args = "-B " + Launcher.Quote(Path.Combine(folder, "app.py")) + " --data " + Launcher.Quote(dataDirectory) +
            " --port " + port + " --service-stop-file " + Launcher.Quote(stopFile);
        child = Launcher.Start(Path.Combine(folder, "runtime", "pythonw.exe"), args, folder);
        child.EnableRaisingEvents = true;
        child.Exited += delegate
        {
            if (!stopping) ThreadPool.QueueUserWorkItem(delegate { if (!stopping) Stop(); });
        };
        if (child.HasExited) throw new InvalidOperationException("The dispatcher worker could not start.");
    }

    protected override void OnStop()
    {
        stopping = true;
        if (child == null) return;
        if (!child.HasExited)
        {
            File.WriteAllText(stopFile, "");
            while (!child.WaitForExit(3000)) RequestAdditionalTime(15000);
        }
        File.Delete(stopFile);
        child.Dispose();
    }

    protected override void OnShutdown()
    {
        OnStop();
    }
}

internal static class Launcher
{
    internal static readonly string Folder = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    internal static readonly string ServiceProgram = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Dispatcher1C-Service");
    internal static string Quote(string value) { return "\"" + value.Replace("\"", "\\\"") + "\""; }

    internal static Process Start(string executable, string arguments, string directory)
    {
        return Process.Start(new ProcessStartInfo(executable, arguments) {
            WorkingDirectory = directory, UseShellExecute = false, CreateNoWindow = true,
        });
    }

    internal static void RunSc(string arguments)
    {
        ProcessStartInfo info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "sc.exe"), arguments) {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
        };
        using (Process process = Process.Start(info))
        {
            string output = process.StandardOutput.ReadToEnd() + process.StandardError.ReadToEnd();
            if (!process.WaitForExit(15000) || process.ExitCode != 0)
                throw new InvalidOperationException(output);
        }
    }

    private static void RecoverUpdate()
    {
        string marker = Path.Combine(Folder, ".dispatcher-update-stage");
        if (!File.Exists(marker)) return;
        string stage = File.ReadAllText(marker);
        if (!Path.IsPathRooted(stage)) throw new InvalidOperationException("Не найден каталог восстановления.");
        string script = Path.Combine(stage, "apply_release.py");
        using (var recovery = Start(Path.Combine(stage, "files", "runtime", "python.exe"),
                                    "-B " + Quote(script) + " --recover " + Quote(Folder), stage))
        {
            if (!recovery.WaitForExit(75000) || recovery.ExitCode != 0)
                throw new InvalidOperationException("Не удалось восстановить прерванное обновление.");
        }
    }

    private static void CopyProgram(string source, string destination)
    {
        Directory.CreateDirectory(destination);
        foreach (string file in Directory.GetFiles(source))
        {
            if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0) continue;
            File.Copy(file, Path.Combine(destination, Path.GetFileName(file)), true);
        }
        foreach (string dir in Directory.GetDirectories(source))
        {
            string name = Path.GetFileName(dir);
            if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) == 0 &&
                Array.IndexOf(new[] { "runtime", "static", "tools", "agent_vendor" }, name) >= 0)
                CopyTree(dir, Path.Combine(destination, name));
        }
    }

    private static void CopyTree(string source, string destination)
    {
        Directory.CreateDirectory(destination);
        foreach (string file in Directory.GetFiles(source))
            if ((File.GetAttributes(file) & FileAttributes.ReparsePoint) == 0)
                File.Copy(file, Path.Combine(destination, Path.GetFileName(file)), true);
        foreach (string dir in Directory.GetDirectories(source))
            if ((File.GetAttributes(dir) & FileAttributes.ReparsePoint) == 0)
                CopyTree(dir, Path.Combine(destination, Path.GetFileName(dir)));
    }

    internal static ServiceController Installed()
    {
        var service = new ServiceController(DispatcherService.Name);
        try { var status = service.Status; return service; }
        catch (InvalidOperationException error)
        {
            service.Dispose();
            var native = error.InnerException as Win32Exception;
            if (native != null && native.NativeErrorCode == 1060) return null;
            throw;
        }
    }

    private static void Install()
    {
        RunServiceInstallation(InstallFromPortable);
    }

    internal static void RunServiceInstallation(Action install)
    {
        using (var mutex = new Mutex(false, @"Global\Dispatcher1C.ServiceInstaller"))
        {
            try
            {
                if (!mutex.WaitOne(0)) throw new InvalidOperationException("Установка службы уже выполняется.");
            }
            catch (AbandonedMutexException) { }
            try { install(); }
            finally { mutex.ReleaseMutex(); }
        }
    }

    private static void InstallFromPortable()
    {
        using (var existing = Installed())
            if (existing != null) throw new InvalidOperationException("Служба уже установлена.");
        if (!File.Exists(Path.Combine(Folder, "runtime", "pythonw.exe")))
            throw new InvalidOperationException("Для установки службы используйте полный выпуск Windows x64.");
        if (!Folder.Equals(ServiceProgram, StringComparison.OrdinalIgnoreCase)) CopyProgram(Folder, ServiceProgram);
        PrepareServiceData();
        RegisterService();
        try
        {
            DispatcherUpdate.ConfigureTask(ServiceProgram);
            using (var service = new ServiceController(DispatcherService.Name)) service.Start();
        }
        catch
        {
            RunSc("delete " + DispatcherService.Name);
            DispatcherUpdate.ConfigureTask(null);
            throw;
        }
    }

    internal static void PrepareServiceData()
    {
        if (Directory.Exists(DispatcherService.Data) &&
            (File.GetAttributes(DispatcherService.Data) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidOperationException("Каталог данных службы не может быть ссылкой.");
        var rules = new DirectorySecurity();
        rules.SetAccessRuleProtection(true, false);
        foreach (string sid in new[] { "S-1-5-18", "S-1-5-19", "S-1-5-32-544" })
            rules.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(sid), FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        Directory.CreateDirectory(DispatcherService.Data, rules);
        Directory.SetAccessControl(DispatcherService.Data, rules);
    }

    internal static void RegisterService()
    {
        string command = Quote(Path.Combine(ServiceProgram, "Dispatcher1C.exe")) + " --service";
        RunSc("create " + DispatcherService.Name + " binPath= " + Quote(command) +
              " start= auto obj= \"NT AUTHORITY\\LocalService\" DisplayName= \"Dispatcher 1C\"");
    }

    internal static bool UsesDefaultServiceRegistration()
    {
        using (var key = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Services\Dispatcher1C"))
        {
            string command = Quote(Path.Combine(ServiceProgram, "Dispatcher1C.exe")) + " --service";
            return key != null && string.Equals(key.GetValue("ImagePath") as string, command, StringComparison.OrdinalIgnoreCase) &&
                string.Equals(key.GetValue("ObjectName") as string, @"NT AUTHORITY\LocalService", StringComparison.OrdinalIgnoreCase) &&
                Equals(key.GetValue("Start"), 2) && Equals(key.GetValue("Type"), 16);
        }
    }

    private static void Remove()
    {
        using (var service = Installed()) if (service == null) return;
        DispatcherUpdate.Stop(DispatcherUpdate.InstalledFolder());
        RunSc("delete " + DispatcherService.Name);
        DispatcherUpdate.ConfigureTask(null);
    }

    private static string Option(string[] args, string name, string defaultValue)
    {
        int index = Array.IndexOf(args, name);
        if (index < 0) return defaultValue;
        if (index + 1 == args.Length || args[index + 1].StartsWith("--", StringComparison.Ordinal))
            throw new ArgumentException("Укажите значение " + name + ".");
        return args[index + 1];
    }

    [STAThread]
    private static int Main(string[] args)
    {
        bool quiet = Array.IndexOf(args, "--quiet") >= 0;
        try
        {
            if (args.Length == 2 && args[0] == "--apply-msi" && quiet)
                DispatcherUpdate.Apply();
            else if (args.Length == 3 && args[0] == "--stop-for-update" && quiet)
                DispatcherUpdate.Stop(Path.GetFullPath(args[1]));
            else if (Array.IndexOf(args, "--service") >= 0)
            {
                string data = Path.GetFullPath(Option(args, "--data", DispatcherService.Data));
                int port;
                if (!int.TryParse(Option(args, "--port", DispatcherService.Port.ToString()), out port) ||
                    port < 1 || port > 65535)
                    throw new ArgumentException("Неверный порт службы.");
                ServiceBase.Run(new DispatcherService(data, port));
            }
            else if (Array.IndexOf(args, "--install-service") >= 0)
            {
                Install();
                if (!quiet) MessageBox.Show("Служба установлена. Интерфейс: http://127.0.0.1:8792/", "Диспетчер 1С");
            }
            else if (Array.IndexOf(args, "--remove-service") >= 0)
            {
                Remove();
                if (!quiet) MessageBox.Show("Служба удалена. Архивы и настройки сохранены.", "Диспетчер 1С");
            }
            else
            {
                RecoverUpdate();
                string runtime = Path.Combine(Folder, "runtime", "pythonw.exe");
                string parameters = "-B " + Quote(Path.Combine(Folder, "launch.py")) + " " +
                    string.Join(" ", Array.ConvertAll(args, Quote));
                if (!File.Exists(runtime)) { runtime = "pyw.exe"; parameters = "-3 " + parameters; }
                Start(runtime, parameters, Folder);
            }
            return 0;
        }
        catch (Exception error)
        {
            if (quiet) Console.Error.WriteLine(error);
            else if (Array.IndexOf(args, "--service") < 0)
                MessageBox.Show(error.Message, "Диспетчер 1С", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
