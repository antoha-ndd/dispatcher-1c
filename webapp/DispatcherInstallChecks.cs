using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Security.AccessControl;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class DispatcherInstallChecks
{
    private const string MigrationKey = @"Software\Dispatcher1C\InstallerMigration";
    private static readonly string[] TrustedOwners = {
        "S-1-5-18", "S-1-5-32-544", // SYSTEM, Administrators
        "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464", // TrustedInstaller
    };

    private static int Main(string[] args)
    {
        try
        {
            switch (args[0])
            {
                case "destination": CheckDestination(args[1]); break;
                case "port": CheckPort(); break;
                case "health": WaitForHealth(args[1]); break;
                case "stop": DispatcherUpdate.Stop(DispatcherUpdate.InstalledFolder()); break;
                case "register-update": DispatcherUpdate.ConfigureTask(DispatcherUpdate.InstalledFolder()); break;
                case "remove-update": DispatcherUpdate.ConfigureTask(null); break;
                case "migrate": Launcher.RunServiceInstallation(DetachLegacy); break;
                case "restore": Launcher.RunServiceInstallation(RestoreLegacy); break;
                case "commit": Registry.LocalMachine.DeleteSubKey(MigrationKey, false); break;
                default: return 1;
            }
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error);
            int level;
            if (args.Length != 0 && args[0] != "health" &&
                int.TryParse(args[args.Length - 1], out level) && level >= 5)
                MessageBox.Show(error.Message, "Установка Диспетчера 1С", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static void CheckDestination(string selected)
    {
        string path = Path.GetFullPath(selected).TrimEnd(Path.DirectorySeparatorChar);
        string root = Path.GetPathRoot(Path.GetFullPath(selected));
        if (root.Length != 3 || root[1] != ':' || path.Length <= root.Length)
            throw new IOException("Выберите отдельную папку на локальном диске NTFS.");
        var drive = new DriveInfo(root);
        if (drive.DriveType != DriveType.Fixed || drive.DriveFormat != "NTFS")
            throw new IOException("Для службы выберите папку на локальном диске NTFS.");

        string data = DispatcherService.Data;
        if (Contains(data, path) || Contains(path, data))
            throw new IOException("Выберите папку программы отдельно от каталога данных " + data);
        if (Contains(Environment.GetFolderPath(Environment.SpecialFolder.Windows), path))
            throw new IOException("Выберите папку программы вне каталога Windows.");
        RejectReparsePoint(data);

        string previous;
        using (var key = Registry.LocalMachine.OpenSubKey(@"Software\Dispatcher1C\Installer"))
            previous = key == null ? "" : (key.GetValue("InstallLocation") as string ?? "").TrimEnd('\\');
        bool legacy = previous.Length == 0 && Launcher.UsesDefaultServiceRegistration();
        using (var installed = Launcher.Installed())
            if (previous.Length == 0 && installed != null && !legacy)
                throw new IOException("Служба Dispatcher1C использует нестандартную конфигурацию. " +
                    "Для переноса потребуется сначала снять её регистрацию.");
        string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        for (DirectoryInfo folder = new DirectoryInfo(path); folder != null; folder = folder.Parent)
        {
            RejectReparsePoint(folder.FullName);
            if (!folder.Exists) continue;
            DirectorySecurity security = folder.GetAccessControl(AccessControlSections.Owner | AccessControlSections.Access);
            FileSystemRights replace = FileSystemRights.DeleteSubdirectoriesAndFiles |
                FileSystemRights.ChangePermissions | FileSystemRights.TakeOwnership | (FileSystemRights)0x10000000;
            if (folder.Parent != null) replace |= FileSystemRights.Delete;
            var owner = (SecurityIdentifier)security.GetOwner(typeof(SecurityIdentifier));
            if (!TrustedOwners.Contains(owner.Value) ||
                security.GetAccessRules(true, true, typeof(SecurityIdentifier)).OfType<FileSystemAccessRule>()
                    .Any(rule => rule.AccessControlType == AccessControlType.Allow &&
                        (rule.PropagationFlags & PropagationFlags.InheritOnly) == 0 &&
                        (rule.FileSystemRights & replace) != 0 && !TrustedOwners.Contains(rule.IdentityReference.Value)))
                throw new IOException("Выберите папку, защищённую правами администратора. Обычные пользователи могут изменять " + folder.FullName);
            if (folder.FullName.Equals(programFiles, StringComparison.OrdinalIgnoreCase)) break;
        }
        string ownedFolder = legacy ? Launcher.ServiceProgram : previous;
        if (File.Exists(path) || (Directory.Exists(path) && !path.Equals(ownedFolder, StringComparison.OrdinalIgnoreCase) &&
            Directory.EnumerateFileSystemEntries(path).Any()))
            throw new IOException("Выберите новую или пустую папку. Выбранный путь уже занят.");
    }

    private static void DetachLegacy()
    {
        if (!Launcher.UsesDefaultServiceRegistration()) throw new InvalidOperationException("Конфигурация прежней службы изменилась.");
        using (var service = new ServiceController(DispatcherService.Name))
        {
            var status = service.Status;
            using (var state = Registry.LocalMachine.CreateSubKey(MigrationKey))
                state.SetValue("WasRunning", status == ServiceControllerStatus.Stopped ? 0 : 1, RegistryValueKind.DWord);
            if (status == ServiceControllerStatus.Running)
            {
                try { StopWhenIdle(); }
                catch (WebException error) { if (error.Response != null) throw; }
            }
            DispatcherUpdate.Stop(Launcher.ServiceProgram);
        }
        Launcher.RunSc("delete " + DispatcherService.Name);
        CheckPort();
    }

    private static void StopWhenIdle()
    {
        string origin = "http://127.0.0.1:" + DispatcherService.Port;
        var state = (HttpWebRequest)WebRequest.Create(origin + "/api/state");
        state.Proxy = null;
        state.Timeout = 5000;
        state.ReadWriteTimeout = 5000;
        string token;
        using (var response = state.GetResponse())
        using (var body = new StreamReader(response.GetResponseStream()))
        {
            var status = new JavaScriptSerializer().Deserialize<System.Collections.Generic.Dictionary<string, object>>(
                body.ReadToEnd());
            token = status["token"] as string;
        }
        if (string.IsNullOrEmpty(token))
            throw new InvalidOperationException("Прежняя служба не подтвердила доступ к штатной остановке.");
        var request = (HttpWebRequest)WebRequest.Create(origin + "/api/stop");
        request.Method = "POST";
        request.Proxy = null;
        request.Timeout = 5000;
        request.ReadWriteTimeout = 5000;
        request.ContentType = "application/json";
        request.Headers["Origin"] = origin;
        request.Headers["X-CSRF"] = token;
        byte[] confirmation = Encoding.UTF8.GetBytes("{\"confirm\":true}");
        request.ContentLength = confirmation.Length;
        using (var stream = request.GetRequestStream()) stream.Write(confirmation, 0, confirmation.Length);
        using (request.GetResponse()) { }
    }

    private static void RestoreLegacy()
    {
        bool start;
        using (var state = Registry.LocalMachine.OpenSubKey(MigrationKey))
        {
            if (state == null) return;
            start = Equals(state.GetValue("WasRunning"), 1);
        }
        using (var existing = Launcher.Installed())
        {
            if (existing == null) Launcher.RegisterService();
            else if (!Launcher.UsesDefaultServiceRegistration()) throw new InvalidOperationException("Имя прежней службы занято.");
        }
        if (start)
        {
            using (var service = new ServiceController(DispatcherService.Name))
            {
                if (service.Status == ServiceControllerStatus.StopPending)
                    service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(25));
                if (service.Status == ServiceControllerStatus.Stopped) service.Start();
                service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(25));
            }
        }
        Registry.LocalMachine.DeleteSubKey(MigrationKey, false);
    }

    private static bool Contains(string parent, string path)
    {
        return (path.TrimEnd('\\') + "\\").StartsWith(parent.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase);
    }

    private static void RejectReparsePoint(string path)
    {
        FileAttributes flags;
        try { flags = File.GetAttributes(path); }
        catch (FileNotFoundException) { return; }
        catch (DirectoryNotFoundException) { return; }
        if ((flags & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Выберите обычную папку. Путь проходит через ссылку или точку подключения " + path);
    }

    private static void CheckPort()
    {
        var listener = new TcpListener(IPAddress.Loopback, DispatcherService.Port);
        try { listener.Start(); }
        catch (SocketException error)
        {
            throw new InvalidOperationException("Освободите локальный порт " + DispatcherService.Port + " перед установкой.", error);
        }
        finally { listener.Stop(); }
    }

    private static void WaitForHealth(string version)
    {
        string address = "http://127.0.0.1:" + DispatcherService.Port + "/api/health";
        var json = new JavaScriptSerializer();
        var timer = Stopwatch.StartNew();
        while (timer.Elapsed < TimeSpan.FromSeconds(30))
        {
            try
            {
                var request = (HttpWebRequest)WebRequest.Create(address);
                request.Proxy = null;
                request.Timeout = 1500;
                request.ReadWriteTimeout = 1500;
                using (var response = request.GetResponse())
                using (var body = new StreamReader(response.GetResponseStream()))
                {
                    var health = json.Deserialize<System.Collections.Generic.Dictionary<string, object>>(body.ReadToEnd());
                    object application, reported;
                    if (health.TryGetValue("application", out application) && Equals(application, "dispatcher-1c") &&
                        health.TryGetValue("version", out reported) && Equals(reported, version)) return;
                }
            }
            catch (WebException) { }
            Thread.Sleep(350);
        }
        throw new System.TimeoutException("Веб-интерфейс службы не ответил на " + address);
    }
}
