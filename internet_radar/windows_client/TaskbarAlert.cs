using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Automation;
using System.Windows.Forms;

namespace BlackoutRadar
{
    // Replaces the taskbar thumbnail toolbar with a labeled, vertical hover panel.
    internal sealed class TaskbarAlert : Form
    {
        const uint DwmDisallowPeek = 11;
        const int SwShowMinNoActive = 7;
        const int ScRestore = 0xF120;
        const int WmSysCommand = 0x112;
        const int GaRoot = 2;
        [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr window, int command);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindow(string className, string windowName);
        [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(NativePoint point);
        [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr window, uint flags);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr window, System.Text.StringBuilder className, int maxCount);
        [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window, out NativeRect rect);
        [DllImport("user32.dll")] static extern bool GetCursorPos(out NativePoint point);
        [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr window, uint attribute, ref int value, int size);
        readonly Action<int> action;
        readonly Timer hoverTimer;
        TaskbarHoverPopup popup;
        string language;
        bool pending, hostVisible;
        DateTime hoverStarted, pointerLeft;

        [StructLayout(LayoutKind.Sequential)]
        struct NativePoint { public int X, Y; }
        [StructLayout(LayoutKind.Sequential)]
        struct NativeRect { public int Left, Top, Right, Bottom; }

        public TaskbarAlert(Icon icon, string language, Action<int> action)
        {
            this.action = action; this.language = language;
            Text = "Blackout Radar"; Icon = icon; ShowInTaskbar = true;
            FormBorderStyle = FormBorderStyle.Sizable;
            StartPosition = FormStartPosition.Manual;
            WindowState = FormWindowState.Minimized;
            hoverTimer = new Timer { Interval = 80 };
            hoverTimer.Tick += delegate { CheckTaskbarHover(); };
            hoverTimer.Start();
        }

        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get { CreateParams p = base.CreateParams; p.ExStyle |= 0x08000000; return p; }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            try { int disallow = 1; DwmSetWindowAttribute(Handle, DwmDisallowPeek, ref disallow, sizeof(int)); }
            catch (DllNotFoundException) { }
            catch (EntryPointNotFoundException) { }
        }

        public void ShowAlert() { Show(); ShowWindow(Handle, SwShowMinNoActive); }

        public void SetLanguage(string value)
        {
            language = value;
            if (popup != null) popup.SetLanguage(language);
        }

        public void SetState(bool hasPending, bool mainWindowVisible, IntPtr mainHandle)
        {
            pending = hasPending; hostVisible = mainWindowVisible;
            if (pending && !hostVisible) ShowAlert();
            else
            {
                HidePopup();
                if (Visible) Hide();
            }
        }

        bool IsBlackoutTaskbarButton(NativePoint point, out Rectangle taskbarBounds)
        {
            taskbarBounds = Rectangle.Empty;
            IntPtr underPointer = WindowFromPoint(point);
            IntPtr root = GetAncestor(underPointer, GaRoot);
            if (root == IntPtr.Zero) return false;
            var className = new System.Text.StringBuilder(128);
            GetClassName(root, className, className.Capacity);
            string name = className.ToString();
            if (name != "Shell_TrayWnd" && name != "Shell_SecondaryTrayWnd")
            {
                // Windows 11 may expose a taskbar-owned presentation surface
                // instead of the tray HWND. Use the primary tray only if the
                // pointer is actually inside its bounds.
                root = FindWindow("Shell_TrayWnd", null);
                if (root == IntPtr.Zero) return false;
            }
            NativeRect rect;
            if (!GetWindowRect(root, out rect)) return false;
            taskbarBounds = Rectangle.FromLTRB(rect.Left, rect.Top, rect.Right, rect.Bottom);
            if (!taskbarBounds.Contains(point.X, point.Y)) return false;
            try
            {
                AutomationElement element = AutomationElement.FromPoint(new System.Windows.Point(point.X, point.Y));
                for (int depth = 0; element != null && depth < 32; depth++)
                {
                    string accessibleName = element.Current.Name ?? String.Empty;
                    if (accessibleName.IndexOf("Blackout Radar", StringComparison.OrdinalIgnoreCase) >= 0)
                        return true;
                    element = TreeWalker.RawViewWalker.GetParent(element);
                }
                // FromPoint can land on an unnamed container. Search only the
                // taskbar subtree, then ensure the named button is under the
                // pointer before opening our custom panel.
                AutomationElement taskbar = AutomationElement.FromHandle(root);
                AutomationElementCollection named = taskbar.FindAll(TreeScope.Descendants,
                    new PropertyCondition(AutomationElement.NameProperty, "Blackout Radar"));
                for (int i = 0; i < named.Count; i++)
                {
                    System.Windows.Rect bounds = named[i].Current.BoundingRectangle;
                    Rectangle itemBounds = new Rectangle((int)Math.Floor(bounds.Left), (int)Math.Floor(bounds.Top),
                        (int)Math.Ceiling(bounds.Width), (int)Math.Ceiling(bounds.Height));
                    if (itemBounds.Contains(point.X, point.Y)) return true;
                }
            }
            catch (ElementNotAvailableException) { }
            catch (InvalidOperationException) { }
            catch (COMException) { }
            return false;
        }

