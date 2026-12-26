using System;
using Windows.ApplicationModel.Activation;
using Windows.UI.ViewManagement;
using Windows.UI.Xaml;

namespace RaceEngineerRadio
{
    sealed partial class App : Application
    {
        public App()
        {
            InitializeComponent();
            RequiresPointerMode = ApplicationRequiresPointerMode.WhenRequested;     // move with the controller, not with a mouse pointer
            ApplicationView.PreferredLaunchWindowingMode = ApplicationViewWindowingMode.FullScreen;
            EnteredBackground += (s, e) =>
            {
                Window.Current.Content = null;                                      // under a game an app may use only 128 MB
                GC.Collect();
            };
            LeavingBackground += (s, e) => Show();
            Resuming += (s, e) => Radio.Only.Sound.Play();
        }

        protected override void OnLaunched(LaunchActivatedEventArgs e)
        {
            ApplicationView.GetForCurrentView().SetDesiredBoundsMode(ApplicationViewBoundsMode.UseCoreWindow);
            Show();
            Window.Current.Activate();
        }

        static void Show()
        {
            if (Window.Current.Content == null) Window.Current.Content = new MainPage();
        }
    }
}
