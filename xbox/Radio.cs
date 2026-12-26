using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using Windows.Networking;
using Windows.Networking.Connectivity;
using Windows.Networking.Sockets;
using Windows.Storage;
using Windows.Storage.Streams;

namespace RaceEngineerRadio
{
    enum Contact { Looking, Nobody, RadioOff, Listening }

    /// <summary>Finds Race Engineer on your PC, plays its radio and keeps trying when it's gone. It doesn't need a screen.</summary>
    sealed class Radio
    {
        const string Question = "race-engineer?", Answer = "race-engineer ", Port = "8720";     // the same as in station.py and config.json
        static readonly Regex Typed = new Regex(@"^\s*(?:https?://)?([A-Za-z0-9.-]+)(?::(\d{1,5}))?(?:/\S*)?\s*$");

        public static readonly Radio Only = new Radio();

        public readonly Sound Sound = new Sound();
        readonly SemaphoreSlim hurry = new SemaphoreSlim(0);
        StreamSocket line;

        public event Action Changed;
        public Contact Contact { get; private set; }
        public bool Testing { get; private set; }

        Radio()
        {
            Sound.Changed += () => Changed?.Invoke();
            Run();
        }

        /// <summary>The PC that worked last time, or the one you typed.</summary>
        public string Where
        {
            get => ApplicationData.Current.LocalSettings.Values["where"] as string;
            private set => ApplicationData.Current.LocalSettings.Values["where"] = value;
        }

        /// <summary>Takes "192.168.1.20" as well as the whole address that Race Engineer shows.</summary>
        public bool Tune(string address)
        {
            var parts = Typed.Match(address);
            if (!parts.Success) return false;
            Where = parts.Groups[1].Value + ":" + (parts.Groups[2].Success ? parts.Groups[2].Value : Port);
            Set(Contact.Looking);
            line?.Dispose();
            hurry.Release();
            return true;
        }

        void Set(Contact contact)
        {
            if (Contact == contact) return;
            Contact = contact;
            Changed?.Invoke();
        }

        async void Run()
        {
            while (true)
            {
                var result = Contact.Nobody;
                if (Where != null) result = await Listen(Where);
                if (result == Contact.Nobody)
                {
                    var found = await Look();
                    if (found != null) result = await Listen(found);
                }
                if (result != Contact.Looking || Contact == Contact.Listening) Set(result);
                await hurry.WaitAsync(result == Contact.Looking ? 300 : 2000);
            }
        }

        /// <summary>Asks everyone on the network where Race Engineer is.</summary>
        static async Task<string> Look()
        {
            var answer = new TaskCompletionSource<string>();
            try
            {
                using (var socket = new DatagramSocket())
                {
                    socket.MessageReceived += (s, e) =>
                    {
                        try
                        {
                            var reader = e.GetDataReader();
                            var text = reader.ReadString(reader.UnconsumedBufferLength);
                            if (text.StartsWith(Answer) && ushort.TryParse(text.Substring(Answer.Length), out var port))
                                answer.TrySetResult(e.RemoteAddress.CanonicalName + ":" + port);
                        }
                        catch (Exception) { }                                           // not for us
                    };
                    await socket.BindServiceNameAsync("");
                    for (var i = 0; i < 3 && !answer.Task.IsCompleted; i++)
                    {
                        foreach (var everyone in Everyone())
                        {
                            try
                            {
                                using (var writer = new DataWriter(await socket.GetOutputStreamAsync(new HostName(everyone), Port)))
                                {
                                    writer.WriteString(Question);
                                    await writer.StoreAsync();
                                }
                            }
                            catch (Exception) { }                                       // a network that is just going away
                        }
                        await Task.WhenAny(answer.Task, Task.Delay(500));
                    }
                }
            }
            catch (Exception) { }                                                       // no network at all
            return answer.Task.IsCompleted ? answer.Task.Result : null;
        }

        /// <summary>The address that reaches every device, for each network we're on.</summary>
        static IEnumerable<string> Everyone()
        {
            var all = new List<string> { "255.255.255.255" };
            foreach (var name in NetworkInformation.GetHostNames().Where(n => n.Type == HostNameType.Ipv4 && n.IPInformation?.PrefixLength != null))
            {
                var bytes = name.CanonicalName.Split('.').Select(byte.Parse).ToArray();
                for (int bit = name.IPInformation.PrefixLength.Value; bit < 32; bit++) bytes[bit / 8] |= (byte)(128 >> bit % 8);
                all.Add(string.Join(".", bytes));
            }
            return all.Distinct();
        }

        /// <summary>Plays the radio until it stops. Looking: it did play. Otherwise it says what went wrong.</summary>
        async Task<Contact> Listen(string where)
        {
            var played = false;
            using (var socket = line = new StreamSocket())
            {
                try
                {
                    var at = where.Split(':');
                    socket.Control.NoDelay = true;
                    await Soon(socket.ConnectAsync(new HostName(at[0]), at[1]).AsTask(), 2);
                    using (var writer = new DataWriter(socket.OutputStream))
                    {
                        writer.WriteString("GET /radio HTTP/1.0\r\nHost: " + where + "\r\n\r\n");
                        await writer.StoreAsync();
                        writer.DetachStream();
                    }
                    var reader = new DataReader(socket.InputStream) { InputStreamOptions = InputStreamOptions.Partial };
                    var head = new StringBuilder();
                    while (!head.ToString().EndsWith("\r\n\r\n") && head.Length < 4000) head.Append((char)(await Read(reader, 1))[0]);
                    if (!head.ToString().Split('\r')[0].Contains(" 200")) return Contact.RadioOff;
                    var start = await Read(reader, 44);                                  // what comes before the sound in a WAV file
                    if (Encoding.ASCII.GetString(start, 0, 4) != "RIFF") return Contact.Nobody;
                    Where = where;
                    played = true;
                    Set(Contact.Listening);
                    while (true) Sound.Put(await Read(reader, 2 * Sound.Rate / 50));     // 20 ms at a time
                }
                catch (Exception)                                                       // the PC is off, asleep, or stopped the radio
                {
                    return played ? Contact.Looking : Contact.Nobody;
                }
            }
        }

        static async Task<byte[]> Read(DataReader reader, uint many)
        {
            while (reader.UnconsumedBufferLength < many)
                if (await Soon(reader.LoadAsync(4096).AsTask(), 3) == 0) throw new TimeoutException();
            var piece = new byte[many];
            reader.ReadBytes(piece);
            return piece;
        }

        static async Task<T> Soon<T>(Task<T> task, int seconds)
        {
            if (await Task.WhenAny(task, Task.Delay(seconds * 1000)) != task) throw new TimeoutException();
            return await task;
        }

        static async Task Soon(Task task, int seconds)
        {
            if (await Task.WhenAny(task, Task.Delay(seconds * 1000)) != task) throw new TimeoutException();
            await task;
        }

        /// <summary>Lets you hear it without a PC: the same message every ten seconds, also under a game.</summary>
        public async void Test(bool on)
        {
            if (Testing == on) return;
            Testing = on;
            Changed?.Invoke();
            if (!on) return;
            var file = await StorageFile.GetFileFromApplicationUriAsync(new Uri("ms-appx:///Assets/radio-check.wav"));
            var message = (await FileIO.ReadBufferAsync(file)).ToArray().Skip(44).ToArray();
            while (Testing)
            {
                for (var i = 0; i < message.Length; i += 1920) Sound.Put(message.Skip(i).Take(1920).ToArray());
                for (var i = 0; i < 100 && Testing; i++) await Task.Delay(100);
            }
        }
    }
}
