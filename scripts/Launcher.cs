using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

internal static class Launcher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr window, string text, string caption, uint flags);

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
#if DESKTOP
            bool windowed = true;
            if (args.Length > 1 || (args.Length == 1 && args[0] != "--offline"))
                throw new ArgumentException();
#else
            bool windowed = false;
            // Both console processes receive Ctrl+C. Let Python close the database.
            Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs e)
            {
                e.Cancel = true;
            };
#endif
            string runtime = Path.Combine(root, "runtime-" + Build.Version);
            string python = Path.Combine(runtime, windowed ? "pythonw.exe" : "python.exe");
            var command = new StringBuilder("-I -B -X utf8 -m app");
            if (windowed)
                command.Append(" --desktop");
            foreach (string arg in args)
                command.Append(' ').Append(Quote(arg));

            var start = new ProcessStartInfo(python, command.ToString());
            start.WorkingDirectory = windowed ? root : Environment.CurrentDirectory;
            start.UseShellExecute = false;
            start.EnvironmentVariables["JARVIS_BUNDLE_ROOT"] = root;
            start.EnvironmentVariables["JARVIS_WINDOWED"] = windowed ? "1" : "0";
            start.EnvironmentVariables.Remove("QT_PLUGIN_PATH");
            start.EnvironmentVariables.Remove("QT_QPA_PLATFORM_PLUGIN_PATH");
            using (Process child = Process.Start(start))
            {
                child.WaitForExit();
                return child.ExitCode;
            }
        }
        catch (Exception)
        {
            const string error = "JARVIS could not start. Verify the installed files and launch arguments.";
#if DESKTOP
            MessageBoxW(IntPtr.Zero, error, "JARVIS", 0x10);
#else
            Console.Error.WriteLine(error);
#endif
            return 1;
        }
    }

    private static string Quote(string value)
    {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char character in value)
        {
            if (character == '\\')
            {
                slashes++;
                continue;
            }
            result.Append('\\', character == '"' ? slashes * 2 + 1 : slashes);
            result.Append(character);
            slashes = 0;
        }
        result.Append('\\', slashes * 2);
        return result.Append('"').ToString();
    }
}
