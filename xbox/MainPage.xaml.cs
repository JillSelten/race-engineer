using System;
using Windows.System;
using Windows.UI;
using Windows.UI.Core;
using Windows.UI.Xaml;
using Windows.UI.Xaml.Controls;
using Windows.UI.Xaml.Input;
using Windows.UI.Xaml.Media;
using Windows.UI.Xaml.Shapes;

namespace RaceEngineerRadio
{
    sealed partial class MainPage : Page
    {
        // The row of lights on a steering wheel, but for your engineer's voice.
        static readonly Color[] Colours = { Color.FromArgb(255, 86, 207, 159), Color.FromArgb(255, 235, 98, 99), Color.FromArgb(255, 51, 140, 237) };
        static readonly SolidColorBrush Dark = new SolidColorBrush(Color.FromArgb(255, 38, 57, 74));
        const int Many = 15;

        readonly Radio radio = Radio.Only;
        readonly SolidColorBrush[] lit = new SolidColorBrush[Many];
        readonly DispatcherTimer timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(33) };
        double level;

        public MainPage()
        {
            InitializeComponent();
            for (var i = 0; i < Many; i++)
            {
                lit[i] = new SolidColorBrush(Colours[i * Colours.Length / Many]);
                Row.Children.Add(new Ellipse { Width = 43, Height = 43, Fill = Dark });
            }
            timer.Tick += (s, e) => Light();
            Loaded += (s, e) =>
            {
                radio.Changed += OnChanged;
                SystemNavigationManager.GetForCurrentView().BackRequested += OnBack;
                timer.Start();
                Draw();
                Main.Focus(FocusState.Keyboard);
            };
            Unloaded += (s, e) =>
            {
                radio.Changed -= OnChanged;
                SystemNavigationManager.GetForCurrentView().BackRequested -= OnBack;
                timer.Stop();
            };
        }

        void Light()
        {
            level = Math.Max(radio.Sound.Level(), level * 0.8);
            var on = (int)Math.Round(Math.Min(1, Math.Sqrt(level) * 1.25) * Many);
            for (var i = 0; i < Many; i++) ((Ellipse)Row.Children[i]).Fill = i < on ? lit[i] : Dark;
        }

        async void OnChanged() => await Dispatcher.RunAsync(CoreDispatcherPriority.Normal, Draw);

        void Draw()
        {
            var paused = radio.Sound.Paused;
            var contact = radio.Contact;
            Headline.Text = paused ? "Your engineer is on pause"
                : contact == Contact.Listening ? "Your engineer is with you"
                : contact == Contact.RadioOff ? "The radio on your PC is off"
                : contact == Contact.Nobody ? "I can't find your PC yet"
                : "Looking for your PC";
            Next.Text = paused ? "Press Play to hear your engineer again."
                : contact == Contact.Listening ? "Press the Xbox button and start your game. The voice goes on while you race."
                : contact == Contact.RadioOff ? "On the PC, go to Settings, Game, and turn on “Play my engineer through my Xbox”."
                : contact == Contact.Nobody ? "I keep looking. Check these three things:"
                : "This takes a few seconds.";
            Steps.Visibility = contact == Contact.Nobody && !paused ? Visibility.Visible : Visibility.Collapsed;
            Main.Content = paused ? "Play" : radio.Testing ? "Stop the test messages" : "Play a test message";
            Pc.Text = contact == Contact.Listening ? "PC " + radio.Where : "";
        }

        void OnMain(object sender, RoutedEventArgs e)
        {
            if (radio.Sound.Paused) radio.Sound.Play();
            else radio.Test(!radio.Testing);
        }

        void OnType(object sender, RoutedEventArgs e) => Show(Typing.Visibility == Visibility.Collapsed);

        void Show(bool typing)
        {
            Typing.Visibility = typing ? Visibility.Visible : Visibility.Collapsed;
            Wrong.Text = "";
            if (!typing) { Type.Focus(FocusState.Keyboard); return; }
            Address.Text = radio.Where ?? "";
            UpdateLayout();
            Address.Focus(FocusState.Keyboard);
        }

        void OnConnect(object sender, RoutedEventArgs e)
        {
            if (radio.Tune(Address.Text)) Show(false);
            else Wrong.Text = "That doesn't look like an address.";
        }

        void OnKey(object sender, KeyRoutedEventArgs e)
        {
            if (e.Key != VirtualKey.Enter) return;
            e.Handled = true;
            OnConnect(sender, e);
        }

        void OnBack(object sender, BackRequestedEventArgs e)
        {
            if (Typing.Visibility == Visibility.Collapsed) return;
            e.Handled = true;
            Show(false);
        }
    }
}
