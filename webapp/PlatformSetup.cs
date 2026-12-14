using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows.Forms;

internal static class PlatformSetup
{
    private const string Title = "Платформа 1С:Предприятие";

    internal static void OfferInstallation()
    {
        if (PlatformFound()) return;
        var choice = MessageBox.Show(
            "Для обслуживания баз нужна платформа 1С с Конфигуратором и компонентом COM-соединения.\n\n" +
            "Да — выбрать setup.exe из распакованного официального дистрибутива 1С.\n" +
            "Нет — установить Диспетчер сейчас и добавить платформу позже.",
            Title, MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question);
        if (choice == DialogResult.No) return;
        if (choice != DialogResult.Yes) throw new Win32Exception(1223);
        using (var dialog = new OpenFileDialog {
            Title = "Выберите setup.exe из полного дистрибутива платформы 1С",
            Filter = "Установщик платформы (setup.exe)|setup.exe", CheckFileExists = true,
            RestoreDirectory = true,
        })
        {
            if (dialog.ShowDialog() != DialogResult.OK) throw new Win32Exception(1223);
            RunPlatformInstaller(dialog.FileName);
        }
        if (!PlatformFound())
            throw new InvalidOperationException("После установки 1С не найдены Конфигуратор и компонент COM-соединения. " +
                "Установите эти компоненты для всех пользователей компьютера и запустите установщик заново.");
    }

    private static bool PlatformFound()
    {
        return new[] { Environment.SpecialFolder.ProgramFiles, Environment.SpecialFolder.ProgramFilesX86 }
            .Select(folder => Path.Combine(Environment.GetFolderPath(folder), "1cv8"))
            .Where(Directory.Exists).SelectMany(Directory.EnumerateDirectories)
            .Any(folder => File.Exists(Path.Combine(folder, "bin", "1cv8.exe")) &&
                           File.Exists(Path.Combine(folder, "bin", "comcntr.dll")));
    }

    private static void RunPlatformInstaller(string path)
    {
        if (!Path.GetFileName(path).Equals("setup.exe", StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("Выберите setup.exe из полного дистрибутива платформы 1С.");
        using (File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            string powershell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
            string signature = "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; " +
                "$s = Get-AuthenticodeSignature -LiteralPath ([Console]::ReadLine()); " +
                "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch " +
                "'(?i)(?<![a-zа-я0-9])1[CС](?![a-zа-я0-9])') { exit 1 }";
            using (var probe = Process.Start(new ProcessStartInfo(powershell,
                "-NoProfile -NonInteractive -Command " + Launcher.Quote(signature)) {
                WorkingDirectory = Environment.SystemDirectory,
                RedirectStandardInput = true, UseShellExecute = false, CreateNoWindow = true,
            }))
            {
                byte[] input = Encoding.UTF8.GetBytes(path + "\n");
                probe.StandardInput.BaseStream.Write(input, 0, input.Length);
                probe.StandardInput.Close();
                if (!probe.WaitForExit(60000))
                {
                    probe.Kill();
                    throw new InvalidOperationException("Истекло время проверки подписи установщика 1С.");
                }
                if (probe.ExitCode != 0)
                    throw new InvalidOperationException("Windows не подтвердила цифровую подпись установщика 1С.");
            }
            MessageBox.Show("В установщике 1С выберите установку для всех пользователей, компоненты " +
                "«1С:Предприятие» (Конфигуратор) и «COM-соединение».", Title, MessageBoxButtons.OK);
            using (var installer = Process.Start(new ProcessStartInfo(path) {
                WorkingDirectory = Path.GetDirectoryName(path), UseShellExecute = false,
            }))
            {
                installer.WaitForExit();
                int code = installer.ExitCode;
                if (code == 1602) throw new Win32Exception(1223);
                if (code == 3010 || code == 1641)
                    throw new InvalidOperationException("Платформа 1С требует перезагрузки. После неё запустите установщик Диспетчера повторно.");
                if (code != 0)
                    throw new InvalidOperationException("Установщик 1С завершился с кодом " + code + ".");
            }
        }
    }
}
