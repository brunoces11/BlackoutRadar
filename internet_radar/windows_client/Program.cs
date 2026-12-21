using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Media;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Toolkit.Uwp.Notifications;

namespace BlackoutRadar
{
    public class Notice
    {
        public long notification_id { get; set; }
        public string source { get; set; }
        public int level { get; set; }
        public string created_at { get; set; }
        public string title { get; set; }
        public string body { get; set; }
        public bool simulation { get; set; }
        public bool Read { get; set; }
    }
    public class Feed
    {
        public int version { get; set; }
        public long head { get; set; }
        public long cursor { get; set; }
        public bool bootstrap { get; set; }
        public bool reset { get; set; }
        public bool has_more { get; set; }
        public List<Notice> items { get; set; }
    }
    public class ClientState
    {
        public bool Initialized { get; set; }
        public long Cursor { get; set; }
        public bool Enabled { get; set; }
        public bool StartMinimized { get; set; }
        public int ListFontSize { get; set; }
        public string Language { get; set; }
        public string Generation { get; set; }
        public List<Notice> Notices { get; set; }
        public ClientState() { Enabled = true; StartMinimized = true; ListFontSize = 9; Notices = new List<Notice>(); Generation = Guid.NewGuid().ToString("N"); }
    }
    public class ClientModel
    {
        public ClientState State;
        readonly Dictionary<long, double> lastPlayed = new Dictionary<long, double>();
        public ClientModel(ClientState state) { State = state; }
        public bool Apply(Feed feed)
        {
            // Validate the complete page before advancing a durable cursor.
            if (feed == null || feed.version != 1 || feed.items == null || feed.items.Count > 100 ||
                feed.head < 0 || feed.cursor < 0 || feed.cursor > feed.head ||
                (!State.Initialized && !feed.bootstrap) ||
                feed.has_more != (feed.cursor < feed.head) ||
                (State.Initialized && !feed.reset && feed.bootstrap) ||
                (State.Initialized && !feed.reset && feed.cursor < State.Cursor))
                throw new InvalidDataException("Resposta incompatível do servidor.");
            long previous = 0;
            foreach (Notice notice in feed.items)
            {
                DateTimeOffset when;
                if (notice.notification_id <= previous || notice.notification_id > feed.cursor ||
                    (State.Initialized && !feed.bootstrap && notice.notification_id <= State.Cursor) ||
                    !(new[] { "outage", "os", "region", "country", "continent", "anomaly" }.Contains(notice.source)) ||
                    (notice.level != 1 && notice.level != 2) || String.IsNullOrWhiteSpace(notice.title) ||
                    notice.title.Length > 512 || notice.body == null || notice.body.Length > 2048 ||
                    !DateTimeOffset.TryParse(notice.created_at, CultureInfo.InvariantCulture, DateTimeStyles.None, out when))
                    throw new InvalidDataException("Alerta incompatível do servidor.");
                previous = notice.notification_id;
            }
            if (!feed.bootstrap && feed.cursor != (feed.items.Count == 0 ? State.Cursor : previous))
                throw new InvalidDataException("Cursor incompleto.");
            bool changed = !State.Initialized || feed.cursor != State.Cursor || feed.reset;
            if (feed.reset) { foreach (Notice notice in State.Notices) notice.Read = true; lastPlayed.Clear(); State.Generation = Guid.NewGuid().ToString("N"); }
            foreach (Notice notice in feed.items)
            {
                if (State.Notices.Any(n => n.notification_id == notice.notification_id)) continue;
                notice.Read = !State.Initialized || feed.bootstrap;
                State.Notices.Add(notice);
                changed = true;
            }
            State.Initialized = true;
            State.Cursor = feed.cursor;
            // Keep every unread alert; bound only the already-read history.
            HashSet<long> keep = new HashSet<long>(State.Notices.Where(n => n.Read)
                .OrderByDescending(n => n.notification_id).Take(1000).Select(n => n.notification_id));
            State.Notices.RemoveAll(n => n.Read && !keep.Contains(n.notification_id));
            return changed;
        }
        public List<Notice> Due(double seconds)
        {
            return State.Enabled ? State.Notices.Where(n => !n.Read &&
                (!lastPlayed.ContainsKey(n.notification_id) || seconds - lastPlayed[n.notification_id] >= 60))
                .OrderBy(n => n.notification_id).ToList() : new List<Notice>();
        }
        public void Played(long id, double seconds) { lastPlayed[id] = seconds; }
        public void Read(IEnumerable<long> ids)
        {
            HashSet<long> seen = new HashSet<long>(ids);
            foreach (Notice notice in State.Notices) if (seen.Contains(notice.notification_id)) notice.Read = true;
        }
        public static string Sound(Notice notice)
        {
            return notice.source == "outage" ? "apito_04_subida.wav" :
                notice.level == 2 ? "apito_09_harmonico.wav" : "apito_03_grave.wav";
        }
    }
    public static class Language
    {
        public static string T(string language, string pt, string en) { return language == "en" ? en : pt; }
        public static string Title(string language, Notice n)
        {
            if (language != "en") return n.title;
            string t = n.title;
            if (t.StartsWith("TESTE — ")) t = "TEST — " + t.Substring(8);
            return t.Replace("Novo outage de rede", "New network outage").Replace("Anomalia de tráfego: ", "Traffic anomaly: ")
                .Replace("Interrupção regional crítica", "Critical regional interruption")
                .Replace("Interrupção regional identificada", "Regional interruption detected")
                .Replace("Alerta regional: múltiplas localidades em 30 minutos", "Regional alert: multiple locations within 30 minutes")
                .Replace("Alerta regional crítico", "Critical regional alert")
                .Replace("Alerta regional persistente", "Persistent regional alert")
                .Replace("sistema não informado", "unknown system");
        }
        public static string Body(string language, Notice n)
        {
            if (language != "en") return n.body;
            return n.body.Replace("Interrupção de rede: ", "Network outage: ").Replace("local não informado", "location not provided")
                .Replace("Localidade: ", "Location: ").Replace("Localidades: ", "Locations: ")
                .Replace("Indicadores: ", "Metrics: ")
                .Replace("Nível significativo", "Significant level").Replace("Nível intermediário", "Intermediate level").Replace("sistema não informado", "unknown system");
        }
    }
    public static class StateFile
    {
        public static JavaScriptSerializer Json { get { return new JavaScriptSerializer { MaxJsonLength = 4000000 }; } }
        public static ClientState Load(string path)
        {
            foreach (string candidate in new string[] { path, path + ".bak" })
            {
                try
                {
                    if (!File.Exists(candidate)) continue;
                    ClientState state = Json.Deserialize<ClientState>(File.ReadAllText(candidate, Encoding.UTF8));
                    if (state != null && state.Notices != null && state.Cursor >= 0 &&
                        state.Notices.All(n => n != null && n.notification_id > 0 && n.title != null && n.body != null &&
                            new[] { "outage", "os", "region", "country", "continent", "anomaly" }.Contains(n.source) &&
                            (n.level == 1 || n.level == 2))) return state;
                }
                catch (Exception) { }
            }
            return new ClientState();
        }
        public static void Save(string path, ClientState state)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string pending = path + ".tmp";
            File.WriteAllText(pending, Json.Serialize(state), new UTF8Encoding(false));
            if (File.Exists(path)) File.Replace(pending, path, path + ".bak");
            else File.Move(pending, path);
        }
    }
    public static class Transport
    {
        public const string Site = "https://radar.criativai.site";
        public static Feed Fetch(bool initialized, long cursor)
        {
            string url = Site + "/api/notifications/feed" + (initialized ? "?after=" + cursor.ToString(CultureInfo.InvariantCulture) : "");
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(url);
            request.Timeout = 10000;
            request.ReadWriteTimeout = 10000;
            request.AllowAutoRedirect = false;
            request.AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate;
            request.UserAgent = "BlackoutRadar-Windows/1.0";
            using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
            {
                if (response.StatusCode != HttpStatusCode.OK) throw new IOException("Servidor indisponível.");
                using (Stream input = response.GetResponseStream())
                using (MemoryStream bytes = new MemoryStream())
                {
                    byte[] buffer = new byte[8192];
                    int length;
                    while ((length = input.Read(buffer, 0, buffer.Length)) > 0)
                    {
                        if (bytes.Length + length > 2000000) throw new InvalidDataException("Resposta muito grande.");
                        bytes.Write(buffer, 0, length);
                    }
                    return StateFile.Json.Deserialize<Feed>(Encoding.UTF8.GetString(bytes.ToArray()));
                }
            }
        }
    }
    // Native notification-area API permits suppressing the OS beep. Only Radar's WAV is played.
    public sealed class Tray : IDisposable
    {
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct Data
        {
            public int cbSize; public IntPtr hWnd; public uint uID, uFlags, uCallbackMessage;
            public IntPtr hIcon;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string szTip;
            public uint dwState, dwStateMask;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string szInfo;
            public uint uTimeout;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string szInfoTitle;
            public uint dwInfoFlags; public Guid guidItem; public IntPtr hBalloonIcon;
        }
        [DllImport("shell32.dll", CharSet = CharSet.Unicode)] static extern bool Shell_NotifyIcon(uint message, ref Data data);
        public const int Callback = 0x8001;
        public bool Added { get; private set; }
        Data data;
        readonly Icon icon;
        public Tray(IntPtr window)
        {
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("radar.ico"))
            using (Icon source = new Icon(stream)) icon = (Icon)source.Clone();
            data = new Data { cbSize = Marshal.SizeOf(typeof(Data)), hWnd = window, uID = 1,
                uFlags = 1 | 2 | 4, uCallbackMessage = Callback, hIcon = icon.Handle, szTip = "Blackout Radar" };
            Add();
        }
        public void Add() { Added = Shell_NotifyIcon(0, ref data); }
        public bool Notify(string title, string body)
        {
            data.uFlags = 0x10;
            data.szInfoTitle = title.Length > 63 ? title.Substring(0, 63) : title;
            data.szInfo = body.Length > 255 ? body.Substring(0, 255) : body;
            data.dwInfoFlags = 1 | 0x10; // NIIF_INFO | NIIF_NOSOUND
            data.uTimeout = 10000;
            bool result = Shell_NotifyIcon(1, ref data);
            data.uFlags = 1 | 2 | 4;
            return result;
        }
        public void Dispose() { Shell_NotifyIcon(2, ref data); icon.Dispose(); }
    }
    public sealed class RadarForm : Form
    {
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern uint RegisterWindowMessage(string message);
        readonly uint taskbarCreated = RegisterWindowMessage("TaskbarCreated");
        readonly object gate = new object();
        readonly ClientModel model;
        readonly string statePath;
        readonly ManualResetEvent stopped = new ManualResetEvent(false);
        readonly Stopwatch clock = Stopwatch.StartNew();
        readonly HashSet<long> announced = new HashSet<long>();
        readonly Label status = new Label { AutoSize = true, Text = "Conectando à VPS…" };
        readonly CheckBox enabled = new CheckBox { AutoSize = true, Text = "Notificações e sons" };
        readonly CheckBox startup = new CheckBox { AutoSize = true, Text = "Iniciar com Windows" };
        readonly CheckBox minimized = new CheckBox { AutoSize = true, Text = "Iniciar minimizado" };
        readonly ListView list = new ListView { Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true, MultiSelect = true, HideSelection = false };
        readonly TextBox details = new TextBox { Dock = DockStyle.Bottom, Height = 100, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical };
        readonly ContextMenuStrip menu = new ContextMenuStrip();
        readonly EventWaitHandle showEvent;
        readonly Button readButton = new Button { AutoSize = true };
        readonly Button allButton = new Button { AutoSize = true };
        readonly Button openButton = new Button { AutoSize = true };
        readonly Button cloudflareButton = new Button { AutoSize = true };
        readonly Button listFontDown = new Button { AutoSize = true, Text = "A−" };
        readonly Button listFontUp = new Button { AutoSize = true, Text = "A+" };
        public const string CloudflareUrl = "https://radar.cloudflare.com/";
        readonly LinkLabel footer = new LinkLabel { Dock = DockStyle.Bottom, Height = 25, TextAlign = ContentAlignment.MiddleCenter };
        readonly ToolTip languageTips = new ToolTip();
        Font listFont;
        TaskbarAlert taskbarAlert;
        long playingId;
        string statusKey = "connecting";
        DateTime lastConnected;
        string Lang { get { return model.State.Language; } }
        string T(string pt, string en) { return Language.T(Lang, pt, en); }
        void SetStatus(string key) { statusKey = key; UpdateStatus(); }
        void UpdateStatus()
        {
            if (statusKey == "connected") status.Text = T("Conectado à VPS · última consulta: ", "Connected to server · last checked: ") + lastConnected.ToString("HH:mm:ss");
            else if (statusKey == "offline") status.Text = T("Sem conexão com a VPS. Nova tentativa automática; alertas pendentes preservados.", "Server unavailable. Retrying automatically; pending alerts are preserved.");
            else if (statusKey == "save") status.Text = T("Não foi possível salvar as preferências e a leitura dos alertas.", "Could not save settings and alert read status.");
            else if (statusKey == "startup") status.Text = T("Não foi possível alterar o início com Windows.", "Could not change Windows startup setting.");
            else if (statusKey == "sound") status.Text = T("Falha ao reproduzir som. Confira o dispositivo de áudio do Windows.", "Could not play sound. Check the Windows audio device.");
            else if (statusKey == "notification") status.Text = T("Falha na notificação interativa; aviso simples ativado.", "Interactive notification failed; using a basic notification.");
            else status.Text = T("Conectando à VPS…", "Connecting to server…");
        }
        void ChangeLanguage(string language)
        {
            lock (gate) { model.State.Language = language; Save(); }
            ApplyLanguage();
        }
        void ApplyLanguage()
        {
            enabled.Text = T("Notificações e sons", "Notifications and sounds");
            startup.Text = T("Iniciar com Windows", "Start with Windows");
            minimized.Text = T("Iniciar minimizado", "Start minimized");
            readButton.Text = T("Marcar selecionadas como lidas", "Mark selected as read");
            allButton.Text = T("Marcar todas como lidas", "Mark all as read");
            openButton.Text = T("Abrir painel", "Open dashboard");
            cloudflareButton.Text = T("Abrir Cloudflare", "Open Cloudflare");
            languageTips.SetToolTip(listFontDown, T("Diminuir fonte da lista (Ctrl + -; Ctrl + 0 restaura)", "Decrease list text size (Ctrl + -; Ctrl + 0 resets)"));
            languageTips.SetToolTip(listFontUp, T("Aumentar fonte da lista (Ctrl + +; Ctrl + 0 restaura)", "Increase list text size (Ctrl + +; Ctrl + 0 resets)"));
            list.Columns[1].Text = T("Recebida / emitida", "Received / issued");
            list.Columns[2].Text = T("Alerta", "Alert");
            list.Columns[3].Text = T("Leitura", "Status");
            menu.Items[0].Text = T("Abrir Blackout Radar", "Open Blackout Radar");
            menu.Items[1].Text = allButton.Text;
            menu.Items[2].Text = enabled.Text; menu.Items[3].Text = startup.Text; menu.Items[4].Text = minimized.Text;
            menu.Items[6].Text = T("Sair", "Exit");
            UpdateSelectionFooter();
            UpdateStatus(); RefreshRows();
            if (taskbarAlert != null) taskbarAlert.SetLanguage(Lang);
        }
        static Image Flag(string name)
        {
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
            using (Image image = Image.FromStream(stream)) return new Bitmap(image);
        }
        Tray tray;
        SoundPlayer player;
        bool exiting, rebuilding, forceVisible, updatingStartup;
        public bool Connected { get; private set; }
        public bool TrayAdded { get { return tray != null && tray.Added; } }
        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        public RadarForm(string path, EventWaitHandle show)
        {
            statePath = path; showEvent = show;
            model = new ClientModel(StateFile.Load(path));
            model.State.ListFontSize = NormalizeListFontSize(model.State.ListFontSize);
            Text = "Blackout Radar"; Size = new Size(820, 520); MinimumSize = new Size(660, 420);
            Font = new Font("Segoe UI", 9); StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("radar.ico"))
            using (Icon source = new Icon(stream)) Icon = (Icon)source.Clone();
            Panel header = new Panel { Dock = DockStyle.Top, Height = 116 };
            FlowLayoutPanel flags = new FlowLayoutPanel { Dock = DockStyle.Right, Width = 102, FlowDirection = FlowDirection.LeftToRight, WrapContents = false, Padding = new Padding(2) };
            Button pt = new Button { Image = Flag("flag-brazil.png"), Size = new Size(40, 30), AccessibleName = "Português" };
            Button en = new Button { Image = Flag("flag-usa.png"), Size = new Size(40, 30), AccessibleName = "English" };
            languageTips.SetToolTip(pt, "Português"); languageTips.SetToolTip(en, "English");
            pt.Click += delegate { ChangeLanguage("pt"); }; en.Click += delegate { ChangeLanguage("en"); };
            flags.Controls.Add(pt); flags.Controls.Add(en);
            FlowLayoutPanel top = new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(10), AutoScroll = true };
            Label title = new Label { Text = "Blackout Radar", Font = new Font(Font, FontStyle.Bold), AutoSize = true };
            top.Controls.Add(title); top.SetFlowBreak(title, true);
            top.Controls.Add(status); top.SetFlowBreak(status, true);
            enabled.Checked = model.State.Enabled; minimized.Checked = model.State.StartMinimized;
            startup.Checked = StartupEnabled();
            top.Controls.Add(enabled); top.Controls.Add(startup); top.Controls.Add(minimized); top.SetFlowBreak(minimized, true);
            readButton.Click += delegate { MarkRead(false); }; allButton.Click += delegate { MarkRead(true); };
            openButton.Click += delegate { Process.Start(new ProcessStartInfo(Transport.Site) { UseShellExecute = true }); };
            cloudflareButton.Click += delegate { Process.Start(new ProcessStartInfo(CloudflareUrl) { UseShellExecute = true }); };
            listFontDown.Click += delegate { ChangeListFontSize(-1); };
            listFontUp.Click += delegate { ChangeListFontSize(1); };
            top.Controls.Add(readButton); top.Controls.Add(allButton); top.Controls.Add(openButton); top.Controls.Add(cloudflareButton);
            top.Controls.Add(listFontDown); top.Controls.Add(listFontUp);
            list.Columns.Add("ID", 65); list.Columns.Add("Recebida / emitida", 145); list.Columns.Add("Alerta", 420); list.Columns.Add("Leitura", 85);
            ApplyListFontSize();
            list.SelectedIndexChanged += delegate { ShowDetails(); UpdateSelectionFooter(); };
            footer.LinkClicked += delegate { Process.Start(new ProcessStartInfo("https://criativai.site") { UseShellExecute = true }); };
            header.Controls.Add(top); header.Controls.Add(flags); Controls.Add(list); Controls.Add(details); Controls.Add(footer); Controls.Add(header);
            enabled.CheckedChanged += delegate { lock (gate) { model.State.Enabled = enabled.Checked; Save(); } if (!enabled.Checked) StopSound(); RefreshRows(); };
            minimized.CheckedChanged += delegate { lock (gate) { model.State.StartMinimized = minimized.Checked; Save(); } };
            startup.CheckedChanged += delegate { ChangeStartup(); };
            menu.Items.Add("Abrir Blackout Radar", null, delegate { ShowRadar(); });
            menu.Items.Add("Marcar todas como lidas", null, delegate { MarkRead(true); });
            ToolStripMenuItem enableMenu = new ToolStripMenuItem("Notificações e sons") { CheckOnClick = true, Checked = enabled.Checked };
            enableMenu.Click += delegate { enabled.Checked = enableMenu.Checked; };
            ToolStripMenuItem startupMenu = new ToolStripMenuItem("Iniciar com Windows") { CheckOnClick = true, Checked = startup.Checked };
            startupMenu.Click += delegate { startup.Checked = startupMenu.Checked; };
            ToolStripMenuItem minimizedMenu = new ToolStripMenuItem("Iniciar minimizado") { CheckOnClick = true, Checked = minimized.Checked };
            minimizedMenu.Click += delegate { minimized.Checked = minimizedMenu.Checked; };
            menu.Items.Add(enableMenu); menu.Items.Add(startupMenu); menu.Items.Add(minimizedMenu);
            menu.Items.Add(new ToolStripSeparator()); menu.Items.Add("Sair", null, delegate { ExitRadar(); });
            menu.Opening += delegate { enableMenu.Checked = enabled.Checked; startupMenu.Checked = startup.Checked; minimizedMenu.Checked = minimized.Checked; };
            FormClosing += delegate(object sender, FormClosingEventArgs args) {
                if (!exiting && args.CloseReason == CloseReason.UserClosing) { args.Cancel = true; Hide(); }
            };
            VisibleChanged += delegate { UpdateTaskbar(); };
            FormClosed += delegate { stopped.Set(); StopSound(); if (taskbarAlert != null) taskbarAlert.Dispose(); if (tray != null) tray.Dispose(); if (listFont != null) listFont.Dispose(); };
            // Create the handle before worker callbacks, even when the form stays hidden.
            IntPtr handle = Handle;
            tray = new Tray(handle);
            new Thread(FetchLoop) { IsBackground = true, Name = "radar-fetch" }.Start();
            new Thread(PlayLoop) { IsBackground = true, Name = "radar-audio" }.Start();
            System.Windows.Forms.Timer signals = new System.Windows.Forms.Timer { Interval = 500 };
            signals.Tick += delegate { if (showEvent != null && showEvent.WaitOne(0)) ShowRadar(); };
            signals.Start();
            ApplyLanguage();
        }
        protected override void SetVisibleCore(bool value) { base.SetVisibleCore(value && (forceVisible || model == null || !model.State.StartMinimized)); }
        public static int NormalizeListFontSize(int value) { return value < 8 || value > 24 ? 9 : value; }
        void ApplyListFontSize()
        {
            Font replacement = new Font(Font.FontFamily, model.State.ListFontSize, Font.Style, GraphicsUnit.Point);
            Font previous = listFont;
            listFont = replacement; list.Font = replacement;
            if (previous != null) previous.Dispose();
        }
        void ChangeListFontSize(int delta)
        {
            int next = Math.Max(8, Math.Min(24, model.State.ListFontSize + delta));
            if (next == model.State.ListFontSize) return;
            lock (gate) { model.State.ListFontSize = next; Save(); }
            ApplyListFontSize();
        }
        protected override bool ProcessCmdKey(ref Message message, Keys keyData)
        {
            if ((keyData & Keys.Control) == Keys.Control)
            {
                Keys key = keyData & Keys.KeyCode;
                if (key == Keys.Oemplus || key == Keys.Add) { ChangeListFontSize(1); return true; }
                if (key == Keys.OemMinus || key == Keys.Subtract) { ChangeListFontSize(-1); return true; }
                if (key == Keys.D0 || key == Keys.NumPad0)
                {
                    int next = NormalizeListFontSize(0);
                    if (model.State.ListFontSize != next)
                    {
                        lock (gate) { model.State.ListFontSize = next; Save(); }
                        ApplyListFontSize();
                    }
                    return true;
                }
            }
            return base.ProcessCmdKey(ref message, keyData);
        }
        public void ShowRadar() { forceVisible = true; try { Show(); } finally { forceVisible = false; } WindowState = FormWindowState.Normal; Activate(); }
        protected override void WndProc(ref Message message)
        {
            if (message.Msg == taskbarCreated && tray != null) tray.Add();
            if (message.Msg == Tray.Callback)
            {
                int kind = message.LParam.ToInt32();
                if (kind == 0x202 || kind == 0x203 || kind == 0x405) ShowRadar();
                if (kind == 0x205) menu.Show(Cursor.Position);
            }
            base.WndProc(ref message);
        }
        bool StartupEnabled()
        {
            try { using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RunKey))
                return key != null && key.GetValue("BlackoutRadar") != null; }
            catch (Exception) { return false; }
        }
        void ChangeStartup()
        {
            if (updatingStartup) return;
            try {
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RunKey))
                {
                    if (startup.Checked) key.SetValue("BlackoutRadar", "\"" + Application.ExecutablePath + "\"");
                    else key.DeleteValue("BlackoutRadar", false);
                }
            } catch (Exception) { updatingStartup = true; startup.Checked = StartupEnabled(); updatingStartup = false; SetStatus("startup"); }
        }
        void Save()
        {
            try { StateFile.Save(statePath, model.State); }
            catch (Exception) { UI(delegate { SetStatus("save"); }); }
        }
        void UI(Action action) { if (!stopped.WaitOne(0) && !IsDisposed) { try { BeginInvoke(action); } catch (InvalidOperationException) { } } }
        void StopSound() { SoundPlayer current = player; if (current != null) { try { current.Stop(); } catch (Exception) { } } }
        void MarkRead(bool all)
        {
            List<long> ids;
            lock (gate)
            {
                ids = all ? model.State.Notices.Select(n => n.notification_id).ToList() :
                    list.SelectedItems.Cast<ListViewItem>().Select(i => (long)i.Tag).ToList();
            }
            MarkIds(ids, null);
        }
        void MarkIds(List<long> ids, string generation)
        {
            lock (gate)
            {
                if (generation != null && generation != model.State.Generation) return;
                List<Notice> changed = model.State.Notices.Where(n => !n.Read && ids.Contains(n.notification_id)).ToList();
                model.Read(ids);
                try { StateFile.Save(statePath, model.State); }
                catch (Exception) { foreach (Notice n in changed) n.Read = false; SetStatus("save"); return; }
                if (ids.Contains(playingId)) StopSound();
            }
            foreach (long id in ids) { try { ToastNotificationManagerCompat.History.Remove(id.ToString(CultureInfo.InvariantCulture)); } catch (Exception) { } }
            RefreshRows();
        }
        void UpdateSelectionFooter()
        {
            int count = list.SelectedItems.Count;
            string prefix = T("Selecionados: ", "Selected: ") + count.ToString(CultureInfo.CurrentCulture) + " · ";
            string credits = T("Idealizado e desenvolvido por Bruno Cesar @CriativaAI.site", "Designed and developed by Bruno Cesar @CriativaAI.site");
            footer.Text = prefix + credits;
            int linkStart = footer.Text.IndexOf("CriativaAI.site", StringComparison.Ordinal);
            footer.LinkArea = linkStart >= 0 ? new LinkArea(linkStart, "CriativaAI.site".Length) : new LinkArea(0, 0);
        }
        void TaskbarAction(int id)
        {
            if (id == 1) Process.Start(new ProcessStartInfo(Transport.Site) { UseShellExecute = true });
            else if (id == 2) Process.Start(new ProcessStartInfo(CloudflareUrl) { UseShellExecute = true });
            else if (id == 3) MarkRead(true);
            else if (id == 4) ShowRadar();
        }
        void UpdateTaskbar()
        {
            bool pending;
            lock (gate) pending = model.State.Enabled && model.State.Notices.Any(n => !n.Read);
            if (pending && taskbarAlert == null)
            {
                taskbarAlert = new TaskbarAlert(Icon, Lang, TaskbarAction);
                taskbarAlert.FormClosed += delegate(object sender, FormClosedEventArgs e) { if (Object.ReferenceEquals(taskbarAlert, sender)) taskbarAlert = null; };
            }
            if (taskbarAlert != null) taskbarAlert.SetState(pending, Visible, Handle);
        }
        public void NotificationAction(string raw)
        {
            UI(delegate {
                try {
                    ToastArguments args = ToastArguments.Parse(raw);
                    string action, generation, rawId;
                    if (!args.TryGetValue("action", out action)) return;
                    if (action == "dashboard") { TaskbarAction(1); return; }
                    if (!args.TryGetValue("generation", out generation) || generation != model.State.Generation) return;
                    if (action == "all") {
                        List<long> ids;
                        lock (gate) ids = model.State.Notices.Where(n => !n.Read).Select(n => n.notification_id).ToList();
                        MarkIds(ids, generation); return;
                    }
                    long id;
                    if (action == "read" && args.TryGetValue("id", out rawId) && long.TryParse(rawId, out id) && id > 0) MarkIds(new List<long> { id }, generation);
                } catch (Exception) { }
            });
        }
        void Notify(Notice notice)
        {
            string generation;
            lock (gate) { if (notice.Read || !model.State.Enabled) return; generation = model.State.Generation; }
            string id = notice.notification_id.ToString(CultureInfo.InvariantCulture);
            try {
                new ToastContentBuilder().AddText(Language.Title(Lang, notice)).AddText(Language.Body(Lang, notice))
                    .AddAudio(new ToastAudio { Silent = true })
                    .AddButton(new ToastButton().SetContent(T("Marcar como lida", "Mark as Read")).AddArgument("action", "read").AddArgument("id", id).AddArgument("generation", generation))
                    .AddButton(new ToastButton().SetContent(T("Marcar todas como lidas", "Mark All as Read")).AddArgument("action", "all").AddArgument("generation", generation))
                    .AddButton(new ToastButton().SetContent(T("Abrir painel", "Open Dashboard")).AddArgument("action", "dashboard"))
                    .Show(toast => { toast.Tag = id; });
            } catch (Exception) { SetStatus("notification"); tray.Notify(Language.Title(Lang, notice), Language.Body(Lang, notice)); }
        }
        void RefreshRows()
        {
            List<long> selected = list.SelectedItems.Cast<ListViewItem>().Select(i => (long)i.Tag).ToList();
            long? visibleAnchor = null;
            if (list.Items.Count > 0)
            {
                try
                {
                    ListViewItem top = list.TopItem;
                    if (top != null && top.Index > 0) visibleAnchor = (long)top.Tag;
                }
                catch (InvalidOperationException) { }
            }
            rebuilding = true; list.BeginUpdate(); list.Items.Clear();
            lock (gate)
                foreach (Notice notice in model.State.Notices.OrderByDescending(n => n.notification_id))
                {
                    DateTimeOffset when; DateTimeOffset.TryParse(notice.created_at, out when);
                    ListViewItem item = new ListViewItem(notice.notification_id.ToString()) { Tag = notice.notification_id };
                    item.SubItems.Add(when.ToLocalTime().ToString("dd/MM HH:mm:ss")); item.SubItems.Add(Language.Title(Lang, notice));
                    item.SubItems.Add(notice.Read ? T("Lida", "Read") : T("Pendente", "Unread"));
                    item.ForeColor = notice.Read ? Color.DimGray : Color.DarkRed;
                    list.Items.Add(item); item.Selected = selected.Contains(notice.notification_id);
                }
            list.EndUpdate(); rebuilding = false; ShowDetails(); UpdateTaskbar();
            if (visibleAnchor.HasValue)
            {
                ListViewItem anchor = list.Items.Cast<ListViewItem>().FirstOrDefault(item => (long)item.Tag == visibleAnchor.Value);
                if (anchor != null)
                {
                    try { list.TopItem = anchor; }
                    catch (InvalidOperationException) { anchor.EnsureVisible(); }
                }
            }
            UpdateSelectionFooter();
        }
        void ShowDetails()
        {
            if (rebuilding || list.SelectedItems.Count == 0) { if (!rebuilding) details.Text = T("Selecione uma notificação para ver os detalhes. Fechar a janela mantém o Radar na bandeja.", "Select a notification to view details. Closing the window keeps Radar in the system tray."); return; }
            long id = (long)list.SelectedItems[0].Tag;
            lock (gate)
            {
                Notice notice = model.State.Notices.FirstOrDefault(n => n.notification_id == id);
                if (notice != null) details.Text = Language.Title(Lang, notice) + Environment.NewLine + Language.Body(Lang, notice) + Environment.NewLine +
                    T("Alerta #", "Alert #") + notice.notification_id + " · " + notice.created_at + Environment.NewLine +
                    (notice.Read ? T("Lida neste computador.", "Read on this computer.") : T("Som repetido a cada minuto até marcar como lida neste computador.", "Sound repeats every minute until marked as read on this computer."));
            }
        }
        void FetchLoop()
        {
            int backoff = 10;
            while (!stopped.WaitOne(0))
            {
                int delay;
                try
                {
                    bool initialized; long cursor;
                    lock (gate) { initialized = model.State.Initialized; cursor = model.State.Cursor; }
                    Feed feed = Transport.Fetch(initialized, cursor);
                    if (stopped.WaitOne(0)) break;
                    lock (gate) { if (model.Apply(feed)) Save(); }
                    Connected = true; backoff = 10;
                    UI(delegate { lastConnected = DateTime.Now; SetStatus("connected"); RefreshRows(); });
                    delay = feed.has_more ? 0 : 10000;
                }
                catch (Exception)
                {
                    UI(delegate { SetStatus("offline"); });
                    delay = backoff * 1000; backoff = Math.Min(60, backoff * 2);
                }
                stopped.WaitOne(delay);
            }
        }
        void PlayLoop()
        {
            while (!stopped.WaitOne(0))
            {
                List<Notice> due;
                lock (gate) due = model.Due(clock.Elapsed.TotalSeconds);
                foreach (Notice notice in due)
                {
                    if (stopped.WaitOne(0)) break;
                    lock (gate) if (notice.Read || !model.State.Enabled) continue;
                    if (announced.Add(notice.notification_id))
                        UI(delegate { Notify(notice); });
                    try
                    {
                        using (Stream sound = Assembly.GetExecutingAssembly().GetManifestResourceStream(ClientModel.Sound(notice)))
                        using (SoundPlayer audio = new SoundPlayer(sound))
                        {
                            player = audio; playingId = notice.notification_id; audio.Load();
                            lock (gate) { if (notice.Read || !model.State.Enabled) continue; }
                            audio.PlaySync();
                        }
                        lock (gate) model.Played(notice.notification_id, clock.Elapsed.TotalSeconds);
                    }
                    catch (Exception) { lock (gate) model.Played(notice.notification_id, clock.Elapsed.TotalSeconds); UI(delegate { SetStatus("sound"); }); }
                    finally { player = null; playingId = 0; }
                    if (stopped.WaitOne(500)) break;
                }
                stopped.WaitOne(500);
            }
        }
        public void ExitRadar() { exiting = true; stopped.Set(); StopSound(); Close(); }
    }
    static class Program
    {
        [STAThread]
        public static void Main(string[] args)
        {
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e) {
                string name = new AssemblyName(e.Name).Name;
                if (name != "Microsoft.Toolkit.Uwp.Notifications" && name != "System.ValueTuple") return null;
                using (Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream(name + ".dll"))
                {
                    if (resource == null) return null;
                    using (MemoryStream buffer = new MemoryStream()) { resource.CopyTo(buffer); return Assembly.Load(buffer.ToArray()); }
                }
            };
            Run(args);
        }
        [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]
        static void Run(string[] args)
        {
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
            Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
            bool smoke = args.Length == 2 && args[0] == "--smoke-test";
            string suffix = smoke ? Guid.NewGuid().ToString("N") : "main";
            bool created;
            using (Mutex single = new Mutex(true, "Local\\BlackoutRadarClient_" + suffix, out created))
            using (EventWaitHandle show = new EventWaitHandle(false, EventResetMode.AutoReset, "Local\\BlackoutRadarShow_" + suffix))
            {
                if (!created) { show.Set(); return; }
                string statePath = smoke ? Path.Combine(Path.GetTempPath(), "radar-smoke-" + suffix, "client.json") :
                    Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "BlackoutRadar", "client.json");
                try
                {
                    using (RadarForm form = new RadarForm(statePath, show))
                    {
                        if (!smoke) ToastNotificationManagerCompat.OnActivated += delegate(ToastNotificationActivatedEventArgsCompat e) { form.NotificationAction(e.Argument); };
                        if (smoke)
                        {
                            System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 15000 };
                            timer.Tick += delegate {
                                timer.Stop();
                                File.WriteAllText(args[1], StateFile.Json.Serialize(new { connected = form.Connected, tray = form.TrayAdded }), Encoding.UTF8);
                                form.ExitRadar();
                            };
                            timer.Start();
                        }
                        Application.Run(form);
                    }
                }
                catch (Exception)
                {
                    if (smoke) File.WriteAllText(args[1], "{\"startup_error\":true}");
                    else MessageBox.Show(Language.T(StateFile.Load(statePath).Language, "Não foi possível iniciar o Blackout Radar. Verifique as permissões da pasta do usuário.", "Could not start Blackout Radar. Check permissions on your user folder."), "Blackout Radar", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                finally { single.ReleaseMutex(); }
            }
        }
    }
}