        void CheckTaskbarHover()
        {
            if (!pending || hostVisible || !IsHandleCreated) { HidePopup(); return; }
            NativePoint point;
            if (!GetCursorPos(out point)) return;
            if (popup != null && popup.Visible && popup.Bounds.Contains(point.X, point.Y))
            {
                pointerLeft = DateTime.MinValue;
                return;
            }
            Rectangle taskbarBounds;
            if (IsBlackoutTaskbarButton(point, out taskbarBounds))
            {
                pointerLeft = DateTime.MinValue;
                if (hoverStarted == DateTime.MinValue) hoverStarted = DateTime.UtcNow;
                if (DateTime.UtcNow - hoverStarted >= TimeSpan.FromMilliseconds(220)) ShowPopup(point, taskbarBounds);
                return;
            }
            hoverStarted = DateTime.MinValue;
            if (popup == null || !popup.Visible) return;
            if (pointerLeft == DateTime.MinValue) pointerLeft = DateTime.UtcNow;
            if (DateTime.UtcNow - pointerLeft >= TimeSpan.FromMilliseconds(280)) HidePopup();
        }

        void ShowPopup(NativePoint point, Rectangle taskbarBounds)
        {
            if (popup == null) popup = new TaskbarHoverPopup(language, delegate(int id) { HidePopup(); action(id); });
            popup.ShowAt(new Point(point.X, point.Y), taskbarBounds);
        }

        void HidePopup()
        {
            hoverStarted = DateTime.MinValue; pointerLeft = DateTime.MinValue;
            if (popup != null) popup.Hide();
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == WmSysCommand && (message.WParam.ToInt64() & 0xfff0) == ScRestore) { action(4); return; }
            base.WndProc(ref message);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                hoverTimer.Stop(); hoverTimer.Dispose();
                if (popup != null) { popup.Dispose(); popup = null; }
            }
            base.Dispose(disposing);
        }
    }

    internal sealed class TaskbarHoverPopup : Form
    {
        readonly Action<int> action;
        readonly Button[] buttons;

        public TaskbarHoverPopup(string language, Action<int> action)
        {
            this.action = action;
            FormBorderStyle = FormBorderStyle.None; ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual; TopMost = true;
            BackColor = Color.FromArgb(12, 20, 33); Padding = new Padding(8);
            Size = new Size(356, 204);
            var stack = new FlowLayoutPanel {
                Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown,
                WrapContents = false, BackColor = BackColor, Margin = Padding.Empty
            };
            Controls.Add(stack);
            buttons = new[] {
                CreateButton(SystemIcons.Application, 1),
                CreateButton(SystemIcons.Information, 2),
                CreateButton(SystemIcons.Shield, 3)
            };
            foreach (Button button in buttons) stack.Controls.Add(button);
            SetLanguage(language);
        }

        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get { CreateParams p = base.CreateParams; p.ExStyle |= 0x08000000 | 0x00000080; return p; }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && buttons != null)
                foreach (Button button in buttons) { if (button.Image != null) button.Image.Dispose(); }
            base.Dispose(disposing);
        }

        Button CreateButton(Icon icon, int id)
        {
            var button = new Button {
                Size = new Size(340, 54), Margin = new Padding(0, 0, 0, 3),
                FlatStyle = FlatStyle.Flat, BackColor = Color.FromArgb(25, 39, 57),
                ForeColor = Color.White, Font = new Font("Segoe UI", 10, FontStyle.Regular),
                Image = icon.ToBitmap(), ImageAlign = ContentAlignment.MiddleLeft,
                TextAlign = ContentAlignment.MiddleLeft, TextImageRelation = TextImageRelation.ImageBeforeText,
                Padding = new Padding(12, 0, 8, 0), Cursor = Cursors.Hand, TabStop = false
            };
            button.FlatAppearance.BorderColor = Color.FromArgb(58, 78, 100);
            button.FlatAppearance.MouseOverBackColor = Color.FromArgb(39, 62, 86);
            button.Click += delegate { action(id); };
            return button;
        }

        public void SetLanguage(string language)
        {
            bool en = language == "en";
            buttons[0].Text = en ? "Open Dashboard" : "Abrir painel";
            buttons[1].Text = en ? "Open Cloudflare Radar" : "Abrir Cloudflare Radar";
            buttons[2].Text = en ? "Mark All as Read" : "Marcar todas como lidas";
        }

        public void ShowAt(Point cursor, Rectangle taskbar)
        {
            if (Visible) return;
            Rectangle bounds = Screen.FromPoint(cursor).WorkingArea;
            int x, y;
            if (taskbar.Width >= taskbar.Height)
            {
                x = cursor.X - Width / 2;
                y = taskbar.Top <= bounds.Top + 4 ? taskbar.Bottom + 4 : taskbar.Top - Height - 4;
            }
            else
            {
                x = taskbar.Left <= bounds.Left + 4 ? taskbar.Right + 4 : taskbar.Left - Width - 4;
                y = cursor.Y - Height / 2;
            }
            x = Math.Max(bounds.Left, Math.Min(x, bounds.Right - Width));
            y = Math.Max(bounds.Top, Math.Min(y, bounds.Bottom - Height));
            Location = new Point(x, y);
            Show();
            TopMost = true;
        }
    }
}
