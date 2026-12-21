using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace BlackoutRadar
{
    // Windows renders these three controls in the taskbar thumbnail toolbar.
    internal sealed class TaskbarAlert : Form
    {
        const int WmCommand = 0x0111;
        const int ThbnClicked = 0x1800;
        const uint ThbIcon = 0x0002;
        const uint ThbTooltip = 0x0004;
        const uint ThbFlags = 0x0008;
        const uint ThbfEnabled = 0x0000;
        const int SwShowMinNoActive = 7;
        const int ScRestore = 0xF120;
        const int WmSysCommand = 0x112;
        readonly uint taskbarCreated = RegisterWindowMessage("TaskbarCreated");
        readonly uint taskbarButtonCreated = RegisterWindowMessage("TaskbarButtonCreated");
        readonly Action<int> action;
        readonly ThumbButton[] buttons = new ThumbButton[3];
        Icon readIcon, globeIcon;
        ITaskbarList3 taskbar;
        bool taskbarInitialized;
        bool toolbarAdded;

        [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr window, int command);
        [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr icon);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern uint RegisterWindowMessage(string message);

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct ThumbButton
        {
            public uint Mask;
            public uint Id;
            public uint Bitmap;
            public IntPtr Icon;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string Tip;
            public uint Flags;
        }

        [ComImport, Guid("56FDF344-FD6D-11D0-958A-006097C9A090"), ClassInterface(ClassInterfaceType.None)]
        class TaskbarListClass { }

        [ComImport, Guid("EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface ITaskbarList3
        {
            [PreserveSig] int HrInit();
            [PreserveSig] int AddTab(IntPtr window);
            [PreserveSig] int DeleteTab(IntPtr window);
            [PreserveSig] int ActivateTab(IntPtr window);
            [PreserveSig] int SetActiveAlt(IntPtr window);
            [PreserveSig] int MarkFullscreenWindow(IntPtr window, [MarshalAs(UnmanagedType.Bool)] bool fullscreen);
            [PreserveSig] int SetProgressValue(IntPtr window, ulong completed, ulong total);
            [PreserveSig] int SetProgressState(IntPtr window, int state);
            [PreserveSig] int RegisterTab(IntPtr tab, IntPtr parent);
            [PreserveSig] int UnregisterTab(IntPtr tab);
            [PreserveSig] int SetTabOrder(IntPtr tab, IntPtr insertBefore);
            [PreserveSig] int SetTabActive(IntPtr tab, IntPtr parent, uint reserved);
            [PreserveSig] int ThumbBarAddButtons(IntPtr window, uint count, [In, MarshalAs(UnmanagedType.LPArray, SizeParamIndex = 1)] ThumbButton[] buttons);
            [PreserveSig] int ThumbBarUpdateButtons(IntPtr window, uint count, [In, MarshalAs(UnmanagedType.LPArray, SizeParamIndex = 1)] ThumbButton[] buttons);
            [PreserveSig] int ThumbBarSetImageList(IntPtr window, IntPtr imageList);
            [PreserveSig] int SetOverlayIcon(IntPtr window, IntPtr icon, [MarshalAs(UnmanagedType.LPWStr)] string description);
            [PreserveSig] int SetThumbnailTooltip(IntPtr window, [MarshalAs(UnmanagedType.LPWStr)] string tooltip);
            [PreserveSig] int SetThumbnailClip(IntPtr window, IntPtr clip);
        }

        public TaskbarAlert(Icon icon, string language, Action<int> action)
        {
            this.action = action;
            Text = "Blackout Radar"; Icon = icon; ShowInTaskbar = true;
            FormBorderStyle = FormBorderStyle.Sizable;
            StartPosition = FormStartPosition.Manual;
            WindowState = FormWindowState.Minimized;
            readIcon = CreateActionIcon(true);
            try { globeIcon = CreateActionIcon(false); }
            catch { readIcon.Dispose(); throw; }
            buttons[0] = CreateButton(3, readIcon, language == "en" ? "Mark All as Read" : "Marcar todas como lidas");
            buttons[1] = CreateButton(1, SystemIcons.Application, language == "en" ? "Open Dashboard" : "Abrir painel");
            buttons[2] = CreateButton(2, globeIcon, language == "en" ? "Open Cloudflare Radar" : "Abrir Cloudflare Radar");
        }

        static Icon CreateActionIcon(bool check)
        {
            using (Bitmap bitmap = new Bitmap(32, 32))
            {
                using (Graphics graphics = Graphics.FromImage(bitmap))
                using (Pen pen = new Pen(check ? Color.LimeGreen : Color.DeepSkyBlue, check ? 4.5f : 2.2f))
                {
                    graphics.SmoothingMode = SmoothingMode.AntiAlias;
                    pen.StartCap = LineCap.Round; pen.EndCap = LineCap.Round; pen.LineJoin = LineJoin.Round;
                    if (check) graphics.DrawLines(pen, new PointF[] { new PointF(4, 16), new PointF(12, 24), new PointF(28, 7) });
                    else
                    {
                        graphics.DrawEllipse(pen, 3, 3, 26, 26);
                        graphics.DrawEllipse(pen, 10, 3, 12, 26);
                        graphics.DrawLine(pen, 4, 16, 28, 16);
                        graphics.DrawArc(pen, 5, 8, 22, 8, 0, 180);
                        graphics.DrawArc(pen, 5, 16, 22, 8, 180, 180);
                    }
                }
                IntPtr handle = bitmap.GetHicon();
                try { using (Icon icon = Icon.FromHandle(handle)) return (Icon)icon.Clone(); }
                finally { DestroyIcon(handle); }
            }
        }

        static ThumbButton CreateButton(uint id, Icon icon, string tooltip)
        {
            return new ThumbButton { Mask = ThbIcon | ThbTooltip | ThbFlags, Id = id,
                Icon = icon.Handle, Tip = tooltip, Flags = ThbfEnabled };
        }

        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get { CreateParams p = base.CreateParams; p.ExStyle |= 0x08000000; return p; }
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            AddThumbnailButtons();
        }

        void AddThumbnailButtons()
        {
            if (toolbarAdded || !IsHandleCreated) return;
            try
            {
                if (taskbar == null)
                    taskbar = (ITaskbarList3)new TaskbarListClass();
                if (!taskbarInitialized)
                {
                    int initialized = taskbar.HrInit();
                    if (initialized < 0) return;
                    taskbarInitialized = true;
                }
                int result = taskbar.ThumbBarAddButtons(Handle, (uint)buttons.Length, buttons);
                toolbarAdded = result >= 0;
            }
            catch (COMException) { toolbarAdded = false; }
            catch (InvalidCastException) { toolbarAdded = false; }
            catch (ArgumentException) { toolbarAdded = false; }
        }

        public void ShowAlert() { Show(); ShowWindow(Handle, SwShowMinNoActive); AddThumbnailButtons(); }
        public void SetLanguage(string language)
        {
            buttons[0].Tip = language == "en" ? "Mark All as Read" : "Marcar todas como lidas";
            buttons[1].Tip = language == "en" ? "Open Dashboard" : "Abrir painel";
            buttons[2].Tip = language == "en" ? "Open Cloudflare Radar" : "Abrir Cloudflare Radar";
            if (toolbarAdded)
            {
                try { taskbar.ThumbBarUpdateButtons(Handle, (uint)buttons.Length, buttons); }
                catch (COMException) { }
                catch (ArgumentException) { }
            }
        }

        public void SetState(bool hasPending, bool mainWindowVisible, IntPtr mainHandle)
        {
            if (hasPending && !mainWindowVisible) ShowAlert();
            else if (Visible) Hide();
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == taskbarButtonCreated)
            {
                AddThumbnailButtons();
            }
            else if (message.Msg == taskbarCreated)
            {
                toolbarAdded = false;
                if (Visible) BeginInvoke((Action)AddThumbnailButtons);
            }
            else if (message.Msg == WmCommand && ((message.WParam.ToInt64() >> 16) & 0xffff) == ThbnClicked)
            {
                action((int)(message.WParam.ToInt64() & 0xffff));
                return;
            }
            else if (message.Msg == WmSysCommand && (message.WParam.ToInt64() & 0xfff0) == ScRestore)
            {
                action(4); return;
            }
            base.WndProc(ref message);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && taskbar != null)
            {
                try { Marshal.FinalReleaseComObject(taskbar); } catch (InvalidComObjectException) { }
                taskbar = null;
            }
            base.Dispose(disposing);
            if (disposing)
            {
                if (readIcon != null) { readIcon.Dispose(); readIcon = null; }
                if (globeIcon != null) { globeIcon.Dispose(); globeIcon = null; }
            }
        }
    }
}
