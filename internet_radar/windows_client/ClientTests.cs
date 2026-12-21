using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;

namespace BlackoutRadar
{
    public static class ClientTests
    {
        static int assertions;
        static void Check(bool value, string label) { if (!value) throw new Exception(label); assertions++; }
        static Notice Item(long id, string source, int level)
        {
            return new Notice { notification_id = id, source = source, level = level,
                created_at = "2026-11-30T00:00:00Z", title = "Alerta " + id, body = "Teste" };
        }
        static Feed Page(long head, long cursor, params Notice[] items)
        {
            return new Feed { version = 1, head = head, cursor = cursor, has_more = cursor < head, items = items.ToList() };
        }
        public static int Main()
        {
            try
            {
                ClientModel model = new ClientModel(new ClientState());
                Feed first = Page(1, 1, Item(1, "outage", 1)); first.bootstrap = true;
                model.Apply(first);
                Check(model.Due(0).Count == 0, "Historical baseline must not play");
                model.Apply(Page(4, 4, Item(2, "os", 1), Item(3, "os", 2), Item(4, "outage", 1)));
                Check(model.Due(0).Select(n => n.notification_id).SequenceEqual(new long[] { 2, 3, 4 }), "Queue order");
                Check(model.Due(0).Select(ClientModel.Sound).SequenceEqual(new string[] { "apito_03_grave.wav", "apito_09_harmonico.wav", "apito_04_subida.wav" }), "Existing sound mapping");
                foreach (Notice notice in model.Due(0)) model.Played(notice.notification_id, 0);
                Check(model.Due(59.9).Count == 0, "No early repeat");
                Check(model.Due(60).Count == 3, "Repeat at sixty seconds");
                model.Read(new long[] { 3 });
                Check(model.Due(60).Select(n => n.notification_id).SequenceEqual(new long[] { 2, 4 }), "Individual acknowledgement");
                Notice translated = Item(7, "os", 2); translated.title = "TESTE — Anomalia de tráfego: WINDOWS"; translated.body = "Nível significativo";
                Check(Language.Title("en", translated) == "TEST — Traffic anomaly: WINDOWS" && Language.Body("en", translated) == "Significant level", "Translate alert text");
                Check(Language.Title("pt", translated) == translated.title && Language.Body("pt", translated) == translated.body, "Portuguese alert unchanged");
                Notice regionalNotice = Item(8, "region", 1);
                regionalNotice.title = "Interrupção regional identificada"; regionalNotice.body = "Localidade: JP · Indicadores: HTTP";
                Check(Language.Title("en", regionalNotice) == "Regional interruption detected" &&
                    Language.Body("en", regionalNotice) == "Location: JP · Metrics: HTTP", "Translate regional individual alert");
                regionalNotice.title = "Alerta regional: múltiplas localidades em 30 minutos";
                regionalNotice.body = "Localidades: JP, CN · Indicadores: HTTP/NETFLOWS";
                Check(Language.Title("en", regionalNotice) == "Regional alert: multiple locations within 30 minutes" &&
                    Language.Body("en", regionalNotice) == "Locations: JP, CN · Metrics: HTTP/NETFLOWS", "Translate regional threshold alert");
                Check(ClientModel.Sound(Item(9, "region", 1)) == "apito_03_grave.wav" &&
                    ClientModel.Sound(Item(10, "region", 2)) == "apito_09_harmonico.wav",
                    "Regional local and cumulative alerts use separate severity sounds");
                model.State.Enabled = false; Check(model.Due(100).Count == 0, "Disabled means silent");
                model.State.Enabled = true; Check(model.Due(100).Count == 2, "Resume unread alerts");
                model.Apply(Page(4, 4)); Check(model.State.Notices.Count == 4, "No duplicate on empty page");
                ClientModel newSources = new ClientModel(new ClientState());
                Feed signalPage = Page(3, 3, Item(1, "country", 1), Item(2, "continent", 2), Item(3, "anomaly", 1));
                signalPage.bootstrap = true; newSources.Apply(signalPage);
                Check(newSources.State.Notices.Count == 3 && newSources.Due(0).Count == 0,
                    "Country, continent and traffic anomaly sources are accepted without replaying history");
                newSources.Apply(Page(6, 6, Item(4, "country", 1), Item(5, "continent", 2), Item(6, "anomaly", 1)));
                Check(newSources.Due(0).Select(ClientModel.Sound).SequenceEqual(new string[] {
                    "apito_03_grave.wav", "apito_09_harmonico.wav", "apito_03_grave.wav" }),
                    "Country, continent and traffic anomaly alerts use severity-based sounds");
                Check(RadarForm.CloudflareUrl == "https://radar.cloudflare.com/", "Cloudflare button target");
                Type taskbarType = typeof(TaskbarAlert);
                Type taskbarInterface = taskbarType.GetNestedType("ITaskbarList3", BindingFlags.NonPublic);
                Type buttonType = taskbarType.GetNestedType("ThumbButton", BindingFlags.NonPublic);
                foreach (string methodName in new[] { "ThumbBarAddButtons", "ThumbBarUpdateButtons" })
                {
                    ParameterInfo buttons = taskbarInterface.GetMethod(methodName).GetParameters()[2];
                    MarshalAsAttribute marshal = (MarshalAsAttribute)Attribute.GetCustomAttribute(buttons, typeof(MarshalAsAttribute));
                    Check(marshal != null && marshal.Value == UnmanagedType.LPArray && marshal.SizeParamIndex == 1,
                        methodName + " marshals a native array with the button count");
                }
                Check(Marshal.SizeOf(buttonType) == (IntPtr.Size == 8 ? 552 : 540), "Native thumbnail button layout");
                Check(new ClientState().ListFontSize == 9 && RadarForm.NormalizeListFontSize(7) == 9 &&
                    RadarForm.NormalizeListFontSize(8) == 8 && RadarForm.NormalizeListFontSize(18) == 18 &&
                    RadarForm.NormalizeListFontSize(25) == 9, "List font default and safe size normalization");
                long oldCursor = model.State.Cursor; int oldCount = model.State.Notices.Count;
                bool rejected = false;
                try { model.Apply(Page(6, 6, Item(5, "outage", 1), Item(6, "invalid", 1))); }
                catch (InvalidDataException) { rejected = true; }
                Check(rejected && model.State.Cursor == oldCursor && model.State.Notices.Count == oldCount, "Reject page atomically");
                model.Apply(Page(6, 5, Item(5, "os", 2)));
                Check(model.State.Cursor == 5, "Pagination cursor must not skip head");
                model.Read(new long[] { 2, 4, 5 });
                model.Apply(Page(6, 6, Item(6, "outage", 1)));
                Check(model.Due(200).Single().notification_id == 6, "Reading a snapshot preserves new alerts");
                string directory = Path.Combine(Path.GetTempPath(), "radar-client-tests-" + Guid.NewGuid().ToString("N"));
                string path = Path.Combine(directory, "state.json");
                model.State.Language = "en";
                model.State.ListFontSize = 16;
                string generation = model.State.Generation;
                StateFile.Save(path, model.State);
                ClientModel restored = new ClientModel(StateFile.Load(path));
                Check(restored.State.Cursor == 6 && restored.Due(0).Single().notification_id == 6, "Restart preserves unread and cursor");
                Check(restored.State.Language == "en", "Language persists");
                Check(restored.State.ListFontSize == 16, "List font preference persists");
                Check(restored.State.Generation == generation, "Notification generation persists across restarts");
                restored.State.Enabled = false; StateFile.Save(path, restored.State);
                Check(!StateFile.Load(path).Enabled, "Settings persist");
                File.WriteAllText(path, "broken");
                Check(StateFile.Load(path).Cursor == 6, "Recover atomic backup");
                Feed reset = Page(1, 1, Item(1, "outage", 1)); reset.bootstrap = true; reset.reset = true;
                restored.Apply(reset);
                Check(restored.State.Cursor == 1, "Database restore resets cursor safely");
                Check(restored.State.Generation != generation, "Reset invalidates older notification actions");
                foreach (string sound in new string[] { "apito_03_grave.wav", "apito_09_harmonico.wav", "apito_04_subida.wav" })
                using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(sound))
                using (BinaryReader reader = new BinaryReader(stream))
                {
                    Check(new String(reader.ReadChars(4)) == "RIFF" && stream.Length > 44, "Embedded WAV " + sound);
                }
                using (Stream icon = Assembly.GetExecutingAssembly().GetManifestResourceStream("radar.ico")) Check(icon.Length > 22, "Embedded tray icon");
                Console.WriteLine("Client tests OK: " + assertions + " assertions.");
                return 0;
            }
            catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        }
    }
}
