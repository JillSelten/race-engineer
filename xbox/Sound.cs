using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Threading.Tasks;
using Windows.Media;
using Windows.Media.Core;
using Windows.Media.MediaProperties;
using Windows.Media.Playback;
using Windows.Storage.Streams;

namespace RaceEngineerRadio
{
    /// <summary>
    /// Plays what comes in. In between it plays silence, because the Xbox puts an app to sleep under a game as soon as its music stops.
    /// </summary>
    sealed class Sound
    {
        public const int Rate = 24000;                      // 16 bits, one channel, like station.py on the PC
        const double Cushion = 0.35;                        // seconds in hand, for a hiccup in the Wi-Fi

        readonly MediaPlayer player = new MediaPlayer { AudioCategory = MediaPlayerAudioCategory.Media, RealTimePlayback = true, AutoPlay = true };
        readonly Queue<byte[]> waiting = new Queue<byte[]>();
        readonly Queue<KeyValuePair<double, double>> peaks = new Queue<KeyValuePair<double, double>>();     // when it plays, how loud
        MediaStreamSource stream;
        long given;                                         // samples the player already has
        int queued;                                         // bytes that wait for it

        public event Action Changed;

        public Sound()
        {
            player.MediaFailed += async (s, e) => { await Task.Delay(1000); Tune(); };
            player.PlaybackSession.PlaybackStateChanged += (s, e) =>
            {
                if (Paused) lock (waiting) { waiting.Clear(); queued = 0; }     // nobody wants to hear an old message later
                Changed?.Invoke();
            };
            Tune();
        }

        public bool Paused => player.PlaybackSession.PlaybackState == MediaPlaybackState.Paused;

        public void Play() => player.Play();

        void Tune()
        {
            var mine = new MediaStreamSource(new AudioStreamDescriptor(AudioEncodingProperties.CreatePcm(Rate, 1, 16)))
            {
                IsLive = true, CanSeek = false, BufferTime = TimeSpan.Zero
            };
            lock (peaks) { stream = mine; given = 0; peaks.Clear(); }
            mine.Starting += (s, e) => e.Request.SetActualStartPosition(TimeSpan.FromSeconds((double)given / Rate));
            mine.SampleRequested += Give;
            var item = new MediaPlaybackItem(MediaSource.CreateFromMediaStreamSource(mine));
            var show = item.GetDisplayProperties();
            show.Type = MediaPlaybackType.Music;
            show.MusicProperties.Title = "Your engineer";
            show.MusicProperties.Artist = "Race Engineer Radio";
            show.Thumbnail = RandomAccessStreamReference.CreateFromUri(new Uri("ms-appx:///Assets/Square150x150Logo.png"));
            item.ApplyDisplayProperties(show);
            player.Source = item;
        }

        public void Put(byte[] piece)
        {
            if (Paused) return;
            lock (waiting) { waiting.Enqueue(piece); queued += piece.Length; }
        }

        double Now => player.PlaybackSession.Position.TotalSeconds;
        double Ahead => (double)given / Rate - Now;

        async void Give(MediaStreamSource from, MediaStreamSourceSampleRequestedEventArgs e)
        {
            var later = e.Request.GetDeferral();
            try
            {
                var piece = await Next();
                if (from != stream) return;
                var at = (double)given / Rate;
                var sample = MediaStreamSample.CreateFromBuffer(piece.AsBuffer(), TimeSpan.FromSeconds(at));
                sample.Duration = TimeSpan.FromSeconds(piece.Length / 2.0 / Rate);
                lock (peaks)
                {
                    given += piece.Length / 2;
                    peaks.Enqueue(new KeyValuePair<double, double>(at, Peak(piece)));
                    while (peaks.Count > 500) peaks.Dequeue();
                }
                e.Request.Sample = sample;
            }
            finally { later.Complete(); }
        }

        async Task<byte[]> Next()
        {
            for (var waited = 0; ; waited += 20)
            {
                lock (waiting)
                {
                    while (waiting.Count > 0)
                    {
                        var piece = waiting.Dequeue();
                        queued -= piece.Length;
                        if (Ahead + queued / 2.0 / Rate > Cushion && piece.All(b => b == 0)) continue;      // running late, so skip silence
                        return piece;
                    }
                }
                if (Ahead < 0.15 || waited >= 100) return new byte[2 * Rate / 25];
                await Task.Delay(20);
            }
        }

        static double Peak(byte[] piece)
        {
            var top = 0;
            for (var i = 0; i + 1 < piece.Length; i += 2) top = Math.Max(top, Math.Abs((int)(short)(piece[i] | piece[i + 1] << 8)));
            return top / 32768.0;
        }

        /// <summary>How loud it is right now, from 0 to 1.</summary>
        public double Level()
        {
            var now = Now;
            lock (peaks)
            {
                var loud = 0.0;
                while (peaks.Count > 0 && peaks.Peek().Key <= now) loud = Math.Max(loud, peaks.Dequeue().Value);
                return loud;
            }
        }
    }
}
