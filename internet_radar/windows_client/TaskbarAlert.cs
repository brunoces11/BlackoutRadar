using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace BlackoutRadar
{
    // The taskbar toolbar belongs to a real window, not the notification-area icon.
    internal sealed class TaskbarAlert : Form
    {
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern uint RegisterWindowMessage(string name);
        [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr window, int command);
        static readonly uint Ready = RegisterWindowMessage("TaskbarButtonCreated");
        readonly Action<int> action;
        ITaskbarList3 taskbar;
        string language;
        IntPtr hostWindow;
        bool hostReady, hostButtonsAdded, pending, hostVisible;

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct ButtonInfo
        {
            public uint mask, id, bitmap;
            public IntPtr icon;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string tip;
            public uint flags;
        }
        [ComImport, Guid("56FDF344-FD6D-11D0-958A-006097C9A090")]
        class TaskbarCom { }
        [ComImport, Guid("EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface ITaskbarList3
        {
            void HrInit(); void AddTab(IntPtr h); void DeleteTab(IntPtr h); void ActivateTab(IntPtr h); void SetActiveAlt(IntPtr h);
            void MarkFullscreenWindow(IntPtr h, [MarshalAs(UnmanagedType.Bool)] bool fullscreen);
            void SetProgressValue(IntPtr h, ulong completed, ulong total); void SetProgressState(IntPtr h, uint state);
            void RegisterTab(IntPtr tab, IntPtr owner); void UnregisterTab(IntPtr tab); void SetTabOrder(IntPtr tab, IntPtr before); void SetTabActive(IntPtr tab, IntPtr owner, uint reserved);
            void ThumbBarAddButtons(IntPtr h, uint count, [In, MarshalAs(UnmanagedType.LPArray, SizeParamIndex = 1)] ButtonInfo[] buttons);
            void ThumbBarUpdateButtons(IntPtr h, uint count, [In, MarshalAs(UnmanagedType.LPArray, SizeParamIndex = 1)] ButtonInfo[] buttons);
        }
        public TaskbarAlert(Icon icon, string language, Action<int> action)
        {
            this.action = action; this.language = language;
            Text = "Blackout Radar"; Icon = icon; ShowInTaskbar = true;
            // Normal overlapped window styling is needed for a taskbar button.
            FormBorderStyle = FormBorderStyle.Sizable;
            StartPosition = FormStartPosition.Manual;
            WindowState = FormWindowState.Minimized;
        }
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get { CreateParams p = base.CreateParams; p.ExStyle |= 0x08000000; return p; }
        }
        public void ShowAlert() { Show(); ShowWindow(Handle, 7); }
        ButtonInfo[] Buttons(bool hidden)
        {
            bool en = language == "en";
            uint flags = hidden ? 8u : 0u; // THBF_HIDDEN
            return new[] {
                new ButtonInfo { mask = 0x2 | 0x4 | 0x8, id = 1, icon = SystemIcons.Application.Handle, tip = en ? "Open Dashboard" : "Abrir painel", flags = flags },
                new ButtonInfo { mask = 0x2 | 0x4 | 0x8, id = 2, icon = SystemIcons.Information.Handle, tip = en ? "Open Cloudflare Radar" : "Abrir Cloudflare Radar", flags = flags },
                new ButtonInfo { mask = 0x2 | 0x4 | 0x8, id = 3, icon = SystemIcons.Shield.Handle, tip = en ? "Mark All as Read" : "Marcar todas como lidas", flags = flags }
            };
        }
        public void SetLanguage(string value)
        {
            language = value;
            UpdateButtons();
        }
        public void SetState(bool hasPending, bool mainWindowVisible, IntPtr mainHandle)
        {
            pending = hasPending; hostVisible = mainWindowVisible;
            if (hostWindow != mainHandle) { hostWindow = mainHandle; hostReady = false; hostButtonsAdded = false; }
            if (taskbar != null)
            {
                if (hostReady) AddOrUpdateHostButtons();
                UpdateButtons();
            }
            if (pending && !hostVisible) ShowAlert();
            else if (Visible) Hide();
        }
        void UpdateButtons()
        {
            if (taskbar == null) return;
            try
            {
                if (hostReady) AddOrUpdateHostButtons();
                taskbar.ThumbBarUpdateButtons(Handle, 3, Buttons(!pending || hostVisible));
            }
            catch (COMException) { }
        }
        void AddOrUpdateHostButtons()
        {
            if (hostWindow == IntPtr.Zero || !hostReady) return;
            if (!hostButtonsAdded)
            {
                taskbar.ThumbBarAddButtons(hostWindow, 3, Buttons(!pending || !hostVisible));
                hostButtonsAdded = true;
            }
            else taskbar.ThumbBarUpdateButtons(hostWindow, 3, Buttons(!pending || !hostVisible));
        }
        public void HandleHostMessage(ref Message message)
        {
            if (message.Msg == Ready && message.HWnd == hostWindow)
            {
                hostReady = true;
                try
                {
                    if (taskbar == null) { taskbar = (ITaskbarList3)new TaskbarCom(); taskbar.HrInit(); }
                    hostButtonsAdded = false;
                    AddOrUpdateHostButtons();
                }
                catch (COMException) { hostButtonsAdded = false; }
            }
            if (message.Msg == 0x111 && message.HWnd == hostWindow && ((message.WParam.ToInt64() >> 16) & 0xffff) == 0x1800)
            {
                int id = (int)(message.WParam.ToInt64() & 0xffff);
                if (id >= 1 && id <= 3 && pending && hostVisible) action(id);
            }
        }
        protected override void WndProc(ref Message m)
        {
            if (m.Msg == Ready)
            {
                try
                {
                    if (taskbar != null) Marshal.ReleaseComObject(taskbar);
                    taskbar = (ITaskbarList3)new TaskbarCom(); taskbar.HrInit();
                    taskbar.ThumbBarAddButtons(Handle, 3, Buttons(!pending || hostVisible));
                    if (hostReady) { hostButtonsAdded = false; AddOrUpdateHostButtons(); }
                }
                catch (COMException) { taskbar = null; }
            }
            if (m.Msg == 0x112 && (m.WParam.ToInt64() & 0xfff0) == 0xf120) { action(4); return; }
            if (m.Msg == 0x111 && ((m.WParam.ToInt64() >> 16) & 0xffff) == 0x1800)
            {
                int id = (int)(m.WParam.ToInt64() & 0xffff);
                if (id >= 1 && id <= 3 && pending && !hostVisible) action(id);
            }
            base.WndProc(ref m);
        }
        protected override void Dispose(bool disposing)
        {
            if (taskbar != null) { Marshal.ReleaseComObject(taskbar); taskbar = null; }
            base.Dispose(disposing);
        }
    }
}
