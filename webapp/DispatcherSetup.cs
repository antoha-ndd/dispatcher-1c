using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class DispatcherSetup
{
    private const string Title = "Установка Диспетчера 1С";
    private const string Payload = "DispatcherInstaller.msi";

    [STAThread]
    private static int Main(string[] args)
    {
        bool quiet = Array.IndexOf(args, "--quiet") >= 0;
        bool verify = args.Length == 1 && args[0] == "--verify";
        try
        {
            if (verify)
            {
                using (ReadVerifiedPackage()) { }
                return 0;
            }
            string destination = ReadArguments(args);
            using (var identity = WindowsIdentity.GetCurrent())
            {
                if (!new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator))
                {
                    if (quiet) throw new InvalidOperationException("Для --quiet запустите консоль от администратора.");
                    using (var elevated = Process.Start(new ProcessStartInfo(Application.ExecutablePath,
                        destination == null ? "" : "--dir " + Launcher.Quote(destination)) {
                        UseShellExecute = true, Verb = "runas", WorkingDirectory = Environment.SystemDirectory,
                    }))
                    {
                        elevated.WaitForExit();
                        return elevated.ExitCode;
                    }
                }
            }
            return Install(quiet, destination);
        }
        catch (Win32Exception error)
        {
            if (error.NativeErrorCode == 1223) return 1223;
            return Failure(error, quiet || verify);
        }
        catch (Exception error) { return Failure(error, quiet || verify); }
    }

    private static string ReadArguments(string[] args)
    {
        string destination = null;
        for (int i = 0; i < args.Length; i++)
        {
            if (args[i] == "--quiet") continue;
            if (args[i] != "--dir" || destination != null || ++i >= args.Length)
                throw new ArgumentException("Поддерживаются параметры --quiet, --dir ПУТЬ и --verify.");
            destination = Path.GetFullPath(args[i]).TrimEnd('\\', '/');
            if (destination.Length <= 2) throw new ArgumentException("Укажите отдельную папку программы.");
        }
        return destination;
    }

    private static Stream ReadVerifiedPackage()
    {
        Assembly setup = Assembly.GetExecutingAssembly();
        var package = setup.GetManifestResourceStream(Payload);
        try
        {
            using (var digestResource = new StreamReader(setup.GetManifestResourceStream(Payload + ".sha256")))
            using (var sha256 = SHA256.Create())
            {
                string expected = digestResource.ReadToEnd().Trim();
                string actual = BitConverter.ToString(sha256.ComputeHash(package)).Replace("-", "");
                if (!actual.Equals(expected, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Пакет установки повреждён. Запустите установщик из новой копии файла.");
                package.Position = 0;
                return package;
            }
        }
        catch { package.Dispose(); throw; }
    }

    private static bool Installed()
    {
        using (var key = Registry.LocalMachine.OpenSubKey(@"Software\Dispatcher1C\Installer"))
            return key != null && key.GetValue("InstallLocation") is string;
    }

    private static int Install(bool quiet, string destination)
    {
        bool existing = Installed();
        if (!existing && !quiet && Launcher.UsesDefaultServiceRegistration() &&
            MessageBox.Show("На компьютере уже есть служба Диспетчера. Продолжить переход к установке через Windows Installer? " +
                "Мастер предложит выбрать папку. Для перехода нужна свободная очередь. Настройки и копии сохранятся.",
                Title, MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK)
            return 1223;
        string stage = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            "Dispatcher1C-Setup-" + Guid.NewGuid().ToString("N"));
        string path = Path.Combine(stage, Payload);
        int code;
        try
        {
            using (Stream package = ReadVerifiedPackage())
            {
                var permissions = new DirectorySecurity();
                permissions.SetAccessRuleProtection(true, false);
                foreach (string sid in new[] { "S-1-5-18", "S-1-5-32-544" })
                    permissions.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(sid), FileSystemRights.FullControl,
                        InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
                Directory.CreateDirectory(stage, permissions);
                using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                    package.CopyTo(file);
            }
            string options = "/i " + Launcher.Quote(path) + " /norestart";
            if (destination != null) options += " INSTALLFOLDER=" + Launcher.Quote(destination);
            if (quiet) options += " /quiet";
            bool restart = existing && DispatcherUpdate.Stop(DispatcherUpdate.InstalledFolder());
            try
            {
                using (var installer = Launcher.Start(Path.Combine(Environment.SystemDirectory, "msiexec.exe"), options, stage))
                {
                    installer.WaitForExit();
                    code = installer.ExitCode;
                }
            }
            finally { if (restart) DispatcherUpdate.EnsureStarted(); }
        }
        finally
        {
            try
            {
                File.Delete(path);
                if (Directory.Exists(stage)) Directory.Delete(stage);
            }
            catch (IOException error) { Console.Error.WriteLine(error.Message); }
            catch (UnauthorizedAccessException error) { Console.Error.WriteLine(error.Message); }
        }

        if (code == 0 && !quiet && !existing && Installed())
        {
            try { PlatformSetup.OfferInstallation(); }
            catch (Win32Exception error) { if (error.NativeErrorCode != 1223) PlatformWarning(error); }
            catch (Exception error) { PlatformWarning(error); }
        }
        return code;
    }

    private static void PlatformWarning(Exception error)
    {
        MessageBox.Show("Диспетчер установлен. Дополнительная установка платформы 1С завершилась сообщением:\n" +
            error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }

    private static int Failure(Exception error, bool quiet)
    {
        Console.Error.WriteLine(error);
        if (!quiet) MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
        return 1;
    }
}
