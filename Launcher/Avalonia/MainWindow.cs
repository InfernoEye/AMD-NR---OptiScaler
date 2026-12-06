using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Threading;
using Avalonia.VisualTree;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Platform.Storage;
using System;
using System.Collections.Generic;
using System.IO;
using System.Diagnostics;
using System.Linq;
using System.Threading.Tasks;
using System.Text.Json;

namespace Amdnr.Linux.Desktop;

public sealed class MainWindow : Window
{
    private static readonly IBrush BackgroundBrush = Brush("#111113");
    private static readonly IBrush SidebarBrush = Brush("#151519");
    private static readonly IBrush SurfaceBrush = Brush("#1E1E23");
    private static readonly IBrush LineBrush = Brush("#353039");
    private static readonly IBrush MutedBrush = Brush("#99969E");
    private static readonly IBrush ForegroundBrush = Brush("#F4F2F4");
    private static readonly IBrush AccentBrush = Brush("#C22E43");
    private static readonly IBrush AccentDarkBrush = Brush("#52202B");

    private readonly StackPanel _content = new() { Spacing = 14 };
    private readonly ScrollViewer _pageScroller;
    private readonly TextBlock _status = new() { Text = "Ready", Foreground = MutedBrush };
    private readonly TextBlock _breadcrumb = Text("AMDNR  /  Library", 15, MutedBrush, FontWeight.SemiBold);
    private string _currentSection = "Library";
    private GameEntry? _selectedGame;
    private IReadOnlyList<ExecutableEntry> _exeCandidates = Array.Empty<ExecutableEntry>();
    private IReadOnlyList<string> _nativeExecutables = Array.Empty<string>();
    private string _exeScanReason = "";
    private string? _steamPreferredExe;
    private string? _steamLaunchReason;
    private IReadOnlyList<string> _steamMissingWindows = Array.Empty<string>();
    private bool _exeScanPartial;
    private bool _showAlternativeExecutables;
    private readonly Dictionary<string, Button> _navigation = new();
    private Backend? _backend;
    private List<GameEntry> _games = new();
    private string? _selectedFolder;
    private string? _exe;
    private string? _archive;
    private string _alias = "dxgi.dll";
    private LauncherSettings? _launcherSettings;
    private bool _launcherSettingsLoaded;
    private TextBox? _exeBox;
    private TextBox? _archiveBox;
    private TextBlock? _installationStatus;
    private Button? _installAction;
    private Button? _uninstallAction;
    private ComboBox? _aliasBox;
    private TextBlock? _installOverridePreview;
    private SteamUserOptions? _steamUserOptions;
    private bool _busy;
    private bool _neuralHubOperationActive;
    private JoystickNavigation? _controller;
    private string _libraryQuery = "";
    private bool _missingArtOnly;
    private StackPanel? _libraryResults;
    private TextBox? _librarySearch;
    private readonly Dictionary<string, LibraryAuditEntry> _libraryAudit = new(StringComparer.Ordinal);
    private readonly Dictionary<string, string> _indexedExecutables = new(StringComparer.Ordinal);
    private string _auditFilter = "All games";
    private bool _auditSnapshotLoaded;
    private readonly Grid _shell = new() { RowDefinitions = new RowDefinitions("54,*,30") };
    private Grid? _workspace;
    private Control? _sideNavigation;
    private Control? _topNavigation;
    private readonly Dictionary<string, Button> _horizontalNavigation = new();
    private bool _gridView = true;
    private Button? _gridViewButton;
    private Button? _listViewButton;
    private Button? _refreshButton;
    private OnboardingTour? _tour;
    private readonly string _onboardingPath = Path.Combine(
        Environment.GetEnvironmentVariable("XDG_CONFIG_HOME")
            ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config"),
        "amdnr-linux", "onboarding-v2.txt");
    private readonly string _viewStateFile = Path.Combine(
        Environment.GetEnvironmentVariable("XDG_CONFIG_HOME")
            ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config"),
        "amdnr-linux", "view-preference.txt");

    public MainWindow()
    {
        Title = "AMDNR Launcher";
        Width = 1120;
        Height = 750;
        MinWidth = 720;
        MinHeight = 450;
        // Never change window bounds in response to content changes.
        SizeToContent = SizeToContent.Manual;
        Background = BackgroundBrush;
        FontFamily = new FontFamily("Inter, Noto Sans, sans-serif");
        WindowStartupLocation = WindowStartupLocation.CenterScreen;

        _gridView = ReadViewPreference();
        var app = new Grid { ColumnDefinitions = new ColumnDefinitions("232,*") };
        _workspace = app;
        _sideNavigation = BuildSidebar();
        _topNavigation = BuildTopNavigation();
        var globalBar = BuildHeader();
        _shell.Children.Add(globalBar);
        Grid.SetRow(app, 1);
        _shell.Children.Add(app);
        // Steam Deck compact mode: keep navigation available at 800 px
        // logical width and let long sections wrap/scroll.
        SizeChanged += (_, e) =>
        {
            UpdateNavigationLayout(e.NewSize.Width);
        };
        KeyDown += (_, e) =>
        {
            if (_tour?.IsActive == true && e.Key == Key.Escape)
            {
                _tour.Close();
                e.Handled = true;
                return;
            }
            if (e.Key == Key.F5 && !_busy)
            {
                _ = RefreshGamesAsync();
                e.Handled = true;
            }
            else if (e.Key == Key.Escape && !_busy &&
                FocusManager?.GetFocusedElement() is not TextBox)
            {
                ShowLibrary();
                e.Handled = true;
            }
            else if (!_neuralHubOperationActive && e.KeyModifiers.HasFlag(KeyModifiers.Control))
            {
                Action? page = e.Key switch
                {
                    Key.D1 => ShowLibrary,
                    Key.D2 => ShowInstalledGames,
                    Key.D3 => ShowDoctor,
                    Key.D4 => ShowCompatibility,
                    Key.D5 => ShowSettings,
                    _ => null
                };
                if (page is not null)
                {
                    page();
                    e.Handled = true;
                }
            }
        };
        app.Children.Add(_sideNavigation);
        // Status lives in the header; the content viewport must never sit behind a footer.
        var main = new Grid { RowDefinitions = new RowDefinitions("*") };
        Grid.SetColumn(main, 1);
        // The trailing spacer is real scroll content, not ScrollViewer padding.
        // It guarantees the final controls can scroll well above the window edge.
        // Insets belong to the content, not the scroll viewer: keep the
        // vertical scrollbar at the workspace's right edge.
        const double leftInset = 28, rightInset = 40, scrollbarReserve = 16;
        var scrollBody = new StackPanel
        {
            Spacing = 0,
            Margin = new Thickness(leftInset, 10, rightInset, 12),
        };
        scrollBody.Children.Add(_content);
        scrollBody.Children.Add(new Border { Height = 40, IsHitTestVisible = false });
        _pageScroller = new ScrollViewer
        {
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            Content = scrollBody,
            Padding = new Thickness(0),
        };
        // Constrain the scroll body to the actual viewport so WrapPanel
        // reflows cards instead of arranging them outside the clipped area.
        _pageScroller.SizeChanged += (_, e) =>
        {
            scrollBody.MaxWidth = Math.Max(0, e.NewSize.Width - leftInset - rightInset - scrollbarReserve);
        };
        Grid.SetRow(_pageScroller, 0);
        main.Children.Add(_pageScroller);
        app.Children.Add(main);
        var statusBar = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("*,Auto"),
            Background = SidebarBrush,
            Margin = new Thickness(0),
        };
        _status.Margin = new Thickness(18, 3, 10, 3);
        _status.VerticalAlignment = VerticalAlignment.Center;
        statusBar.Children.Add(_status);
        var runtimeLabel = Text("AMDNR LINUX  •  PROTON", 10, MutedBrush);
        runtimeLabel.Margin = new Thickness(12, 3, 18, 3);
        Grid.SetColumn(runtimeLabel, 1);
        statusBar.Children.Add(runtimeLabel);
        Grid.SetRow(statusBar, 2);
        _shell.Children.Add(statusBar);
        Content = _shell;
        _tour = new OnboardingTour(_shell, PrepareTourStep, ShowLibrary,
            () => _topNavigation?.IsVisible == true, _onboardingPath);
        UpdateNavigationLayout(Width);
        try { _backend = new Backend(); }
        catch (Exception ex) { _status.Text = ex.Message; }
        ShowLibrary();
        Closing += (_, e) =>
        {
            if (!_neuralHubOperationActive) return;
            e.Cancel = true;
            _status.Text = "Wait for NeuralHub to finish before closing the launcher.";
        };
        Closed += (_, _) => { _controller?.Dispose(); _controller = null; };
        Opened += async (_, _) =>
        {
            _controller ??= new JoystickNavigation(action => Dispatcher.UIThread.Post(() => OnControllerAction(action)));
            await LoadLauncherSettingsAsync();
            await RefreshGamesAsync();
            await ShowOnboardingAsync();
        };
    }

    private Task ShowOnboardingAsync(bool replay = false)
    {
        if (_tour is null) return Task.CompletedTask;
        if (!replay && _tour.HasBeenSeen) return Task.CompletedTask;
        _tour.Start();
        return Task.CompletedTask;
    }

    private Control TourNavigation(string section)
    {
        if (_sideNavigation?.IsVisible == true &&
            _navigation.TryGetValue(section, out var sidebar))
            return sidebar;
        if (_horizontalNavigation.TryGetValue(section, out var horizontal))
            return horizontal;
        return (Control?)_gridViewButton ?? _pageScroller;
    }

    private Control PrepareTourStep(int index)
    {
        // Tour visits real launcher pages before anchoring each visible control.
        // Never trigger an install, repair, download, or external configuration.
        switch (index)
        {
            case 0:
                ShowLibrary();
                return TourNavigation("Library");
            case 1:
                ShowLibrary();
                return _gridViewButton ?? TourNavigation("Library");
            case 2:
                ShowLibrary();
                return _librarySearch ?? TourNavigation("Library");
            case 3:
                ShowInstalledGames();
                return TourNavigation("Installed");
            case 4:
                ShowLibrary();
                return TourNavigation("Library");
            case 5:
                ShowDoctor();
                return TourNavigation("Doctor");
            case 6:
                ShowSettings();
                return TourNavigation("Settings");
            default:
                ShowHelp();
                return TourNavigation("Help");
        }
    }

    private bool ReadViewPreference()
    {
        try
        {
            return !File.Exists(_viewStateFile) ||
                File.ReadAllText(_viewStateFile).Trim() != "list";
        }
        catch (IOException) { return true; }
        catch (UnauthorizedAccessException) { return true; }
    }

    private void SaveViewPreference()
    {
        try
        {
            var directory = Path.GetDirectoryName(_viewStateFile)!;
            Directory.CreateDirectory(directory);
            var temp = _viewStateFile + ".tmp";
            File.WriteAllText(temp, _gridView ? "grid\n" : "list\n");
            File.Move(temp, _viewStateFile, overwrite: true);
        }
        catch (IOException) { _status.Text = "View preference couldn't be saved."; }
        catch (UnauthorizedAccessException) { _status.Text = "View preference couldn't be saved."; }
    }

    private void SwitchLibraryView(bool grid)
    {
        if (_neuralHubOperationActive || _gridView == grid) return;
        _gridView = grid;
        SaveViewPreference();
        UpdateNavigationLayout(Bounds.Width > 0 ? Bounds.Width : Width);
        if (_currentSection == "Library" && _selectedGame is null)
            ShowLibrary();
    }

    private void UpdateNavigationLayout(double windowWidth)
    {
        if (_workspace is null || _sideNavigation is null || _topNavigation is null)
            return;
        var horizontal = !_gridView || windowWidth < 860;
        _sideNavigation.IsVisible = !horizontal;
        _topNavigation.IsVisible = horizontal;
        _breadcrumb.IsVisible = !horizontal;
        _workspace.ColumnDefinitions[0].Width = horizontal ? new GridLength(0)
            : new GridLength(windowWidth < 1040 ? 188 : 232);
    }

    private Control BuildTopNavigation()
    {
        var buttons = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Spacing = 5,
            Margin = new Thickness(3, 2),
        };
        AddTopNav(buttons, "Library", ShowLibrary);
        AddTopNav(buttons, "Installed", ShowInstalledGames);
        AddTopNav(buttons, "Doctor", ShowDoctor);
        AddTopNav(buttons, "Compatibility", ShowCompatibility);
        AddTopNav(buttons, "Settings", ShowSettings);
        AddTopNav(buttons, "Help", ShowHelp);
        return new ScrollViewer
        {
            Content = buttons,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
            VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
            VerticalAlignment = VerticalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
    }

    private void AddTopNav(StackPanel panel, string name, Action action)
    {
        var button = Button(NavIcon(name) + "  " + UiLanguage.Translate(name));
        button.Padding = new Thickness(9, 6);
        button.Click += (_, _) => { if (!_neuralHubOperationActive) action(); };
        _horizontalNavigation[name] = button;
        panel.Children.Add(button);
    }

    private void OnControllerAction(JoystickNavigation.Action action)
    {
        if (!IsActive) return;
        if (_tour?.IsActive == true)
        {
            if (action == JoystickNavigation.Action.Confirm) _tour.Next();
            else if (action == JoystickNavigation.Action.Back) _tour.Back();
            return;
        }
        if (action == JoystickNavigation.Action.Back)
        {
            // Gamepad B returns to the library, except while a modal window
            // owns focus; game installations never run on controller input alone.
            if (!_busy) ShowLibrary();
            return;
        }
        var focused = FocusManager?.GetFocusedElement();
        if (action == JoystickNavigation.Action.Confirm)
        {
            if (_busy) return;
            if (focused is Button button && button.IsEnabled)
                button.RaiseEvent(new RoutedEventArgs(Avalonia.Controls.Button.ClickEvent));
            else if (focused is ComboBox combo && combo.IsEnabled)
                combo.IsDropDownOpen = !combo.IsDropDownOpen;
            else if (focused is CheckBox checkbox && checkbox.IsEnabled)
                checkbox.IsChecked = !(checkbox.IsChecked ?? false);
            else if (focused is TextBox textbox && textbox.IsEnabled)
                textbox.Focus();
            return;
        }
        // Keyboard Tab order is a stable fallback for joystick layouts on
        // Avalonia 11.3.8, whose focus manager lacks spatial navigation.
        // Only visible, enabled, focusable controls can be selected.
        var candidates = this.GetVisualDescendants().OfType<Control>()
            .Where(control => control.Focusable && control.IsVisible && control.IsEnabled)
            .ToList();
        if (candidates.Count == 0) return;
        var index = candidates.FindIndex(control => ReferenceEquals(control, focused));
        var backwards = action is JoystickNavigation.Action.Up or JoystickNavigation.Action.Left;
        var next = index < 0 ? 0
            : (index + (backwards ? candidates.Count - 1 : 1)) % candidates.Count;
        candidates[next].Focus();
        // Keep focused controls visible when using a gamepad on long pages.
        candidates[next].BringIntoView();
    }

    private static IBrush Brush(string hex) => new SolidColorBrush(Color.Parse(hex));

    private static TextBlock Text(string text, double size = 14, IBrush? color = null,
        FontWeight? weight = null)
        => new()
        {
            Text = text,
            FontSize = size,
            Foreground = color ?? ForegroundBrush,
            FontWeight = weight ?? FontWeight.Normal,
            TextWrapping = TextWrapping.Wrap,
            VerticalAlignment = VerticalAlignment.Center,
        };

    private static Border Panel(Control child, Thickness? padding = null)
        => new()
        {
            Background = SurfaceBrush,
            BorderBrush = LineBrush,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(9),
            Padding = padding ?? new Thickness(18),
            Child = child,
        };

    private static Button Button(string label, bool primary = false)
    {
        var control = new Button
        {
            Content = UiLanguage.TranslateButton(label),
            Padding = new Thickness(18, 10),
            Background = primary ? AccentBrush : SurfaceBrush,
            Foreground = ForegroundBrush,
            BorderBrush = primary ? AccentBrush : LineBrush,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(7),
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        control.GotFocus += (_, _) =>
        {
            control.BorderBrush = ForegroundBrush;
            control.BorderThickness = new Thickness(2);
        };
        control.LostFocus += (_, _) =>
        {
            control.BorderBrush = control.Background == AccentDarkBrush
                ? AccentBrush : (primary ? AccentBrush : LineBrush);
            control.BorderThickness = new Thickness(1);
        };
        return control;
    }

    private static string NavIcon(string name) => name switch
    {
        "Library" => "▦",
        "Installed" => "✓",
        "Doctor" => "✚",
        "Compatibility" => "◈",
        "Settings" => "⚙",
        "Help" => "?",
        _ => "·",
    };

    private static string NavLabel(string name) =>
        NavIcon(name) + "   " + UiLanguage.Translate(name).ToUpperInvariant();

    private Control BuildSidebar()
    {
        var stack = new StackPanel { Spacing = 6, Margin = new Thickness(10, 17) };
        stack.Children.Add(Text("WORKSPACE", 10, MutedBrush, FontWeight.Bold));
        stack.Children.Add(new Border { Height = 6 });
        AddNav(stack, "Library", ShowLibrary);
        AddNav(stack, "Installed", ShowInstalledGames);
        AddNav(stack, "Doctor", ShowDoctor);
        stack.Children.Add(new Border { Height = 18 });
        stack.Children.Add(Text("SYSTEM", 10, MutedBrush, FontWeight.Bold));
        stack.Children.Add(new Border { Height = 4 });
        AddNav(stack, "Compatibility", ShowCompatibility);
        AddNav(stack, "Settings", ShowSettings);
        AddNav(stack, "Help", ShowHelp);
        stack.Children.Add(new Border { Height = 24 });
        stack.Children.Add(new Border
        {
            BorderBrush = LineBrush,
            BorderThickness = new Thickness(0, 1, 0, 0),
            Height = 15,
        });
        stack.Children.Add(Text("DEFAULT RUNTIME", 10, MutedBrush, FontWeight.Bold));
        stack.Children.Add(Text("AMDNR / OptiScaler", 12, ForegroundBrush));
        stack.Children.Add(Text("Linux + Proton · Setup is always reviewed",
            11, MutedBrush));
        return new Border
        {
            Background = SidebarBrush,
            BorderBrush = LineBrush,
            BorderThickness = new Thickness(0, 0, 1, 0),
            Child = new ScrollViewer
            {
                Content = stack,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            },
        };
    }

    private void AddNav(StackPanel stack, string name, Action action)
    {
        var button = new Button
        {
            Content = NavLabel(name),
            HorizontalContentAlignment = HorizontalAlignment.Left,
            HorizontalAlignment = HorizontalAlignment.Stretch,
            Padding = new Thickness(12, 12),
            Background = Brushes.Transparent,
            Foreground = ForegroundBrush,
            BorderBrush = Brushes.Transparent,
            BorderThickness = new Thickness(2, 0, 0, 0),
            CornerRadius = new CornerRadius(6),
        };
        button.Click += (_, _) => { if (!_neuralHubOperationActive) { action(); Highlight(name); } };
        stack.Children.Add(button);
        _navigation[name] = button;
    }

    private void ApplyLanguage()
    {
        foreach (var (name, button) in _navigation)
            button.Content = NavLabel(name);
        foreach (var (name, button) in _horizontalNavigation)
            button.Content = NavIcon(name) + "  " + UiLanguage.Translate(name);
        if (_gridViewButton is not null)
            _gridViewButton.Content = "▦ " + UiLanguage.Translate("Grid");
        if (_listViewButton is not null)
            _listViewButton.Content = "☰ " + UiLanguage.Translate("List");
        if (_refreshButton is not null)
            _refreshButton.Content = "↻  " + UiLanguage.Translate("Refresh");
        if (_currentSection == "Settings") ShowSettings();
        else if (_currentSection == "Library")
        {
            if (_selectedGame is not null) ShowGameDetails();
            else ShowLibrary();
        }
        else if (_currentSection == "Help") ShowHelp();
        else _status.Text = UiLanguage.Current == "pl"
            ? "Język zmieniony. Otwórz ponownie bieżącą stronę, aby odświeżyć etykiety."
            : "Language changed. Reopen this page to refresh labels.";
    }

    private void Highlight(string selected)
    {
        foreach (var (name, button) in _navigation)
        {
            button.Background = name == selected ? AccentDarkBrush : Brushes.Transparent;
            button.Foreground = name == selected ? ForegroundBrush : MutedBrush;
            button.BorderBrush = name == selected ? AccentBrush : Brushes.Transparent;
        }
        foreach (var (name, button) in _horizontalNavigation)
        {
            button.Background = name == selected ? AccentDarkBrush : SurfaceBrush;
            button.Foreground = name == selected ? ForegroundBrush : MutedBrush;
            button.BorderBrush = name == selected ? AccentBrush : LineBrush;
        }
    }

    private Control BuildHeader()
    {
        // The global toolbar matches the reference launcher hierarchy:
        // brand at left, current workspace, compact mode/actions at right.
        var header = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("88,*,Auto"),
            Background = BackgroundBrush,
            ColumnSpacing = 10,
            Margin = new Thickness(15, 5, 15, 4),
        };
        var logo = new StackPanel { Spacing = -5, VerticalAlignment = VerticalAlignment.Center };
        logo.Children.Add(Text("AMD", 16, ForegroundBrush, FontWeight.Bold));
        logo.Children.Add(Text("NR", 21, AccentBrush, FontWeight.Bold));
        header.Children.Add(logo);
        _breadcrumb.FontSize = 12;
        _breadcrumb.Foreground = MutedBrush;
        _breadcrumb.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(_breadcrumb, 1);
        header.Children.Add(_breadcrumb);
        var topNavigation = _topNavigation
            ?? throw new InvalidOperationException("Top navigation must be initialized before the header.");
        Grid.SetColumn(topNavigation, 1);
        header.Children.Add(topNavigation);
        _status.FontSize = 11;
        _status.MaxLines = 1;
        _status.TextTrimming = TextTrimming.CharacterEllipsis;

        var headerActions = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Spacing = 5,
            VerticalAlignment = VerticalAlignment.Center,
        };
        var gridView = Button("▦ " + UiLanguage.Translate("Grid"));
        var listView = Button("☰ " + UiLanguage.Translate("List"));
        _gridViewButton = gridView;
        _listViewButton = listView;
        gridView.Padding = new Thickness(10, 6);
        listView.Padding = new Thickness(10, 6);
        gridView.Click += (_, _) => SwitchLibraryView(true);
        listView.Click += (_, _) => SwitchLibraryView(false);
        void SetViewColors()
        {
            gridView.Background = _gridView ? AccentBrush : SurfaceBrush;
            listView.Background = !_gridView ? AccentBrush : SurfaceBrush;
        }
        SetViewColors();
        gridView.Click += (_, _) => SetViewColors();
        listView.Click += (_, _) => SetViewColors();
        headerActions.Children.Add(gridView);
        headerActions.Children.Add(listView);
        var refresh = Button("↻", false);
        _refreshButton = refresh;
        refresh.Padding = new Thickness(12, 6);
        refresh.Click += async (_, _) =>
        {
            if (_busy) return;
            _selectedGame = null;
            await RefreshGamesAsync();
        };
        headerActions.Children.Add(refresh);
        Grid.SetColumn(headerActions, 2);
        header.Children.Add(headerActions);
        return new Border
        {
            Background = BackgroundBrush,
            BorderBrush = LineBrush,
            BorderThickness = new Thickness(0, 0, 0, 1),
            Child = header,
        };
    }

    private void Clear(string section)
    {
        _content.Children.Clear();
        _currentSection = section;
        _breadcrumb.Text = "AMDNR  /  " + UiLanguage.Translate(section);
        Highlight(section);
        // Navigation returns to the beginning of the new page; user-sized
        // window dimensions are intentionally unchanged.
        _pageScroller.Offset = new Vector(0, 0);
    }

    private void ShowHelp()
    {
        Clear("Help");
        bool polish = UiLanguage.Current == "pl";
        _content.Children.Add(Text(UiLanguage.Translate("Help") + " / FAQ",
            29, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text(polish
            ? "Porady dotyczące instalacji AMDNR i Protona. Ta strona nie instaluje sterowników ani nie zmienia opcji Steam."
            : "Practical guidance for AMDNR installation and Proton troubleshooting. This page does not install drivers or change Steam options.",
            14, MutedBrush));

        void Question(string enTitle, string enAnswer, string plTitle, string plAnswer)
        {
            var stack = new StackPanel { Spacing = 8 };
            stack.Children.Add(Text(polish ? plTitle : enTitle, 17, ForegroundBrush, FontWeight.SemiBold));
            stack.Children.Add(Text(polish ? plAnswer : enAnswer, 13, MutedBrush));
            _content.Children.Add(Panel(stack));
        }

        Question("How do I install AMDNR safely?",
            "Select a game in Library, confirm its Windows executable and choose Install. Review the official release ZIP and proxy DLL; downloads are checked and backups saved. Steam launch options remain under your control.",
            "Jak bezpiecznie zainstalować AMDNR?",
            "Wybierz grę w Bibliotece, potwierdź plik Windows .exe i przejdź do Instalacji. Sprawdź oficjalny ZIP i bibliotekę proxy DLL. Launcher weryfikuje pobierane pliki i tworzy kopie zapasowe. Opcje Steam zmieniasz samodzielnie.");
        Question("Why does AMDNR not appear in my game?",
            "Check the Windows build under Proton, the correct executable and proxy DLL alias. Copy the suggested WINEDLLOVERRIDES into Steam launch options only if appropriate. Doctor explains possible errors.",
            "Dlaczego AMDNR nie pojawia się w grze?",
            "Sprawdź wersję Windows uruchamianą przez Proton, prawidłowy plik .exe i nazwę proxy DLL. W razie potrzeby samodzielnie skopiuj proponowane WINEDLLOVERRIDES do opcji Steam. Diagnostyka pomoże znaleźć błąd.");
        Question("What about lmxxf and Daniel?",
            "lmxxf has community reports of neural rendering on compatible AMD GPUs and Proton versions; results vary. Game Setup lists the available Daniel strategies. The launcher can verify prepared and managed files, not that the game renders neural frames.",
            "Co z lmxxf i Danielem?",
            "Użytkownicy zgłaszają działanie lmxxf na zgodnych GPU AMD i wersjach Protona; wyniki są różne. Konfiguracja gry pokazuje dostępne strategie Daniel. Launcher może zweryfikować przygotowane pliki i instalację, ale nie renderowanie neuronowe w grze.");
        Question("How do I recover or remove an installation?",
            "Installed and Doctor check tracked files. Recovery/Repair protects earlier files and refuses uncertain changes. Managed uninstall restores backups. Do not remove recovery journals by hand.",
            "Jak naprawić lub usunąć instalację?",
            "Zainstalowane i Diagnostyka sprawdzają pliki. Naprawa i odzyskiwanie chronią wcześniejsze pliki oraz odmawiają niepewnych zmian. Bezpieczne odinstalowanie przywraca kopie zapasowe. Nie usuwaj ręcznie dzienników odzyskiwania.");
        Question("Why can't the AppImage start?",
            "Mark the AppImage executable. On systems without FUSE use --appimage-extract-and-run. Linux desktop libraries and GPU drivers are still required; .NET and Python are bundled.",
            "Dlaczego AppImage nie uruchamia się?",
            "Ustaw AppImage jako plik wykonywalny. Bez FUSE użyj --appimage-extract-and-run. Nadal potrzebne są biblioteki pulpitu Linux i sterowniki GPU; .NET i Python są dołączone.");
        Question("What belongs in a bug report?",
            "Include distro, desktop session, GPU, Proton version, game, steps and a redacted Doctor support report. Check it before sharing; never publish credentials or private game files.",
            "Co zamieścić w zgłoszeniu błędu?",
            "Podaj dystrybucję, środowisko graficzne, GPU, wersję Protona, grę, kroki odtworzenia i zanonimizowany raport Diagnostyki. Sprawdź raport przed wysłaniem. Nie publikuj haseł ani prywatnych plików.");
        var actions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        var doctor = Button(UiLanguage.Translate("Doctor").ToUpperInvariant(), true);
        doctor.Click += (_, _) => ShowDoctor();
        actions.Children.Add(doctor);
        var introduction = Button(UiLanguage.Translate("Replay introduction").ToUpperInvariant());
        introduction.Click += async (_, _) => await ShowOnboardingAsync(replay: true);
        actions.Children.Add(introduction);
        var credits = Button("COMMUNITY RESEARCH / CREDITS");
        credits.Click += (_, _) =>
        {
            try
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = "https://github.com/hassanm0301/AMDNR-Linux",
                    UseShellExecute = true,
                });
            }
            catch (Exception ex) { _status.Text = "Could not open credits: " + ex.Message; }
        };
        actions.Children.Add(credits);
        _content.Children.Add(actions);
    }

    private async void ShowInstalledGames()
    {
        Clear("Installed");
        _content.Children.Add(Text("Installed Games", 30, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text("Manage AMDNR installations from your saved game library. " +
            "This view reads only recorded installation metadata; it never scans or hashes game files.",
            14, MutedBrush));

        var results = new StackPanel { Spacing = 12 };
        results.Children.Add(Text("Checking saved installation records…", 14, MutedBrush));
        _content.Children.Add(results);
        if (_backend is null)
        {
            results.Children.Clear();
            results.Children.Add(Text("Linux backend is unavailable.", 14, MutedBrush));
            return;
        }
        try
        {
            var installed = await _backend.InstalledGamesAsync();
            if (_currentSection != "Installed") return;
            results.Children.Clear();
            var valid = installed.Count(item => item.Status == "recorded");
            var invalid = installed.Count - valid;
            results.Children.Add(Text(
                $"{valid} recorded installation{(valid == 1 ? "" : "s")}" +
                (invalid > 0 ? $"  ·  {invalid} record{(invalid == 1 ? "" : "s")} need attention" : ""),
                15, AccentBrush, FontWeight.SemiBold));
            var healthTools = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
            var verifyAll = Button("VERIFY ALL INSTALLED FILES", true);
            verifyAll.IsEnabled = installed.Any(item => item.Status == "recorded");
            var healthResults = new StackPanel { Spacing = 8 };
            verifyAll.Click += async (_, _) =>
            {
                if (_backend is null || _busy) return;
                _busy = true;
                verifyAll.IsEnabled = false;
                _status.Text = "Verifying tracked AMDNR files and backups…";
                healthResults.Children.Clear();
                try
                {
                    var healthy = 0;
                    var attention = 0;
                    foreach (var game in installed)
                    {
                        if (game.Status != "recorded") continue;
                        var report = await _backend.InstallationAsync(game.Executable);
                        if (_currentSection != "Installed") return;
                        var good = report.Status is "healthy" or "community_managed";
                        if (good) healthy++; else attention++;
                        healthResults.Children.Add(Text(
                            (good ? "✓  " : "!  ") + game.Name + " · " +
                            report.Status + (report.Status == "invalid_record"
                                ? ": " + report.Error
                                : $" · {report.Verified}/{report.Files} verified, " +
                                  $"{report.Missing} missing, {report.Modified} modified, " +
                                  $"{report.BackupsMissing} missing backups"),
                            13, good ? AccentBrush : ForegroundBrush));
                    }
                    _status.Text = $"Verified {healthy + attention} installations: " +
                        $"{healthy} healthy, {attention} need attention.";
                }
                catch (Exception ex) { _status.Text = "Verification stopped: " + ex.Message; }
                finally { _busy = false; verifyAll.IsEnabled = true; }
            };
            healthTools.Children.Add(verifyAll);
            results.Children.Add(healthTools);
            results.Children.Add(healthResults);
            var releaseTools = new StackPanel { Spacing = 9 };
            releaseTools.Children.Add(Text("RELEASE / UPDATE MANAGEMENT",
                12, AccentBrush, FontWeight.Bold));
            releaseTools.Children.Add(Text("Compare recorded archive names with published builds. " +
                "Download a verified ZIP to prepare a manual update. No live game files are " +
                "replaced automatically.", 12, MutedBrush));
            var builds = new ComboBox
            {
                MinWidth = 350, MaxWidth = 720,
                PlaceholderText = "Check upstream releases",
                HorizontalAlignment = HorizontalAlignment.Left,
            };
            var compareText = Text("No release check performed.", 13, MutedBrush);
            var check = Button("CHECK AVAILABLE VERSIONS");
            check.Click += async (_, _) =>
            {
                if (_backend is null || _busy) return;
                _busy = true;
                check.IsEnabled = false;
                try
                {
                    var candidates = await _backend.ReleasesAsync();
                    var visible = _launcherSettings?.ShowPrereleases == true
                        ? candidates : candidates.Where(x => !x.Prerelease).ToList();
                    if (_currentSection != "Installed") return;
                    builds.ItemsSource = visible;
                    builds.SelectedIndex = visible.Count > 0 ? 0 : -1;
                    if (visible.Count == 0)
                    {
                        compareText.Text = "No releases available.";
                    }
                    else
                    {
                        var latest = visible[0];
                        var matching = installed.Count(game =>
                            string.Equals(Path.GetFileName(game.SourceArchive ?? ""),
                                latest.Asset, StringComparison.OrdinalIgnoreCase));
                        compareText.Text = $"Latest listed package: {latest.Tag} / {latest.Asset}. " +
                            $"{matching} of {installed.Count} indexed installation records " +
                            "match this archive name. Other records may be older, custom " +
                            "or unknown; no automatic upgrade is performed.";
                    }
                    _status.Text = $"Loaded {visible.Count} published releases.";
                }
                catch (Exception ex) { _status.Text = "Version lookup failed: " + ex.Message; }
                finally { _busy = false; check.IsEnabled = true; }
            };
            releaseTools.Children.Add(check);
            releaseTools.Children.Add(builds);
            releaseTools.Children.Add(compareText);
            var fetch = Button("DOWNLOAD VERIFIED BUILD");
            fetch.Click += async (_, _) =>
            {
                if (_backend is null || _busy || builds.SelectedItem is not ReleaseEntry chosen)
                    return;
                _busy = true;
                fetch.IsEnabled = false;
                try
                {
                    var (exit, result) = await _backend.RunAsync(new[]
                    {
                        "--download-release", chosen.Tag, "--release-asset", chosen.Asset
                    });
                    if (exit != 0) throw new InvalidOperationException(result);
                    var path = result.Trim();
                    if (!File.Exists(path)) throw new IOException("Downloaded archive is missing");
                    _archive = path;
                    _status.Text = "Verified " + chosen.Asset +
                        ". Open a game in Library to manage installation.";
                    compareText.Text = "Verified archive prepared: " + path;
                }
                catch (Exception ex) { _status.Text = "Release download failed: " + ex.Message; }
                finally { _busy = false; fetch.IsEnabled = true; }
            };
            releaseTools.Children.Add(fetch);
            var manageVersions = Button("OPEN GAME SETUP");
            manageVersions.Click += (_, _) => ShowLibrary();
            releaseTools.Children.Add(manageVersions);
            releaseTools.Children.Add(Text("For a recorded installation, use Verify first. " +
                "The installer requires an explicit uninstall/restore before a new package; " +
                "there is no automatic update or rollback.", 12, MutedBrush));
            results.Children.Add(Panel(releaseTools));
            if (installed.Count == 0)
            {
                var empty = new StackPanel { Spacing = 10 };
                empty.Children.Add(Text("No indexed AMDNR installations found",
                    19, ForegroundBrush, FontWeight.SemiBold));
                empty.Children.Add(Text("Install AMDNR into a game with a remembered Windows " +
                    "executable to see its record here. Previously installed games without " +
                    "a selected executable may need to be opened or rescanned once.",
                    13, MutedBrush));
                var library = Button("OPEN LIBRARY", true);
                library.Click += (_, _) => ShowLibrary();
                empty.Children.Add(library);
                results.Children.Add(Panel(empty));
                return;
            }
            foreach (var item in installed)
            {
                var entry = item;
                var details = new StackPanel { Spacing = 8 };
                details.Children.Add(Text(entry.Name, 20, ForegroundBrush, FontWeight.SemiBold));
                details.Children.Add(Text(entry.Status == "recorded"
                    ? "✓  Installation record found · file integrity not verified"
                    : "!  Installation record is invalid or unreadable",
                    13, entry.Status == "recorded" ? AccentBrush : MutedBrush,
                    FontWeight.SemiBold));
                details.Children.Add(Text("Game executable: " +
                    Path.GetFileName(entry.Executable), 13, ForegroundBrush));
                if (entry.RecordKind == "neuralhub")
                    details.Children.Add(Text("Managed NeuralHub " + (entry.Runtime ?? "(version unknown)"), 13));
                if (entry.Status == "recorded")
                {
                    details.Children.Add(Text("Proxy DLL: " + entry.Alias +
                        $"  ·  Tracked files: {entry.TrackedFiles}", 13, MutedBrush));
                    if (!string.IsNullOrEmpty(entry.SourceArchive))
                        details.Children.Add(Text("Source: " +
                            Path.GetFileName(entry.SourceArchive), 12, MutedBrush));
                }
                var actions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
                var manage = Button("OPEN GAME", true);
                var game = _games.FirstOrDefault(g =>
                    string.Equals(Path.GetFullPath(g.Folder),
                        Path.GetFullPath(entry.Folder), StringComparison.Ordinal));
                manage.IsEnabled = game is not null;
                manage.Click += (_, _) =>
                {
                    if (game is not null) SelectGame(game);
                };
                actions.Children.Add(manage);
                var manageInstall = Button(entry.RecordKind == "neuralhub" ? "MANAGE NEURALHUB" : "MANAGE / RESTORE");
                manageInstall.Click += (_, _) =>
                {
                    if (_busy) return;
                    _exe = entry.Executable;
                    _selectedGame = game ?? new GameEntry(entry.Name, entry.Folder, null, entry.Custom);
                    _selectedFolder = entry.Folder;
                    _exeCandidates = Array.Empty<ExecutableEntry>();
                    _nativeExecutables = Array.Empty<string>();
                    _exeScanReason = "";
                    _steamPreferredExe = null;
                    _steamLaunchReason = null;
                    _steamMissingWindows = Array.Empty<string>();
                    _steamUserOptions = null;
                    _exeScanPartial = false;
                    _showAlternativeExecutables = false;
                    ShowGameDetails();
                };
                actions.Children.Add(manageInstall);
                var oneResult = Text("", 12, MutedBrush);
                var verifyOne = Button("VERIFY FILES");
                verifyOne.Click += async (_, _) =>
                {
                    if (_busy || _backend is null) return;
                    _busy = true;
                    verifyOne.IsEnabled = false;
                    oneResult.Text = "Verifying tracked files…";
                    try
                    {
                        var report = await _backend.InstallationAsync(entry.Executable);
                        oneResult.Text = report.Status is "healthy" or "community_managed"
                            ? $"✓  {report.Verified}/{report.Files} tracked files verified; in-game rendering not checked"
                            : $"!  {report.Status} · {report.Missing} missing · " +
                                $"{report.Modified} modified · " +
                                $"{report.BackupsMissing} missing backups";
                        _status.Text = "Verification complete for " + entry.Name;
                    }
                    catch (Exception ex) { oneResult.Text = "Verification failed: " + ex.Message; }
                    finally { _busy = false; verifyOne.IsEnabled = true; }
                };
                actions.Children.Add(verifyOne);
                var folder = Button("OPEN FOLDER");
                folder.Click += (_, _) => OpenGameFolder(entry.Folder);
                actions.Children.Add(folder);
                details.Children.Add(actions);
                details.Children.Add(oneResult);
                results.Children.Add(Panel(details));
            }
            results.Children.Add(Text("This is an inventory of installation records, not a " +
                "compatibility or file-integrity verdict. Open a game and run Doctor / " +
                "Verify Installed Files to check its installation.", 12, MutedBrush));
        }
        catch (Exception ex)
        {
            if (_currentSection != "Installed") return;
            results.Children.Clear();
            results.Children.Add(Text("Could not read installed games: " + ex.Message,
                13, MutedBrush));
        }
    }

    private void ShowLibrary()
    {
        Clear("Library");
        _content.Children.Add(Text(UiLanguage.Translate("Your library").ToUpperInvariant(),
            27, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text(
            $"{_games.Count} games in library  ·  Steam / Heroic / Lutris / Custom",
            12, MutedBrush));
        var libraryTabs = new WrapPanel { ItemSpacing = 6, LineSpacing = 7 };
        void AddLibraryTab(string key, string display)
        {
            var tab = Button(display, _auditFilter == key);
            tab.Padding = new Thickness(12, 6);
            tab.Click += (_, _) =>
            {
                _auditFilter = key;
                ShowLibrary();
            };
            libraryTabs.Children.Add(tab);
        }
        AddLibraryTab("All games", UiLanguage.Translate("All games"));
        AddLibraryTab("AMDNR recorded", UiLanguage.Translate("Installed"));
        AddLibraryTab("Windows ready", UiLanguage.Translate("Windows ready"));
        _content.Children.Add(libraryTabs);

        var toolbar = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto,Auto"), ColumnSpacing = 12 };
        _librarySearch = new TextBox
        {
            Text = _libraryQuery,
            Watermark = UiLanguage.Translate("Search your games…"),
            Background = SurfaceBrush,
            Foreground = ForegroundBrush,
            MinHeight = 42,
        };
        _librarySearch.TextChanged += (_, _) =>
        {
            _libraryQuery = _librarySearch.Text ?? "";
            RenderLibraryResults();
        };
        toolbar.Children.Add(_librarySearch);
        var missing = Button(UiLanguage.Translate(_missingArtOnly ? "Show all" : "Missing art").ToUpperInvariant());
        missing.Click += (_, _) =>
        {
            _missingArtOnly = !_missingArtOnly;
            ShowLibrary();
        };
        Grid.SetColumn(missing, 1);
        toolbar.Children.Add(missing);
        var manual = Button("+  " + UiLanguage.Translate("Add manually"));
        manual.Click += (_, _) => ShowAddCustomGame();
        Grid.SetColumn(manual, 2);
        toolbar.Children.Add(manual);
        _content.Children.Add(toolbar);

        var auditBar = new StackPanel { Spacing = 10 };
        auditBar.Children.Add(Text("GAME READINESS  /  LIBRARY AUDIT", 12, AccentBrush, FontWeight.Bold));
        auditBar.Children.Add(Text("Results are saved across restarts. Refresh updates the game list without reanalyzing; " +
            "only Analyze / Rescan Library rebuilds this snapshot. AMDNR records do not verify file integrity.",
            12, MutedBrush));
        var auditControls = new WrapPanel { Orientation = Orientation.Horizontal, ItemSpacing = 10,
            LineSpacing = 8 };
        var auditButton = Button(UiLanguage.Translate(_libraryAudit.Count > 0
            ? "Rescan library" : "Analyze library").ToUpperInvariant(), true);
        auditButton.Click += async (_, _) => await AuditLibraryAsync(auditButton);
        auditControls.Children.Add(auditButton);
        var filters = new ComboBox
        {
            ItemsSource = new[] { "All games", "Windows ready", "Native Linux",
                "Needs attention", "AMDNR recorded" }.Select(UiLanguage.Translate).ToArray(),
            SelectedItem = UiLanguage.Translate(_auditFilter),
            MinWidth = 200,
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        filters.SelectionChanged += (_, _) =>
        {
            var localized = filters.SelectedItem?.ToString() ?? UiLanguage.Translate("All games");
            _auditFilter = new[] { "All games", "Windows ready", "Native Linux",
                "Needs attention", "AMDNR recorded" }
                .FirstOrDefault(key => UiLanguage.Translate(key) == localized) ?? "All games";
            RenderLibraryResults();
        };
        auditControls.Children.Add(filters);
        auditBar.Children.Add(auditControls);
        _content.Children.Add(new Expander
        {
            Header = "LIBRARY HEALTH  /  AUDIT AND READINESS FILTERS",
            IsExpanded = false,
            Background = SurfaceBrush,
            Content = Panel(auditBar, new Thickness(13)),
        });

        _libraryResults = new StackPanel { Spacing = 12 };
        _content.Children.Add(_libraryResults);
        RenderLibraryResults();
    }

    private void ShowAddCustomGame()
    {
        Clear("Library");
        _content.Children.Add(Text("Add custom game", 27, ForegroundBrush, FontWeight.Bold));
        var form = new StackPanel { Spacing = 12 };
        form.Children.Add(Text("DISPLAY NAME (OPTIONAL)", 11, AccentBrush, FontWeight.Bold));
        var nameBox = new TextBox { Watermark = "Defaults to folder name" };
        form.Children.Add(nameBox);
        form.Children.Add(Text("GAME INSTALLATION FOLDER", 11, AccentBrush, FontWeight.Bold));
        var folderBox = new TextBox { Watermark = "/path/to/your/game" };
        form.Children.Add(folderBox);
        var browse = Button("BROWSE GAME FOLDER");
        browse.Click += async (_, _) =>
        {
            var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions
            {
                Title = "Choose custom game installation folder", AllowMultiple = false,
            });
            var chosen = folders.FirstOrDefault()?.TryGetLocalPath();
            if (chosen is not null)
            {
                folderBox.Text = chosen;
                if (string.IsNullOrWhiteSpace(nameBox.Text))
                    nameBox.Text = Path.GetFileName(chosen.TrimEnd(Path.DirectorySeparatorChar));
            }
        };
        form.Children.Add(browse);
        form.Children.Add(Text("OPTIONAL WINDOWS EXECUTABLE", 11, AccentBrush, FontWeight.Bold));
        var exeBox = new TextBox { Watermark = "Select a .exe if known; otherwise leave blank" };
        form.Children.Add(exeBox);
        var browseExe = Button("BROWSE EXE");
        browseExe.Click += async (_, _) =>
        {
            var picked = await PickFileAsync("Choose game executable",
                new FilePickerFileType("Windows executable") { Patterns = new[] { "*.exe" } });
            if (picked is not null)
            {
                exeBox.Text = picked;
                if (string.IsNullOrWhiteSpace(folderBox.Text))
                    folderBox.Text = Path.GetDirectoryName(picked);
                if (string.IsNullOrWhiteSpace(nameBox.Text))
                    nameBox.Text = Path.GetFileNameWithoutExtension(picked);
            }
        };
        form.Children.Add(browseExe);
        form.Children.Add(Text("The launcher will scan this folder for Windows executables. " +
            "This does not modify the selected game.", 12, MutedBrush));
        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 10 };
        var save = Button("SAVE TO LIBRARY", true);
        save.Click += async (_, _) =>
        {
            if (_backend is null || _busy) return;
            var folder = folderBox.Text?.Trim() ?? "";
            if (!Directory.Exists(folder))
            {
                _status.Text = "Choose an existing game folder first.";
                return;
            }
            var chosenExe = exeBox.Text?.Trim() ?? "";
            if (chosenExe.Length > 0 && (!File.Exists(chosenExe) ||
                !chosenExe.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ||
                !Path.GetFullPath(chosenExe).StartsWith(
                    Path.GetFullPath(folder).TrimEnd(Path.DirectorySeparatorChar) +
                    Path.DirectorySeparatorChar, StringComparison.Ordinal)))
            {
                _status.Text = "Choose a Windows .exe inside the selected game folder.";
                return;
            }
            if (_games.Any(g => string.Equals(Path.GetFullPath(g.Folder),
                Path.GetFullPath(folder), StringComparison.Ordinal)))
            {
                _status.Text = "This folder is already in your Library.";
                return;
            }
            _busy = true;
            save.IsEnabled = false;
            try
            {
                await _backend.AddCustomGameAsync(folder, nameBox.Text ?? "");
                string preferenceWarning = "";
                if (chosenExe.Length > 0)
                {
                    try { await _backend.RememberExecutableAsync(folder, chosenExe); }
                    catch (Exception ex) { preferenceWarning = " Executable preference was not saved: " + ex.Message; }
                }
                await ReloadGamesAsync();
                ShowLibrary();
                _status.Text = "Custom game saved to your library." + preferenceWarning;
            }
            catch (Exception ex) { _status.Text = "Could not add game: " + ex.Message; }
            finally { _busy = false; save.IsEnabled = true; }
        };
        actions.Children.Add(save);
        var cancel = Button("CANCEL");
        cancel.Click += (_, _) => ShowLibrary();
        actions.Children.Add(cancel);
        form.Children.Add(actions);
        _content.Children.Add(Panel(form));
    }

    private void ShowEditCustomGame(GameEntry game)
    {
        if (!game.Custom) return;
        Clear("Library");
        _content.Children.Add(Text("Edit custom game", 27, ForegroundBrush, FontWeight.Bold));
        var form = new StackPanel { Spacing = 12 };
        form.Children.Add(Text("DISPLAY NAME", 11, AccentBrush, FontWeight.Bold));
        var nameBox = new TextBox { Text = game.Name };
        form.Children.Add(nameBox);
        form.Children.Add(Text("Installation folder: " + game.Folder, 13, MutedBrush));
        var save = Button("SAVE NAME", true);
        save.Click += async (_, _) =>
        {
            if (_backend is null || _busy) return;
            try
            {
                await _backend.RenameCustomGameAsync(game.Folder, nameBox.Text ?? "");
                await ReloadGamesAsync();
                _selectedGame = _games.FirstOrDefault(g => g.Custom && g.Folder == game.Folder);
                ShowLibrary();
                _status.Text = "Custom game renamed.";
            }
            catch (Exception ex) { _status.Text = "Rename failed: " + ex.Message; }
        };
        form.Children.Add(save);
        var remove = Button("REMOVE FROM LIBRARY");
        remove.Click += (_, _) =>
        {
            remove.IsEnabled = false;
            var confirm = Button("CONFIRM REMOVAL (GAME FILES UNTOUCHED)", true);
            confirm.Click += async (_, _) =>
            {
                if (_backend is null || _busy) return;
                _busy = true;
                try
                {
                    await _backend.RemoveCustomGameAsync(game.Folder);
                    _selectedGame = null;
                    _exe = null;
                    await ReloadGamesAsync();
                    ShowLibrary();
                    _status.Text = "Custom entry removed; no game files were changed.";
                }
                catch (Exception ex) { _status.Text = "Removal failed: " + ex.Message; }
                finally { _busy = false; }
            };
            form.Children.Add(confirm);
        };
        form.Children.Add(remove);
        var back = Button("BACK");
        back.Click += (_, _) => ShowGameDetails();
        form.Children.Add(back);
        _content.Children.Add(Panel(form));
    }

    private async Task AuditLibraryAsync(Button trigger)
    {
        if (_busy || _backend is null) return;
        _busy = true;
        trigger.IsEnabled = false;
        trigger.Content = "ANALYZING LIBRARY…";
        _status.Text = "Auditing installed game executables (read-only)…";
        try
        {
            var entries = await _backend.AuditLibraryAsync();
            _libraryAudit.Clear();
            foreach (var item in entries)
            {
                var folder = Path.GetFullPath(item.Folder);
                _libraryAudit[folder] = item;
                if (item.Executable is not null && File.Exists(item.Executable))
                    _indexedExecutables[folder] = item.Executable;
                else
                    _indexedExecutables.Remove(folder);
            }
            _status.Text = $"Analyzed {entries.Count} games · " +
                $"{entries.Count(e => e.Status == "windows_ready")} Windows ready · " +
                $"{entries.Count(e => e.Status == "native_linux")} native Linux · " +
                $"{entries.Count(e => e.InstalledRecord)} AMDNR records.";
            RenderLibraryResults();
            trigger.Content = "RESCAN LIBRARY";
        }
        catch (Exception ex)
        {
            _status.Text = "Library audit failed: " + ex.Message;
            trigger.Content = _libraryAudit.Count > 0 ? "RESCAN LIBRARY" : "ANALYZE LIBRARY";
        }
        finally { _busy = false; trigger.IsEnabled = true; }
    }

    private bool MatchesAuditFilter(GameEntry game)
    {
        if (_auditFilter == "All games") return true;
        if (!_libraryAudit.TryGetValue(Path.GetFullPath(game.Folder), out var entry))
            return false;
        return _auditFilter switch
        {
            "Windows ready" => entry.Status == "windows_ready",
            "Native Linux" => entry.Status == "native_linux",
            "AMDNR recorded" => entry.InstalledRecord,
            "Needs attention" => entry.Status is not ("windows_ready" or "native_linux"),
            _ => true,
        };
    }

    private void RenderLibraryResults()
    {
        if (_libraryResults is null) return;
        _libraryResults.Children.Clear();
        var filtered = _games.Where(game =>
            (!_missingArtOnly || (!game.Custom && string.IsNullOrEmpty(game.Artwork))) &&
            MatchesAuditFilter(game) &&
            (game.Name.Contains(_libraryQuery, StringComparison.OrdinalIgnoreCase) ||
             game.Folder.Contains(_libraryQuery, StringComparison.OrdinalIgnoreCase))).ToList();
        var missingCount = _games.Count(game => !game.Custom && string.IsNullOrEmpty(game.Artwork));
        var customCount = _games.Count(game => game.Custom);
        _libraryResults.Children.Add(Text(
            $"{filtered.Count} of {_games.Count} entries  •  {customCount} custom  •  {missingCount} Steam covers missing" +
            (_libraryAudit.Count == 0 ? "  •  readiness not scanned" :
                $"  •  {_libraryAudit.Values.Count(a => a.Status == "windows_ready")} Windows ready" +
                $"  •  {_libraryAudit.Values.Count(a => a.Status == "native_linux")} native Linux"),
            12, AccentBrush, FontWeight.SemiBold));

        if (filtered.Count == 0)
        {
            var empty = new StackPanel { Spacing = 12 };
            empty.Children.Add(Text(_games.Count == 0 ? "No Steam games detected" : "No matching games",
                20, ForegroundBrush, FontWeight.SemiBold));
            empty.Children.Add(Text(_games.Count == 0
                ? "Check Steam libraries or add a custom game."
                : _missingArtOnly ? "All visible games have covers. Choose SHOW ALL to return." :
                    _auditFilter != "All games" ?
                        "No games match this readiness filter. Choose All games or analyze the library." :
                        "Try searching for a shorter name or clear the search field.", 13, MutedBrush));
            var action = Button(_games.Count == 0 ? "Add a custom game" : "Clear search", true);
            action.Click += (_, _) =>
            {
                if (_games.Count == 0) ShowAddCustomGame();
                else if (_librarySearch is not null) _librarySearch.Text = "";
            };
            empty.Children.Add(action);
            _libraryResults.Children.Add(Panel(empty));
            return;
        }

        if (_gridView)
        {
            var tiles = new WrapPanel
            {
                Orientation = Orientation.Horizontal,
                ItemSpacing = 12,
                LineSpacing = 12,
            };
            foreach (var game in filtered)
                tiles.Children.Add(BuildGameTile(game));
            _libraryResults.Children.Add(tiles);
        }
        else
        {
            foreach (var game in filtered)
                _libraryResults.Children.Add(BuildGameCard(game));
        }
    }

    private Control BuildGameTile(GameEntry game)
    {
        // Artwork first, like the official launcher; all actions remain
        // keyboard/controller accessible and never install on selection.
        var stack = new StackPanel { Width = 292, Spacing = 7 };
        var artFrame = new Grid { Height = 178, ClipToBounds = true };
        artFrame.Cursor = new Cursor(StandardCursorType.Hand);
        ToolTip.SetTip(artFrame, "Open game details / Otwórz szczegóły gry");
        artFrame.PointerPressed += (_, e) =>
        {
            if (e.GetCurrentPoint(artFrame).Properties.IsLeftButtonPressed)
                SelectGame(game);
        };
        artFrame.Children.Add(GameArtwork(game, 178, fill: true));
        var artHeader = new Border
        {
            Background = Brush("#DB161418"),
            Padding = new Thickness(9, 5),
            VerticalAlignment = VerticalAlignment.Top,
            Child = new Grid
            {
                ColumnDefinitions = new ColumnDefinitions("*,Auto"),
                Children =
                {
                    Text("AMDNR  /  LINUX LIBRARY", 10, AccentBrush, FontWeight.Bold),
                },
            },
        };
        var platformText = Text(game.Custom ? "CUSTOM" : "STEAM", 10, MutedBrush);
        Grid.SetColumn(platformText, 1);
        ((Grid)artHeader.Child!).Children.Add(platformText);
        artFrame.Children.Add(artHeader);
        stack.Children.Add(artFrame);

        var info = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"),
            ColumnSpacing = 8, Margin = new Thickness(3, 0, 3, 0) };
        var details = new StackPanel { Spacing = 3 };
        var title = Text(game.Name, 15, ForegroundBrush, FontWeight.SemiBold);
        title.MaxLines = 2;
        details.Children.Add(title);
        if (_libraryAudit.TryGetValue(Path.GetFullPath(game.Folder), out var audit))
        {
            details.Children.Add(Text(audit.InstalledRecord ? "● AMDNR recorded" :
                audit.Status == "windows_ready" ? "● Windows game ready" :
                audit.Status == "native_linux" ? "● Native Linux" :
                "○ Needs review", 11, audit.InstalledRecord ? AccentBrush : MutedBrush));
        }
        else
            details.Children.Add(Text(game.Custom ? "Custom game" : "Steam game",
                11, MutedBrush));
        info.Children.Add(details);
        var choose = Button("→", true);
        choose.VerticalAlignment = VerticalAlignment.Center;
        choose.Padding = new Thickness(13, 9);
        ToolTip.SetTip(choose, "Open game details / Otwórz szczegóły gry");
        choose.Click += (_, _) => SelectGame(game);
        Grid.SetColumn(choose, 1);
        info.Children.Add(choose);
        stack.Children.Add(info);

        var tile = Panel(stack, new Thickness(9));
        tile.PointerEntered += (_, _) =>
        {
            tile.BorderBrush = AccentBrush;
            choose.Content = UiLanguage.Current == "pl" ? "WYBIERZ →" : "SELECT →";
        };
        tile.PointerExited += (_, _) =>
        {
            tile.BorderBrush = LineBrush;
            if (!choose.IsFocused) choose.Content = "→";
        };
        choose.GotFocus += (_, _) =>
        {
            tile.BorderBrush = AccentBrush;
            choose.Content = UiLanguage.Current == "pl" ? "WYBIERZ →" : "SELECT →";
        };
        choose.LostFocus += (_, _) =>
        {
            tile.BorderBrush = LineBrush;
            choose.Content = "→";
        };
        return tile;
    }

    private Control BuildGameCard(GameEntry game)
    {
        var row = new Grid { ColumnDefinitions = new ColumnDefinitions("138,*,Auto"), ColumnSpacing = 18 };
        var illustration = GameArtwork(game, 110);
        illustration.Cursor = new Cursor(StandardCursorType.Hand);
        ToolTip.SetTip(illustration, "Open game details / Otwórz szczegóły gry");
        illustration.PointerPressed += (_, e) =>
        {
            if (e.GetCurrentPoint(illustration).Properties.IsLeftButtonPressed)
                SelectGame(game);
        };
        row.Children.Add(illustration);

        var detail = new StackPanel { Spacing = 7, VerticalAlignment = VerticalAlignment.Center };
        detail.Children.Add(Text(game.Name, 19, ForegroundBrush, FontWeight.SemiBold));
        detail.Children.Add(Text(game.Custom ? "CUSTOM GAME  ·  LOCAL" : "STEAM  ·  GAME INSTALLATION", 11, MutedBrush, FontWeight.SemiBold));
        if (_libraryAudit.TryGetValue(Path.GetFullPath(game.Folder), out var audit))
        {
            var readiness = audit.Status switch
            {
                "windows_ready" => "✓  WINDOWS EXE READY" +
                    (audit.Source is null ? "" : $"  ·  {audit.Source.ToUpperInvariant()}"),
                "native_linux" => "●  NATIVE LINUX BUILD",
                "needs_selection" => "○  CHOOSE WINDOWS EXECUTABLE",
                "no_windows_exe" => "○  WINDOWS EXECUTABLE NOT FOUND",
                "missing_folder" => "!  INSTALLATION FOLDER UNAVAILABLE",
                "scan_incomplete" => "!  SCAN INCOMPLETE",
                _ => "!  EXECUTABLE NEEDS ATTENTION",
            };
            detail.Children.Add(Text(readiness +
                (audit.InstalledRecord ? "  ·  AMDNR RECORDED" : ""),
                11, audit.Status == "windows_ready" ? AccentBrush : MutedBrush,
                FontWeight.SemiBold));
        }
        var location = Text(game.Folder, 12, MutedBrush);
        location.MaxLines = 2;
        detail.Children.Add(location);
        Grid.SetColumn(detail, 1);
        row.Children.Add(detail);

        var manage = Button(UiLanguage.Translate("Select game").ToUpperInvariant() + "  →", true);
        manage.VerticalAlignment = VerticalAlignment.Center;
        manage.Click += (_, _) => SelectGame(game);
        Grid.SetColumn(manage, 2);
        row.Children.Add(manage);
        var card = Panel(row, new Thickness(15));
        card.PointerEntered += (_, _) => card.BorderBrush = AccentBrush;
        card.PointerExited += (_, _) => card.BorderBrush = LineBrush;
        return card;
    }

    private Control GameArtwork(GameEntry game, double height, bool fill = false)
    {
        var illustration = new Grid { Height = height };
        // Always have useful artwork, even when Steam has no published capsule.
        // Generated locally from the game title: no name-based exceptions or extra APIs.
        var placeholder = new Grid { RowDefinitions = new RowDefinitions("Auto,*,Auto") };
        var artBackground = new Border
        {
            Background = Brush("#30202C"),
            BorderBrush = AccentDarkBrush,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8),
        };
        Grid.SetRowSpan(artBackground, 3);
        placeholder.Children.Add(artBackground);
        var top = Text("AMDNR  /  LIBRARY", 10, AccentBrush, FontWeight.Bold);
        top.Margin = new Thickness(12, 11, 12, 0);
        placeholder.Children.Add(top);
        var title = Text(game.Name, height >= 200 ? 25 : 16,
            ForegroundBrush, FontWeight.Bold);
        title.Margin = new Thickness(12, 4, 12, 4);
        title.MaxLines = height >= 200 ? 4 : 3;
        Grid.SetRow(title, 1);
        placeholder.Children.Add(title);
        var bottom = Text(game.Custom ? "CUSTOM  ·  COVER NOT AVAILABLE" : "STEAM  ·  COVER NOT AVAILABLE", 9, MutedBrush);
        bottom.Margin = new Thickness(12, 0, 12, 10);
        Grid.SetRow(bottom, 2);
        placeholder.Children.Add(bottom);
        illustration.Children.Add(new Border
        {
            Child = placeholder,
            Background = SidebarBrush,
            CornerRadius = new CornerRadius(8),
            ClipToBounds = true,
        });
        if (!string.IsNullOrEmpty(game.Artwork))
        {
            try
            {
                // Decode first; if the cache is corrupt retain the letter placeholder.
                var bitmap = new Bitmap(game.Artwork);
                illustration.Children.Clear();
                illustration.Children.Add(new Border
                {
                    CornerRadius = new CornerRadius(8),
                    ClipToBounds = true,
                    Child = new Image
                    {
                        Source = bitmap,
                        Stretch = fill ? Stretch.UniformToFill : Stretch.Uniform,
                        HorizontalAlignment = HorizontalAlignment.Stretch,
                        VerticalAlignment = VerticalAlignment.Stretch,
                    },
                });
            }
            catch (Exception ex) when (ex is IOException or ArgumentException or
                                       UnauthorizedAccessException or NotSupportedException)
            {
                // Steam can remove its cached image during a session.
            }
        }
        return illustration;
    }

    private async Task ReadGameSteamOptionsAsync(GameEntry game)
    {
        if (_backend is null || game.Custom)
        {
            _steamUserOptions = null;
            return;
        }
        try
        {
            var alias = _exe is not null ? RecordedAlias(_exe) ?? _alias : _alias;
            var options = await _backend.SteamUserOptionsAsync(game.Folder, alias);
            if (_selectedGame?.Folder == game.Folder)
                _steamUserOptions = options;
        }
        catch (Exception)
        {
            if (_selectedGame?.Folder == game.Folder)
                _steamUserOptions = new SteamUserOptions("unavailable", null, null, null);
        }
    }

    private async void SelectGame(GameEntry game)
    {
        if (_busy) return;
        _selectedGame = game;
        _selectedFolder = game.Folder;
        _exe = null;
        _exeCandidates = Array.Empty<ExecutableEntry>();
        _nativeExecutables = Array.Empty<string>();
        _exeScanReason = "";
        _steamPreferredExe = null;
        _steamLaunchReason = null;
        _steamMissingWindows = Array.Empty<string>();
        _steamUserOptions = null;
        _exeScanPartial = false;
        _showAlternativeExecutables = false;
        if (_indexedExecutables.TryGetValue(Path.GetFullPath(game.Folder), out var cached) &&
            File.Exists(cached))
        {
            _exe = cached;
            await ReadGameSteamOptionsAsync(game);
            _status.Text = "Restored indexed executable: " + Path.GetFileName(cached) +
                " · Rescan for updated candidates.";
            ShowGameDetails();
            return;
        }
        // Native / no-EXE results from a completed audit do not require another
        // expensive binary crawl when opening the same game.
        if (_libraryAudit.TryGetValue(Path.GetFullPath(game.Folder), out var audit) &&
            audit.Status is "native_linux" or "no_windows_exe" or "scan_incomplete")
        {
            _exeScanReason = audit.Status == "native_linux"
                ? "native_linux_files" : audit.Status;
            await ReadGameSteamOptionsAsync(game);
            _status.Text = audit.Status == "native_linux"
                ? "Restored native Linux detection from saved audit · Rescan to update."
                : "Restored executable scan result from saved audit · Rescan to update.";
            ShowGameDetails();
            return;
        }
        ShowGameDetails();
        await FindExecutablesAsync(game);
    }

    private async Task FindExecutablesAsync(GameEntry game)
    {
        if (_backend is null || _busy) return;
        _busy = true;
        _status.Text = "Finding game executable candidates…";
        try
        {
            var scan = await _backend.ScanExecutablesAsync(game.Folder);
            var results = scan.Candidates;
            // Do not navigate to a different game after an asynchronous scan.
            if (_selectedGame?.Folder != game.Folder) return;
            _exeCandidates = results;
            _nativeExecutables = scan.NativeFiles;
            _exeScanReason = scan.Reason;
            _steamPreferredExe = scan.SteamPreferred;
            _steamLaunchReason = scan.SteamReason;
            _steamMissingWindows = scan.SteamMissingWindows;
            _exeScanPartial = scan.Partial;
            var saved = await _backend.SavedExecutableAsync(game.Folder);
            if (_selectedGame?.Folder != game.Folder) return;
            var chosen = saved ?? results.FirstOrDefault(e => e.AutoSelect)?.Path;
            _exe = chosen;
            await ReadGameSteamOptionsAsync(game);
            if (chosen is not null && File.Exists(chosen))
            {
                _indexedExecutables[Path.GetFullPath(game.Folder)] = chosen;
                // The indexed choice is distinct from a manual preference: saving
                // automatic discovery must not override explicit manual selection.
                try { await _backend.IndexLibraryExecutableAsync(game.Folder, chosen); }
                catch (Exception) { /* Valid in-session selection still works. */ }
            }
            _status.Text = saved is not null
                ? "Restored saved executable: " + Path.GetFileName(saved)
                : chosen is not null
                    ? scan.SteamPreferred == chosen
                        ? (scan.SteamReason == "steam_unique_option"
                            ? "Selected Steam's sole installed Windows executable: "
                            : "Selected Steam's primary Windows executable: ") + Path.GetFileName(chosen)
                        : "Automatically selected likely game executable: " + Path.GetFileName(chosen)
                    : results.Count == 0
                        ? scan.Reason == "native_linux_files"
                            ? "Native Linux executables found; no Windows .exe detected."
                            : scan.Partial
                                ? "No Windows EXE found; some folders could not be scanned."
                                : "No Windows executable detected. Choose one manually."
                        : "Several possible executables found. Select the correct one.";
            ShowGameDetails();
        }
        catch (Exception ex)
        {
            _exeScanReason = "scan_error";
            _status.Text = "Executable scan failed: " + ex.Message;
            if (_selectedGame?.Folder == game.Folder) ShowGameDetails();
        }
        finally { _busy = false; }
    }

    private async Task ConfirmExecutableAsync(string path)
    {
        if (_selectedGame is not { } game || _backend is null) return;
        if (!File.Exists(path) || !path.EndsWith(".exe", StringComparison.OrdinalIgnoreCase))
        {
            _status.Text = "Selected executable is no longer available.";
            return;
        }
        try
        {
            await _backend.RememberExecutableAsync(game.Folder, path);
            if (_selectedGame?.Folder != game.Folder) return;
            _exe = path;
            await ReadGameSteamOptionsAsync(game);
            _indexedExecutables[Path.GetFullPath(game.Folder)] = path;
            try { await _backend.IndexLibraryExecutableAsync(game.Folder, path); }
            catch (Exception) { /* Manual choice was already saved independently. */ }
            _status.Text = "Saved executable preference: " + Path.GetFileName(path);
            ShowGameDetails();
        }
        catch (Exception ex) { _status.Text = "Could not save executable choice: " + ex.Message; }
    }

    private bool HasInstallRecord()
        => !string.IsNullOrWhiteSpace(_exe) &&
           File.Exists(Path.Combine(Path.GetDirectoryName(_exe)!, ".amdnr-linux-install.json"));

    private static string? ProtonOverride(string alias)
    {
        if (alias.EndsWith(".asi", StringComparison.OrdinalIgnoreCase))
            return null;
        return $"WINEDLLOVERRIDES=\"{Path.GetFileNameWithoutExtension(alias).ToLowerInvariant()}=n,b\" %command%";
    }

    private static string? RecordedAlias(string executable)
    {
        try
        {
            var stateFile = Path.Combine(Path.GetDirectoryName(executable)!,
                ".amdnr-linux-install.json");
            if (!File.Exists(stateFile)) return null;
            using var record = JsonDocument.Parse(File.ReadAllText(stateFile));
            return record.RootElement.TryGetProperty("alias", out var value) &&
                value.ValueKind == JsonValueKind.String ? value.GetString() : null;
        }
        catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    private async Task CopyToClipboardAsync(string value, string success)
    {
        if (Clipboard is null)
        {
            _status.Text = "Clipboard not available on this desktop session.";
            return;
        }
        try
        {
            await Clipboard.SetTextAsync(value);
            _status.Text = success;
        }
        catch (Exception ex)
        {
            _status.Text = "Clipboard unavailable: " + ex.Message;
        }
    }

    private void OpenGameFolder(string folder)
    {
        if (!Directory.Exists(folder))
        {
            _status.Text = "Game folder is unavailable.";
            return;
        }
        try
        {
            var process = new ProcessStartInfo("xdg-open")
            {
                UseShellExecute = false,
                CreateNoWindow = true,
            };
            process.ArgumentList.Add(folder);
            Process.Start(process)?.Dispose();
        }
        catch (Exception ex)
        {
            _status.Text = "Could not open game folder: " + ex.Message;
        }
    }

    private void ShowGameDetails()
    {
        if (_selectedGame is not { } game) { ShowLibrary(); return; }
        Clear("Library");
        _breadcrumb.Text = "AMDNR  /  Library  /  " + game.Name;

        var back = Button("←  " + UiLanguage.Translate("All games back").ToUpperInvariant());
        back.Click += (_, _) => { if (!_neuralHubOperationActive) ShowLibrary(); };
        _content.Children.Add(back);

        // Artwork remains decorative; game modifications always require explicit action.
        var hero = new Grid { MinHeight = 170, ClipToBounds = true };
        hero.Children.Add(GameArtwork(game, 310, fill: true));
        hero.Children.Add(new Border
        {
            Background = Brush("#DB111113"),
            IsHitTestVisible = false,
        });
        var summary = new StackPanel
        {
            Spacing = 10,
            Margin = new Thickness(22, 18),
            VerticalAlignment = VerticalAlignment.Center,
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        var nativeOnly = _exeScanReason == "native_linux_files" && _exe is null;
        summary.Children.Add(Text(game.Custom ? "CUSTOM GAME  /  LOCAL" :
            nativeOnly ? "STEAM  /  NATIVE LINUX" : "STEAM  /  PROTON",
            12, AccentBrush, FontWeight.SemiBold));
        summary.Children.Add(Text(game.Name, 31, ForegroundBrush, FontWeight.Bold));
        bool installed = HasInstallRecord();
        summary.Children.Add(Text(installed ? "●  AMDNR installation recorded" :
            nativeOnly ? "●  Native Linux build installed · no Windows DLL target" :
            _exe is null ? "○  No Windows executable selected" :
            "○  No AMDNR installation recorded for selected executable", 13,
            installed ? AccentBrush : MutedBrush));
        summary.Children.Add(Text(game.Folder, 12, MutedBrush));
        var actions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        // Optional tools stay collapsed; install/uninstall is on the game page below.
        var doctor = Button(UiLanguage.Translate("Doctor").ToUpperInvariant());
        doctor.Click += (_, _) => ShowDoctor();
        actions.Children.Add(doctor);
        // Linux/Proton users reach the bridge wizard from the primary Install action.
        // Legacy Windows-DLL installation remains under Advanced in that wizard.
        // No second install entry point in the hero; keep it uncluttered.
        if (_exe is not null && File.Exists(_exe))
        {
            var configure = Button(UiLanguage.Translate("Configure AMDNR").ToUpperInvariant());
            configure.Click += (_, _) => ShowGameConfiguration();
            actions.Children.Add(configure);

        }
        var coverButton = Button(UiLanguage.Translate("Change cover art").ToUpperInvariant());
        coverButton.Click += async (_, _) =>
        {
            var image = await PickFileAsync("Select game artwork (JPG / PNG)",
                new FilePickerFileType("Images")
                {
                    Patterns = new[] { "*.jpg", "*.jpeg", "*.png" },
                });
            if (image is null || _backend is null) return;
            _status.Text = "Saving custom artwork…";
            try
            {
                var (exit, message) = await _backend.RunAsync(new[]
                {
                    "--set-artwork", image, "--game-folder", game.Folder,
                });
                if (exit != 0) { _status.Text = message; return; }
                _status.Text = "Cover saved. Refresh the library to display it.";
                await RefreshGamesAsync();
            }
            catch (Exception ex) { _status.Text = "Cover update failed: " + ex.Message; }
        };
        actions.Children.Add(coverButton);
        if (game.Custom)
        {
            var edit = Button("EDIT / REMOVE CUSTOM GAME");
            edit.Click += (_, _) => ShowEditCustomGame(game);
            actions.Children.Add(edit);
        }
        summary.Children.Add(new Expander
        {
            Header = "More game tools",
            IsExpanded = false,
            Content = actions,
        });
        hero.Children.Add(summary);
        _content.Children.Add(new Border
        {
            Child = hero,
            BorderBrush = LineBrush,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(10),
            ClipToBounds = true,
        });

        var detail = new StackPanel { Spacing = 13 };
        detail.Children.Add(Text("GAME EXECUTABLE", 12, AccentBrush, FontWeight.Bold));
        var recommended = _exeCandidates.FirstOrDefault(e => e.Recommended);
        var chosen = _exe;

        if (!string.IsNullOrWhiteSpace(chosen) && File.Exists(chosen))
        {
            var selected = new StackPanel { Spacing = 5 };
            selected.Children.Add(Text(_steamPreferredExe == chosen
                ? "✓  Steam launch configuration · Windows executable"
                : "✓  Selected game executable · change anytime", 15,
                AccentBrush, FontWeight.SemiBold));
            selected.Children.Add(Text(Path.GetFileName(chosen), 20,
                ForegroundBrush, FontWeight.SemiBold));
            selected.Children.Add(Text(Path.GetRelativePath(game.Folder, chosen), 12, MutedBrush));
            detail.Children.Add(Panel(selected, new Thickness(14)));
        }
        else if (recommended is not null)
        {
            var suggestion = new StackPanel { Spacing = 9 };
            suggestion.Children.Add(Text(_steamPreferredExe == recommended.Path
                ? "★  Steam-declared Windows executable"
                : "★  Recommended executable · not yet confirmed",
                13, AccentBrush, FontWeight.SemiBold));
            suggestion.Children.Add(Text(Path.GetFileName(recommended.Path), 20,
                ForegroundBrush, FontWeight.SemiBold));
            suggestion.Children.Add(Text(Path.GetRelativePath(game.Folder, recommended.Path),
                13, MutedBrush));
            var confirm = Button("USE THIS EXECUTABLE", true);
            confirm.Click += async (_, _) => await ConfirmExecutableAsync(recommended.Path);
            suggestion.Children.Add(confirm);
            detail.Children.Add(Panel(suggestion, new Thickness(14)));
        }
        else
        {
            detail.Children.Add(Text(_exeScanReason.Length == 0 ? "Scanning game folder for Windows executables…"
                : _exeScanReason == "native_linux_files"
                    ? "This installation appears to be a native Linux game. No Windows .exe was found. " +
                      "AMDNR's Windows DLL cannot be installed into a native Linux executable."
                    : _exeScanReason == "scan_error"
                        ? "Executable scan failed. Check the header for details, then try Rescan."
                    : _exeScanPartial
                        ? "No Windows EXE found. The scan was incomplete; browse manually or check permissions."
                        : "No Windows executable detected. This may be a Linux-native build or a game " +
                          "with files located outside the scanned folder.", 14, MutedBrush));
            if (_nativeExecutables.Count > 0)
                detail.Children.Add(Text("Installed Linux executables: " +
                    string.Join(", ", _nativeExecutables.Take(3)), 13, ForegroundBrush));
            if (_steamMissingWindows.Count > 0)
                detail.Children.Add(Text("Steam lists a Windows launch target, but it is not installed: " +
                    string.Join(", ", _steamMissingWindows.Take(3)), 13, MutedBrush));
            else if (_steamLaunchReason == "metadata_missing" ||
                     _steamLaunchReason == "cache_unavailable")
                detail.Children.Add(Text("Steam launch metadata unavailable; filesystem scan used.",
                    12, MutedBrush));
        }

        if (!nativeOnly)
            detail.Children.Add(Text("Likely Windows game executables are selected automatically. " +
                "Your manual choice is remembered per game. Check the path before installing.", 12, MutedBrush));

        var exeActions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 10 };
        var alternatives = _exeCandidates.Where(e => e.Path != chosen &&
            e.Path != recommended?.Path).ToList();
        if (alternatives.Count > 0 || (recommended is not null && chosen != recommended.Path))
        {
            var toggle = Button(_showAlternativeExecutables
                ? "HIDE ALTERNATIVES" : $"CHANGE EXECUTABLE ({_exeCandidates.Count})");
            toggle.Click += (_, _) =>
            {
                _showAlternativeExecutables = !_showAlternativeExecutables;
                ShowGameDetails();
            };
            exeActions.Children.Add(toggle);
        }
        var browse = Button("BROWSE EXE");
        browse.Click += async (_, _) =>
        {
            var selected = await PickFileAsync("Select Windows game executable",
                new FilePickerFileType("Windows executable") { Patterns = new[] { "*.exe" } });
            if (selected is not null) await ConfirmExecutableAsync(selected);
        };
        exeActions.Children.Add(browse);
        var rescan = Button("RESCAN");
        rescan.Click += async (_, _) => await FindExecutablesAsync(game);
        exeActions.Children.Add(rescan);
        detail.Children.Add(exeActions);

        if (_showAlternativeExecutables)
        {
            var entries = new StackPanel { Spacing = 7 };
            foreach (var candidate in _exeCandidates)
            {
                var choice = candidate;
                var relative = Path.GetRelativePath(game.Folder, choice.Path);
                var select = Button((choice.Suspicious ? "⚠  " :
                    choice.Recommended ? "★  " : "") + relative +
                    (choice.Path == _exe ? "  ·  SELECTED" : ""));
                select.Click += async (_, _) =>
                {
                    _showAlternativeExecutables = false;
                    await ConfirmExecutableAsync(choice.Path);
                };
                entries.Children.Add(select);
            }
            detail.Children.Add(Panel(entries, new Thickness(12)));
        }
        _content.Children.Add(new Expander
        {
            Header = "Game executable: " + (string.IsNullOrEmpty(_exe) ? "Select executable" : Path.GetFileName(_exe)),
            IsExpanded = false,
            Content = Panel(detail),
        });

        AddGameInstallPanel(game);
    }

    private void AddGameInstallPanel(GameEntry game)
    {
        var selection = _exe;
        var panel = new StackPanel { Spacing = 12 };
        var corePanel = new StackPanel { Spacing = 11 };
        corePanel.Children.Add(Text("AMDNR / OPTISCALER  ·  SHARED GAME HOST",
            19, AccentBrush, FontWeight.Bold));
        corePanel.Children.Add(Text(
            "Main game host and Linux ROCm/HIP bridge. Choose the reviewed AMDNR " +
            "host independently of its neural compute runtime below. These " +
            "installation controls manage the selected host/runtime pair.",
            13, MutedBrush));
        panel.Children.Add(Text("LEGACY DANIEL  /  PASS-DLL RUNTIMES",
            19, AccentBrush, FontWeight.Bold));
        panel.Children.Add(Text(
            "Optional legacy Daniel three-pass-DLL runtime for the shared AMDNR " +
            "host. Use Native lmxxf in the host panel to switch back.",
            13, MutedBrush));

        if (_backend is null || string.IsNullOrWhiteSpace(selection) || !File.Exists(selection))
        {
            panel.Children.Add(Text("Select the Windows game executable above to enable setup.",
                13, MutedBrush));
            _content.Children.Add(Panel(panel));
            return;
        }
        var gameExe = selection!;
        corePanel.Children.Add(Text("AMDNR HOST VERSION", 12, AccentBrush, FontWeight.Bold));
        var hostPicker = new ComboBox
        {
            PlaceholderText = "Checking reviewed AMDNR hosts…",
            IsEnabled = false,
            HorizontalAlignment = HorizontalAlignment.Left, MinWidth = 210,
        };
        var proxyPicker = new ComboBox
        {
            ItemsSource = new[] { "auto", "winmm.dll", "version.dll", "dbghelp.dll", "wininet.dll", "winhttp.dll" },
            SelectedItem = "auto", MinWidth = 160,
        };
        var proxyRow = new WrapPanel { ItemSpacing = 12, LineSpacing = 8 };
        proxyRow.Children.Add(hostPicker);
        proxyRow.Children.Add(Text("PROXY DLL", 12, AccentBrush, FontWeight.Bold));
        proxyRow.Children.Add(proxyPicker);
        var applyProxy = Button("CHANGE PROXY");
        proxyRow.Children.Add(applyProxy);
        corePanel.Children.Add(proxyRow);
        var proxyStatus = Text("Auto selects a free supported proxy. DXGI/D3D12 are reserved by the bridge; ASI requires a separate loader.", 12, MutedBrush);
        corePanel.Children.Add(proxyStatus);
        corePanel.Children.Add(Text(
            "Linux injection: OptiScaler loads through the selected proxy DLL (Auto chooses a free supported slot). " +
            "DXGI remains DXVK's graphics implementation; D3D12 uses the bridge's patched compatibility DLL. " +
            "OptiScaler can still hook graphics calls through another proxy. " +
            "Direct dxgi.dll and d3d12.dll injection are not supported by this bridge; " +
            "OptiScaler.asi requires a separate compatible ASI loader.", 12, MutedBrush));
        var installedVersion = Text("Checking installed AMDNR host…", 12, MutedBrush);
        corePanel.Children.Add(installedVersion);
        var updateHint = Text("", 12, AccentBrush);
        corePanel.Children.Add(updateHint);
        var chooseLatest = Button("SELECT LATEST REVIEWED AMDNR");
        chooseLatest.IsVisible = false;
        corePanel.Children.Add(chooseLatest);
        panel.Children.Add(Text("DANIEL VERSION", 12, MutedBrush, FontWeight.Bold));
        var runtimePicker = new ComboBox
        {
            HorizontalAlignment = HorizontalAlignment.Left, MinWidth = 210,
        };
        // Keep the backend-facing runtime selection separate from what the
        // user sees: native lmxxf belongs with AMDNR, not in Daniel's menu.
        var legacyPicker = new ComboBox
        {
            PlaceholderText = "Choose a Daniel runtime",
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        panel.Children.Add(legacyPicker);
        var latestLegacy = Button("USE LATEST REVIEWED LEGACY DANIEL");
        panel.Children.Add(latestLegacy);
        var selectedLegacyStatus = Text(
            "Native AMDNR lmxxf selected.", 12, MutedBrush);
        panel.Children.Add(selectedLegacyStatus);
        panel.Children.Add(Text(
            "Only reviewed versions compatible with this AMDNR host are shown.",
            12, MutedBrush));
        var nativeRuntime = Button("USE NATIVE AMDNR (lmxxf)", true);
        corePanel.Children.Add(nativeRuntime);
        // Native is the default for a fresh host install.
        var legacyInstall = Button("INSTALL DANIEL", true);
        var legacyUpdate = Button("UPDATE / CHANGE DANIEL");
        var legacyRemove = Button("REMOVE DANIEL");
        var legacyActions = new WrapPanel { ItemSpacing = 8, LineSpacing = 8 };
        legacyActions.Children.Add(legacyInstall);
        legacyActions.Children.Add(legacyUpdate);
        legacyActions.Children.Add(legacyRemove);
        panel.Children.Add(legacyActions);
        var activeRuntimeStatus = Text(
            "Legacy bridge selection: native AMDNR lmxxf", 13, ForegroundBrush);
        corePanel.Children.Add(activeRuntimeStatus);
        var runtimeByHost = new Dictionary<string, string[]>(StringComparer.Ordinal);
        string Host() => hostPicker.SelectedItem as string ?? "";
        string Runtime() => runtimePicker.SelectedItem as string ?? "lmxxf";
        bool RuntimeAvailable() => runtimeByHost.TryGetValue(Host(), out var allowed) &&
            allowed.Contains(Runtime());
        bool NativeAvailable() => runtimeByHost.TryGetValue(Host(), out var allowed) &&
            allowed.Contains("lmxxf");
        string[] DisplayRuntimes(string host) => runtimeByHost.TryGetValue(host, out var allowed)
            ? allowed : Array.Empty<string>();
        var extraAddonOptions = new StackPanel { Spacing = 5 };
        var addonCatalogueState = Text("Checking verified optional component releases…",
            12, MutedBrush);
        extraAddonOptions.Children.Add(addonCatalogueState);
        var selectedAddons = new List<(ReleaseEntry Release, CheckBox Option)>();
        var installedAddons = new Dictionary<string, ManagedComponent>(
            StringComparer.OrdinalIgnoreCase);
        var backupModifiedApproval = new CheckBox
        {
            Content = "Preserve modified AMDNR component files in a recovery backup " +
                      "before removal. I approve removing the recorded files.",
            Foreground = ForegroundBrush, IsChecked = false, IsVisible = false,
        };
        var state = Text("Checking existing bridge and prepared packages…", 13, ForegroundBrush);
        corePanel.Children.Add(state);
        var neuralHubReadiness = Text("", 12, MutedBrush);
        neuralHubReadiness.IsVisible = false;
        // This older isolated research workflow is for the exact v0.9.0 publisher
        // setup. It is not the versioned managed game installation workflow.
        var neuralHubQuick = new StackPanel { Spacing = 10 };
        neuralHubQuick.Children.Add(Text("NEURALHUB 0.9  /  ISOLATED MANAGER LAB",
            17, AccentBrush, FontWeight.Bold));
        neuralHubQuick.Children.Add(Text(
            "Your imported NR model stays in the isolated Proton profile. " +
            "This setup does not install NeuralHub into a game or change Daniel 0.6.",
            12, MutedBrush));
        var neuralHubQuickStatus = Text(
            "1. Check your model  →  2. Configure HIP  →  3. Open NeuralHub",
            13, ForegroundBrush);
        neuralHubQuick.Children.Add(neuralHubQuickStatus);
        var neuralHubCheckModel = Button("1  CHECK MODEL STATUS", true);
        neuralHubQuick.Children.Add(neuralHubCheckModel);
        // NeuralHub's official runtime is user-owned and must be prepared from
        // a real host DLL, never silently replaced by Daniel's 0.6 pass DLLs.
        // This is preparation only; install remains gated by Linux GPU support.
        var neuralHubModelAuto = Button("FIND OWNED DLSS 5 NR MODEL");
        neuralHubModelAuto.IsVisible = false;
        // Advanced preparation is optional when the vendor model is already imported.
        var neuralHubAdvanced = new StackPanel { Spacing = 9 };
        neuralHubAdvanced.Children.Add(neuralHubModelAuto);
        var neuralHubModelLocal = Button("SELECT OWNED DLSS NR DLL");
        neuralHubModelLocal.IsVisible = false;
        neuralHubAdvanced.Children.Add(neuralHubModelLocal);
        var neuralHubOfficial = Button("PREPARE NEURALHUB 0.9 SOURCES");
        neuralHubOfficial.IsVisible = false;
        neuralHubAdvanced.Children.Add(neuralHubOfficial);
        var neuralHubLabConsent = new CheckBox
        {
            Content = "I approve original setup execution and HIP configuration in an isolated Proton prefix. " +
                      "Wine is NOT a security sandbox; vendor code may access my host files.",
            Foreground = ForegroundBrush, IsChecked = false, IsVisible = false,
        };
        neuralHubAdvanced.Children.Add(neuralHubLabConsent);
        var neuralHubRunSetup = Button("RUN OFFICIAL SETUP IN ISOLATED PROTON");
        neuralHubRunSetup.IsVisible = false;
        neuralHubAdvanced.Children.Add(neuralHubRunSetup);
        neuralHubQuick.Children.Add(Text("STEP 2  /  CONFIGURE HIP",
            12, AccentBrush, FontWeight.Bold));
        var neuralHubHipConsent = new CheckBox
        {
            Content = "Allow changes to the isolated NeuralHub 0.9 HIP setting " +
                      "(reversible; never changes game files).",
            Foreground = ForegroundBrush, IsChecked = false,
        };
        neuralHubQuick.Children.Add(neuralHubHipConsent);
        var neuralHubVerifyAndHip = Button("2  VERIFY MODEL + CONFIGURE HIP");
        neuralHubQuick.Children.Add(neuralHubVerifyAndHip);
        neuralHubQuick.Children.Add(Text("STEP 3  /  OPEN THE ORIGINAL MANAGER",
            12, AccentBrush, FontWeight.Bold));
        var neuralHubManagerConsent = new CheckBox
        {
            Content = "Allow running the official NeuralHub manager under Proton. " +
                      "Wine can access files on this computer.",
            Foreground = ForegroundBrush, IsChecked = false,
        };
        neuralHubQuick.Children.Add(neuralHubManagerConsent);
        var neuralHubRunManager = Button("3  OPEN NEURALHUB 0.9", true);
        neuralHubQuick.Children.Add(neuralHubRunManager);
        var neuralHubOpenStore = Button("OPEN IMPORTED MODEL FOLDER");
        neuralHubAdvanced.Children.Add(neuralHubOpenStore);
        var neuralHubInteropConsent = new CheckBox
        {
            Content = "I approve disposable D3D12/HIP texture and automatically selected AMD GPU kernel tests. " +
                      "They can exercise and potentially hang the GPU; the game is not touched.",
            Foreground = ForegroundBrush, IsChecked = false, IsVisible = false,
        };
        neuralHubAdvanced.Children.Add(neuralHubInteropConsent);
        var neuralHubInterop = Button("CHECK HIP7 TEXTURE + DETECTED GPU");
        neuralHubInterop.IsVisible = false;
        neuralHubAdvanced.Children.Add(neuralHubInterop);
        var neuralHubRestoreHip = Button("RESTORE ISOLATED HIP SETTINGS");
        neuralHubRestoreHip.IsVisible = false;
        neuralHubAdvanced.Children.Add(neuralHubRestoreHip);
        var neuralHubLabImport = Button("IMPORT HOST FROM ISOLATED PROTON INSTALL");
        neuralHubLabImport.IsVisible = false;
        neuralHubAdvanced.Children.Add(neuralHubLabImport);
        var neuralHubSource = Button("USE LOCAL SETUP / HOST INSTEAD");
        neuralHubSource.IsVisible = false;
        neuralHubAdvanced.Children.Add(neuralHubSource);
        var neuralHubSourceStatus = Text(
            "No action taken yet. Start with CHECK MODEL STATUS above.",
            12, MutedBrush);
        neuralHubSourceStatus.IsVisible = true;
        neuralHubQuick.Children.Add(neuralHubSourceStatus);
        var neuralHubCard = Panel(neuralHubQuick, new Thickness(14));
        var neuralHubAdvancedExpander = new Expander
        {
            Header = "Advanced NeuralHub tools  /  source setup, model folder, recovery and GPU tests",
            IsExpanded = false,
            Content = Panel(neuralHubAdvanced, new Thickness(12)),
        };
        var compilerSource = Text("", 12, MutedBrush);
        var compilerApproval = new CheckBox
        {
            Content = "I verified the detected compiler is a native x64 Microsoft DLL I own, " +
                      "and approve verified dependency preparation if needed.",
            IsChecked = false, Foreground = ForegroundBrush, IsVisible = false,
        };
        corePanel.Children.Add(compilerSource);
        corePanel.Children.Add(compilerApproval);
        var replaceApproval = new CheckBox
        {
            Content = "Back up and replace existing AMDNR/ReShade hooks if needed.",
            Foreground = ForegroundBrush, IsChecked = false, IsVisible = true,
        };
        corePanel.Children.Add(replaceApproval);
        var addonConflicts = Text("", 12, MutedBrush);
        // A single, stable action authorizes backed-up replacement of eligible files.
        var applyAddons = Button("APPLY CHANGES", true);
        var addonFeedback = Text("", 13, ForegroundBrush);
        bool addonCatalogueLoaded = false;
        var actions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        var install = Button("INSTALL AMDNR", true);
        var uninstall = Button("UNINSTALL ALL");
        var updateHost = Button("UPDATE / CHANGE VERSION", true);
        updateHost.IsVisible = false;
        var forceUninstall = Button("FORCE REMOVE AMDNR");
        var confirmForce = new CheckBox
        {
            Content = "I approve force removal of tracked AMDNR components and bridge files. " +
                      "Preserve modified files in recovery snapshots; do not restore the old AMDNR.",
            Foreground = ForegroundBrush, IsChecked = false, IsVisible = true,
        };
        var refresh = Button("REFRESH STATUS");
        actions.Children.Add(install);
        actions.Children.Add(updateHost);
        actions.Children.Add(uninstall);
        corePanel.Children.Add(actions);
        var forcePanel = new StackPanel { Spacing = 7 };
        forcePanel.Children.Add(confirmForce);
        forcePanel.Children.Add(forceUninstall);
        corePanel.Children.Add(new Expander
        {
            Header = "Advanced: force remove AMDNR",
            IsExpanded = false,
            Content = forcePanel,
        });
        var feedback = Text("", 13, ForegroundBrush);
        corePanel.Children.Add(feedback);

        var steamPanel = new StackPanel { Spacing = 8 };
        steamPanel.Children.Add(Text("CURRENT STEAM OPTIONS / REVIEW", 12, AccentBrush, FontWeight.Bold));
        var steamStatus = Text("", 12, MutedBrush);
        steamPanel.Children.Add(steamStatus);
        var current = new TextBox
        {
            Watermark = "Existing Steam launch options",
            AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MinHeight = 42,
            Background = BackgroundBrush, Foreground = ForegroundBrush,
        };
        steamPanel.Children.Add(current);
        var reviewOptions = Button("CHECK AGAIN");
        steamPanel.Children.Add(reviewOptions);
        var cleaned = Text("", 12, MutedBrush);
        steamPanel.Children.Add(cleaned);
        var optionContext = Text(
            "Read-only preview; no game settings have been changed.", 12, MutedBrush);
        steamPanel.Children.Add(optionContext);
        var finalOptions = new TextBox
        {
            IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap,
            MinHeight = 48, Background = BackgroundBrush, Foreground = ForegroundBrush,
        };
        steamPanel.Children.Add(finalOptions);
        var copy = Button("COPY REVIEWED", true);
        copy.IsEnabled = false;
        steamPanel.Children.Add(copy);
        var steamHelp = Text(
            "Read-only. Current options are read from Steam where possible; " +
            "otherwise paste them for safe review. A matching existing AMDNR " +
            "wrapper is preserved, not reinserted.", 12, MutedBrush);
        var advanced = new StackPanel { Spacing = 6 };
        advanced.Children.Add(refresh);
        var moreAddons = Button("MANAGE OTHER COMPONENTS / ADD-ONS");
        moreAddons.Click += (_, _) => ShowExtensions();
        advanced.Children.Add(moreAddons);
        var details = Button("ADVANCED BRIDGE DIAGNOSTICS / RECOVERY");
        details.Click += (_, _) => ShowCommunityBridge();
        advanced.Children.Add(details);
        corePanel.Children.Add(new Expander
        {
            Header = "Advanced bridge diagnostics / add-on tools",
            IsExpanded = false,
            Content = advanced,
        });
        // Keep both runtime families visible while sharing the independent
        // per-game add-on registry and conflict-safe file transaction.
        var neuralPanel = new StackPanel { Spacing = 12 };
        neuralPanel.Children.Add(Text("NEURALHUB  /  NEW RUNTIMES", 19,
            AccentBrush, FontWeight.Bold));
        neuralPanel.Children.Add(Text(
            "Choose a NeuralHub runtime for the selected AMDNR host. Install the patched official manager, " +
            "import your own NR model and deploy to the staging executable, then complete AMDNR integration. Rendering is not verified.",
            13, MutedBrush));
        neuralPanel.Children.Add(Text("NEURALHUB VERSION", 12, AccentBrush, FontWeight.Bold));
        var neuralVersionPicker = new ComboBox
        {
            PlaceholderText = "Checking runtime catalog…", IsEnabled = false,
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        neuralPanel.Children.Add(neuralVersionPicker);
        var neuralChoiceStatus = Text("No runtime selected.", 13, MutedBrush);
        neuralPanel.Children.Add(neuralChoiceStatus);
        var neuralInstalledStatus = Text("Checking for a managed NeuralHub installation…", 13, ForegroundBrush);
        neuralPanel.Children.Add(neuralInstalledStatus);
        var neuralPreparationStatus = Text("", 12, MutedBrush);
        neuralPanel.Children.Add(neuralPreparationStatus);
        var neuralApproval = new CheckBox
        {
            Content = Text("I approve all three steps for this selected release: installing and launching NeuralHub " +
                "in a private Proton prefix, preparing any required rollback package, and integrating its deployment into AMDNR. " +
                "Proton is not a security sandbox: vendor software can access host files. The game is closed.", 12),
            Foreground = ForegroundBrush,
        };
        var neuralRemoveApproval = new CheckBox
        {
            Content = Text("The game is closed. I approve restoring managed game files and Proton settings.", 12),
            Foreground = ForegroundBrush, IsVisible = false,
        };
        neuralPanel.Children.Add(neuralApproval);
        neuralPanel.Children.Add(neuralRemoveApproval);
        var neuralPrepare = Button("1. INSTALL NEURALHUB & DEPENDENCIES");
        var neuralManager = Button("2. LAUNCH NEURALHUB MANAGER");
        var neuralSetup = Button("3. COMPLETE AMDNR INTEGRATION", true);
        var neuralSmoke = Button("TEST HIP BRIDGE & GPU");
        var neuralRemove = Button("UNINSTALL NEURALHUB");
        var neuralRecover = Button("RECOVER INTERRUPTED OPERATION");
        var neuralRefresh = Button("REFRESH NEURALHUB STATUS");
        var neuralDependencyStage = Text("1. Dependencies: checking…", 12, MutedBrush);
        var neuralVendorStage = Text("2. Vendor model / staging: checking…", 12, MutedBrush);
        var neuralLiveStage = Text("3. Live game: checking…", 12, MutedBrush);
        var neuralGpuStage = Text("Optional validation: not tested.", 12, MutedBrush);
        var neuralButtons = new StackPanel { Spacing = 6 };
        foreach (var item in new (TextBlock Status, Button Action)[] {
            (neuralDependencyStage, neuralPrepare), (neuralVendorStage, neuralManager),
            (neuralLiveStage, neuralSetup), (neuralGpuStage, neuralSmoke) })
        {
            item.Action.IsEnabled = false;
            neuralButtons.Children.Add(item.Status);
            neuralButtons.Children.Add(item.Action);
        }
        var maintenanceButtons = new WrapPanel { ItemSpacing = 8, LineSpacing = 8 };
        foreach (var action in new[] { neuralRemove, neuralRecover, neuralRefresh })
        {
            action.IsEnabled = false;
            maintenanceButtons.Children.Add(action);
        }
        neuralButtons.Children.Add(maintenanceButtons);
        neuralPanel.Children.Add(neuralButtons);
        var neuralProgress = new ProgressBar { IsIndeterminate = true, IsVisible = false, Height = 4 };
        neuralPanel.Children.Add(neuralProgress);
        var neuralFeedback = Text("", 13, ForegroundBrush);
        neuralPanel.Children.Add(neuralFeedback);
        var neuralIdentity = Text("Checking backend identity…", 11, MutedBrush);
        neuralPanel.Children.Add(new Expander { Header = "Launcher / backend identity", Content = neuralIdentity });
        var neuralOverrides = new StackPanel { Spacing = 8 };
        neuralOverrides.Children.Add(Text("Leave these blank for automatic discovery. A verified Steam " +
            "game prefix is still required. Use only a Proton runner and model DLL you trust and own.", 12, MutedBrush));
        var neuralProton = new TextBox { Watermark = "Optional path to your Proton runner" };
        var neuralModel = new TextBox { Watermark = "Optional path to your owned nvngx_dlssnr.dll" };
        var neuralHip = new TextBox { Watermark = "Optional local libamdhip64.so.7 (applied in step 1)" };
        bool neuralHipDirty = false;
        neuralProton.TextChanged += (_, _) => neuralApproval.IsChecked = false;
        neuralModel.TextChanged += (_, _) => neuralApproval.IsChecked = false;
        neuralOverrides.Children.Add(neuralProton);
        var chooseNeuralProton = Button("BROWSE PROTON RUNNER");
        chooseNeuralProton.Click += async (_, _) =>
        {
            var path = await PickFileAsync("Select your Proton runner", new FilePickerFileType("Proton runner")
                { Patterns = new[] { "proton", "*" } });
            if (path is not null) neuralProton.Text = path;
        };
        neuralOverrides.Children.Add(chooseNeuralProton);
        neuralOverrides.Children.Add(neuralModel);
        var chooseNeuralModel = Button("BROWSE OWNED NR DLL");
        chooseNeuralModel.Click += async (_, _) =>
        {
            var path = await PickFileAsync("Select your owned nvngx_dlssnr.dll", new FilePickerFileType("DLSS NR DLL")
                { Patterns = new[] { "nvngx_dlssnr.dll", "*.dll" } });
            if (path is not null) neuralModel.Text = path;
        };
        neuralOverrides.Children.Add(chooseNeuralModel);
        neuralOverrides.Children.Add(neuralHip);
        var chooseNeuralHip = Button("BROWSE NATIVE HIP7 LIBRARY");
        chooseNeuralHip.Click += async (_, _) =>
        {
            var path = await PickFileAsync("Select your installed ROCm HIP7 library", new FilePickerFileType("Native HIP7 library")
                { Patterns = new[] { "libamdhip64.so.7*", "*.so*" } });
            if (path is not null) neuralHip.Text = path;
        };
        neuralOverrides.Children.Add(chooseNeuralHip);
        neuralPanel.Children.Add(new Expander
        {
            Header = "Optional: Proton, owned NR model and native HIP7 sources",
            Content = neuralOverrides,
        });
        var neuralLab = new StackPanel { Spacing = 8 };
        neuralLab.Children.Add(neuralHubReadiness);
        neuralLab.Children.Add(neuralHubCard);
        neuralLab.Children.Add(neuralHubAdvancedExpander);
        var neuralLabExpander = new Expander
        {
            Header = "Separate NeuralHub 0.9.0 manager lab (not game setup)",
            Content = neuralLab, IsVisible = false,
        };
        neuralPanel.Children.Add(neuralLabExpander);

        var columns = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("*,*"),
            ColumnSpacing = 16,
        };
        var legacyCard = Panel(panel, new Thickness(16));
        var modernCard = Panel(neuralPanel, new Thickness(16));
        Grid.SetColumn(legacyCard, 0);
        Grid.SetColumn(modernCard, 1);
        columns.Children.Add(legacyCard);
        columns.Children.Add(modernCard);


        var sharedSteam = new StackPanel { Spacing = 9 };
        sharedSteam.Children.Add(Text("STEAM LAUNCH OPTIONS  /  SHARED GAME INTEGRATION",
            16, AccentBrush, FontWeight.Bold));
        sharedSteam.Children.Add(steamHelp);
        sharedSteam.Children.Add(steamPanel);


        var sharedAddons = new StackPanel { Spacing = 10 };
        sharedAddons.Children.Add(Text("SHARED GAME ADD-ONS  /  LEGACY + NEURALHUB",
            16, AccentBrush, FontWeight.Bold));
        sharedAddons.Children.Add(Text(
            "Managed per-game components are available independently of either runtime. " +
            "Their ZIPs and file ownership are verified, but compatibility with the " +
            "experimental NeuralHub rendering backend is not guaranteed. " +
            "Apply installs checked and removes unchecked components, backing up replaceable or modified files. " +
            "It does not change the selected runtime.",
            12, MutedBrush));
        sharedAddons.Children.Add(Text(
            "Core AMDNR host files and legacy *-Runtime.zip packages are " +
            "not optional add-ons. Their installed files remain managed by " +
            "their original owners.", 12, MutedBrush));
        sharedAddons.Children.Add(extraAddonOptions);
        sharedAddons.Children.Add(backupModifiedApproval);
        sharedAddons.Children.Add(addonConflicts);
        sharedAddons.Children.Add(applyAddons);
        sharedAddons.Children.Add(addonFeedback);
        var top = new Grid { ColumnDefinitions = new ColumnDefinitions("*,*"), ColumnSpacing = 16 };
        var hostCard = Panel(corePanel, new Thickness(16));
        var addonsCard = Panel(sharedAddons, new Thickness(16));
        Grid.SetColumn(hostCard, 0);
        Grid.SetColumn(addonsCard, 1);
        top.Children.Add(hostCard);
        top.Children.Add(addonsCard);
        _content.Children.Add(top);
        _content.Children.Add(columns);
        _content.Children.Add(Panel(sharedSteam, new Thickness(16)));

        bool ready = false;
        bool rollbackReady = false;
        bool bridgeInstalled = false;
        bool migrationPending = false;
        bool conflicts = false;
        string? compiler = null;
        string finalText = "";
        bool busy = false;
        bool syncingInstalledRuntime = false;
        bool catalogLoaded = false;
        string latestHost = "";
        BridgeRuntimeCatalog? hostCatalog = null;
        bool bridgeStatusKnown = false;
        bool neuralManaged = false;
        bool neuralNeedsAttention = false;
        bool neuralPreparationKnown = false;
        bool neuralPrepared = false;
        string neuralProvisionPhase = "not_started";
        string neuralDeploymentTarget = "";
        string neuralDeploymentWindows = "";
        bool neuralImportReady = false;
        bool neuralStageVerified = false;
        bool neuralNativeVerified = false;
        string neuralLastGpuTest = "Not run; native HIP is not proof of Proton GPU execution.";
        string neuralImportVersion = "";
        bool bootstrappingCatalog = false;
        int bridgeStatusRequest = 0;
        int neuralStatusRequest = 0;
        bool Busy() => busy || _busy;
        bool installationSynced = false;
        string? actualInstalledHost = null;
        string? actualInstalledRuntime = null;
        string? actualInstalledProxy = null;
        bool proxySynced = false;
        string? DefaultRuntime(string host) => hostCatalog?.Hosts.FirstOrDefault(x => x.Version == host)?.DefaultRuntime;
        NeuralHubChoice? SelectedNeural() => neuralVersionPicker.SelectedItem as NeuralHubChoice;
        string[] LegacyRuntimes(string host) => DisplayRuntimes(host)
            .Where(x => x is not ("lmxxf" or "latest") &&
                !((hostCatalog?.NeuralHub.Any(option => option.Version == x)) ?? false)).ToArray();
        bool IsSelectedLegacy() => Runtime() == "latest" && DisplayRuntimes(Host()).Contains("latest") ||
            LegacyRuntimes(Host()).Contains(Runtime());
        string? PreferredLegacyRuntime(string host, string? requested)
        {
            var options = DisplayRuntimes(host);
            bool Available(string? runtime) => runtime is not null &&
                (runtime == "lmxxf" || runtime == "latest" || LegacyRuntimes(host).Contains(runtime)) &&
                options.Contains(runtime);
            var defaultRuntime = DefaultRuntime(host);
            return Available(requested) ? requested : Available(defaultRuntime) ? defaultRuntime :
                options.FirstOrDefault(Available);
        }
        void SetLegacySelection(string? preferred)
        {
            var host = Host();
            runtimePicker.ItemsSource = DisplayRuntimes(host);
            legacyPicker.ItemsSource = LegacyRuntimes(host);
            runtimePicker.SelectedItem = PreferredLegacyRuntime(host, preferred);
            legacyPicker.SelectedItem = LegacyRuntimes(host).Contains(Runtime()) ? Runtime() : null;
        }
        async Task LoadHosts()
        {
            if (_backend is null || bootstrappingCatalog) return;
            bootstrappingCatalog = true;
            Buttons();
            try
            {
                var result = await _backend.RunWithProgressAsync(new[] { "--bridge-hosts-json", "--bridge-refresh-hosts" });
                if (result.ExitCode != 0) throw new InvalidOperationException(result.FailureMessage());
                hostCatalog = BridgeRuntimeCatalog.Parse(result.Output);
                var versions = hostCatalog.Hosts.Select(entry => entry.Version).ToArray();
                runtimeByHost.Clear();
                foreach (var host in hostCatalog.Hosts) runtimeByHost[host.Version] = host.Runtimes;
                latestHost = versions.Contains(hostCatalog.DefaultHost) ? hostCatalog.DefaultHost : versions[0];
                var previousHost = Host();
                var previousLegacy = Runtime();
                var previousNeural = SelectedNeural()?.Version;
                syncingInstalledRuntime = true;
                try
                {
                    hostPicker.ItemsSource = versions;
                    hostPicker.SelectedItem = versions.Contains(previousHost) ? previousHost : latestHost;
                    SetLegacySelection(string.IsNullOrEmpty(previousHost) ? null : previousLegacy);
                    neuralVersionPicker.ItemsSource = hostCatalog.NeuralHub;
                    neuralVersionPicker.SelectedItem = hostCatalog.NeuralHub.FirstOrDefault(x => x.Version == previousNeural)
                        ?? hostCatalog.NeuralHub.FirstOrDefault(x => x.Installable)
                        ?? hostCatalog.NeuralHub.FirstOrDefault();
                }
                finally { syncingInstalledRuntime = false; }
                catalogLoaded = true;
                await Check();
            }
            catch (Exception ex)
            {
                catalogLoaded = false;
                neuralPreparationKnown = false;
                await Check();
                state.Text = "Host catalog unavailable: " + ex.Message;
            }
            finally { bootstrappingCatalog = false; UpdateNeuralHubView(); Buttons(); }
        }
        async Task LoadOptionalAddons()
        {
            if (_backend is null) return;
            try
            {
                var installed = await _backend.InstalledComponentsAsync(gameExe);
                IReadOnlyList<ReleaseEntry> catalog;
                try { catalog = await _backend.ComponentsAsync(); }
                catch { catalog = Array.Empty<ReleaseEntry>(); }
                var supported = catalog.Where(x =>
                    !x.Asset.EndsWith("-Runtime.zip", StringComparison.OrdinalIgnoreCase) &&
                    !x.Asset.Contains("lmxxf", StringComparison.OrdinalIgnoreCase) &&
                    !x.Asset.Contains("neuralhub", StringComparison.OrdinalIgnoreCase) &&
                    !x.Prerelease)
                    .GroupBy(x => x.Asset.StartsWith("AMDNR-Mochi-", StringComparison.OrdinalIgnoreCase)
                        ? "AMDNR-Mochi" : x.Asset, StringComparer.OrdinalIgnoreCase)
                    .Select(x => x.First()).Take(8).ToList();
                // Include installed components even when no longer in the latest
                // release catalog, so they can be unchecked and removed.
                foreach (var component in installed)
                {
                    if (component.Asset.Contains("lmxxf", StringComparison.OrdinalIgnoreCase) ||
                        component.Asset.EndsWith("-Runtime.zip", StringComparison.OrdinalIgnoreCase))
                        continue; // Core neural runtimes are never optional add-ons.
                    if (!supported.Any(x => x.Asset.Equals(component.Asset,
                            StringComparison.OrdinalIgnoreCase)))
                        supported.Add(new ReleaseEntry(component.Tag ?? "",
                            component.Asset, component.Asset, 0, false));
                }
                // A setup/repair refresh must not discard choices the user
                // checked but has not applied yet.
                var pendingAddons = selectedAddons.Where(x =>
                    (x.Option.IsChecked == true) != installedAddons.ContainsKey(x.Release.Asset))
                    .ToDictionary(x => x.Release.Asset, x => x.Option.IsChecked == true,
                                  StringComparer.OrdinalIgnoreCase);
                installedAddons.Clear();
                foreach (var component in installed)
                    installedAddons[component.Asset] = component;
                selectedAddons.Clear();
                addonCatalogueLoaded = true;
                extraAddonOptions.Children.Clear();
                extraAddonOptions.Children.Add(addonCatalogueState);
                addonCatalogueState.Text = catalog.Count == 0
                    ? "Release catalog unavailable. Installed modules can still be unchecked and removed."
                    : "Check to install; uncheck to remove, then Apply Changes.";
                foreach (var release in supported)
                {
                    var existing = installedAddons.ContainsKey(release.Asset);
                    var damaged = existing && installedAddons[release.Asset].Modified.Count > 0;
                    var toggle = new CheckBox
                    {
                        Content = release.Name + (damaged ? " (missing/modified — needs attention)" : existing ? " (installed)" : ""),
                        Foreground = ForegroundBrush,
                        IsChecked = pendingAddons.TryGetValue(release.Asset, out var pendingChoice)
                            ? pendingChoice : existing,
                    };
                    toggle.IsCheckedChanged += (_, _) => Buttons();
                    extraAddonOptions.Children.Add(toggle);
                    if (release.Asset.StartsWith("AMDNR-Mochi-", StringComparison.OrdinalIgnoreCase))
                        extraAddonOptions.Children.Add(Text(
                            "Mochi requires separately prepared model weights. Installing its ZIP " +
                            "alone does not confirm the neural model can initialize.",
                            12, MutedBrush));
                    selectedAddons.Add((release, toggle));
                }
                backupModifiedApproval.IsVisible = installed.Any(x =>
                    x.Modified.Count > 0);
                confirmForce.IsVisible = true;
                if (!backupModifiedApproval.IsVisible)
                    backupModifiedApproval.IsChecked = false;
                Buttons();
            }
            catch (Exception ex)
            {
                addonCatalogueLoaded = false;
                addonCatalogueState.Text = "Add-on inventory unavailable: " + ex.Message;
                // Do not guess removal state when registry is unavailable.
                selectedAddons.Clear();
                installedAddons.Clear();
            }
        }

        void Buttons()
        {
            var active = Runtime();
            activeRuntimeStatus.Text = "Legacy bridge selection: " +
                (active == "lmxxf" ? "native AMDNR lmxxf" : 
                    active == "latest" ? "latest reviewed Daniel" : "Daniel " + active);
            selectedLegacyStatus.Text = active == "lmxxf"
                ? "Native AMDNR lmxxf selected. Choose a Daniel version here to switch."
                : "Selected legacy runtime: " + active;
            nativeRuntime.Content = active == "lmxxf"
                ? "NATIVE AMDNR (lmxxf)  ·  SELECTED" : "USE NATIVE AMDNR (lmxxf)";
            bool addOnsSelected = selectedAddons.Any(x =>
                (x.Option.IsChecked == true) != installedAddons.ContainsKey(x.Release.Asset));
            bool locked = Busy() || bootstrappingCatalog;
            bool writable = !locked && bridgeStatusKnown && !migrationPending;
            install.IsEnabled = writable && catalogLoaded && NativeAvailable();
            install.Content = neuralManaged ? "SWITCH TO NATIVE AMDNR" : "INSTALL AMDNR";
            install.IsVisible = !bridgeInstalled || neuralManaged;
            legacyInstall.IsEnabled = writable && catalogLoaded && IsSelectedLegacy() &&
                (!bridgeInstalled || actualInstalledRuntime == "lmxxf");
            legacyUpdate.IsEnabled = writable && catalogLoaded && bridgeInstalled && IsSelectedLegacy() &&
                (actualInstalledRuntime != Runtime() || actualInstalledHost != Host());
            legacyRemove.IsEnabled = writable && catalogLoaded && !neuralManaged &&
                bridgeInstalled && actualInstalledRuntime is not null && actualInstalledRuntime != "lmxxf" &&
                actualInstalledHost is not null && DisplayRuntimes(actualInstalledHost).Contains("lmxxf");
            updateHost.IsVisible = bridgeInstalled && !neuralManaged;
            chooseLatest.IsVisible = bridgeInstalled && catalogLoaded &&
                actualInstalledHost is not null && actualInstalledHost != latestHost;
            chooseLatest.IsEnabled = !locked;
            updateHost.IsEnabled = writable && bridgeInstalled && catalogLoaded && !neuralManaged &&
                actualInstalledHost != Host() && actualInstalledRuntime is not null &&
                DisplayRuntimes(Host()).Contains(actualInstalledRuntime);
            uninstall.IsVisible = !neuralManaged;
            uninstall.IsEnabled = writable && !neuralManaged && bridgeInstalled;
            forceUninstall.IsEnabled = !Busy() && confirmForce.IsChecked == true;
            refresh.IsEnabled = !locked;
            hostPicker.IsEnabled = !locked && catalogLoaded;
            proxyPicker.IsEnabled = !locked && catalogLoaded && !neuralManaged;
            applyProxy.IsEnabled = writable && bridgeInstalled && !neuralManaged &&
                actualInstalledProxy is not null && proxyPicker.SelectedItem is string chosenProxy &&
                chosenProxy != "auto" && chosenProxy != actualInstalledProxy;
            legacyPicker.IsEnabled = !locked && catalogLoaded && LegacyRuntimes(Host()).Length > 0;
            latestLegacy.IsEnabled = !locked && catalogLoaded && DisplayRuntimes(Host()).Contains("latest");
            nativeRuntime.IsEnabled = !locked && catalogLoaded && NativeAvailable();
            applyAddons.IsEnabled = !locked && bridgeStatusKnown && !migrationPending && addonCatalogueLoaded && addOnsSelected;
            foreach (var (_, option) in selectedAddons) option.IsEnabled = !locked;

            var neural = SelectedNeural();
            bool sameNeuralPair = neuralManaged && actualInstalledHost == Host() && actualInstalledRuntime == neural?.Version;
            bool neuralWritable = writable && catalogLoaded && neuralPreparationKnown && neural?.Installable == true;
            neuralVersionPicker.IsEnabled = !locked && catalogLoaded && hostCatalog?.NeuralHub.Length > 0;
            var managerReady = neuralProvisionPhase is "manager_ready" or "manager_closed" or "prepared";
            neuralPrepare.IsEnabled = neuralWritable && neuralApproval.IsChecked == true;
            neuralManager.IsEnabled = neuralWritable && managerReady && !neuralHipDirty && neuralApproval.IsChecked == true;
            neuralSetup.IsEnabled = neuralWritable &&
                !neuralHipDirty && (neuralProvisionPhase == "prepared" || (neuralProvisionPhase == "manager_closed" && neuralStageVerified)) &&
                neuralApproval.IsChecked == true;
            neuralSetup.Content = sameNeuralPair && neuralPrepared ? "3. REPAIR NEURALHUB" : "3. COMPLETE AMDNR INTEGRATION";
            neuralSmoke.IsEnabled = neuralWritable && managerReady && !neuralHipDirty && neuralApproval.IsChecked == true;
            neuralDependencyStage.Text = "1. Dependencies: " + (neuralProvisionPhase == "staging_stale" ? "refresh required" :
                managerReady ? (neuralNativeVerified ? "prepared; native HIP probe recorded" : "workspace recorded; run step 1 to verify native HIP") : "not verified");
            neuralVendorStage.Text = "2. Vendor model / staging: " + (neuralPrepared || neuralStageVerified ? "verified" :
                neuralProvisionPhase == "manager_closed" ? "verification failed — reopen manager" : "not verified");
            neuralLiveStage.Text = "3. Live game: " + (sameNeuralPair && !neuralNeedsAttention ? "selected payload verified; rendering untested" :
                sameNeuralPair ? "repair required" : "current runtime: " + (actualInstalledRuntime ?? "none") + " — integration required");
            neuralGpuStage.Text = "Optional HIP GPU validation: " + neuralLastGpuTest;
            if (neuralHipDirty)
                neuralDependencyStage.Text += " · HIP source changed; repeat step 1";
            if (neuralApproval.IsChecked != true)
                neuralDependencyStage.Text += " · approval required";
            neuralRemove.IsVisible = neuralManaged && !migrationPending;
            neuralRecover.IsVisible = bridgeStatusKnown && migrationPending;
            neuralRemoveApproval.IsVisible = neuralManaged || neuralRecover.IsVisible;
            // Recovery may be possible even before there is an intact managed record.
            neuralRemove.IsEnabled = writable && neuralManaged && neuralRemoveApproval.IsChecked == true;
            neuralRecover.IsEnabled = !locked && neuralRecover.IsVisible && neuralRemoveApproval.IsChecked == true;
            neuralApproval.IsEnabled = !locked && neural?.Installable == true;
            neuralRemoveApproval.IsEnabled = !locked;
            neuralRefresh.IsEnabled = !locked;
            neuralOverrides.IsEnabled = !locked;
            neuralLabExpander.IsEnabled = !locked;
            moreAddons.IsEnabled = !locked;
            details.IsEnabled = !locked;
            addonConflicts.Text = "Apply backs up replaceable files automatically. " +
                "Unsafe or other managed-file conflicts remain protected.";
        }

        string steamReadStatus = "unavailable";
        async Task PreviewSteam(string? manual = null)
        {
            if (manual is not null && steamReadStatus is not ("found" or "empty") &&
                string.IsNullOrWhiteSpace(manual))
            {
                steamStatus.Text = "Steam's actual launch options could not be read. " +
                    "Paste them into the field above before reviewing; " +
                    "an empty field does not prove Steam options are empty.";
                copy.IsEnabled = false;
                return;
            }
            var args = new List<string> { "--bridge-steam-preview-json", "--exe", gameExe };
            if (manual is not null)
            {
                if (manual.Length > 8192)
                {
                    steamStatus.Text = "Launch options are too long to merge automatically.";
                    copy.IsEnabled = false;
                    return;
                }
                args.Add("--bridge-existing-options");
                args.Add(manual);
            }
            try
            {
                var (exit, raw) = await _backend.RunAsync(args);
                if (exit != 0) throw new InvalidOperationException(raw);
                using var doc = JsonDocument.Parse(raw);
                var root = doc.RootElement;
                string Get(string key) => root.TryGetProperty(key, out var item) &&
                    item.ValueKind == JsonValueKind.String ? item.GetString() ?? "" : "";
                string[] GetArray(string key) =>
                    root.TryGetProperty(key, out var item) && item.ValueKind == JsonValueKind.Array
                    ? item.EnumerateArray().Select(x => x.GetString() ?? "").ToArray()
                    : Array.Empty<string>();
                string status = Get("steam_status");
                if (manual is null)
                {
                    steamReadStatus = status;
                    if (status == "found" || status == "empty")
                        current.Text = Get("existing");
                }
                finalText = Get("preview");
                finalOptions.Text = string.IsNullOrWhiteSpace(finalText)
                    ? "No safe automatic change. Review the current options and warnings below."
                    : finalText;
                var composeStatus = Get("compose_status");
                optionContext.Text = composeStatus == "already_configured"
                    ? "Current reviewed AMDNR command is already configured. No change is needed."
                    : !bridgeInstalled
                        ? "Proposed bridge wrapper only; it is not installed yet. " +
                          "Do not apply this preview until the bridge is installed."
                        : "Review the proposed command before copying it into Steam. " +
                          "No Steam settings are changed automatically.";
                var removed = GetArray("removed");
                var kept = GetArray("kept");
                var warnings = GetArray("review");
                cleaned.Text = (removed.Length > 0
                    ? "REMOVE: " + string.Join("; ", removed) + "\n"
                    : "REMOVE: nothing verified as obsolete\n") +
                    "KEEP: " + (kept.Length > 0 ? string.Join("; ", kept) :
                    "unrelated launch flags") +
                    (warnings.Length > 0 ? "\nREVIEW: " + string.Join("; ", warnings) : "");
                steamStatus.Text = status switch
                {
                    "found" => "Loaded from Steam (read-only).",
                    "empty" => "No Steam options found.",
                    "manual" => "Previewing your manually entered options.",
                    _ => "Steam options could not be read reliably. Paste the active options above."
                };
                copy.IsEnabled = bridgeInstalled && !string.IsNullOrWhiteSpace(finalText);
            }
            catch (Exception ex)
            {
                steamStatus.Text = "Steam launch preview unavailable: " + ex.Message;
                copy.IsEnabled = false;
            }
        }

        async Task Check()
        {
            var request = ++bridgeStatusRequest;
            neuralStatusRequest++;
            bridgeStatusKnown = false;
            neuralPreparationKnown = false;
            copy.IsEnabled = false;
            installedVersion.Text = "Checking managed installation…";
            Buttons();
            try
            {
                var statusArgs = new List<string> { "--bridge-status-json", "--exe", gameExe };
                if (catalogLoaded && RuntimeAvailable()) statusArgs.AddRange(new[]
                    { "--bridge-runtime", Runtime(), "--bridge-host-version", Host() });
                var result = await _backend.RunWithProgressAsync(statusArgs);
                if (request != bridgeStatusRequest) return;
                if (result.ExitCode != 0) throw new InvalidOperationException(result.FailureMessage());
                using var doc = JsonDocument.Parse(result.Output);
                var root = doc.RootElement;
                ready = root.GetProperty("prepared").GetBoolean();
                bridgeInstalled = root.GetProperty("community_installed").GetBoolean();
                neuralManaged = BridgeRuntimeCatalog.IsManagedNeuralHub(root);
                neuralNeedsAttention = BridgeRuntimeCatalog.ReadString(root, "status") == "needs_attention";
                migrationPending = BridgeRuntimeCatalog.RequiresRecovery(root);
                rollbackReady = root.TryGetProperty("rollback_prepared", out var rollbackState) &&
                    rollbackState.ValueKind == JsonValueKind.True;
                actualInstalledHost = root.TryGetProperty("installed_host_version", out var savedHost) &&
                    savedHost.ValueKind == JsonValueKind.String ? savedHost.GetString() : null;
                actualInstalledProxy = root.TryGetProperty("installed_proxy", out var savedProxy) &&
                    savedProxy.ValueKind == JsonValueKind.String ? savedProxy.GetString() : null;
                if (!proxySynced && actualInstalledProxy is not null)
                {
                    proxySynced = true;
                    proxyPicker.SelectedItem = actualInstalledProxy;
                }
                proxyStatus.Text = bridgeInstalled ? "Installed proxy: " + (actualInstalledProxy ?? "unknown") +
                    ". The bridge wrapper manages Wine overrides." : "Auto selects a free supported proxy.";
                actualInstalledRuntime = root.TryGetProperty("installed_runtime", out var savedRuntime) &&
                    savedRuntime.ValueKind == JsonValueKind.String ? savedRuntime.GetString() : null;
                if (bridgeInstalled && !installationSynced && catalogLoaded)
                {
                    syncingInstalledRuntime = true;
                    try
                    {
                        if (actualInstalledHost is not null && runtimeByHost.ContainsKey(actualInstalledHost))
                        {
                            hostPicker.SelectedItem = actualInstalledHost;
                            SetLegacySelection(actualInstalledRuntime);
                        }
                        if (neuralManaged && hostCatalog?.NeuralHub.FirstOrDefault(x => x.Version == actualInstalledRuntime)
                            is { } installedOption)
                            neuralVersionPicker.SelectedItem = installedOption;
                        installationSynced = true;
                    }
                    finally { syncingInstalledRuntime = false; }
                    // Refresh staging readiness for the now-selected installed profile.
                    await Check();
                    return;
                }
                updateHint.Text = bridgeInstalled && actualInstalledHost is not null &&
                    actualInstalledHost != latestHost
                    ? "New upstream host available: AMDNR " + latestHost +
                      ". Use the latest-version button to choose it."
                    : bridgeInstalled ? "The installed host is the latest listed version."
                    : "Latest listed host: AMDNR " + latestHost;
                installedVersion.Text = bridgeInstalled
                    ? "Managed AMDNR: " + (actualInstalledHost ?? "unknown host") +
                      " · runtime: " + (actualInstalledRuntime ?? "unknown")
                    : "No managed AMDNR bridge installation detected.";
                conflicts = root.TryGetProperty("conflicts", out var foundConflicts) && foundConflicts.GetArrayLength() > 0;
                replaceApproval.IsVisible = conflicts && !bridgeInstalled;
                bool versionChanged = actualInstalledHost != Host() ||
                    actualInstalledRuntime != Runtime();
                bool needsHostPreparation = RuntimeAvailable() && (!bridgeInstalled ? !ready :
                    versionChanged && (!ready || (!neuralManaged && !rollbackReady)));
                compilerApproval.IsVisible = needsHostPreparation;
                compilerSource.IsVisible = needsHostPreparation;
                state.Text = migrationPending ? "Interrupted operation requires recovery; changes are blocked."
                    : neuralManaged ? "NeuralHub is managed in its panel below. Switching to a legacy runtime " +
                        "uses the selected host and may require a verified compiler."
                    : bridgeInstalled
                        ? !versionChanged ? "Linux ROCm Bridge record matches this host/runtime selection."
                            : ready && rollbackReady ? "Selected version and rollback package are ready."
                            : "Version update will prepare missing verified staging packages first."
                        : ready ? "Selected AMDNR package is prepared."
                        : "Selected legacy runtime needs bridge preparation.";
                neuralInstalledStatus.Text = neuralManaged
                    ? "Managed NeuralHub: " + (actualInstalledRuntime ?? "unknown runtime") + " / AMDNR " +
                        (actualInstalledHost ?? "unknown host") + " · " +
                        (migrationPending ? "recovery required" : neuralNeedsAttention ? "needs attention" :
                         "installation recorded; rendering not verified")
                    : migrationPending ? "Recovery required. A complete NeuralHub installation cannot be confirmed."
                    : "No managed NeuralHub installation detected. Current runtime: " + (actualInstalledRuntime ?? "none") + ".";
                if (neuralManaged && root.TryGetProperty("problems", out var neuralProblems) &&
                    neuralProblems.ValueKind == JsonValueKind.Array)
                    foreach (var problem in neuralProblems.EnumerateArray())
                        neuralInstalledStatus.Text += Environment.NewLine + problem.GetString();
                if (root.TryGetProperty("configuration_warnings", out var configWarnings) &&
                    configWarnings.ValueKind == JsonValueKind.Array)
                    foreach (var warning in configWarnings.EnumerateArray())
                        neuralInstalledStatus.Text += Environment.NewLine + warning.GetString();
                if (neuralManaged && root.TryGetProperty("modified_configs", out var configs) &&
                    configs.ValueKind == JsonValueKind.Array && configs.GetArrayLength() > 0)
                    neuralInstalledStatus.Text += Environment.NewLine + "Managed configuration has user edits; repair preserves a recovery copy.";
                if (needsHostPreparation && compiler is null)
                {
                    var (discoveryExit, discovered) = await _backend.RunAsync(
                        new[] { "--bridge-discover-json", "--exe", gameExe });
                    if (request != bridgeStatusRequest) return;
                    if (discoveryExit == 0)
                    {
                        using var info = JsonDocument.Parse(discovered);
                        var candidates = info.RootElement.GetProperty("compiler_candidates");
                        if (candidates.GetArrayLength() > 0)
                            compiler = candidates[0].GetProperty("path").GetString();
                    }
                }
                compilerSource.Text = compiler is null
                    ? "No verified compiler candidate found. Use Advanced bridge diagnostics."
                    : "Compiler to verify: " + compiler;
                if (compiler is null && !ready) compilerApproval.IsChecked = false;
                bridgeStatusKnown = true;
                Buttons();
                await Task.WhenAll(PreviewSteam(), CheckNeuralPreparation());
            }
            catch (Exception ex)
            {
                if (request != bridgeStatusRequest) return;
                ready = false;
                bridgeStatusKnown = false;
                installedVersion.Text = "Managed installation state is unknown.";
                state.Text = "Bridge status unavailable: " + ex.Message;
                neuralInstalledStatus.Text = "NeuralHub installation status unavailable. No changes allowed.";
                Buttons();
            }
        }

        async Task CheckNeuralPreparation()
        {
            var request = ++neuralStatusRequest;
            var choice = SelectedNeural();
            var host = Host();
            neuralPreparationKnown = false;
            neuralPrepared = false;
            neuralProvisionPhase = "not_started";
            neuralDeploymentTarget = "";
            neuralDeploymentWindows = "";
            neuralImportReady = false;
            neuralStageVerified = false;
            neuralNativeVerified = false;
            neuralLastGpuTest = "Not run; native HIP is not proof of Proton GPU execution.";
            neuralImportVersion = "";
            neuralPreparationStatus.Text = "";
            Buttons();
            if (!catalogLoaded || choice?.Installable != true || string.IsNullOrEmpty(host)) return;
            neuralPreparationStatus.Text = "Checking preparation for this host/runtime…";
            try
            {
                var args = new List<string> { "--bridge-status-json", "--exe", gameExe,
                    "--bridge-host-version", host, "--bridge-runtime", choice.Version };
                if (!string.IsNullOrWhiteSpace(neuralProton.Text))
                    args.AddRange(new[] { "--bridge-proton", neuralProton.Text.Trim() });
                if (!string.IsNullOrWhiteSpace(neuralModel.Text))
                    args.AddRange(new[] { "--bridge-model", neuralModel.Text.Trim() });
                neuralIdentity.Text = await _backend.IdentityAsync();
                var result = await _backend.RunWithProgressAsync(args);
                if (request != neuralStatusRequest || Host() != host || SelectedNeural() != choice) return;
                if (result.ExitCode != 0) throw new InvalidOperationException(result.FailureMessage());
                using var doc = JsonDocument.Parse(result.Output);
                var root = doc.RootElement;
                if (BridgeRuntimeCatalog.ReadString(root, "host_version") != host ||
                    BridgeRuntimeCatalog.ReadString(root, "selected_runtime") != choice.Version)
                    throw new InvalidOperationException("The backend did not confirm the requested host/runtime.");
                var recovery = BridgeRuntimeCatalog.RequiresRecovery(root);
                neuralPreparationKnown = !recovery;
                neuralPrepared = BridgeRuntimeCatalog.IsPrepared(root, host, choice.Version);
                if (root.TryGetProperty("vendor_provision", out var provision))
                {
                    neuralProvisionPhase = BridgeRuntimeCatalog.ReadString(provision, "phase") ?? "not_started";
                    neuralDeploymentTarget = BridgeRuntimeCatalog.ReadString(provision, "deployment_target") ?? "";
                    neuralDeploymentWindows = BridgeRuntimeCatalog.ReadString(provision, "deployment_windows") ?? "";
                    neuralImportReady = provision.TryGetProperty("import_ready", out var importReady) && importReady.ValueKind == JsonValueKind.True;
                    neuralImportVersion = BridgeRuntimeCatalog.ReadString(provision, "model_version") ?? "";
                    neuralStageVerified = provision.TryGetProperty("stage_verified", out var staged) && staged.ValueKind == JsonValueKind.True;
                    neuralNativeVerified = provision.TryGetProperty("native_hip_probe", out var native) && native.ValueKind == JsonValueKind.Object;
                    if (!string.IsNullOrWhiteSpace(neuralHip.Text) &&
                        BridgeRuntimeCatalog.ReadString(provision, "native_hip_override") != neuralHip.Text.Trim())
                        neuralHipDirty = true;
                    if (provision.TryGetProperty("gpu_smoke", out var smoke) && smoke.ValueKind == JsonValueKind.Object)
                        neuralLastGpuTest = (smoke.TryGetProperty("passed", out var passed) && passed.ValueKind == JsonValueKind.True)
                            ? "Last test passed (" + (BridgeRuntimeCatalog.ReadString(smoke, "gpu_arch") ?? "GPU") + "); rendering untested."
                            : "Last test failed: " + (BridgeRuntimeCatalog.ReadString(smoke, "error") ?? BridgeRuntimeCatalog.ReadString(smoke, "stage") ?? "see operation log");
                }
                var provisionError = root.TryGetProperty("vendor_provision", out var details)
                    ? BridgeRuntimeCatalog.ReadString(details, "error") : null;
                neuralPreparationStatus.Text = recovery ? "Interrupted operation requires recovery; changes are blocked."
                    : !string.IsNullOrWhiteSpace(provisionError) ? provisionError
                    : neuralPrepared ? "Cached vendor deployment ready. You can repeat steps 1 and 2, or complete integration directly. Rendering is not verified."
                    : neuralProvisionPhase == "prepared" ? "Cached payload needs repair. Complete integration to rebuild from the vendor deployment."
                    : neuralProvisionPhase == "manager_closed" ? "Vendor model and staging loader verified. Complete integration into the live game."
                    : neuralProvisionPhase == "manager_ready" ? "Dependencies ready. Launch the manager, import your NR model, and install to the staging executable below."
                    : "First install the selected NeuralHub manager and compatibility dependencies.";
                if (root.TryGetProperty("vendor_provision", out var sourceDetails) &&
                    BridgeRuntimeCatalog.ReadString(sourceDetails, "native_hip_source") is { } source)
                    neuralPreparationStatus.Text += Environment.NewLine + "Prepared native HIP source: " + source;
                if (root.TryGetProperty("vendor_provision", out var probeDetails) &&
                    probeDetails.TryGetProperty("native_hip_probe", out var hipProbe) && hipProbe.ValueKind == JsonValueKind.Object)
                {
                    neuralPreparationStatus.Text += Environment.NewLine + "Native HIP probe: runtime " +
                        hipProbe.GetProperty("runtime_version_raw").GetRawText() + ", driver " +
                        hipProbe.GetProperty("driver_version_raw").GetRawText() + ", visible GPUs " +
                        hipProbe.GetProperty("device_count").GetRawText() + ". Proton GPU execution not yet verified.";
                }
                if (neuralDeploymentTarget.Length > 0 && (neuralProvisionPhase is "manager_ready" or "manager_closed" or "prepared"))
                {
                    neuralPreparationStatus.Text += Environment.NewLine + Environment.NewLine +
                        (neuralImportReady ? "NR model ready (" + neuralImportVersion + ")." : "The launcher checks the local model cache when you launch NeuralHub.") +
                        Environment.NewLine + "1. Click Import nvngx_dlssnr.dll in NeuralHub." +
                        Environment.NewLine + @"2. Open This PC > C: > AMDNR-Import and select nvngx_dlssnr.dll." +
                        Environment.NewLine + @"   File: C:\AMDNR-Import\nvngx_dlssnr.dll" +
                        Environment.NewLine + "3. In Add Game, open This PC > C: > AMDNR-Game and select " + Path.GetFileName(neuralDeploymentTarget) + "." +
                        Environment.NewLine + "   File: " + neuralDeploymentWindows +
                        Environment.NewLine + "Install the NeuralHub loader there, then close the manager." +
                        Environment.NewLine + "If the import folder is empty, choose your own NR source DLL.";
                }
            }
            catch (Exception ex)
            {
                if (request != neuralStatusRequest) return;
                neuralPreparationStatus.Text = "Preparation status unavailable: " + ex.Message;
            }
            finally { if (request == neuralStatusRequest) Buttons(); }
        }

        async Task ManageNeuralHub(string action)
        {
            var recovering = action == "recover";
            if (Busy() || !bridgeStatusKnown || migrationPending != recovering) return;
            var removing = action == "remove";
            var restoring = removing || recovering;
            var preparing = action == "prepare";
            var launchingManager = action == "manager";
            var testing = action == "smoke";
            var provisioning = preparing || launchingManager;
            var choice = SelectedNeural();
            var host = Host();
            var version = choice?.Version ?? "";
            if (restoring ? ((!recovering && !neuralManaged) || neuralRemoveApproval.IsChecked != true)
                : (!neuralPreparationKnown || choice?.Installable != true || neuralApproval.IsChecked != true)) return;
            var command = recovering ? "--bridge-recover-migration" : removing ? "--bridge-remove" :
                preparing ? "--bridge-prepare-neuralhub" : launchingManager ? "--bridge-launch-neuralhub-manager" : testing ? "--bridge-neuralhub-smoke" : bridgeInstalled ? "--bridge-update" : "--bridge-install";
            var args = new List<string> { command,
                restoring ? "--approve-bridge-remove" : "--approve-bridge-install", "--exe", gameExe };
            if (!restoring)
            {
                args.AddRange(new[] { "--bridge-host-version", host, "--bridge-runtime", version });
                foreach (var (flag, value) in new[]
                {
                    ("--bridge-proton", neuralProton.Text?.Trim() ?? ""),
                    ("--bridge-model", neuralModel.Text?.Trim() ?? "")
                })
                {
                    if (value.Length == 0) continue;
                    if (!Path.IsPathFullyQualified(value) || !File.Exists(value))
                    {
                        neuralFeedback.Text = "Choose an existing file for the optional Proton runner or model source.";
                        return;
                    }
                    args.AddRange(new[] { flag, value });
                }
            }
            if (preparing && !string.IsNullOrWhiteSpace(neuralHip.Text))
            {
                var hip = neuralHip.Text.Trim();
                if (!Path.IsPathFullyQualified(hip) || !File.Exists(hip))
                {
                    neuralFeedback.Text = "Choose an existing installed libamdhip64.so.7 library.";
                    return;
                }
                args.AddRange(new[] { "--bridge-native-hip", hip });
            }
            busy = true;
            _busy = true;
            _neuralHubOperationActive = true;
            Buttons();
            neuralProgress.IsVisible = true;
            neuralFeedback.Text = restoring ? "Restoring the managed game files and Proton settings…"
                : preparing ? "Installing NeuralHub and compiling Linux compatibility dependencies…"
                : launchingManager ? @"In NeuralHub: import C:\AMDNR-Import\nvngx_dlssnr.dll. Then Add Game: " + neuralDeploymentWindows
                : testing ? "Testing HIP module execution in an isolated Proton prefix…"
                : "Verifying the vendor deployment and integrating with AMDNR…";
            _status.Text = neuralFeedback.Text;
            var acceptProgress = true;
            string operationLog = "";
            try
            {
                var progress = new Progress<string>(message =>
                {
                    if (!acceptProgress) return;
                    neuralFeedback.Text = message;
                    _status.Text = message;
                });
                var result = await _backend.RunWithProgressAsync(args, progress);
                acceptProgress = false;
                operationLog = result.Diagnostics.Split('\n').LastOrDefault(line => line.StartsWith("Operation log: ", StringComparison.Ordinal))?.Trim() ?? "";
                if (result.ExitCode != 0) throw new InvalidOperationException(result.FailureMessage());
                if (provisioning)
                {
                    using var receipt = JsonDocument.Parse(result.Output);
                    var phase = BridgeRuntimeCatalog.ReadString(receipt.RootElement, "phase");
                    if (phase is not ("manager_ready" or "manager_closed" or "prepared"))
                        throw new InvalidOperationException("The backend did not confirm the requested provisioning step.");
                }
                if (preparing) neuralHipDirty = false;
                await Check();
                if (!bridgeStatusKnown || migrationPending || (provisioning && neuralProvisionPhase is not ("manager_ready" or "manager_closed" or "prepared")))
                    throw new InvalidOperationException("The resulting state could not be verified. Refresh NeuralHub status before retrying.");
                if (removing && neuralManaged)
                    throw new InvalidOperationException("A managed NeuralHub record remains. Check the recovery details before retrying.");
                if (!restoring && !provisioning && !testing && (!neuralManaged || !bridgeInstalled || neuralNeedsAttention ||
                    actualInstalledRuntime != version || actualInstalledHost != host))
                    throw new InvalidOperationException("The selected installation is not confirmed or needs attention. See managed status above.");
                var preservedAddonOverlays = Array.Empty<string>();
                if (!restoring && !provisioning && !testing && !string.IsNullOrWhiteSpace(result.Output))
                {
                    using var receipt = JsonDocument.Parse(result.Output);
                    preservedAddonOverlays = BridgeRuntimeCatalog.ReadStringArray(
                        receipt.RootElement, "preserved_addon_overlays");
                }
                neuralFeedback.Text = recovering ? "Interrupted operation recovered. Review the current managed status above."
                    : removing ? "Managed NeuralHub removed. Shared add-ons were not removed. Review any copied launcher command in Steam manually."
                    : preparing ? "Official manager and compatibility dependencies ready. Launch NeuralHub next."
                    : launchingManager ? "Manager closed. Staging is not the live game. Step 3 must verify the model and deploy the runtime before playing."
                    : testing ? "HIP GPU module execution and readback passed in Proton. This does not verify NeuralHub frames."
                    : "Managed NeuralHub payload and prefix verified. Review Steam launch options below; rendering is not verified.";
                if (preservedAddonOverlays.Length > 0)
                    neuralFeedback.Text += Environment.NewLine + "Verified optional add-on file(s) preserved: " +
                        string.Join(", ", preservedAddonOverlays) + ".";
                if (operationLog.Length > 0) neuralFeedback.Text += Environment.NewLine + operationLog;
                _status.Text = neuralFeedback.Text;
                await LoadOptionalAddons();
            }
            catch (Exception ex)
            {
                acceptProgress = false;
                await Check();
                neuralFeedback.Text = "NeuralHub operation stopped: " + ex.Message;
                if (operationLog.Length > 0 && !neuralFeedback.Text.Contains(operationLog))
                    neuralFeedback.Text += Environment.NewLine + operationLog;
                _status.Text = "NeuralHub operation needs attention.";
            }
            finally
            {
                neuralProgress.IsVisible = false;
                // One approval covers the three-step workflow for the selected pair.
                // Selection/input changes still revoke approval; preparation and
                // manager exit (including retryable failures) do not.
                if (!provisioning) neuralApproval.IsChecked = false;
                neuralRemoveApproval.IsChecked = false;
                _neuralHubOperationActive = false;
                _busy = false;
                busy = false;
                Buttons();
            }
        }

        async Task RunInstall(bool addonsOnly = false)
        {
            if (Busy() || !bridgeStatusKnown || migrationPending) return;
            if (!addonsOnly && !RuntimeAvailable())
            {
                feedback.Text = "This Daniel version cannot run on Linux yet. Choose a compatible version.";
                return;
            }
            if (addonsOnly && !selectedAddons.Any(x =>
                    (x.Option.IsChecked == true) != installedAddons.ContainsKey(x.Release.Asset))) return;
            if (!addonsOnly && !bridgeInstalled && conflicts && replaceApproval.IsChecked != true)
            {
                feedback.Text = "Approve backup and replacement of old hooks first.";
                return;
            }
            if (!addonsOnly && !bridgeInstalled && !ready && (compilerApproval.IsChecked != true ||
                           string.IsNullOrWhiteSpace(compiler) || !File.Exists(compiler)))
            {
                feedback.Text = "Confirm compiler provenance. If none was detected, open Advanced.";
                return;
            }
            busy = true;
            Buttons();
            try
            {
                // Backend validates approvals, source hashes and conflicts again.
                if (!addonsOnly && !bridgeInstalled)
                {
                if (!ready)
                {
                    state.Text = "Preparing AMDNR and the Linux bridge…";
                    var prepareArgs = new List<string>
                    {
                        "--bridge-prepare", compiler!, "--bridge-runtime", Runtime(),
                        "--bridge-host-version", Host()
                    };
                    var (preparedExit, prepared) = await _backend.RunAsync(prepareArgs);
                    if (preparedExit != 0) throw new InvalidOperationException(prepared);
                    ready = true;
                }
                state.Text = "Installing prepared AMDNR with ROCm Bridge…";
                var args = new List<string>
                {
                    "--bridge-install", "--approve-bridge-install",
                    "--bridge-runtime", Runtime(), "--bridge-host-version", Host(),
                    "--exe", gameExe, "--bridge-proxy", proxyPicker.SelectedItem as string ?? "auto",
                };
                if (conflicts && replaceApproval.IsChecked == true)
                    args.Add("--bridge-backup-and-replace");
                var (exit, result) = await _backend.RunAsync(args);
                if (exit != 0) throw new InvalidOperationException(result);
                }
                if (!addonsOnly)
                {
                    await Check();
                    if (!bridgeStatusKnown || !bridgeInstalled || migrationPending || actualInstalledHost != Host() ||
                        (Runtime() != "latest" && actualInstalledRuntime != Runtime()))
                        throw new InvalidOperationException("The selected installation was not verified. Refresh status before retrying.");
                    feedback.Text = "Managed AMDNR " + actualInstalledHost + " / " + actualInstalledRuntime +
                        " installed. Rendering is not verified.";
                    await LoadOptionalAddons();
                    return;
                }
                var added = new List<string>();
                var skipped = new List<string>();
                foreach (var (release, checkbox) in selectedAddons)
                {
                    if (checkbox.IsChecked == true) continue;
                    if (!installedAddons.TryGetValue(release.Asset, out var previous)) continue;
                    try
                    {
                        await _backend.RemoveComponentAsync(gameExe, release.Asset,
                            backupModified: previous.Modified.Count > 0);
                        added.Add("Removed " + release.Name);
                        installedAddons.Remove(release.Asset);
                    }
                    catch (Exception addonError)
                    {
                        skipped.Add("Could not remove " + release.Name + ": " + addonError.Message);
                    }
                }
                foreach (var (release, checkbox) in selectedAddons)
                {
                    if (checkbox.IsChecked != true || installedAddons.ContainsKey(release.Asset)) continue;
                    try
                    {
                        // Recheck each selected package at Apply time. The user
                        // authorizes backed-up replacement, never unsafe ownership conflicts.
                        var preview = await _backend.PreviewComponentAsync(
                            gameExe, release.Tag, release.Asset);
                        if (preview.SafetyLimitExceeded || preview.ManagedConflicts.Count > 0 ||
                            preview.ConflictCount > preview.ReplaceableCount)
                        {
                            skipped.Add(release.Name + ": " +
                                (preview.ManagedConflicts.Count > 0
                                    ? "bridge/managed files: " + string.Join(", ", preview.ManagedConflicts.Take(5))
                                    : "unsafe conflicts: " + string.Join(", ", preview.Conflicts.Take(5))));
                            continue;
                        }
                        var replacement = preview.ConflictCount > 0;
                        await _backend.InstallComponentAsync(
                            gameExe, release.Tag, release.Asset, replaceConflicts: replacement);
                        added.Add("Installed " + release.Name);
                    }
                    catch (Exception addonError)
                    {
                        skipped.Add(release.Name + " (" + addonError.Message + ")");
                    }
                }
                feedback.Text = (addonsOnly ? "Shared add-ons updated without changing the runtime. " :
                    "AMDNR with Linux bridge installed. ") +
                    (added.Count > 0 ? "Added: " + string.Join(", ", added) + ". " : "") +
                    (skipped.Count > 0 ? "Add-ons requiring review: " +
                        string.Join(", ", skipped) + ". " : "") +
                    (addonsOnly ? "No runtime installation was attempted." :
                        "Copy the final Steam launch options below.");
                addonFeedback.Text = feedback.Text;
                await Check();
                await LoadOptionalAddons();
            }
            catch (Exception ex)
            {
                feedback.Text = "Installation stopped: " + ex.Message;
                await Check();
            }
            finally
            {
                busy = false;
                Buttons();
            }
        }

        async Task<bool> SelectTarget(string target, string? targetHost = null)
        {
            var host = targetHost ?? Host();
            syncingInstalledRuntime = true;
            try
            {
                if (targetHost is not null)
                {
                    hostPicker.SelectedItem = targetHost;
                }
                SetLegacySelection(target);
            }
            finally { syncingInstalledRuntime = false; }
            await Check();
            return bridgeStatusKnown && host == Host() && target == Runtime();
        }
        proxyPicker.SelectionChanged += (_, _) => Buttons();
        applyProxy.Click += async (_, _) =>
        {
            if (busy || !bridgeInstalled || proxyPicker.SelectedItem is not string chosen || chosen == "auto") return;
            busy = true;
            Buttons();
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[]
                {
                    "--bridge-switch-proxy", "--approve-bridge-install", "--exe", gameExe,
                    "--bridge-proxy", chosen
                });
                if (exit != 0) throw new InvalidOperationException(raw);
                feedback.Text = "Managed proxy changed to " + chosen + ". Steam wrapper unchanged.";
                await Check();
            }
            catch (Exception ex) { feedback.Text = "Proxy change stopped: " + ex.Message; await Check(); }
            finally { busy = false; Buttons(); }
        };
        install.Click += async (_, _) =>
        {
            if (Busy() || !bridgeStatusKnown || migrationPending || !NativeAvailable()) return;
            if (!await SelectTarget("lmxxf")) return;
            if (neuralManaged) await SwitchSelectedPair();
            else if (!bridgeInstalled) await RunInstall();
        };
        applyAddons.Click += async (_, _) => await RunInstall(addonsOnly: true);
        chooseLatest.Click += (_, _) =>
        {
            if (catalogLoaded && !busy) hostPicker.SelectedItem = latestHost;
        };
        async Task SwitchSelectedPair()
        {
            if (_backend is null || Busy() || !bridgeStatusKnown || migrationPending || !bridgeInstalled ||
                !RuntimeAvailable() || (actualInstalledHost == Host() && actualInstalledRuntime == Runtime())) return;
            if ((!ready || (!neuralManaged && !rollbackReady)) &&
                (compilerApproval.IsChecked != true ||
                 string.IsNullOrWhiteSpace(compiler) || !File.Exists(compiler)))
            {
                feedback.Text = "Verify the compiler source to prepare this version and its rollback backup.";
                return;
            }
            busy = true;
            Buttons();
            try
            {
                if (!neuralManaged && !rollbackReady)
                {
                    if (actualInstalledHost is null || actualInstalledRuntime is null)
                        throw new InvalidOperationException("The installed host/runtime cannot be verified.");
                    state.Text = "Preparing the current AMDNR version for safe rollback…";
                    var (oldExit, oldOutput) = await _backend.RunAsync(new[]
                    {
                        "--bridge-prepare", compiler!, "--bridge-runtime", actualInstalledRuntime,
                        "--bridge-host-version", actualInstalledHost
                    });
                    if (oldExit != 0) throw new InvalidOperationException(oldOutput);
                    rollbackReady = true;
                }
                if (!ready)
                {
                    state.Text = "Preparing AMDNR " + Host() + " / " + Runtime() + "…";
                    var (prepareExit, prepareResult) = await _backend.RunAsync(new[]
                    {
                        "--bridge-prepare", compiler!, "--bridge-runtime", Runtime(),
                        "--bridge-host-version", Host()
                    });
                    if (prepareExit != 0) throw new InvalidOperationException(prepareResult);
                    ready = true;
                }
                state.Text = "Updating AMDNR with rollback protection…";
                var (exit, result) = await _backend.RunAsync(new[]
                {
                    "--bridge-update", "--approve-bridge-install", "--exe", gameExe,
                    "--bridge-runtime", Runtime(), "--bridge-host-version", Host()
                });
                if (exit != 0) throw new InvalidOperationException(result);
                await Check();
                if (!bridgeStatusKnown || neuralManaged || !bridgeInstalled || migrationPending ||
                    actualInstalledHost != Host() || (Runtime() != "latest" && actualInstalledRuntime != Runtime()))
                    throw new InvalidOperationException("The resulting legacy host/runtime was not verified. Refresh status before retrying.");
                feedback.Text = "Managed AMDNR now reports " + actualInstalledHost + " / " + actualInstalledRuntime +
                    ". Rendering is not verified.";
                await LoadOptionalAddons();
            }
            catch (Exception ex)
            {
                feedback.Text = "Version change stopped: " + ex.Message;
                await Check();
            }
            finally
            {
                busy = false;
                Buttons();
            }
        }
        updateHost.Click += async (_, _) =>
        {
            if (busy || actualInstalledRuntime is null ||
                !DisplayRuntimes(Host()).Contains(actualInstalledRuntime)) return;
            if (await SelectTarget(actualInstalledRuntime)) await SwitchSelectedPair();
        };
        async Task ApplyLegacy()
        {
            if (Busy() || !bridgeStatusKnown || migrationPending || !IsSelectedLegacy()) return;
            if (!await SelectTarget(Runtime())) return;
            if (bridgeInstalled) await SwitchSelectedPair();
            else await RunInstall();
        }
        legacyInstall.Click += async (_, _) => await ApplyLegacy();
        legacyUpdate.Click += async (_, _) => await ApplyLegacy();
        legacyRemove.Click += async (_, _) =>
        {
            if (busy || !bridgeInstalled || actualInstalledHost is null) return;
            if (await SelectTarget("lmxxf", actualInstalledHost)) await SwitchSelectedPair();
        };
        hostPicker.SelectionChanged += async (_, _) =>
        {
            if (!catalogLoaded || syncingInstalledRuntime) return;
            syncingInstalledRuntime = true;
            try
            {
                neuralApproval.IsChecked = false;
                SetLegacySelection(Runtime());
            }
            finally { syncingInstalledRuntime = false; }
            await Check();
        };
        neuralHubModelAuto.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            busy = true;
            neuralHubModelAuto.IsEnabled = false;
            neuralHubModelLocal.IsEnabled = false;
            neuralHubSourceStatus.Text = "Checking installed Steam games for your own compatible DLSS 5 NR DLL…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[] { "--neuralhub-nr-auto-prepare" });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                if (!result.RootElement.GetProperty("prepared").GetBoolean() ||
                    result.RootElement.GetProperty("installable").GetBoolean())
                    throw new InvalidOperationException("NeuralHub NR input does not have a safe receipt.");
                var version = result.RootElement.GetProperty("file_version").GetString();
                var cc = result.RootElement.GetProperty("cc_model_eligible").GetBoolean();
                neuralHubSourceStatus.Text =
                    "A user-owned DLSS NR " + version + " DLL was staged privately. " +
                    (cc ? "The CC model's minimum source version is met. "
                        : "Only the older HT model's source version is met. ") +
                    "The NVIDIA model has not yet been imported into NeuralHub; " +
                    "no game files were changed.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text =
                    "Automatic model discovery could not find a compatible owned copy. " +
                    "Use SELECT OWNED DLSS NR DLL if you have one in another location. " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubModelAuto.IsEnabled = true;
                neuralHubModelLocal.IsEnabled = true;
            }
        };
        neuralHubModelLocal.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            var selected = await PickFileAsync(
                "Select nvngx_dlssnr.dll from a DLSS 5 game you own",
                new FilePickerFileType("DLSS 5 Neural Rendering") {
                    Patterns = new[] { "nvngx_dlssnr.dll" }
                });
            if (string.IsNullOrWhiteSpace(selected)) return;
            busy = true;
            neuralHubModelAuto.IsEnabled = false;
            neuralHubModelLocal.IsEnabled = false;
            neuralHubSourceStatus.Text = "Validating your local DLSS 5 NR model DLL and its PE version…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(
                    new[] { "--neuralhub-nr-local-prepare", selected });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                if (!result.RootElement.GetProperty("prepared").GetBoolean() ||
                    result.RootElement.GetProperty("installable").GetBoolean())
                    throw new InvalidOperationException("NeuralHub NR model source was not staged safely.");
                neuralHubSourceStatus.Text =
                    "Your original DLSS NR DLL version " +
                    result.RootElement.GetProperty("file_version").GetString() +
                    " was staged privately with a checksum receipt. It has not been " +
                    "imported into NeuralHub or installed in the game.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text = "Owned DLSS NR model preparation stopped: " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubModelAuto.IsEnabled = true;
                neuralHubModelLocal.IsEnabled = true;
            }
        };
        neuralHubOfficial.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            busy = true;
            neuralHubOfficial.IsEnabled = false;
            neuralHubSource.IsEnabled = false;
            neuralHubSourceStatus.Text = "Downloading and verifying the publisher's NeuralHub v0.9.0 setup…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[] { "--neuralhub-official-prepare" });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                if (!result.RootElement.GetProperty("prepared").GetBoolean() ||
                    result.RootElement.GetProperty("installable").GetBoolean() ||
                    !result.RootElement.GetProperty("release_asset_sha256_verified").GetBoolean())
                    throw new InvalidOperationException("NeuralHub source preparation did not pass the publisher's release checksum.");
                neuralHubSourceStatus.Text =
                    "Original NeuralHub 0.9 setup verified. Attempting bounded offline host extraction " +
                    "(no Wine/vendor execution)…";
                var (hostExit, hostRaw) = await _backend.RunAsync(
                    new[] { "--neuralhub-embedded-host-prepare" });
                var hostMessage = hostExit == 0
                    ? "The embedded host was identified by its actual PE exports and staged. "
                    : "Offline host extraction could not verify the v0.9 manager layout. " +
                      "The isolated Proton preparation remains an optional fallback. ";
                neuralHubSourceStatus.Text =
                    hostMessage + "Searching owned Steam games for a compatible DLSS 5 NR model…";
                var (modelExit, modelRaw) = await _backend.RunAsync(
                    new[] { "--neuralhub-nr-auto-prepare" });
                if (modelExit == 0)
                {
                    using var modelResult = JsonDocument.Parse(modelRaw);
                    if (!modelResult.RootElement.GetProperty("prepared").GetBoolean() ||
                        modelResult.RootElement.GetProperty("installable").GetBoolean())
                        throw new InvalidOperationException("NeuralHub NR input staging did not return a safe receipt.");
                    var version = modelResult.RootElement.GetProperty("file_version").GetString();
                    var cc = modelResult.RootElement.GetProperty("cc_model_eligible").GetBoolean();
                    neuralHubSourceStatus.Text =
                        hostMessage + "Official setup and a user-owned NR input " + version +
                        " are staged in private cache. " +
                        (cc ? "CC model source version is eligible. "
                            : "The source version supports HT, not the newer CC model. ") +
                        "Model import, vendor execution, GPU rendering, and game installation " +
                        "have NOT occurred.";
                }
                else
                {
                    neuralHubSourceStatus.Text =
                        hostMessage + "Official NeuralHub 0.9 setup is staged. No compatible owned DLSS 5 NR " +
                        "DLL was found in installed Steam games. Use SELECT OWNED DLSS NR DLL " +
                        "to choose your copy from another location. No game files changed.";
                }
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text = "Official preparation failed; local-file option is available. " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubOfficial.IsEnabled = true;
                neuralHubSource.IsEnabled = true;
            }
        };
        neuralHubRunSetup.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            if (neuralHubLabConsent.IsChecked != true)
            {
                neuralHubSourceStatus.Text =
                    "To run the publisher's original Windows installer in Proton, " +
                    "first approve execution and acknowledge Wine's host-file access above.";
                return;
            }
            var proton = await PickFileAsync(
                "Select the installed Proton runner script named proton",
                new FilePickerFileType("Proton runner") { Patterns = new[] { "proton", "*" } });
            if (string.IsNullOrWhiteSpace(proton)) return;
            busy = true;
            neuralHubRunSetup.IsEnabled = false;
            neuralHubOfficial.IsEnabled = false;
            neuralHubLabImport.IsEnabled = false;
            neuralHubSource.IsEnabled = false;
            neuralHubSourceStatus.Text =
                "Preparing official setup and running it in a separate Proton test prefix…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[]
                {
                    "--neuralhub-lab-setup-proton", proton,
                    "--neuralhub-approve-vendor-execution",
                    "--neuralhub-acknowledge-host-access",
                });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                var outcome = result.RootElement.GetProperty("status").GetString() ?? "unknown";
                var staged = result.RootElement.GetProperty("host_staged").GetBoolean();
                if (staged)
                {
                    var (hipExit, hipRaw) = await _backend.RunAsync(new[]
                    {
                        "--neuralhub-lab-hip-config", "--neuralhub-approve-vendor-execution",
                    });
                    neuralHubSourceStatus.Text = hipExit == 0
                        ? "Original NeuralHub host staged; the isolated Proton profile's HIP backend " +
                          "is configured with a recovery journal. The game remains unchanged; " +
                          "NeuralHub 0.9 rendering is not yet validated."
                        : "Original NeuralHub host staged, but HIP configuration was blocked: " +
                          hipRaw + ". The game remains unchanged.";
                }
                else
                {
                    neuralHubSourceStatus.Text =
                        "The isolated setup result was " + outcome + ". No host was imported. " +
                        "The launcher did not edit the game's files. A separate GPU backend is still required.";
                }
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text = "Original setup preparation stopped: " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubRunSetup.IsEnabled = true;
                neuralHubOfficial.IsEnabled = true;
                neuralHubLabImport.IsEnabled = true;
                neuralHubSource.IsEnabled = true;
            }
        };
        neuralHubVerifyAndHip.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            if (neuralHubHipConsent.IsChecked != true)
            {
                neuralHubSourceStatus.IsVisible = true;
                neuralHubSourceStatus.Text =
                    "Approve the isolated NeuralHub HIP configuration change first.";
                return;
            }
            busy = true;
            neuralHubVerifyAndHip.IsEnabled = false;
            neuralHubSourceStatus.IsVisible = true;
            neuralHubSourceStatus.Text =
                "Checking the official imported NR index and DLL SHA-256 before changing HIP settings…";
            try
            {
                var (checkExit, checkRaw) = await _backend.RunAsync(
                    new[] { "--neuralhub-readiness-json" });
                if (checkExit != 0) throw new InvalidOperationException(checkRaw);
                using var checkedReport = JsonDocument.Parse(checkRaw);
                if (!checkedReport.RootElement.GetProperty("vendor_model_import_verified").GetBoolean())
                {
                    neuralHubSourceStatus.Text =
                        "The official NeuralHub data/index.ini and imported NR DLL could not be " +
                        "verified. Open the genuine manager and import your owned NR model; " +
                        "no HIP configuration was changed.";
                    return;
                }
                var (configExit, configRaw) = await _backend.RunAsync(new[]
                {
                    "--neuralhub-lab-hip-config", "--neuralhub-approve-vendor-execution",
                });
                if (configExit != 0) throw new InvalidOperationException(configRaw);
                using var configured = JsonDocument.Parse(configRaw);
                var outcome = configured.RootElement.GetProperty("changed").GetBoolean();
                neuralHubQuickStatus.Text =
                    "MODEL VERIFIED  /  isolated HIP configured. You can now open NeuralHub.";
                neuralHubSourceStatus.Text =
                    "Verified publisher-imported NR model and index. Isolated [Compute] Backend=HIP " +
                    (outcome ? "configured with a recovery journal." :
                     "was already set to HIP.") +
                    " No game files were changed; first NeuralHub neural-rendered frame remains unverified.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text =
                    "Model verification or isolated HIP configuration failed: " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubVerifyAndHip.IsEnabled = true;
            }
        };
        neuralHubCheckModel.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            busy = true;
            neuralHubCheckModel.IsEnabled = false;
            neuralHubSourceStatus.IsVisible = true;
            neuralHubQuickStatus.Text = "Checking the isolated official model index and file hash…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(
                    new[] { "--neuralhub-readiness-json" });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                var status = result.RootElement;
                if (status.GetProperty("vendor_model_import_verified").GetBoolean())
                {
                    var modelVersion = status.GetProperty("vendor_model_import_file_version").GetString();
                    neuralHubQuickStatus.Text = "MODEL READY  /  imported NR " + modelVersion +
                        " verified. Next: approve Step 2 and configure HIP.";
                    neuralHubSourceStatus.Text = "The original index.ini and NR DLL hashes match. " +
                        "No model download or re-import is needed. GPU rendering in a game is not yet verified.";
                }
                else
                {
                    neuralHubQuickStatus.Text = "MODEL NOT VERIFIED  /  import an owned NR DLL in the original manager.";
                    neuralHubSourceStatus.Text = "Approve Step 3 and open the NeuralHub manager to import your " +
                        "owned NVIDIA NR DLL. Then return to Step 1.";
                }
            }
            catch (Exception ex)
            {
                neuralHubQuickStatus.Text = "MODEL STATUS UNAVAILABLE";
                neuralHubSourceStatus.Text = "Couldn't verify the model: " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubCheckModel.IsEnabled = true;
            }
        };
        neuralHubOpenStore.Click += (_, _) =>
        {
            // The vendor-generated model index and imported DLLs live in this
            // isolated Proton app directory. Never modify or synthesize them.
            var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            var store = Path.Combine(home, ".cache", "amdnr-linux",
                "neuralhub09-webview-lab-v1", "compatdata", "pfx", "drive_c",
                "users", "steamuser", "AppData", "Local", "Danielblnc",
                "NeuralHub", "data");
            if (!Directory.Exists(store))
            {
                neuralHubSourceStatus.IsVisible = true;
                neuralHubSourceStatus.Text =
                    "The original NeuralHub 0.9 model store does not exist yet. " +
                    "Open NeuralHub and import your owned NR DLL first.";
                return;
            }
            try
            {
                var info = new ProcessStartInfo
                {
                    FileName = "xdg-open",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                info.ArgumentList.Add(store);
                Process.Start(info)?.Dispose();
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.IsVisible = true;
                neuralHubSourceStatus.Text =
                    "Unable to open the existing NeuralHub model store: " + ex.Message;
            }
        };
        neuralHubRunManager.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            if (neuralHubManagerConsent.IsChecked != true)
            {
                neuralHubSourceStatus.IsVisible = true;
                neuralHubSourceStatus.Text =
                    "Approve original NeuralHub execution and Wine host-file access above first.";
                return;
            }
            // Keep the hardware-tested X11/WebView2 presentation settings.
            if (string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("DISPLAY")))
            {
                neuralHubSourceStatus.IsVisible = true;
                neuralHubSourceStatus.Text =
                    "NeuralHub's verified Linux UI path needs an X11/XWayland DISPLAY.";
                return;
            }
            busy = true;
            neuralHubRunManager.IsEnabled = false;
            neuralHubSourceStatus.IsVisible = true;
            neuralHubSourceStatus.Text =
                "Preparing local Wine compatibility and opening NeuralHub 0.9 through Proton/X11 with the WebView2 " +
                "disable-GPU switch and a fresh browser profile (no backup). " +
                "Imported NR model and index remain untouched.";
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[]
                {
                    "--neuralhub-lab-manager",
                    "--neuralhub-auto-wine-bundle",
                    "--neuralhub-manager-x11",
                    "--neuralhub-fresh-webview-profile",
                    "--neuralhub-host-webview-disable-gpu",
                    "--neuralhub-approve-vendor-execution",
                    "--neuralhub-acknowledge-host-access",
                });
                if (exit != 0) throw new InvalidOperationException(raw);
                // The manager reports progress on stderr while running; Backend.RunAsync
                // combines that with JSON stdout. Do not parse the combined stream
                // as one JSON document after closing the vendor window.
                neuralHubQuickStatus.Text =
                    "MANAGER SESSION FINISHED  /  verify model readiness separately.";
                neuralHubSourceStatus.Text =
                    "NeuralHub 0.9 manager session finished. The original model files " +
                    "remain in the isolated NeuralHub/data store. No game installation " +
                    "was attempted; neural rendering on gfx1030 remains unverified.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text =
                    "Isolated NeuralHub manager launch failed: " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubRunManager.IsEnabled = true;
            }
        };
        neuralHubInterop.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            if (neuralHubInteropConsent.IsChecked != true)
            {
                neuralHubSourceStatus.Text =
                    "The GPU bridge test uses experimental HIP7 compute and may hang the GPU. " +
                    "Approve its separate consent checkbox first.";
                return;
            }
            var proton = await PickFileAsync(
                "Select the Proton runner script for the disposable D3D12/HIP check",
                new FilePickerFileType("Proton runner") { Patterns = new[] { "proton", "*" } });
            if (string.IsNullOrWhiteSpace(proton)) return;
            busy = true;
            neuralHubInterop.IsEnabled = false;
            neuralHubSourceStatus.Text =
                "Detecting the graphics GPU automatically; testing HIP7 D3D12 texture and its native HIP kernel…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[]
                {
                    "--neuralhub-gpu-interop-proton", proton,
                    "--neuralhub-approve-gpu-interop",
                });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                var passed = result.RootElement.GetProperty("gpu_interop_passed").GetBoolean();
                var kernelPassed = result.RootElement.GetProperty("hip_kernel_execution_verified").GetBoolean();
                var gpu = result.RootElement.TryGetProperty("gpu_arch", out var selectedGpu) &&
                          selectedGpu.ValueKind == JsonValueKind.String
                    ? selectedGpu.GetString() : "AMD GPU";
                neuralHubSourceStatus.Text = passed && kernelPassed
                    ? "The detected " + gpu + " GPU passed experimental imported-buffer texture " +
                      "creation and HIP kernel launch/readback. This does NOT verify NeuralHub " +
                      "model import, texture sampling or game rendering."
                    : "D3D12/HIP GPU prerequisites failed on the detected device in this test.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text =
                    "Experimental GPU bridge check did not pass: " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubInterop.IsEnabled = true;
            }
        };
        neuralHubRestoreHip.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            busy = true;
            neuralHubRestoreHip.IsEnabled = false;
            neuralHubSourceStatus.Text = "Restoring the isolated Proton NeuralHub configuration…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[] { "--neuralhub-lab-hip-restore" });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                if (!result.RootElement.GetProperty("restored").GetBoolean())
                    throw new InvalidOperationException("NeuralHub HIP recovery did not confirm restoration.");
                neuralHubSourceStatus.Text =
                    "The original global NeuralHub settings have been restored in the isolated " +
                    "Proton test prefix. Game files and your Steam prefix remain unchanged.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text =
                    "Isolated HIP recovery was not performed. The recovery journal is preserved: " +
                    ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubRestoreHip.IsEnabled = true;
            }
        };
        neuralHubLabImport.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            busy = true;
            neuralHubOfficial.IsEnabled = false;
            neuralHubLabImport.IsEnabled = false;
            neuralHubSource.IsEnabled = false;
            neuralHubSourceStatus.Text = "Checking the isolated NeuralHub Proton environment for an installed host…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(new[] { "--neuralhub-lab-import" });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                if (!result.RootElement.GetProperty("prepared").GetBoolean() ||
                    result.RootElement.GetProperty("installable").GetBoolean())
                    throw new InvalidOperationException("NeuralHub host import has no safe receipt.");
                neuralHubSourceStatus.Text =
                    "The existing isolated Proton-installed host is staged in the private cache. " +
                    "The game's files remain unchanged. Version and GPU compatibility still need validation.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text =
                    "No usable original NeuralHub host was found in the isolated Proton environment. " +
                    ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubOfficial.IsEnabled = true;
                neuralHubLabImport.IsEnabled = true;
                neuralHubSource.IsEnabled = true;
            }
        };
        neuralHubSource.Click += async (_, _) =>
        {
            if (busy || _backend is null) return;
            var selected = await PickFileAsync(
                "Select original NeuralHub_v0.9.0_setup.exe or neuralhub_host.dll",
                new FilePickerFileType("NeuralHub setup or host") {
                    Patterns = new[] { "NeuralHub_v0.9.0_setup.exe", "neuralhub_host.dll" }
                });
            if (string.IsNullOrWhiteSpace(selected)) return;
            busy = true;
            neuralHubSource.IsEnabled = false;
            neuralHubSourceStatus.Text = "Checking the host and preparing its original files…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(
                    new[] { "--neuralhub-host-prepare", selected });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                if (!result.RootElement.GetProperty("prepared").GetBoolean() ||
                    result.RootElement.GetProperty("installable").GetBoolean())
                    throw new InvalidOperationException("NeuralHub source preparation did not return a safe receipt.");
                var sourceKind = result.RootElement.GetProperty("source_kind").GetString();
                neuralHubSourceStatus.Text =
                    (sourceKind == "original_setup_executable"
                     ? "Your original NeuralHub setup is staged intact, without being executed. "
                     : "Your existing NeuralHub host and companion files are staged. ") +
                    "Local checksums do not verify official provenance. No game files changed. " +
                    "Installation remains unavailable until Linux GPU compatibility is validated.";
            }
            catch (Exception ex)
            {
                neuralHubSourceStatus.Text = "Source preparation stopped: " + ex.Message;
            }
            finally
            {
                busy = false;
                neuralHubSource.IsEnabled = true;
            }
        };
        void UpdateNeuralHubView()
        {
            var choice = catalogLoaded ? SelectedNeural() : null;
            var is09 = choice?.Version == "0.9.0";
            neuralChoiceStatus.Text = choice is null
                ? catalogLoaded ? "No NeuralHub runtimes in this catalog." : "NeuralHub catalog unavailable or not yet loaded."
                : choice.Installable
                    ? (string.IsNullOrWhiteSpace(choice.Reason) ? "Managed setup path available. GPU compatibility is not verified." : choice.Reason)
                    : "Managed setup unavailable. " + choice.Reason;
            neuralLabExpander.IsVisible = is09;
            neuralHubCard.IsVisible = is09;
            neuralHubAdvancedExpander.IsVisible = is09;
            neuralHubReadiness.IsVisible = is09;
            neuralHubModelAuto.IsVisible = is09;
            neuralHubModelLocal.IsVisible = is09;
            neuralHubOfficial.IsVisible = is09;
            neuralHubLabConsent.IsVisible = is09;
            neuralHubRunSetup.IsVisible = is09;
            neuralHubLabImport.IsVisible = is09;
            neuralHubRestoreHip.IsVisible = is09;
            neuralHubInteropConsent.IsVisible = is09;
            neuralHubInterop.IsVisible = is09;
            neuralHubSource.IsVisible = is09;
        }
        neuralVersionPicker.SelectionChanged += async (_, _) =>
        {
            if (syncingInstalledRuntime) return;
            neuralApproval.IsChecked = false;
            neuralFeedback.Text = "";
            UpdateNeuralHubView();
            await CheckNeuralPreparation();
        };
        neuralHip.TextChanged += (_, _) => { neuralHipDirty = true; neuralApproval.IsChecked = false; Buttons(); };
        neuralApproval.IsCheckedChanged += (_, _) => Buttons();
        neuralRemoveApproval.IsCheckedChanged += (_, _) => Buttons();
        neuralPrepare.Click += async (_, _) => await ManageNeuralHub("prepare");
        neuralManager.Click += async (_, _) => await ManageNeuralHub("manager");
        neuralSetup.Click += async (_, _) => await ManageNeuralHub("setup");
        neuralSmoke.Click += async (_, _) => await ManageNeuralHub("smoke");
        neuralRemove.Click += async (_, _) => await ManageNeuralHub("remove");
        neuralRecover.Click += async (_, _) => await ManageNeuralHub("recover");
        neuralRefresh.Click += async (_, _) =>
        {
            if (Busy()) return;
            await LoadHosts();
        };
        legacyPicker.SelectionChanged += (_, _) =>
        {
            if (syncingInstalledRuntime) return;
            if (legacyPicker.SelectedItem is string choice &&
                runtimeByHost.TryGetValue(Host(), out var allowed) &&
                allowed.Contains(choice))
                runtimePicker.SelectedItem = choice;
        };
        nativeRuntime.Click += (_, _) =>
        {
            if (busy || !catalogLoaded || !NativeAvailable()) return;
            runtimePicker.SelectedItem = "lmxxf";
        };
        latestLegacy.Click += (_, _) =>
        {
            if (busy || !catalogLoaded ||
                !runtimeByHost.TryGetValue(Host(), out var allowed) ||
                !allowed.Contains("latest")) return;
            runtimePicker.SelectedItem = "latest";
        };
        runtimePicker.SelectionChanged += async (_, _) =>
        {
            if (!catalogLoaded || syncingInstalledRuntime) return;
            syncingInstalledRuntime = true;
            try
            {
                legacyPicker.SelectedItem = LegacyRuntimes(Host()).Contains(Runtime()) ? Runtime() : null;
            }
            finally { syncingInstalledRuntime = false; }
            await Check();
        };
        UpdateNeuralHubView();
        uninstall.Click += async (_, _) =>
        {
            if (busy || !bridgeInstalled) return;
            busy = true;
            Buttons();
            try
            {
                // Remove only components that this installer's managed-component
                // registry can safely restore. The backend checks hashes/backups.
                var managed = await _backend.InstalledComponentsAsync(gameExe);
                if (managed.Any(x => x.Modified.Count > 0) &&
                    backupModifiedApproval.IsChecked != true)
                    throw new InvalidOperationException(
                        "Some AMDNR-managed files were modified. Check the recovery-backup " +
                        "approval to preserve them before uninstalling.");
                var removed = new List<string>();
                foreach (var component in managed)
                {
                    await _backend.RemoveComponentAsync(gameExe, component.Asset,
                        backupModified: component.Modified.Count > 0);
                    removed.Add(component.Asset);
                }
                var (exit, result) = await _backend.RunAsync(new[]
                {
                    "--bridge-remove", "--bridge-remove-all",
                    "--approve-bridge-remove", "--exe", gameExe
                });
                if (exit != 0) throw new InvalidOperationException(result);
                feedback.Text = "AMDNR Linux bridge and " + removed.Count +
                    " managed components removed. Earlier installations remain only " +
                    "in recovery snapshots. Remove the old wrapper from Steam launch options.";
                await Check();
                await LoadOptionalAddons();
            }
            catch (Exception ex)
            {
                feedback.Text = "Uninstall stopped: " + ex.Message;
                await Check();
            }
            finally { busy = false; Buttons(); }
        };
        forceUninstall.Click += async (_, _) =>
        {
            if (Busy() || confirmForce.IsChecked != true) return;
            busy = true;
            _busy = true;
            Buttons();
            try
            {
                var (exit, result) = await _backend.RunAsync(new[]
                {
                    "--bridge-remove", "--bridge-remove-all", "--bridge-force-remove",
                    "--approve-bridge-remove", "--exe", gameExe
                });
                if (exit != 0) throw new InvalidOperationException(result);
                using var report = JsonDocument.Parse(result);
                bool prefixNeedsReview = report.RootElement.TryGetProperty(
                    "prefix_recovery_required", out var prefix) && prefix.GetBoolean();
                string recovery = "";
                if (prefixNeedsReview &&
                    report.RootElement.TryGetProperty("fallback", out var fallback) &&
                    fallback.ValueKind == JsonValueKind.Object &&
                    fallback.TryGetProperty("forced_quarantine", out var saved))
                    recovery = " Recovery snapshot: " + (saved.GetString() ?? "");
                bool partial = report.RootElement.TryGetProperty("partial", out var incomplete) && incomplete.GetBoolean();
                var issues = report.RootElement.TryGetProperty("issues", out var problems) &&
                    problems.ValueKind == JsonValueKind.Array
                    ? string.Join("; ", problems.EnumerateArray().Select(p => p.GetString())) : "";
                feedback.Text = partial
                    ? "Force removal performed where possible. Remaining paths: " + issues + recovery
                    : prefixNeedsReview
                        ? "Recorded AMDNR game files quarantined; modified bytes preserved. Proton prefix restoration needs review." + recovery
                        : "Force removal completed. Prior AMDNR installations and modified files retained in recovery snapshots. Remove the bridge Steam launch option manually.";
                await Check();
                await LoadOptionalAddons();
            }
            catch (Exception ex)
            {
                feedback.Text = "Force removal encountered an error. Recovery snapshots are retained. Remaining issue: " + ex.Message;
                await Check();
                await LoadOptionalAddons();
            }
            finally
            {
                confirmForce.IsChecked = false;
                _busy = false;
                busy = false;
                Buttons();
            }
        };
        confirmForce.IsCheckedChanged += (_, _) => Buttons();
        compilerApproval.IsCheckedChanged += (_, _) => Buttons();
        replaceApproval.IsCheckedChanged += (_, _) => Buttons();
        backupModifiedApproval.IsCheckedChanged += (_, _) => Buttons();
        refresh.Click += async (_, _) => { await LoadHosts(); await LoadOptionalAddons(); };
        reviewOptions.Click += async (_, _) => await PreviewSteam();
        var reviewManual = Button("REVIEW EDITED OPTIONS");
        steamPanel.Children.Add(reviewManual);
        reviewManual.Click += async (_, _) => await PreviewSteam(current.Text ?? "");
        copy.Click += async (_, _) =>
        {
            if (!string.IsNullOrWhiteSpace(finalText))
                await CopyToClipboardAsync(finalText, "Steam launch options copied.");
        };
        Buttons();
        _ = LoadHosts();
        _ = LoadOptionalAddons();
        _ = RefreshNeuralReadiness();

        async Task RefreshNeuralReadiness()
        {
            if (_backend is null) return;
            try
            {
                var (exit, raw) = await _backend.RunAsync(
                    new[] { "--neuralhub-readiness-json" });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                var report = result.RootElement;
                if (report.GetProperty("installable").GetBoolean() ||
                    !report.GetProperty("read_only").GetBoolean())
                    throw new InvalidOperationException("Unexpected unsafe readiness response.");
                bool Verified(string key) => report.GetProperty(key).GetBoolean();
                neuralHubReadiness.Text =
                    "Official setup: " + (Verified("official_setup_verified") ? "verified" : "missing") +
                    " · host: " + (Verified("staged_host_available") ? "staged" : "missing") +
                    "\nImported NR model: " + (Verified("vendor_model_import_verified") ?
                        "verified" : "not verified") +
                    " · HIP7 package: " +
                    (Verified("neuralhub_dedicated_hip7_bridge_verified") ? "dedicated bridge verified" :
                        Verified("experimental_hip7_package_verified") ? "experimental package verified" : "missing") +
                    "\nIn-game NeuralHub rendering: NOT VERIFIED by this isolated lab.";
            }
            catch (Exception ex)
            {
                neuralHubReadiness.Text = "NeuralHub readiness unavailable: " + ex.Message;
            }
        }
    }


    private void ShowLegacyInstall()
    {
        Clear("Legacy install");
        _content.Children.Add(Text("Legacy DLL install / maintenance", 30, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text("Choose a game, review the verified package and DLL name, then confirm installation. " +
            "Nothing changes in Steam settings automatically.", 14, MutedBrush));
        var instructions = new StackPanel { Spacing = 7 };
        instructions.Children.Add(Text("1  SELECT YOUR GAME", 12, AccentBrush, FontWeight.SemiBold));
        instructions.Children.Add(Text("2  REVIEW THE DOWNLOAD AND PROXY DLL", 12, MutedBrush));
        instructions.Children.Add(Text("3  CONFIRM CHANGES AND KEEP YOUR BACKUPS", 12, MutedBrush));
        instructions.Children.Add(Text("Steam launch options remain a copyable preview. " +
            "Daniel's Proton runtime is not verified; lmxxf is the preferred Linux testing option.",
            12, MutedBrush));
        _content.Children.Add(Panel(instructions, new Thickness(14)));

        var section = new StackPanel { Spacing = 14 };
        section.Children.Add(Text("GAME EXECUTABLE", 11, MutedBrush, FontWeight.Bold));
        var exeRow = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), ColumnSpacing = 10 };
        _exeBox = new TextBox
        {
            Text = _exe ?? "", Watermark = "/path/to/game/Binaries/Win64/Game.exe",
            Background = BackgroundBrush, Foreground = ForegroundBrush,
        };
        _exeBox.TextChanged += (_, _) =>
        {
            _exe = _exeBox.Text;
            RefreshInstallStatus();
        };
        exeRow.Children.Add(_exeBox);
        var browseExe = Button("Browse");
        browseExe.Click += async (_, _) =>
        {
            var selected = await PickFileAsync("Select the Windows game executable",
                new FilePickerFileType("Windows executable") { Patterns = new[] { "*.exe" } });
            if (selected is not null) _exeBox.Text = selected;
        };
        Grid.SetColumn(browseExe, 1);
        exeRow.Children.Add(browseExe);
        section.Children.Add(exeRow);
        var quickInstall = Button("QUICK INSTALL LATEST VERIFIED AMDNR", true);
        section.Children.Add(quickInstall);
        section.Children.Add(Text(
            "Automatically selects the newest eligible official AMDNR ZIP, verifies its SHA-256, " +
            "and installs it for the selected Windows executable using your preferred proxy DLL. " +
            "Existing game files are backed up; an existing AMDNR installation must be managed via Update.",
            12, MutedBrush));
        quickInstall.Click += async (_, _) =>
        {
            if (_busy || _backend is null || string.IsNullOrWhiteSpace(_exe) ||
                !File.Exists(_exe))
            {
                _status.Text = "Select the game's Windows executable before quick install.";
                return;
            }
            if (HasInstallRecord())
            {
                _status.Text = "AMDNR already installed. Use Repair / Update rather than overwriting it.";
                return;
            }
            _busy = true;
            quickInstall.IsEnabled = false;
            string? verifiedArchive = null;
            try
            {
                var entries = await _backend.ReleasesAsync();
                var latest = (_launcherSettings?.ShowPrereleases == true
                    ? entries : entries.Where(x => !x.Prerelease)).FirstOrDefault();
                if (latest is null)
                    throw new InvalidOperationException("No verified official AMDNR release found.");
                _status.Text = "Downloading and verifying official AMDNR: " + latest.Asset;
                var (exit, output) = await _backend.RunAsync(new[]
                { "--download-release", latest.Tag, "--release-asset", latest.Asset });
                if (exit != 0) throw new InvalidOperationException(output);
                verifiedArchive = output.Trim();
                if (!File.Exists(verifiedArchive))
                    throw new FileNotFoundException("Verified release archive unavailable.");
            }
            catch (Exception ex) { _status.Text = "Quick install failed: " + ex.Message; }
            finally
            {
                _busy = false;
                quickInstall.IsEnabled = true;
            }
            if (verifiedArchive is not null)
            {
                _archive = verifiedArchive;
                if (_archiveBox is not null) _archiveBox.Text = verifiedArchive;
                await ExecuteAsync(true);
            }
        };

        var releaseSection = new StackPanel { Spacing = 11 };
        releaseSection.Children.Add(Text("UPSTREAM AMDNR BUILDS", 12, AccentBrush, FontWeight.Bold));
        releaseSection.Children.Add(Text("Browse published AMDNR packages. Downloaded ZIPs are verified against " +
            "upstream SHA256SUMS.txt before use. Downloads do not install anything.", 13, MutedBrush));

        var releases = new ComboBox
        {
            MinWidth = 350,
            MaxWidth = 720,
            PlaceholderText = "Load upstream builds to select a release",
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        releaseSection.Children.Add(releases);
        var releaseActions = new StackPanel
        {
            Orientation = Orientation.Horizontal, Spacing = 12,
        };
        var loadReleases = Button("LOAD BUILDS");
        var download = Button("DOWNLOAD SELECTED ZIP", true);
        download.IsEnabled = false;
        loadReleases.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            _busy = true;
            loadReleases.IsEnabled = false;
            _status.Text = "Loading upstream AMDNR releases…";
            try
            {
                var entries = await _backend.ReleasesAsync();
                var visible = _launcherSettings?.ShowPrereleases == true
                    ? entries : entries.Where(e => !e.Prerelease).ToList();
                releases.ItemsSource = visible;
                releases.SelectedIndex = visible.Count > 0 ? 0 : -1;
                download.IsEnabled = visible.Count > 0;
                _status.Text = visible.Count > 0
                    ? $"Found {visible.Count} upstream AMDNR ZIP builds."
                    : "No verified upstream release ZIPs found.";
            }
            catch (Exception ex) { _status.Text = "Release lookup failed: " + ex.Message; }
            finally { _busy = false; loadReleases.IsEnabled = true; }
        };
        download.Click += async (_, _) =>
        {
            if (_busy || _backend is null || releases.SelectedItem is not ReleaseEntry chosen)
                return;
            _busy = true;
            download.IsEnabled = false;
            _status.Text = $"Downloading {chosen.Asset} ({chosen.Bytes / (1024 * 1024)} MiB); checking SHA-256…";
            try
            {
                var (exit, output) = await _backend.RunAsync(new[]
                {
                    "--download-release", chosen.Tag,
                    "--release-asset", chosen.Asset,
                });
                if (exit != 0) { _status.Text = "Download failed: " + output; return; }
                var path = output.Trim();
                if (!File.Exists(path)) { _status.Text = "Downloaded ZIP not found."; return; }
                _archive = path;
                if (_archiveBox is not null) _archiveBox.Text = path;
                _status.Text = "Verified ZIP ready. Review the game executable before installing.";
            }
            catch (Exception ex) { _status.Text = "Download failed: " + ex.Message; }
            finally { _busy = false; download.IsEnabled = true; }
        };
        releaseActions.Children.Add(loadReleases);
        releaseActions.Children.Add(download);
        releaseSection.Children.Add(releaseActions);
        _content.Children.Add(Panel(releaseSection));

        section.Children.Add(Text("RELEASE ARCHIVE", 11, MutedBrush, FontWeight.Bold));
        var archiveRow = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), ColumnSpacing = 10 };
        _archiveBox = new TextBox
        {
            Text = _archive ?? "", Watermark = "/path/to/AMDNR-release.zip",
            Background = BackgroundBrush, Foreground = ForegroundBrush,
        };
        _archiveBox.TextChanged += (_, _) => _archive = _archiveBox.Text;
        archiveRow.Children.Add(_archiveBox);
        var browseZip = Button("Browse");
        browseZip.Click += async (_, _) =>
        {
            var selected = await PickFileAsync("Choose a trusted AMDNR release ZIP",
                new FilePickerFileType("ZIP archive") { Patterns = new[] { "*.zip" } });
            if (selected is not null) _archiveBox.Text = selected;
        };
        Grid.SetColumn(browseZip, 1);
        archiveRow.Children.Add(browseZip);
        section.Children.Add(archiveRow);

        var installStatus = new StackPanel { Spacing = 6 };
        installStatus.Children.Add(Text("INSTALLATION STATUS", 11, AccentBrush, FontWeight.Bold));
        _installationStatus = Text("", 14, ForegroundBrush);
        installStatus.Children.Add(_installationStatus);
        section.Children.Add(Panel(installStatus, new Thickness(14)));
        var inspect = Button("VERIFY INSTALLED FILES");
        var inspection = new StackPanel { Spacing = 6 };
        inspect.Click += async (_, _) =>
        {
            if (_busy || _backend is null || string.IsNullOrWhiteSpace(_exe) || !File.Exists(_exe))
                return;
            _busy = true;
            inspect.IsEnabled = false;
            _status.Text = "Verifying installed files and backups…";
            try
            {
                var report = await _backend.InstallationAsync(_exe);
                inspection.Children.Clear();
                if (!report.Installed)
                    inspection.Children.Add(Text("No installation record exists for this executable.", 13, MutedBrush));
                else if (report.Status == "invalid_record")
                    inspection.Children.Add(Text("Installation record needs attention: " + report.Error,
                        13, ForegroundBrush));
                else
                {
                    var verified = report.Status is "healthy" or "community_managed";
                    inspection.Children.Add(Text(verified
                        ? "✓  Installation files verified; rendering not checked" : "!  Installation needs attention",
                        15, verified ? AccentBrush : ForegroundBrush,
                        FontWeight.SemiBold));
                    inspection.Children.Add(Text(
                        $"Verified: {report.Verified}/{report.Files}  ·  Missing: {report.Missing}" +
                        $"  ·  Modified: {report.Modified}  ·  Missing backups: {report.BackupsMissing}",
                        13, MutedBrush));
                    inspection.Children.Add(Text("Proxy DLL: " + (report.Alias ?? "unknown"), 13));
                    inspection.Children.Add(Text("Installed from: " +
                        (report.SourceArchive ?? "Unknown (older install record)"), 13, MutedBrush));
                }
                _status.Text = "Installation inventory checked. No files were modified.";
            }
            catch (Exception ex) { _status.Text = "Installation verification failed: " + ex.Message; }
            finally { _busy = false; inspect.IsEnabled = true; RefreshInstallStatus(); }
        };
        section.Children.Add(inspect);
        section.Children.Add(inspection);
        var maintenanceSection = new StackPanel { Spacing = 10 };
        maintenanceSection.Children.Add(Text("REPAIR / UPDATE / RECOVERY", 12, AccentBrush, FontWeight.Bold));
        maintenanceSection.Children.Add(Text(
            "Repair restores files from the exact recorded package. Update verifies the selected ZIP, " +
            "keeps original game backups and records changes for crash recovery. " +
            "Modified files require explicit approval; an interrupted transaction must be recovered first.",
            12, MutedBrush));
        var maintenanceActions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        var autoRepair = Button("REPAIR INSTALLED FILES", true);
        var update = Button("UPDATE USING SELECTED ZIP");
        var reviewRepair = Button("BACK UP CHANGES & REPAIR");
        var recover = Button("RESTORE INTERRUPTED UPDATE");
        var nextProxy = Button("TRY NEXT PROXY");
        var copyNewLaunchOptions = Button("COPY SAFE STEAM OPTIONS");
        copyNewLaunchOptions.IsEnabled = false;
        string? composedSteamOptions = null;
        maintenanceActions.Children.Add(autoRepair);
        maintenanceActions.Children.Add(update);
        maintenanceActions.Children.Add(reviewRepair);
        maintenanceActions.Children.Add(recover);
        maintenanceActions.Children.Add(nextProxy);
        maintenanceActions.Children.Add(copyNewLaunchOptions);
        copyNewLaunchOptions.Click += async (_, _) =>
        {
            if (composedSteamOptions is not null)
                await CopyToClipboardAsync(composedSteamOptions,
                    "Merged Steam launch options copied; paste into Steam manually.");
        };
        maintenanceSection.Children.Add(maintenanceActions);
        var maintenanceResult = Text(
            "No maintenance operation has been run. Verify installed files first.", 12, MutedBrush);
        maintenanceSection.Children.Add(maintenanceResult);
        async Task RunMaintenance(params string[] args)
        {
            if (_busy || _backend is null || string.IsNullOrWhiteSpace(_exe) || !File.Exists(_exe))
            {
                _status.Text = "Select a valid installed game first.";
                return;
            }
            _busy = true;
            foreach (var button in new[] { autoRepair, update, reviewRepair, recover, nextProxy })
                button.IsEnabled = false;
            _status.Text = "Checking managed files and applying safe maintenance…";
            try
            {
                var command = new List<string>(args) { "--exe", _exe };
                var (exit, output) = await _backend.RunAsync(command);
                maintenanceResult.Text = output.Trim();
                _status.Text = exit == 0 ? "Maintenance completed; review the result below."
                                         : "Maintenance safely refused; see the result below.";
                if (exit == 0)
                {
                    if (args.Length > 0 && args[0] == "--try-next-proxy")
                    {
                        composedSteamOptions = null;
                        copyNewLaunchOptions.IsEnabled = false;
                        var alias = RecordedAlias(_exe);
                        if (!string.IsNullOrWhiteSpace(alias) &&
                            !alias.EndsWith(".asi", StringComparison.OrdinalIgnoreCase))
                        {
                            try
                            {
                                var folder = _selectedGame?.Folder ??
                                    Path.GetDirectoryName(_exe)!;
                                var options = await _backend.SteamUserOptionsAsync(folder, alias);
                                if (!string.IsNullOrWhiteSpace(options.Preview))
                                {
                                    composedSteamOptions = options.Preview;
                                    copyNewLaunchOptions.IsEnabled = true;
                                    maintenanceResult.Text += "\nMerged Steam launch preview: " +
                                        composedSteamOptions;
                                }
                                else
                                    maintenanceResult.Text +=
                                        "\nSteam options ambiguous; review them manually before launching.";
                            }
                            catch (Exception ex)
                            {
                                maintenanceResult.Text += "\nSteam preview unavailable: " + ex.Message;
                            }
                        }
                    }
                    RefreshInstallStatus();
                    try
                    {
                        var report = await _backend.InstallationAsync(_exe);
                        maintenanceResult.Text += "\nIntegrity: " + report.Status +
                            " · Missing " + report.Missing + " · Modified " + report.Modified;
                    }
                    catch { /* The maintenance result remains available. */ }
                }
            }
            catch (Exception ex) { _status.Text = "Maintenance failed: " + ex.Message; }
            finally
            {
                _busy = false;
                foreach (var button in new[] { autoRepair, update, reviewRepair, recover, nextProxy })
                    button.IsEnabled = true;
                RefreshInstallStatus();
            }
        }
        autoRepair.Click += async (_, _) => await RunMaintenance("--repair-auto");
        update.Click += async (_, _) =>
        {
            if (string.IsNullOrWhiteSpace(_archive) || !File.Exists(_archive))
            {
                _status.Text = "Select the replacement AMDNR ZIP above before updating.";
                return;
            }
            await RunMaintenance("--update-from", _archive);
        };
        reviewRepair.Click += async (_, _) => await RunMaintenance("--repair-auto", "--backup-modified");
        recover.Click += async (_, _) => await RunMaintenance("--recover-transaction");
        nextProxy.Click += async (_, _) => await RunMaintenance("--try-next-proxy");
        section.Children.Add(Panel(maintenanceSection));
        RefreshInstallStatus();

        section.Children.Add(Text("PROXY DLL NAME", 11, MutedBrush, FontWeight.Bold));
        var aliases = new[] { "dxgi.dll", "version.dll", "winmm.dll", "winhttp.dll",
            "wininet.dll", "dbghelp.dll", "d3d12.dll", "OptiScaler.asi" };
        _aliasBox = new ComboBox
        {
            ItemsSource = aliases,
            SelectedItem = _alias,
            Width = 220,
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        _aliasBox.SelectionChanged += (_, _) =>
        {
            _alias = _aliasBox.SelectedItem?.ToString() ?? "dxgi.dll";
            if (_installOverridePreview is not null)
                _installOverridePreview.Text = ProtonOverride(_alias) ??
                    "ASI plugins require a compatible ASI loader.";
        };
        section.Children.Add(_aliasBox);
        var buttons = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 12 };
        var installButton = Button("Install AMDNR", true);
        _installAction = installButton;
        installButton.Click += async (_, _) => await ExecuteAsync(true);
        var uninstallButton = Button("Uninstall / restore");
        _uninstallAction = uninstallButton;
        uninstallButton.Click += async (_, _) => await ExecuteAsync(false);
        buttons.Children.Add(installButton);
        buttons.Children.Add(uninstallButton);
        section.Children.Add(buttons);
        _content.Children.Add(Panel(section));
        RefreshInstallStatus();

        var help = new StackPanel { Spacing = 8 };
        help.Children.Add(Text("Proton launch options", 18, ForegroundBrush, FontWeight.Bold));
        _installOverridePreview = Text(ProtonOverride(_alias) ??
            "ASI plugins require a compatible ASI loader.", 14, AccentBrush);
        help.Children.Add(_installOverridePreview);
        var copyOverride = Button("Copy launch options");
        copyOverride.Click += async (_, _) =>
        {
            var value = ProtonOverride(_alias);
            if (value is null)
            {
                _status.Text = "ASI plugins require a compatible loader; no DLL override to copy.";
                return;
            }
            await CopyToClipboardAsync(value, "Steam launch options copied to clipboard.");
        };
        help.Children.Add(copyOverride);
        help.Children.Add(Text("Set the override in Steam → Properties → General → Launch Options. " +
            "Some games or anti-cheat configurations may reject DLL injection.", 13, MutedBrush));
        _content.Children.Add(Panel(help));
    }

    private async Task<string?> PickFileAsync(string title, FilePickerFileType filter)
    {
        var files = await StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = title, AllowMultiple = false, FileTypeFilter = new[] { filter },
        });
        return files.FirstOrDefault()?.TryGetLocalPath();
    }

    private void RefreshInstallStatus()
    {
        if (_installationStatus is null) return;
        bool validExe = !string.IsNullOrWhiteSpace(_exe) && File.Exists(_exe);
        bool hasRecord = validExe && HasInstallRecord();
        if (!validExe)
            _installationStatus.Text = "No game executable selected.";
        else if (!hasRecord)
            _installationStatus.Text = "Not installed by this Linux launcher for the selected executable.";
        else
        {
            try
            {
                var path = Path.Combine(Path.GetDirectoryName(_exe!)!,
                    ".amdnr-linux-install.json");
                using var record = JsonDocument.Parse(File.ReadAllText(path));
                var state = record.RootElement;
                if (!state.TryGetProperty("format", out var version) ||
                    version.GetInt32() != 1 ||
                    !state.TryGetProperty("files", out var files) ||
                    files.ValueKind != JsonValueKind.Array)
                    throw new JsonException("Invalid installation format");
                var alias = state.TryGetProperty("alias", out var dll)
                    ? dll.GetString() ?? "unknown" : "unknown";
                _installationStatus.Text = $"Installation recorded · {alias} · " +
                    $"{files.GetArrayLength()} tracked files. Use Doctor to verify integrity.";
            }
            catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException or InvalidOperationException)
            {
                _installationStatus.Text = "Installation record found but cannot be read. " +
                    "Run Doctor before making changes.";
            }
        }
        if (_installAction is not null)
        {
            _installAction.IsEnabled = validExe && !hasRecord && !_busy;
            _installAction.Content = hasRecord ? "Already installed" : "Install AMDNR";
        }
        if (_uninstallAction is not null)
            _uninstallAction.IsEnabled = validExe && hasRecord && !_busy;
    }

    private async Task ExecuteAsync(bool install)
    {
        if (_busy) return;
        if (_backend is null)
        {
            _status.Text = "Linux backend not found; see Launcher/Avalonia/README.md";
            return;
        }
        if (string.IsNullOrWhiteSpace(_exe) || !File.Exists(_exe))
        {
            _status.Text = "Select an existing Windows game executable first.";
            return;
        }
        if (install && (string.IsNullOrWhiteSpace(_archive) || !File.Exists(_archive)))
        {
            _status.Text = "Select an existing AMDNR release ZIP first.";
            return;
        }
        _busy = true;
        _status.Text = install ? "Installing AMDNR…" : "Restoring backups…";
        try
        {
            var args = install
                ? new[] { "--install", _archive!, "--exe", _exe!, "--alias", _alias }
                : new[] { "--uninstall", "--exe", _exe! };
            var (exit, output) = await _backend.RunAsync(args);
            _status.Text = exit == 0
                ? (install ? "Installation completed. " : "Uninstall completed. ") + output
                : $"Operation returned {exit}: {output}";
        }
        catch (Exception ex) { _status.Text = $"Operation failed: {ex.Message}"; }
        finally { _busy = false; RefreshInstallStatus(); }
    }

    private void ShowDoctor()
    {
        Clear("Doctor");
        _content.Children.Add(Text("Doctor", 30, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text("Environment and installation checks for Steam/Proton.",
            14, MutedBrush));
        var columns = new Grid
        {
            ColumnDefinitions = new ColumnDefinitions("*,*"),
            RowDefinitions = new RowDefinitions("Auto,Auto"),
            ColumnSpacing = 16,
            RowSpacing = 14,
        };
        var left = new StackPanel { Spacing = 14 };
        var right = new StackPanel { Spacing = 14 };
        columns.Children.Add(left);
        Grid.SetColumn(right, 1);
        columns.Children.Add(right);
        columns.SizeChanged += (_, e) =>
        {
            var compact = e.NewSize.Width < 790;
            columns.ColumnDefinitions[1].Width = compact ? new GridLength(0)
                : new GridLength(1, GridUnitType.Star);
            Grid.SetColumn(right, compact ? 0 : 1);
            Grid.SetRow(right, compact ? 1 : 0);
        };
        _content.Children.Add(columns);
        var checks = new StackPanel { Spacing = 14 };
        checks.Children.Add(Text("SYSTEM READINESS", 12, AccentBrush, FontWeight.Bold));
        var lines = new List<(string Name, bool Okay, bool Pending)>
        {
            ("Linux desktop", OperatingSystem.IsLinux(), false),
            ("Python 3 backend", _backend is not null, false),
            ("Steam library discovered", _games.Count > 0, false),
            ("Selected game executable", _exe is not null && File.Exists(_exe),
                string.IsNullOrWhiteSpace(_exe)),
            ("Selected release archive", _archive is not null && File.Exists(_archive),
                string.IsNullOrWhiteSpace(_archive)),
        };
        foreach (var (name, okay, pending) in lines)
        {
            var row = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*"), ColumnSpacing = 12 };
            row.Children.Add(Text(okay ? "✓" : pending ? "○" : "!", 18,
                okay ? AccentBrush : MutedBrush));
            var info = Text(name + (pending ? "  ·  Not selected" : ""), 15);
            Grid.SetColumn(info, 1);
            row.Children.Add(info);
            checks.Children.Add(row);
        }
        left.Children.Add(Panel(checks));

        var runChecks = Button("RUN INSTALLATION DIAGNOSTICS", true);
        var results = new StackPanel { Spacing = 12 };
        runChecks.Click += async (_, _) =>
        {
            if (_backend is null || _busy) return;
            _busy = true;
            runChecks.IsEnabled = false;
            _status.Text = "Checking Steam and installed files…";
            try
            {
                var arguments = new List<string> { "--doctor-json" };
                if (!string.IsNullOrWhiteSpace(_exe))
                {
                    arguments.Add("--exe");
                    arguments.Add(_exe);
                }
                if (!string.IsNullOrWhiteSpace(_archive))
                {
                    arguments.Add("--archive");
                    arguments.Add(_archive);
                }
                var (exit, output) = await _backend.RunAsync(arguments);
                if (exit != 0) throw new InvalidOperationException(output);
                using var report = JsonDocument.Parse(output);
                results.Children.Clear();
                foreach (var check in report.RootElement.GetProperty("checks").EnumerateArray())
                {
                    var name = check.GetProperty("name").GetString() ?? "Check";
                    var detail = check.GetProperty("detail").GetString() ?? "";
                    var okay = check.GetProperty("ok").GetBoolean();
                    var pending = check.TryGetProperty("status", out var state)
                        && state.GetString() == "not_selected";
                    var line = new StackPanel { Spacing = 3 };
                    line.Children.Add(Text((okay ? "✓  " : pending ? "○  " : "!  ") +
                        name + (pending ? " · Not selected" : ""), 15,
                        okay ? AccentBrush : pending ? MutedBrush : ForegroundBrush,
                        FontWeight.SemiBold));
                    line.Children.Add(Text(detail, 12, MutedBrush));
                    results.Children.Add(line);
                }
                _status.Text = "Read-only diagnostics completed.";
            }
            catch (Exception ex) { _status.Text = "Doctor failed: " + ex.Message; }
            finally { _busy = false; runChecks.IsEnabled = true; }
        };
        var diagnosticCard = new StackPanel { Spacing = 12 };
        diagnosticCard.Children.Add(Text("INSTALLATION DIAGNOSTICS",
            12, AccentBrush, FontWeight.Bold));
        diagnosticCard.Children.Add(Text("Read-only verification of the selected game and AMDNR files.",
            12, MutedBrush));
        diagnosticCard.Children.Add(runChecks);
        diagnosticCard.Children.Add(results);
        right.Children.Add(Panel(diagnosticCard));
        var diagnosticActions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        var bundle = Button("COLLECT REDACTED SUPPORT REPORT");

        var diagnosticDetails = new StackPanel { Spacing = 6 };
        diagnosticActions.Children.Add(bundle);
        var supportCard = new StackPanel { Spacing = 11 };
        supportCard.Children.Add(Text("SUPPORT / LOGS", 12, AccentBrush, FontWeight.Bold));
        supportCard.Children.Add(Text("Support reports are saved locally. Nothing is uploaded.",
            12, MutedBrush));
        supportCard.Children.Add(diagnosticActions);
        supportCard.Children.Add(diagnosticDetails);
        left.Children.Add(Panel(supportCard));
        bundle.Click += async (_, _) =>
        {
            if (_busy || _backend is null || string.IsNullOrWhiteSpace(_exe) || !File.Exists(_exe))
            {
                _status.Text = "Select the game executable first.";
                return;
            }
            _busy = true;
            bundle.IsEnabled = false;
            try
            {
                var (exit, output) = await _backend.RunAsync(new[]
                { "--support-bundle", "--exe", _exe });
                if (exit != 0) throw new InvalidOperationException(output);
                using var doc = JsonDocument.Parse(output);
                var filename = doc.RootElement.GetProperty("file").GetString() ?? "";
                diagnosticDetails.Children.Clear();
                diagnosticDetails.Children.Add(Text("Support report saved locally: " + filename, 13));
                diagnosticDetails.Children.Add(Text(
                    "Review the ZIP before sharing. It includes redacted logs and diagnostic metadata; " +
                    "nothing is uploaded automatically.", 12, MutedBrush));
                _status.Text = "Local support report created.";
            }
            catch (Exception ex) { _status.Text = "Support report failed: " + ex.Message; }
            finally { _busy = false; bundle.IsEnabled = true; }
        };
        _content.Children.Add(Text("These are launcher-environment checks, not a verification of " +
            "GPU compatibility, rendering quality, or the Windows DLL runtime under Proton.",
            13, MutedBrush));
    }

    private async void ShowCommunityBridge()
    {
        Clear("Compatibility");
        _content.Children.Add(Text("LINUX NEURAL RENDERING  /  EXPERIMENTAL",
            26, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text(
            "Guided setup for the separately maintained AMDNR-Linux ROCm/HIP bridge. " +
            "Detection is automatic and read-only; downloads require your approval, and " +
            "installation is a separate, explicit action. Nothing edits Steam launch options.",
            14, MutedBrush));

        var gameExe = _exe;
        if (_backend is null || string.IsNullOrEmpty(gameExe) || !File.Exists(gameExe))
        {
            _content.Children.Add(Panel(Text(
                "Select the real Windows game executable in Library first. " +
                "For Unreal Engine experimental builds this may be Binaries/Win64/*-Win64-Test.exe.",
                14, AccentBrush)));
            return;
        }

        // Step 1: purely local inspection, including the final game-directory DLLs.
        var selection = gameExe;
        var inspection = new StackPanel { Spacing = 9 };
        inspection.Children.Add(Text("1   DETECT & CHECK", 13, AccentBrush, FontWeight.Bold));
        inspection.Children.Add(Text("Selected game: " + selection, 13, ForegroundBrush));
        var advancedEnvironment = new StackPanel { Spacing = 7 };
        var hostInfo = Text("Checking GPU, Steam library and local compiler candidates…",
            13, MutedBrush);
        advancedEnvironment.Children.Add(hostInfo);
        var distroInfo = Text("Checking installed system libraries (no system changes)…", 12, MutedBrush);
        advancedEnvironment.Children.Add(distroInfo);
        var systemInstallPreview = Text("", 12, MutedBrush);
        advancedEnvironment.Children.Add(systemInstallPreview);
        var copySystemCommand = Button("COPY DISTRO INSTALL COMMAND");
        copySystemCommand.IsVisible = false;
        advancedEnvironment.Children.Add(copySystemCommand);
        string suggestedSystemCommand = "";
        copySystemCommand.Click += async (_, _) =>
        {
            if (!string.IsNullOrWhiteSpace(suggestedSystemCommand))
                await CopyToClipboardAsync(suggestedSystemCommand,
                    "Optional distro package command copied. Not executed.");
        };
        var packageState = Text("Checking bridge package and installation…", 13, MutedBrush);
        inspection.Children.Add(packageState);
        var releaseState = Text(
            "Bridge release: approved SHA-256 pin. New upstream releases are not automatically trusted.",
            12, MutedBrush);
        advancedEnvironment.Children.Add(releaseState);
        var checkReleases = Button("CHECK UPSTREAM BRIDGE UPDATES");
        advancedEnvironment.Children.Add(checkReleases);
        checkReleases.Click += async (_, _) =>
        {
            if (_backend is null) return;
            checkReleases.IsEnabled = false;
            releaseState.Text = "Checking published AMDNR-Linux releases (read-only)…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(
                    new[] { "--bridge-check-updates-json" });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                var state = result.RootElement;
                var pinned = state.GetProperty("installed_adapter_version").GetString() ?? "?";
                var latest = state.GetProperty("latest_upstream_version").GetString();
                bool newer = state.GetProperty("newer_upstream_available").GetBoolean();
                releaseState.Text = "Verified launcher pin: " + pinned +
                    " · Latest published upstream: " + (latest ?? "not found") +
                    (newer ? "\nNew release requires checksum and compatibility review before use."
                           : "\nNo newer published stable release found. " +
                             "Proton and GPU compatibility still require actual testing.");
            }
            catch (Exception ex)
            {
                releaseState.Text = "Could not check upstream releases: " + ex.Message;
            }
            finally
            {
                checkReleases.IsEnabled = true;
            }
        };
        var issueSummary = Text("", 13, AccentBrush);
        inspection.Children.Add(issueSummary);
        var problems = Text("", 12, MutedBrush);
        var conflictDetails = new Expander
        {
            Header = "Existing game-file conflicts (details)",
            IsExpanded = false,
            Content = problems,
            IsVisible = false,
        };
        inspection.Children.Add(conflictDetails);
        var scan = Button("SCAN GAME AND LOCAL DEPENDENCIES");
        advancedEnvironment.Children.Add(scan);
        inspection.Children.Add(new Expander
        {
            Header = "Advanced: environment scan, Ubuntu packages and bridge updates",
            IsExpanded = false,
            Content = advancedEnvironment,
        });
        _content.Children.Add(Panel(inspection));

        // Step 2: read-only discovery may suggest a file; user checks provenance
        // and approves downloads before the upstream prepare script is executed.
        var preparation = new StackPanel { Spacing = 10 };
        preparation.Children.Add(Text("2   PREPARE DEPENDENCIES", 13, AccentBrush, FontWeight.Bold));
        var legacyCatalogStatus = Text("Checking reviewed legacy runtimes for the default AMDNR host…", 13);
        preparation.Children.Add(legacyCatalogStatus);
        var managedSetup = Button("OPEN GAME SETUP FOR NEURALHUB");
        managedSetup.IsEnabled = _selectedGame is not null;
        managedSetup.Click += (_, _) => ShowGameDetails();
        preparation.Children.Add(managedSetup);
        var runtimeChoices = new ComboBox
        {
            PlaceholderText = "Checking runtime catalog…", IsEnabled = false,
            MinWidth = 250,
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        preparation.Children.Add(runtimeChoices);
        var experimentalHip7Advanced = new CheckBox
        {
            Content = "Experimental HIP 7 bridge: compile additional Wine/ROCm forwards " +
                      "locally for compatibility research (no NeuralHub 0.8/0.9 guarantee).",
            IsChecked = false, Foreground = ForegroundBrush,
        };
        preparation.Children.Add(experimentalHip7Advanced);
        string SelectedBridgeRuntime() => runtimeChoices.SelectedItem as string ?? "";
        string? defaultBridgeHost = null;
        bool managesNeuralHub = false;
        bool advancedStatusKnown = false;
        preparation.Children.Add(Text(
            "Choose a native x64 Microsoft compiler from software you own. " +
            "Dependencies are SHA-256 verified and staged privately; no Ubuntu installation is needed.",
            13, MutedBrush));
        var compilerChoices = new ComboBox
        {
            MinWidth = 250,
            HorizontalAlignment = HorizontalAlignment.Stretch,
            IsVisible = false,
        };
        preparation.Children.Add(new Expander
        {
            Header = "Advanced: other detected compiler candidates",
            IsExpanded = false,
            Content = compilerChoices,
        });
        var compilerPath = new TextBox
        {
            Watermark = "Compiler path (auto-discovered, or browse to your own d3dcompiler_47.dll)",
            Foreground = ForegroundBrush,
            Background = BackgroundBrush,
        };
        compilerChoices.SelectionChanged += (_, _) =>
        {
            if (compilerChoices.SelectedItem is string selected)
                compilerPath.Text = selected;
        };
        preparation.Children.Add(compilerPath);
        var browseCompiler = Button("BROWSE FOR COMPILER");
        browseCompiler.Click += async (_, _) =>
        {
            var path = await PickFileAsync("Select your own native x64 d3dcompiler_47.dll",
                new FilePickerFileType("DLL") { Patterns = new[] { "*.dll" } });
            if (path is not null) compilerPath.Text = path;
        };
        preparation.Children.Add(browseCompiler);
        var provenance = new CheckBox
        {
            Content = "I verified that the selected compiler is a native x64 Microsoft DLL " +
                      "from software I own and have permission to use.",
            Foreground = ForegroundBrush, IsChecked = false,
        };
        preparation.Children.Add(provenance);
        var approval = new CheckBox
        {
            Content = "I approve downloading and running the separately maintained GPL bridge " +
                      "preparation scripts and their pinned AMDNR/ROCm dependencies. " +
                      "This preparation changes no game, Proton prefix or Steam settings.",
            Foreground = ForegroundBrush, IsChecked = false,
        };
        preparation.Children.Add(approval);
        var prepare = Button("DOWNLOAD & PREPARE BRIDGE", true);
        prepare.IsEnabled = false;
        preparation.Children.Add(prepare);
        var prepareState = Text("Several GB of free storage required. " +
            "Proton-Wineland and Subnautica 2 rendering are not yet validated.", 12, MutedBrush);
        preparation.Children.Add(prepareState);
        _content.Children.Add(Panel(preparation));

        // Step 3: never auto-install; conflicts must be resolved separately.
        var installation = new StackPanel { Spacing = 11 };
        installation.Children.Add(Text("3   REVIEW CHANGES TO THE GAME", 13, AccentBrush, FontWeight.Bold));
        var installReview = Text(
            "Existing AMDNR/ReShade hooks can be backed up before installing the prepared Linux bridge.",
            13, MutedBrush);
        installation.Children.Add(installReview);
        var consent = new CheckBox
        {
            Content = "Game is closed. I approve installing the prepared Linux ROCm Bridge.",
            Foreground = ForegroundBrush, IsChecked = false,
        };
        installation.Children.Add(consent);
        var replacementConsent = new CheckBox
        {
            Content = "Move conflicting AMDNR/ReShade files and records into a recoverable backup " +
                      "before installing. I approve replacing the current game hooks.",
            Foreground = ForegroundBrush, IsChecked = false,
        };
        installation.Children.Add(replacementConsent);
        var install = Button("INSTALL PREPARED LINUX BRIDGE", true);
        install.IsEnabled = false;
        installation.Children.Add(install);
        var installResult = Text("", 13, ForegroundBrush);
        installation.Children.Add(installResult);
        var steamPanel = new StackPanel { Spacing = 8, IsVisible = false };
        steamPanel.Children.Add(Text("STEAM LAUNCH OPTIONS", 14, AccentBrush, FontWeight.Bold));
        var steamReadStatus = Text("", 12, MutedBrush);
        steamPanel.Children.Add(steamReadStatus);
        steamPanel.Children.Add(Text("CURRENT OPTIONS (read from Steam, or paste your own)", 11, MutedBrush,
            FontWeight.Bold));
        var currentSteamOptions = new TextBox
        {
            Watermark = "Steam → Game Properties → General → Launch Options",
            MinHeight = 46, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap,
            Background = BackgroundBrush, Foreground = ForegroundBrush,
        };
        steamPanel.Children.Add(currentSteamOptions);
        var recheckSteam = Button("REVIEW EDITED STEAM OPTIONS");
        steamPanel.Children.Add(recheckSteam);
        var steamRemove = Text("", 12, AccentBrush);
        var steamKeep = Text("", 12, MutedBrush);
        var steamWarning = Text("", 12, ForegroundBrush);
        steamPanel.Children.Add(steamRemove);
        steamPanel.Children.Add(steamKeep);
        steamPanel.Children.Add(steamWarning);
        steamPanel.Children.Add(Text("FINAL OPTIONS TO COPY INTO STEAM", 11, AccentBrush,
            FontWeight.Bold));
        var finalSteamOptions = new TextBox
        {
            IsReadOnly = true, MinHeight = 50, AcceptsReturn = true,
            TextWrapping = TextWrapping.Wrap,
            Background = BackgroundBrush, Foreground = ForegroundBrush,
        };
        steamPanel.Children.Add(finalSteamOptions);
        var copy = Button("COPY FINAL STEAM OPTIONS", true);
        copy.IsEnabled = false;
        steamPanel.Children.Add(copy);
        installation.Children.Add(steamPanel);
        var restoreControls = new StackPanel { Spacing = 8 };
        restoreControls.Children.Add(Text(
            "Restore an existing community bridge using its own managed backups. " +
            "Remove its Steam wrapper manually before restoring.",
            12, MutedBrush));
        var restoreConsent = new CheckBox
        {
            Content = "I approve managed removal with the community project's restore tool.",
            Foreground = ForegroundBrush, IsChecked = false,
        };
        restoreControls.Children.Add(restoreConsent);
        var restore = Button("RESTORE COMMUNITY INSTALLATION");
        restore.IsEnabled = false;
        restoreControls.Children.Add(restore);
        var recoverMigration = Button("RECOVER INTERRUPTED FILE MIGRATION");
        restoreControls.Children.Add(recoverMigration);
        installation.Children.Add(new Expander
        {
            Header = "Advanced: restore separately managed bridge",
            IsExpanded = false,
            Content = restoreControls,
        });
        _content.Children.Add(Panel(installation));

        var advancedInstall = Button("ADVANCED: LEGACY DLL INSTALL / REPAIR");
        advancedInstall.Click += (_, _) => ShowLegacyInstall();
        _content.Children.Add(advancedInstall);
        var footer = new StackPanel { Spacing = 5 };
        footer.Children.Add(Text(
            "Third-party credits: hassanm0301/AMDNR-Linux (GPL-3.0+), patched vkd3d-proton " +
            "(LGPL) and separately licensed AMDNR/ROCm/model assets. The release is fetched " +
            "from GitHub with a pinned SHA-256; bridge binaries are not bundled.",
            12, MutedBrush));
        footer.Children.Add(Text(
            "After installation, Steam's launch-option text is provided for manual copy. " +
            "Using the wrapper can modify the EXISTING Proton prefix on game launch; " +
            "do not create a replacement prefix. Subnautica 2 rendering is unverified.",
            12, MutedBrush));
        _content.Children.Add(Panel(footer));

        bool ready = false;
        bool blocked = true;
        bool communityInstalled = false;
        bool migrationPending = false;
        string launchOptionText = "";
        async Task RefreshSteamPreviewAsync(string? entered = null)
        {
            if (_backend is null) return;
            try
            {
                var arguments = new List<string> {
                    "--bridge-steam-preview-json", "--exe", selection
                };
                if (entered is not null)
                {
                    if (entered.Length > 8192)
                        throw new InvalidOperationException("Steam launch options exceed the review limit.");
                    arguments.Add("--bridge-existing-options");
                    arguments.Add(entered);
                }
                var (exit, raw) = await _backend.RunAsync(arguments);
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                var state = result.RootElement;
                string GetString(string key) =>
                    state.TryGetProperty(key, out var item) &&
                    item.ValueKind == JsonValueKind.String ? item.GetString() ?? "" : "";
                var source = GetString("steam_status");
                var existing = GetString("existing");
                if (entered is null && (source == "found" || source == "empty"))
                    currentSteamOptions.Text = existing;
                var composed = GetString("compose_status");
                launchOptionText = GetString("preview");
                finalSteamOptions.Text = string.IsNullOrEmpty(launchOptionText)
                    ? "Unable to merge automatically; review the warnings and enter the active Steam options."
                    : launchOptionText;
                string[] GetLines(string key) =>
                    state.TryGetProperty(key, out var items) && items.ValueKind == JsonValueKind.Array
                    ? items.EnumerateArray().Select(x => x.GetString() ?? "").ToArray()
                    : Array.Empty<string>();
                var removed = GetLines("removed");
                var kept = GetLines("kept");
                var warnings = GetLines("review");
                steamRemove.Text = removed.Length > 0
                    ? "REMOVE (previous managed AMDNR):\n• " + string.Join("\n• ", removed)
                    : "REMOVE: No proven obsolete options were removed.";
                steamKeep.Text = kept.Length > 0
                    ? "KEEP:\n• " + string.Join("\n• ", kept)
                    : "KEEP: Existing unrelated options are retained.";
                steamWarning.Text = warnings.Length > 0
                    ? "REVIEW:\n• " + string.Join("\n• ", warnings)
                    : "No known Steam option conflicts.";
                steamReadStatus.Text = source switch
                {
                    "found" => "Loaded from Steam userdata (read-only).",
                    "empty" => "Steam has no existing launch options for this game.",
                    "manual" => "Reviewing the options you entered; Steam was not changed.",
                    "multiple_profiles" => "Steam accounts disagree; paste the active account's options below.",
                    _ => "Steam options could not be read reliably; paste the current options below."
                };
                copy.IsEnabled = !string.IsNullOrEmpty(launchOptionText);
                steamPanel.IsVisible = true;
            }
            catch (Exception ex)
            {
                steamPanel.IsVisible = true;
                steamReadStatus.Text = "Steam preview failed: " + ex.Message;
                copy.IsEnabled = false;
                launchOptionText = "";
            }
        }
        recheckSteam.Click += async (_, _) =>
            await RefreshSteamPreviewAsync(currentSteamOptions.Text ?? "");
        void UpdateButtons()
        {
            bool active = !_busy && advancedStatusKnown;
            install.IsEnabled = active && ready && !migrationPending && !communityInstalled &&
                (!blocked || replacementConsent.IsChecked == true);
            restore.IsEnabled = active && communityInstalled && !managesNeuralHub;
            recoverMigration.IsEnabled = active && migrationPending && !managesNeuralHub;
            scan.IsEnabled = !_busy;
            runtimeChoices.IsEnabled = !_busy && defaultBridgeHost is not null;
            prepare.IsEnabled = active && !ready && !managesNeuralHub && !migrationPending &&
                !string.IsNullOrEmpty(SelectedBridgeRuntime());
        }
        replacementConsent.IsCheckedChanged += (_, _) => UpdateButtons();
        async Task CheckStatusAsync()
        {
            if (_backend is null || defaultBridgeHost is null || string.IsNullOrEmpty(SelectedBridgeRuntime())) return;
            advancedStatusKnown = false;
            UpdateButtons();
            try
            {
                var reply = await _backend.RunWithProgressAsync(
                    new List<string> { "--bridge-status-json", "--bridge-runtime", SelectedBridgeRuntime(),
                        "--bridge-host-version", defaultBridgeHost, "--exe", selection }
                        .Concat(experimentalHip7Advanced.IsChecked == true
                            ? new[] { "--bridge-experimental-hip7" } : Array.Empty<string>()).ToArray());
                if (reply.ExitCode != 0) throw new InvalidOperationException(reply.FailureMessage());
                using var result = JsonDocument.Parse(reply.Output);
                var state = result.RootElement;
                ready = state.GetProperty("prepared").GetBoolean();
                communityInstalled = state.GetProperty("community_installed").GetBoolean();
                migrationPending = BridgeRuntimeCatalog.RequiresRecovery(state);
                managesNeuralHub = BridgeRuntimeCatalog.IsManagedNeuralHub(state);
                var archiveVerified = BridgeRuntimeCatalog.ReadFlag(state, "release_verified");
                var conflicts = state.GetProperty("conflicts").EnumerateArray()
                    .Select(x => x.GetString() ?? "").Where(x => x.Length > 0).ToArray();
                blocked = conflicts.Length > 0 || migrationPending;
                conflictDetails.IsVisible = conflicts.Length > 0;
                issueSummary.Text = migrationPending
                    ? "Migration recovery required before another installation."
                    : conflicts.Length > 0
                    ? $"{conflicts.Length} existing AMDNR/ReShade items. Backup and replace to install."
                    : "No existing game-file conflicts detected.";
                var hostVersion = state.GetProperty("host_version").GetString() ?? "?";
                var runtimeName = state.GetProperty("selected_runtime").GetString() ?? "lmxxf";
                packageState.Text = $"Verified release archive: {(archiveVerified ? "ready" : "not downloaded")} · " +
                    $"AMDNR {hostVersion} / {runtimeName} prepared: {(ready ? "ready" : "not prepared")} · " +
                    $"Community wrapper: {(communityInstalled ? "installed" : "not installed")}";
                problems.Text = blocked
                    ? "Existing hooks will be backed up if you approve replacement:\n" +
                      string.Join("\n", conflicts.Take(12))
                    : "No known conflicting hooks. Game/GPU compatibility remains unverified.";
                advancedStatusKnown = true;
                installReview.Text = managesNeuralHub
                    ? "A managed NeuralHub installation exists. Use Game Setup for repair, recovery or removal."
                    : migrationPending ? "Interrupted migration detected. Recover it from Advanced before continuing."
                    : !ready
                    ? "Prepare a Linux bridge runtime before installing."
                    : blocked
                    ? "Existing files detected. Check backup-and-replace approval to install."
                    : "Prepared bridge ready. Review and approve installation.";
            }
            catch (Exception ex)
            {
                blocked = true;
                ready = false;
                communityInstalled = false;
                migrationPending = true;
                packageState.Text = "Read-only status failed: " + ex.Message;
                problems.Text = "Installation blocked until checks complete successfully.";
            }
            UpdateButtons();
        }

        async Task CheckHostAsync()
        {
            if (_backend is null) return;
            scan.IsEnabled = false;
            hostInfo.Text = "Scanning selected Steam library and local hardware (read-only)…";
            try
            {
                var (exit, raw) = await _backend.RunAsync(
                    new[] { "--bridge-discover-json", "--exe", selection });
                if (exit != 0) throw new InvalidOperationException(raw);
                using var result = JsonDocument.Parse(raw);
                var root = result.RootElement;
                var amd = root.GetProperty("amd_gpu_detected").GetBoolean();
                var kfd = root.GetProperty("kfd_present").GetBoolean();
                var render = root.GetProperty("render_nodes_present").GetBoolean();
                var kfdAccess = root.GetProperty("kfd_accessible").GetBoolean();
                var preflight = root.GetProperty("proton_preflight");
                var preflightStatus = preflight.GetProperty("status").GetString() ?? "unknown";
                var preflightBlockers = preflight.GetProperty("blockers").EnumerateArray()
                    .Select(x => x.GetString() ?? "").Where(x => x.Length > 0).ToArray();
                var preflightWarnings = preflight.GetProperty("warnings").EnumerateArray()
                    .Select(x => x.GetString() ?? "").Where(x => x.Length > 0).ToArray();
                var versions = root.GetProperty("proton_installations").EnumerateArray()
                    .Select(x => x.GetString() ?? "").Take(6).ToArray();
                var candidates = root.GetProperty("compiler_candidates").EnumerateArray()
                    .Select(x => x.GetProperty("path").GetString() ?? "")
                    .Where(x => x.Length > 0).ToArray();
                var libs = root.GetProperty("host_libraries");
                var missingSystem = libs.GetProperty("missing_system_libraries").EnumerateArray()
                    .Select(x => x.GetString() ?? "").Where(x => x.Length > 0).ToArray();
                var distribution = libs.GetProperty("distro").GetString() ?? "Linux";
                suggestedSystemCommand = libs.GetProperty("install_command_preview").GetString() ?? "";
                distroInfo.Text = missingSystem.Length == 0
                    ? $"System libraries on {distribution}: libelf and libnuma found. " +
                      "The bridge still needs its separately pinned private ROCm runtime."
                    : $"System libraries missing on {distribution}: " +
                      string.Join(", ", missingSystem) +
                      ". You may install them using your distro's package manager, with your approval.";
                systemInstallPreview.Text = missingSystem.Length > 0 && suggestedSystemCommand.Length > 0
                    ? "Optional manual system command (not executed): " + suggestedSystemCommand
                    : "";
                copySystemCommand.IsVisible = missingSystem.Length > 0 &&
                    suggestedSystemCommand.Length > 0;
                hostInfo.Text = $"AMD GPU: {(amd ? "detected" : "not detected")} · " +
                    $"/dev/kfd: {(kfd ? (kfdAccess ? "accessible" : "permission denied") : "missing")} · " +
                    $"GPU render node: {(render ? "present" : "missing")}\n" +
                    $"Proton installs (not active versions): {(versions.Length == 0 ? "not found" : string.Join(", ", versions))}\n" +
                    $"Local x64 compiler candidates: {candidates.Length} " +
                    "(PE architecture checked; publisher unverified)." +
                    "\nBridge preflight: " + preflightStatus +
                    (preflightBlockers.Length == 0 ? "" : "\nBLOCKERS: " + string.Join(" | ", preflightBlockers)) +
                    (preflightWarnings.Length == 0 ? "" : "\nNOT VERIFIED: " + string.Join(" | ", preflightWarnings));
                compilerChoices.IsVisible = candidates.Length > 0;
                compilerChoices.ItemsSource = candidates;
                if (candidates.Length > 0 && string.IsNullOrWhiteSpace(compilerPath.Text))
                    compilerChoices.SelectedIndex = 0;
            }
            catch (Exception ex)
            {
                hostInfo.Text = "Local detection unavailable: " + ex.Message +
                    ". You can still browse to a compiler, but installation remains gated by conflict checks.";
            }
            finally { scan.IsEnabled = !_busy; }
        }

        var loadingBridgeCatalog = true;
        runtimeChoices.SelectionChanged += async (_, _) =>
        {
            if (!loadingBridgeCatalog) await CheckStatusAsync();
        };
        experimentalHip7Advanced.IsCheckedChanged += async (_, _) =>
        {
            if (_backend is not null) await CheckStatusAsync();
        };
        scan.Click += async (_, _) =>
        {
            await CheckHostAsync();
            await CheckStatusAsync();
        };
        prepare.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            if (approval.IsChecked != true || provenance.IsChecked != true)
            {
                prepareState.Text = "Confirm both the third-party preparation consent and your compiler's provenance.";
                return;
            }
            var compiler = compilerPath.Text?.Trim() ?? "";
            if (Path.GetFileName(compiler).ToLowerInvariant() != "d3dcompiler_47.dll" ||
                !File.Exists(compiler))
            {
                prepareState.Text = "Choose a valid local d3dcompiler_47.dll from software you own.";
                return;
            }
            _busy = true;
            UpdateButtons();
            prepareState.Text = "Downloading and verifying the pinned release, preparing " +
                "ROCm assets and shader compiler. Game and Steam settings remain unchanged…";
            try
            {
                var prepArgs = new List<string>
                { "--bridge-prepare", compiler, "--bridge-runtime", SelectedBridgeRuntime(),
                    "--bridge-host-version", defaultBridgeHost! };
                if (experimentalHip7Advanced.IsChecked == true)
                    prepArgs.Add("--bridge-experimental-hip7");
                var (exit, output) = await _backend.RunAsync(prepArgs);
                if (exit != 0) throw new InvalidOperationException(output);
                prepareState.Text = "Bridge prepared and checked. Review the installation conflicts below.";
                await CheckStatusAsync();
            }
            catch (Exception ex) { prepareState.Text = "Preparation stopped: " + ex.Message; }
            finally { _busy = false; UpdateButtons(); }
        };
        install.Click += async (_, _) =>
        {
            if (_busy || _backend is null || consent.IsChecked != true)
            {
                installResult.Text = "Explicit reviewed game-install approval is required.";
                return;
            }
            _busy = true;
            UpdateButtons();
            try
            {
                // Refuse stale decisions in both the Avalonia UI and Python adapter.
                await CheckStatusAsync();
                if (!ready || migrationPending || communityInstalled ||
                    (blocked && replacementConsent.IsChecked != true))
                    throw new InvalidOperationException("Review installation and approve replacement where needed.");
                var command = new List<string> {
                    "--bridge-install", "--approve-bridge-install",
                    "--bridge-runtime", SelectedBridgeRuntime(), "--bridge-host-version", defaultBridgeHost!, "--exe", selection
                };
                if (experimentalHip7Advanced.IsChecked == true)
                    command.Add("--bridge-experimental-hip7");
                if (blocked && replacementConsent.IsChecked == true)
                    command.Add("--bridge-backup-and-replace");
                var (exit, output) = await _backend.RunAsync(command);
                if (exit != 0) throw new InvalidOperationException(output);
                using var result = JsonDocument.Parse(output);
                launchOptionText = result.RootElement.GetProperty("launch_option_preview").GetString() ?? "";
                var snapshot = result.RootElement.TryGetProperty("migration_snapshot", out var migration)
                    ? migration.GetString() : null;
                installResult.Text = "Linux bridge installed. " +
                    (string.IsNullOrEmpty(snapshot) ? "" : "Recovery snapshot: " + snapshot + "\n") +
                    "Review the combined Steam options below; Steam has not been modified.";
                await CheckStatusAsync();
                await RefreshSteamPreviewAsync();
            }
            catch (Exception ex)
            {
                installResult.Text = "Installation refused or stopped: " + ex.Message;
                await CheckStatusAsync();
            }
            finally { _busy = false; UpdateButtons(); }
        };
        copy.Click += async (_, _) =>
        {
            if (!string.IsNullOrWhiteSpace(launchOptionText))
                await CopyToClipboardAsync(launchOptionText,
                    "Final combined Steam options copied. Paste into Steam manually.");
        };
        restore.Click += async (_, _) =>
        {
            if (_busy || _backend is null || restoreConsent.IsChecked != true)
            {
                installResult.Text = "Confirm managed removal before restoring.";
                return;
            }
            _busy = true;
            UpdateButtons();
            try
            {
                var (exit, output) = await _backend.RunAsync(
                    new[] { "--bridge-remove", "--approve-bridge-remove", "--exe", selection });
                if (exit != 0) throw new InvalidOperationException(output);
                installResult.Text = "Community-managed backups restored. Remove the wrapper " +
                    "from Steam launch options manually.";
                launchOptionText = "";
                steamPanel.IsVisible = false;
                copy.IsEnabled = false;
                await CheckStatusAsync();
            }
            catch (Exception ex)
            {
                installResult.Text = "Managed restore stopped: " + ex.Message;
                await CheckStatusAsync();
            }
            finally { _busy = false; UpdateButtons(); }
        };
        recoverMigration.Click += async (_, _) =>
        {
            if (_busy || _backend is null || restoreConsent.IsChecked != true) 
            {
                installResult.Text = "Confirm recovery approval under Advanced.";
                return;
            }
            _busy = true;
            UpdateButtons();
            try
            {
                var (exit, raw) = await _backend.RunAsync(
                    new[] { "--bridge-recover-migration", "--approve-bridge-remove", "--exe", selection });
                if (exit != 0) throw new InvalidOperationException(raw);
                installResult.Text = "Migration recovery checked: " + raw;
                await CheckStatusAsync();
            }
            catch (Exception ex) { installResult.Text = "Recovery needs attention: " + ex.Message; }
            finally { _busy = false; UpdateButtons(); }
        };
        try
        {
            var result = await _backend.RunWithProgressAsync(new[] { "--bridge-hosts-json" });
            if (result.ExitCode != 0) throw new InvalidOperationException(result.FailureMessage());
            var catalog = BridgeRuntimeCatalog.Parse(result.Output);
            var host = catalog.Hosts.FirstOrDefault(x => x.Version == catalog.DefaultHost) ?? catalog.Hosts[0];
            var runtimes = host.Runtimes.Where(x => !catalog.NeuralHub.Any(option => option.Version == x)).ToArray();
            if (runtimes.Length == 0) throw new InvalidOperationException("No reviewed legacy runtimes for the default host.");
            defaultBridgeHost = host.Version;
            runtimeChoices.ItemsSource = runtimes;
            runtimeChoices.SelectedItem = runtimes.Contains(host.DefaultRuntime) ? host.DefaultRuntime : runtimes[0];
            legacyCatalogStatus.Text = "AMDNR " + host.Version + " · reviewed legacy bridge runtimes. " +
                "Open Game Setup to choose another host or manage NeuralHub.";
        }
        catch (Exception ex) { legacyCatalogStatus.Text = "Runtime catalog unavailable: " + ex.Message; }
        finally { loadingBridgeCatalog = false; }
        await CheckStatusAsync();
        if (communityInstalled) await RefreshSteamPreviewAsync();
        await CheckHostAsync();
    }

    private async void ShowCompatibility()
    {
        Clear("Compatibility");
        _content.Children.Add(Text("Linux / Proton compatibility", 30, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text(
            "Inspect GPU, Proton tools, active game processes and possible anti-cheat. " +
            "Nothing here changes Steam or installs GPU drivers.", 13, MutedBrush));
        var exe = _exe;
        var folder = _selectedGame?.Folder ?? _selectedFolder;
        if (string.IsNullOrWhiteSpace(folder) && !string.IsNullOrWhiteSpace(exe))
            folder = Path.GetDirectoryName(exe);
        if (_backend is null || string.IsNullOrWhiteSpace(folder) || !Directory.Exists(folder))
        {
            _content.Children.Add(Text(
                "Select a game in Library first. A remembered Windows executable enables full diagnostics.",
                14, MutedBrush));
            var openLibrary = Button("OPEN LIBRARY", true);
            openLibrary.Click += (_, _) => ShowLibrary();
            _content.Children.Add(openLibrary);
            return;
        }
        var gameFolder = folder;
        var bridgeLink = Button("EXPERIMENTAL COMMUNITY ROCm / HIP BRIDGE");
        bridgeLink.Click += (_, _) => ShowCommunityBridge();
        _content.Children.Add(bridgeLink);
        var panel = new StackPanel { Spacing = 12 };
        var scan = Button("RUN COMPATIBILITY CHECK", true);
        var scanOutput = Text("No compatibility checks run yet.", 12, MutedBrush);
        panel.Children.Add(scan);
        panel.Children.Add(scanOutput);
        _content.Children.Add(Panel(panel));
        scan.Click += async (_, _) =>
        {
            if (_busy || _backend is null || string.IsNullOrWhiteSpace(exe) || !File.Exists(exe))
            {
                _status.Text = "Select a Windows game executable to check compatibility.";
                return;
            }
            _busy = true;
            scan.IsEnabled = false;
            try
            {
                var (exit, result) = await _backend.RunAsync(new[]
                { "--compatibility-json", "--exe", exe });
                if (exit != 0) throw new InvalidOperationException(result);
                using var doc = JsonDocument.Parse(result);
                var root = doc.RootElement;
                var gpu = root.GetProperty("gpu").EnumerateArray().Select(e =>
                    e.GetProperty("vendor").GetString() + " (" + e.GetProperty("pci_id").GetString() +
                    "; driver " + e.GetProperty("driver").GetString() + ")").ToArray();
                var proton = root.GetProperty("proton_tools").EnumerateArray().Select(e =>
                    e.GetProperty("name").GetString()).ToArray();
                var antiCheat = root.GetProperty("anti_cheat");
                var process = root.GetProperty("game_process");
                var warnings = root.GetProperty("blockers").EnumerateArray().Select(e => e.GetString()).ToArray();
                scanOutput.Text =
                    "GPU: " + (gpu.Length == 0 ? "Not detected" : string.Join(", ", gpu)) +
                    "\nProton tools: " + (proton.Length == 0 ? "Not detected" : string.Join(", ", proton)) +
                    "\nGame running (heuristic): " +
                        (process.GetProperty("running").ValueKind == JsonValueKind.Null ? "Unknown" :
                            process.GetProperty("running").GetBoolean() ? "Possibly" : "Not detected") +
                    "\nAnti-cheat files: " + (antiCheat.GetProperty("potential_anti_cheat").GetBoolean()
                        ? string.Join(", ", antiCheat.GetProperty("filenames").EnumerateArray()
                            .Select(e => e.GetString())) : "No known filenames detected") +
                    "\nRuntime confidence: " + root.GetProperty("verdict").GetString() +
                    "\nNeuralHub: " + root.GetProperty("daniel_080").GetString() +
                    (warnings.Length == 0 ? "" : "\nWarnings: " + string.Join(" | ", warnings));
                _status.Text = "Compatibility checks completed. In-game rendering still requires testing.";
            }
            catch (Exception ex) { _status.Text = "Compatibility scan failed: " + ex.Message; }
            finally { _busy = false; scan.IsEnabled = true; }
        };

        var profile = new StackPanel { Spacing = 11 };
        profile.Children.Add(Text("PER-GAME PROTON PROFILE", 12, AccentBrush, FontWeight.Bold));
        profile.Children.Add(Text(
            "These preferences are saved only in the launcher. Steam compatibility-tool selection " +
            "must be applied in Steam itself; launch options remain copy-only.",
            12, MutedBrush));
        var gameMode = new CheckBox { Content = "Use GameMode (gamemoderun)", Foreground = ForegroundBrush };
        var mangoHud = new CheckBox { Content = "Use MangoHud", Foreground = ForegroundBrush };
        profile.Children.Add(gameMode);
        profile.Children.Add(mangoHud);
        profile.Children.Add(Text("PREFERRED PROTON (informational)", 11, MutedBrush));
        var protonField = new TextBox { Text = "Steam default",
            Background = BackgroundBrush, Foreground = ForegroundBrush };
        profile.Children.Add(protonField);
        profile.Children.Add(Text("TESTED RUNTIME", 11, MutedBrush));
        var runtime = new TextBox { Watermark = "e.g. mochizuki",
            Background = BackgroundBrush, Foreground = ForegroundBrush };
        profile.Children.Add(runtime);
        var statuses = new[] { "unverified", "files_present", "detected_in_game",
            "rendering_confirmed", "failed" };
        var tested = new ComboBox { ItemsSource = statuses, SelectedItem = "unverified",
            Width = 260, HorizontalAlignment = HorizontalAlignment.Left };
        profile.Children.Add(tested);
        var profileButtons = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        var save = Button("SAVE GAME PROFILE");
        var preview = Button("COPY SAFE STEAM PREVIEW");
        profileButtons.Children.Add(save);
        profileButtons.Children.Add(preview);
        profile.Children.Add(profileButtons);
        _content.Children.Add(Panel(profile));
        try
        {
            var (exit, result) = await _backend.RunAsync(new[]
                { "--proton-profile-json", gameFolder });
            if (_currentSection != "Compatibility" || exit != 0) return;
            using var doc = JsonDocument.Parse(result);
            var settings = doc.RootElement;
            gameMode.IsChecked = settings.GetProperty("gamemode").GetBoolean();
            mangoHud.IsChecked = settings.GetProperty("mangohud").GetBoolean();
            protonField.Text = settings.GetProperty("selected_proton").GetString();
            runtime.Text = settings.GetProperty("tested_runtime").ValueKind == JsonValueKind.Null
                ? "" : settings.GetProperty("tested_runtime").GetString();
            tested.SelectedItem = settings.GetProperty("tested_result").GetString();
        }
        catch (Exception ex) { _status.Text = "Could not read Proton profile: " + ex.Message; }
        save.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            _busy = true;
            save.IsEnabled = false;
            try
            {
                var payload = JsonSerializer.Serialize(new {
                    gamemode = gameMode.IsChecked == true,
                    mangohud = mangoHud.IsChecked == true,
                    selected_proton = protonField.Text ?? "Steam default",
                    tested_runtime = string.IsNullOrWhiteSpace(runtime.Text) ? null : runtime.Text,
                    tested_result = tested.SelectedItem?.ToString() ?? "unverified",
                });
                var (exit, result) = await _backend.RunAsync(new[]
                    { "--save-proton-profile", gameFolder, "--profile-json", payload });
                if (exit != 0) throw new InvalidOperationException(result);
                _status.Text = "Per-game Proton preferences saved; Steam settings unchanged.";
            }
            catch (Exception ex) { _status.Text = "Proton preferences rejected: " + ex.Message; }
            finally { _busy = false; save.IsEnabled = true; }
        };
        preview.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            _busy = true;
            preview.IsEnabled = false;
            try
            {
                var alias = !string.IsNullOrWhiteSpace(exe)
                    ? RecordedAlias(exe) ?? _alias : _alias;
                var (exit, output) = await _backend.RunAsync(new[]
                    { "--proton-options-json", gameFolder, "--alias", alias });
                if (exit != 0) throw new InvalidOperationException(output);
                using var doc = JsonDocument.Parse(output);
                var data = doc.RootElement;
                if (data.GetProperty("status").GetString() != "ok")
                    throw new InvalidOperationException(data.GetProperty("reason").GetString() ??
                        "Existing Steam launch options need manual review.");
                var value = data.GetProperty("launch_options").GetString();
                if (value is null) throw new InvalidOperationException("No safe launch preview.");
                await CopyToClipboardAsync(value, "Steam launch preview copied; apply it manually in Steam.");
            }
            catch (Exception ex) { _status.Text = "Steam preview unavailable: " + ex.Message; }
            finally { _busy = false; preview.IsEnabled = true; }
        };
    }

    private async Task LoadLauncherSettingsAsync()
    {
        if (_backend is null || _launcherSettingsLoaded) return;
        try
        {
            _launcherSettings = await _backend.SettingsAsync();
            _alias = _launcherSettings.DefaultAlias;
            _launcherSettingsLoaded = true;
        }
        catch (Exception ex) { _status.Text = "Launcher preferences unavailable: " + ex.Message; }
    }

    private async void ShowExtensions()
    {
        Clear("Library");
        _breadcrumb.Text = "AMDNR  /  Extensions";
        _content.Children.Add(Text("AMDNR Extensions", 30, ForegroundBrush, FontWeight.Bold));
        var back = Button("←  BACK TO GAME");
        back.Click += (_, _) => ShowGameDetails();
        _content.Children.Add(back);
        var selected = _exe;
        if (_backend is null || string.IsNullOrEmpty(selected) || !File.Exists(selected))
        {
            _content.Children.Add(Text("Select a Windows game executable first.",
                14, MutedBrush));
            return;
        }
        var body = new StackPanel { Spacing = 12 };
        _content.Children.Add(Panel(body));
        // Official release components are independent from local ASI plugins.
        var official = new StackPanel { Spacing = 11 };
        official.Children.Add(Text("OFFICIAL AMDNR COMPONENTS", 12, AccentBrush, FontWeight.Bold));
        official.Children.Add(Text(
            "Download from 3zwr1/AMD-NR---OptiScaler. ZIPs are SHA-256 verified. " +
            "Review files before installation. Differing files require explicit backed-up replacement.",
            12, MutedBrush));
        var checkRuntimes = Button("CHECK GAME RUNTIME FILES");
        var runtimeReport = new StackPanel { Spacing = 5 };
        checkRuntimes.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            _busy = true;
            checkRuntimes.IsEnabled = false;
            runtimeReport.Children.Clear();
            try
            {
                var report = await _backend.RuntimeDiagnosticsAsync(selected);
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                runtimeReport.Children.Add(Text(report, 12, MutedBrush));
                _status.Text = "Runtime file inspection completed; no game files changed.";
            }
            catch (Exception ex) { _status.Text = "Runtime inspection failed: " + ex.Message; }
            finally { _busy = false; checkRuntimes.IsEnabled = true; }
        };
        official.Children.Add(checkRuntimes);
        var prepareMochi = Button("PREPARE MOCHI MODEL (LOCAL NVIDIA DLL)");
        var fetchMochi = Button("USE UNOFFICIAL MIRROR & PREPARE MOCHI");
        official.Children.Add(Text(
            "Mochi 0.0.9 needs a locally prepared model. Select your own " +
            "nvngx_dlssnr.dll 310.9.16 or 310.8.0 (or a ZIP containing it). " +
            "The Linux extractor verifies source and model weights; NVIDIA files are never downloaded by this action.",
            12, MutedBrush));
        official.Children.Add(prepareMochi);
        official.Children.Add(Text(
            "Optional third-party source: RankFTW/rhi-repo. Not operated by NVIDIA or AMDNR; " +
            "redistribution authorization has not been verified. By choosing the button below, " +
            "you request a temporary download of that community mirror's pinned ZIP. " +
            "The ZIP and NVIDIA DLL must BOTH match fixed SHA-256 values before local model preparation. " +
            "No NVIDIA binary is installed or kept. Manual import above remains available.",
            12, MutedBrush));
        official.Children.Add(fetchMochi);
        official.Children.Add(runtimeReport);
        fetchMochi.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            _busy = true;
            fetchMochi.IsEnabled = false;
            prepareMochi.IsEnabled = false;
            _status.Text = "Verifying optional community ZIP + NVIDIA DLL, preparing local Mochi model…";
            try
            {
                var report = await _backend.PrepareMochiFromCommunityAsync(selected);
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                runtimeReport.Children.Clear();
                runtimeReport.Children.Add(Text(report, 12, ForegroundBrush));
                runtimeReport.Children.Add(Text(
                    await _backend.RuntimeDiagnosticsAsync(selected), 12, MutedBrush));
                _status.Text = "Verified Mochi model prepared. Restart Deadlock to test runtime availability.";
            }
            catch (Exception ex)
            {
                _status.Text = "Community model preparation refused: " + ex.Message;
            }
            finally
            {
                _busy = false;
                fetchMochi.IsEnabled = true;
                prepareMochi.IsEnabled = true;
            }
        };
        prepareMochi.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            var input = await PickFileAsync(
                "Select your own NVIDIA nvngx_dlssnr.dll or ZIP (310.9.16 / 310.8.0)",
                new FilePickerFileType("NVIDIA DLSS-NR input")
                { Patterns = new[] { "nvngx_dlssnr.dll", "*.zip" } });
            if (string.IsNullOrWhiteSpace(input)) return;
            _busy = true;
            prepareMochi.IsEnabled = false;
            _status.Text = "Verifying input and locally preparing Mochi Model A/B…";
            try
            {
                var report = await _backend.PrepareMochiModelAsync(selected, input);
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                runtimeReport.Children.Clear();
                runtimeReport.Children.Add(Text(report, 12, ForegroundBrush));
                runtimeReport.Children.Add(Text(
                    await _backend.RuntimeDiagnosticsAsync(selected), 12, MutedBrush));
                _status.Text = "Mochi models prepared. Restart the game to test runtime availability.";
            }
            catch (Exception ex)
            {
                _status.Text = "Mochi model preparation refused: " + ex.Message;
            }
            finally { _busy = false; prepareMochi.IsEnabled = true; }
        };
        var componentPicker = new ComboBox
        {
            PlaceholderText = "Load official AMDNR components",
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        official.Children.Add(componentPicker);
        var componentActions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        var loadComponents = Button("LOAD OFFICIAL COMPONENTS");
        var previewComponent = Button("DOWNLOAD & PREVIEW");
        var installComponent = Button("INSTALL PREVIEWED COMPONENT", true);
        var replaceComponent = Button("BACK UP & REPLACE CONFLICTS");
        previewComponent.IsEnabled = false;
        installComponent.IsEnabled = false;
        replaceComponent.IsEnabled = false;
        componentActions.Children.Add(loadComponents);
        componentActions.Children.Add(previewComponent);
        componentActions.Children.Add(installComponent);
        componentActions.Children.Add(replaceComponent);
        official.Children.Add(componentActions);
        var previewDetails = new StackPanel { Spacing = 6 };
        official.Children.Add(previewDetails);
        var managedComponents = new StackPanel { Spacing = 9 };
        official.Children.Add(Text("INSTALLED RELEASE COMPONENTS", 12, AccentBrush, FontWeight.Bold));
        official.Children.Add(managedComponents);
        _content.Children.Add(Panel(official));

        // Daniel has its own version manager rather than sharing the
        // Mochi/lmxxf/WrongGPU archive selector or install controls.
        var danielSection = new StackPanel { Spacing = 11 };
        danielSection.Children.Add(Text("LEGACY DANIEL RUNTIME ZIPs", 12, AccentBrush, FontWeight.Bold));
        danielSection.Children.Add(Text(
            "This section manages legacy pass-DLL ZIP components, not NeuralHub. To switch " +
            "legacy ZIP versions, remove the previous managed ZIP first so backups are restored.", 12, MutedBrush));
        var modernSetup = Button("OPEN GAME SETUP FOR NEURALHUB");
        modernSetup.IsEnabled = _selectedGame is not null;
        modernSetup.Click += (_, _) => ShowGameDetails();
        danielSection.Children.Add(modernSetup);
        var danielPicker = new ComboBox
        {
            PlaceholderText = "Load Daniel runtime versions",
            HorizontalAlignment = HorizontalAlignment.Stretch,
        };
        danielSection.Children.Add(danielPicker);
        var danielButtons = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
        var loadDaniel = Button("LOAD DANIEL VERSIONS");
        var previewDaniel = Button("SET UP SELECTED DANIEL", true);
        var replaceDaniel = Button("BACK UP & REPLACE DANIEL FILES");
        previewDaniel.IsEnabled = false;
        replaceDaniel.IsEnabled = false;
        danielButtons.Children.Add(loadDaniel);
        danielButtons.Children.Add(previewDaniel);
        danielButtons.Children.Add(replaceDaniel);
        danielSection.Children.Add(danielButtons);
        var danielPreviewDetails = new StackPanel { Spacing = 6 };
        danielSection.Children.Add(danielPreviewDetails);
        danielSection.Children.Add(Text("INSTALLED DANIEL RUNTIME", 12, AccentBrush, FontWeight.Bold));
        var installedDaniel = new StackPanel { Spacing = 8 };
        danielSection.Children.Add(installedDaniel);
        _content.Children.Add(Panel(danielSection));

        async Task ReloadManagedComponents()
        {
            if (_backend is null) return;
            managedComponents.Children.Clear();
            installedDaniel.Children.Clear();
            try
            {
                var installed = await _backend.InstalledComponentsAsync(selected);
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                if (!installed.Any(x => !IsDanielRuntime(x.Asset)))
                    managedComponents.Children.Add(Text("No launcher-managed release components.",
                        12, MutedBrush));
                if (!installed.Any(x => IsDanielRuntime(x.Asset)))
                    installedDaniel.Children.Add(Text("No managed Daniel runtime installed.",
                        12, MutedBrush));
                foreach (var component in installed)
                {
                    var item = component;
                    var entry = new StackPanel { Spacing = 6 };
                    entry.Children.Add(Text(item.Asset + " · " + item.FileCount +
                        " files · " + item.Tag, 13, ForegroundBrush, FontWeight.SemiBold));
                    if (item.Modified.Count > 0)
                    {
                        entry.Children.Add(Text("Modified/missing files: " +
                            string.Join(", ", item.Modified.Take(5)) +
                            " — removal blocked", 12, MutedBrush));
                    }
                    else
                    {
                        var remove = Button("REMOVE COMPONENT");
                        remove.Click += async (_, _) =>
                        {
                            if (_busy || _backend is null) return;
                            _busy = true;
                            remove.IsEnabled = false;
                            try
                            {
                                await _backend.RemoveComponentAsync(selected, item.Asset);
                                _status.Text = "Removed component: " + item.Asset;
                            }
                            catch (Exception ex) { _status.Text = "Removal refused: " + ex.Message; }
                            finally { _busy = false; await ReloadManagedComponents(); }
                        };
                        entry.Children.Add(remove);
                    }
                    var destination = IsDanielRuntime(item.Asset) ? installedDaniel : managedComponents;
                    destination.Children.Add(Panel(entry, new Thickness(10)));
                }
            }
            catch (Exception ex)
            {
                managedComponents.Children.Add(Text(
                    "Component inventory unavailable: " + ex.Message, 12, MutedBrush));
                installedDaniel.Children.Add(Text("Daniel inventory unavailable.", 12, MutedBrush));
            }
        }

        string? previewedTag = null;
        string? previewedAsset = null;
        bool previewReplaceable = false;
        componentPicker.SelectionChanged += (_, _) =>
        {
            previewedTag = null;
            previewedAsset = null;
            previewReplaceable = false;
            installComponent.IsEnabled = false;
            replaceComponent.IsEnabled = false;
            previewDetails.Children.Clear();
            previewComponent.IsEnabled = componentPicker.SelectedItem is ReleaseEntry;
        };
        loadComponents.Click += async (_, _) =>
        {
            if (_busy || _backend is null) return;
            _busy = true;
            loadComponents.IsEnabled = false;
            try
            {
                var entries = await _backend.ComponentsAsync();
                var visible = (_launcherSettings?.ShowPrereleases == true
                    ? entries : entries.Where(x => !x.Prerelease))
                    .Where(x => !IsDanielRuntime(x.Asset)).ToArray();
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                componentPicker.ItemsSource = visible;
                componentPicker.SelectedIndex = visible.Length > 0 ? 0 : -1;
                _status.Text = visible.Length + " official AMDNR component packages found.";
            }
            catch (Exception ex) { _status.Text = "Component lookup failed: " + ex.Message; }
            finally { _busy = false; loadComponents.IsEnabled = true; }
        };
        previewComponent.Click += async (_, _) =>
        {
            if (_busy || _backend is null || componentPicker.SelectedItem is not ReleaseEntry chosen)
                return;
            _busy = true;
            previewComponent.IsEnabled = false;
            installComponent.IsEnabled = false;
            replaceComponent.IsEnabled = false;
            previewedTag = null;
            previewedAsset = null;
            previewReplaceable = false;
            previewDetails.Children.Clear();
            _status.Text = "Downloading and verifying official component…";
            try
            {
                var result = await _backend.PreviewComponentAsync(selected, chosen.Tag, chosen.Asset);
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                previewDetails.Children.Add(Text(result.FileCount + " archive files · " +
                    (result.ExtractedBytes / (1024.0 * 1024 * 1024)).ToString("F2") +
                    " GiB extracted. Sample paths: " + string.Join(", ", result.Files.Take(12)) +
                    (result.FileCount > 12 ? "…" : ""), 12, MutedBrush));
                previewDetails.Children.Add(Text(
                    result.NewFileCount + " new files · " + result.IdenticalCount +
                    " identical existing files (preserved) · " + result.ConflictCount +
                    " differing/unsafe files (installation blocked)", 12, MutedBrush));
                if (result.SafetyLimitExceeded)
                {
                    previewDetails.Children.Add(Text(
                        "SAFETY BLOCK: " +
                        (result.TooManyFiles ? "Archive has over 10,000 files. " : "") +
                        "Extraction limits: 12 GiB total, 8 GiB per file, 10,000 files. " +
                        "Preview only; installation disabled.", 13, AccentBrush, FontWeight.Bold));
                    foreach (var file in result.LargestFiles)
                        previewDetails.Children.Add(Text(file.Name + " — " +
                            (file.Bytes / (1024.0 * 1024 * 1024)).ToString("F2") +
                            " GiB unpacked", 12, MutedBrush));
                }
                if (result.Conflicts.Count > 0)
                    previewDetails.Children.Add(Text(result.ConflictCount +
                        " existing files differ: " +
                        string.Join(", ", result.Conflicts.Take(8)), 12, MutedBrush));
                if (!result.SafetyLimitExceeded &&
                    result.ConflictCount > 0 &&
                    result.ConflictCount == result.ReplaceableCount)
                {
                    previewedTag = chosen.Tag;
                    previewedAsset = chosen.Asset;
                    previewReplaceable = true;
                    replaceComponent.IsEnabled = true;
                    previewDetails.Children.Add(Text(
                        "Backed-up replacement is optional. Originals are stored outside the game " +
                        "and restored on removal if replacements remain unchanged. " +
                        "The base AMDNR Doctor may report modified tracked files.",
                        12, MutedBrush));
                }
                else if (result.Installable)
                {
                    previewedTag = chosen.Tag;
                    previewedAsset = chosen.Asset;
                    installComponent.IsEnabled = true;
                }
                _status.Text = result.Installable
                    ? "Component verified. Existing identical files will be preserved."
                    : result.SafetyLimitExceeded
                        ? "Archive size exceeds extraction limits; inspect the largest files below."
                        : "Component install blocked by existing files.";
            }
            catch (Exception ex) { _status.Text = "Component preview failed: " + ex.Message; }
            finally { _busy = false; previewComponent.IsEnabled = true; }
        };
        // Distinct Daniel version selection with independent preview/install state.
        string? previewedDanielTag = null;
        string? previewedDanielAsset = null;
        bool danielCanReplace = false;
        bool IsDanielRuntime(string asset) =>
            asset.StartsWith("v", StringComparison.OrdinalIgnoreCase) &&
            asset.EndsWith("-Runtime.zip", StringComparison.OrdinalIgnoreCase) &&
            asset.Length > "v0.0.0-Runtime.zip".Length - 1;
        danielPicker.SelectionChanged += (_, _) =>
        {
            previewedDanielTag = null;
            previewedDanielAsset = null;
            danielCanReplace = false;
            replaceDaniel.IsEnabled = false;
            danielPreviewDetails.Children.Clear();
            previewDaniel.IsEnabled = danielPicker.SelectedItem is ReleaseEntry;
        };
        async Task LoadDanielVersions()
        {
            if (_busy || _backend is null) return;
            _busy = true;
            loadDaniel.IsEnabled = false;
            try
            {
                var result = await _backend.RunWithProgressAsync(new[] { "--bridge-hosts-json" });
                if (result.ExitCode != 0) throw new InvalidOperationException(result.FailureMessage());
                var catalog = BridgeRuntimeCatalog.Parse(result.Output);
                var legacyAssets = catalog.Hosts.SelectMany(x => x.Runtimes)
                    .Where(x => x is not ("lmxxf" or "latest") && !catalog.NeuralHub.Any(option => option.Version == x))
                    .Select(x => "v" + x + "-Runtime.zip").ToHashSet(StringComparer.OrdinalIgnoreCase);
                var entries = await _backend.ComponentsAsync();
                var versions = entries.Where(x => legacyAssets.Contains(x.Asset) &&
                    (_launcherSettings?.ShowPrereleases == true || !x.Prerelease)).ToArray();
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                danielPicker.ItemsSource = versions;
                danielPicker.SelectedItem = versions.FirstOrDefault();
                _status.Text = versions.Length == 0 ? "No reviewed legacy Daniel ZIPs found."
                    : versions.Length + " reviewed legacy Daniel ZIPs found.";
            }
            catch (Exception ex) { _status.Text = "Daniel versions unavailable: " + ex.Message; }
            finally { _busy = false; loadDaniel.IsEnabled = true; }
        };
        loadDaniel.Click += async (_, _) => await LoadDanielVersions();
        previewDaniel.Click += async (_, _) =>
        {
            if (_busy || _backend is null || danielPicker.SelectedItem is not ReleaseEntry chosen)
                return;
            _busy = true;
            previewDaniel.IsEnabled = false;
            replaceDaniel.IsEnabled = false;
            danielCanReplace = false;
            previewedDanielTag = null;
            previewedDanielAsset = null;
            danielPreviewDetails.Children.Clear();
            _status.Text = "Verifying official Daniel " + chosen.Name + " package…";
            try
            {
                var result = await _backend.PreviewComponentAsync(selected, chosen.Tag, chosen.Asset);
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions" ||
                    !ReferenceEquals(danielPicker.SelectedItem, chosen)) return;
                danielPreviewDetails.Children.Add(Text(
                    result.FileCount + " Daniel runtime files · " +
                    result.NewFileCount + " new · " +
                    result.IdenticalCount + " identical · " +
                    result.ConflictCount + " conflicting. " +
                    string.Join(", ", result.Files.Take(12)), 12, MutedBrush));
                if (result.Conflicts.Count > 0)
                    danielPreviewDetails.Children.Add(Text(
                        "Conflicts: " + string.Join(", ", result.Conflicts.Take(10)),
                        12, MutedBrush));
                if (result.Installable)
                {
                    // The selected version's entire supported pipeline runs from
                    // this one action; never silently replace differing files.
                    await _backend.InstallComponentAsync(selected, chosen.Tag, chosen.Asset);
                    _status.Text = chosen.Name + " files installed and tracked. " +
                        "Restart the game to test runtime initialization.";
                    danielPreviewDetails.Children.Add(Text(
                        "Setup complete. Verified package files are tracked for safe removal.",
                        12, MutedBrush));
                    await ReloadManagedComponents();
                }
                else if (!result.SafetyLimitExceeded &&
                         result.ConflictCount > 0 &&
                         result.ConflictCount == result.ReplaceableCount)
                {
                    previewedDanielTag = chosen.Tag;
                    previewedDanielAsset = chosen.Asset;
                    danielCanReplace = true;
                    replaceDaniel.IsEnabled = true;
                    danielPreviewDetails.Children.Add(Text(
                        "Some files differ from those already installed. The launcher " +
                        "can back up the originals before replacing them. " +
                        "No files were changed yet.", 12, MutedBrush));
                    _status.Text = "Daniel setup needs approval to back up and replace existing files.";
                }
                else
                    _status.Text = "Daniel setup blocked by existing files or safety checks.";
            }
            catch (Exception ex) { _status.Text = "Daniel preview refused: " + ex.Message; }
            finally { _busy = false; previewDaniel.IsEnabled = true; }
        };
        async Task InstallSelectedDaniel()
        {
            if (_busy || _backend is null || danielPicker.SelectedItem is not ReleaseEntry chosen ||
                previewedDanielTag != chosen.Tag || previewedDanielAsset != chosen.Asset ||
                !danielCanReplace)
                return;
            _busy = true;
            replaceDaniel.IsEnabled = false;
            try
            {
                await _backend.InstallComponentAsync(selected, chosen.Tag, chosen.Asset,
                    replaceConflicts: true);
                _status.Text = "Daniel runtime installed: " + chosen.Name +
                    ". Restart the game to test initialization.";
                previewedDanielTag = null;
                previewedDanielAsset = null;
                danielCanReplace = false;
                danielPreviewDetails.Children.Clear();
            }
            catch (Exception ex) { _status.Text = "Daniel installation refused: " + ex.Message; }
            finally { _busy = false; await ReloadManagedComponents(); }
        }
        replaceDaniel.Click += async (_, _) => await InstallSelectedDaniel();
        installComponent.Click += async (_, _) =>
        {
            if (_busy || _backend is null || componentPicker.SelectedItem is not ReleaseEntry chosen ||
                previewedTag != chosen.Tag || previewedAsset != chosen.Asset)
                return;
            _busy = true;
            installComponent.IsEnabled = false;
            try
            {
                await _backend.InstallComponentAsync(selected, chosen.Tag, chosen.Asset);
                _status.Text = "Component files installed: " + chosen.Asset +
                    ". Neural runtime detection is checked separately.";
                runtimeReport.Children.Clear();
                try
                {
                    runtimeReport.Children.Add(Text(
                        await _backend.RuntimeDiagnosticsAsync(selected), 12, MutedBrush));
                }
                catch (Exception ex)
                {
                    runtimeReport.Children.Add(Text(
                        "Files installed; runtime diagnostics unavailable: " + ex.Message,
                        12, MutedBrush));
                }
                previewedTag = null;
                previewedAsset = null;
                previewDetails.Children.Clear();
            }
            catch (Exception ex) { _status.Text = "Component installation refused: " + ex.Message; }
            finally { _busy = false; await ReloadManagedComponents(); }
        };
        replaceComponent.Click += async (_, _) =>
        {
            if (_busy || _backend is null || !previewReplaceable ||
                componentPicker.SelectedItem is not ReleaseEntry chosen ||
                previewedTag != chosen.Tag || previewedAsset != chosen.Asset)
                return;
            _busy = true;
            replaceComponent.IsEnabled = false;
            installComponent.IsEnabled = false;
            try
            {
                await _backend.InstallComponentAsync(selected, chosen.Tag, chosen.Asset,
                    replaceConflicts: true);
                _status.Text = "Component files installed: " + chosen.Asset +
                    "; replaced originals backed up. Runtime presence checked below.";
                runtimeReport.Children.Clear();
                try
                {
                    runtimeReport.Children.Add(Text(
                        await _backend.RuntimeDiagnosticsAsync(selected), 12, MutedBrush));
                }
                catch (Exception ex)
                {
                    runtimeReport.Children.Add(Text(
                        "Files installed; runtime diagnostics unavailable: " + ex.Message,
                        12, MutedBrush));
                }
                previewedTag = null;
                previewedAsset = null;
                previewReplaceable = false;
                previewDetails.Children.Clear();
            }
            catch (Exception ex) { _status.Text = "Backup-aware install refused: " + ex.Message; }
            finally { _busy = false; await ReloadManagedComponents(); }
        };
        await ReloadManagedComponents();
        await LoadDanielVersions();

        async Task Reload()
        {
            if (_backend is null) return;
            body.Children.Clear();
            body.Children.Add(Text("Reading plugin directory and loader settings…", 13, MutedBrush));
            try
            {
                var extensions = await _backend.ExtensionsAsync(selected);
                if (_exe != selected || _breadcrumb.Text != "AMDNR  /  Extensions") return;
                body.Children.Clear();
                body.Children.Add(Text("OPTISCALER PLUGINS", 12, AccentBrush, FontWeight.Bold));
                body.Children.Add(Text("Installed .asi and .dll plugins found in: " +
                    extensions.Folder, 12, MutedBrush));
                body.Children.Add(Text(extensions.Enabled is true
                    ? "ASI loader: enabled in OptiScaler.ini"
                    : extensions.Enabled is false
                        ? "ASI loader: disabled in OptiScaler.ini"
                        : "ASI loader: not explicitly configured", 14,
                    ForegroundBrush, FontWeight.SemiBold));
                var toggles = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
                var enable = Button("ENABLE ASI LOADER");
                var disable = Button("DISABLE ASI LOADER");
                enable.IsEnabled = extensions.IniPresent;
                disable.IsEnabled = extensions.IniPresent;
                async Task Toggle(bool state)
                {
                    if (_busy || _backend is null) return;
                    _busy = true;
                    enable.IsEnabled = false;
                    disable.IsEnabled = false;
                    try
                    {
                        var snapshot = await _backend.ReadIniAsync(selected);
                        var saved = await _backend.SetExtensionLoaderAsync(
                            selected, snapshot.Sha256, state);
                        _status.Text = "ASI loader " + (state ? "enabled" : "disabled") +
                            ". INI backup: " + saved.Backup;
                    }
                    catch (Exception ex) { _status.Text = "Loader change refused: " + ex.Message; }
                    finally { _busy = false; await Reload(); }
                }
                enable.Click += async (_, _) => await Toggle(true);
                disable.Click += async (_, _) => await Toggle(false);
                toggles.Children.Add(enable);
                toggles.Children.Add(disable);
                body.Children.Add(toggles);
                body.Children.Add(Text("ASI loader changes are backed up. Importing a plugin " +
                    "does not automatically enable it; use a trusted plugin source.",
                    12, MutedBrush));
                var import = Button("IMPORT LOCAL .ASI", true);
                import.Click += async (_, _) =>
                {
                    if (_busy || _backend is null) return;
                    var file = await PickFileAsync("Import a trusted ASI plugin",
                        new FilePickerFileType("ASI plugins") { Patterns = new[] { "*.asi" } });
                    if (file is null) return;
                    _busy = true;
                    try
                    {
                        await _backend.ImportExtensionAsync(selected, file);
                        _status.Text = "Plugin imported: " + Path.GetFileName(file);
                    }
                    catch (Exception ex) { _status.Text = "Plugin import refused: " + ex.Message; }
                    finally { _busy = false; await Reload(); }
                };
                body.Children.Add(import);
                if (extensions.Plugins.Count == 0)
                    body.Children.Add(Text("No .asi or .dll plugins found in this game's " +
                        "plugins folder.", 13, MutedBrush));
                foreach (var plugin in extensions.Plugins)
                {
                    var item = plugin;
                    var detail = new StackPanel { Spacing = 7 };
                    detail.Children.Add(Text(item.Name, 15, ForegroundBrush,
                        FontWeight.SemiBold));
                    detail.Children.Add(Text(item.Managed
                        ? item.Modified
                            ? "Managed · modified since import · removal blocked"
                            : "Managed by Linux launcher · can safely remove"
                        : "Existing external plugin · not managed by this launcher",
                        12, MutedBrush));
                    if (item.Managed && !item.Modified)
                    {
                        var remove = Button("REMOVE MANAGED PLUGIN");
                        remove.Click += async (_, _) =>
                        {
                            if (_busy || _backend is null) return;
                            _busy = true;
                            remove.IsEnabled = false;
                            try
                            {
                                await _backend.RemoveExtensionAsync(selected, item.Name);
                                _status.Text = "Removed launcher-managed plugin: " + item.Name;
                            }
                            catch (Exception ex)
                            {
                                _status.Text = "Removal refused: " + ex.Message;
                            }
                            finally { _busy = false; await Reload(); }
                        };
                        detail.Children.Add(remove);
                    }
                    body.Children.Add(Panel(detail, new Thickness(12)));
                }
                body.Children.Add(Text("The launcher never removes pre-existing plugins, " +
                    "never replaces an extension on import, and refuses removal " +
                    "when an imported file has changed.", 12, MutedBrush));
            }
            catch (Exception ex)
            {
                body.Children.Clear();
                body.Children.Add(Text("Could not inspect extensions: " + ex.Message,
                    13, MutedBrush));
            }
        }
        await Reload();
    }

    private async void ShowGameConfiguration()
    {
        Clear("Library");
        _breadcrumb.Text = "AMDNR  /  Game Configuration";
        _content.Children.Add(Text("AMDNR Configuration", 30, ForegroundBrush, FontWeight.Bold));
        var back = Button("←  BACK TO GAME");
        back.Click += (_, _) => ShowGameDetails();
        _content.Children.Add(back);
        if (_backend is null || string.IsNullOrWhiteSpace(_exe) || !File.Exists(_exe))
        {
            _content.Children.Add(Text("Select a Windows executable first.", 14, MutedBrush));
            return;
        }
        var exe = _exe;
        var panel = new StackPanel { Spacing = 12 };
        panel.Children.Add(Text("Loading OptiScaler.ini…", 14, MutedBrush));
        _content.Children.Add(Panel(panel));
        try
        {
            var snapshot = await _backend.ReadIniAsync(exe);
            if (_selectedGame is null || _exe != exe) return;
            panel.Children.Clear();
            panel.Children.Add(Text("CONFIGURATION SECTIONS", 12, AccentBrush, FontWeight.Bold));
            var sections = snapshot.Sections
                .Where(s => s.Keys.Count > 0 || s.Name != "General (before sections)")
                .Select(s => s.Name + $" ({s.Keys.Count} settings)")
                .ToArray();
            panel.Children.Add(Text(sections.Length == 0 ? "No named settings found." :
                string.Join("  ·  ", sections), 12, MutedBrush));
            panel.Children.Add(Text("Edit the original INI text below. Comments and unknown " +
                "settings are preserved. Save creates an independent backup and refuses " +
                "to overwrite changes made by another application.", 13, MutedBrush));
            var editor = new TextBox
            {
                Text = snapshot.Text,
                AcceptsReturn = true,
                TextWrapping = TextWrapping.NoWrap,
                MinHeight = 340,
                MaxHeight = 560,
                FontFamily = new FontFamily("monospace"),
                Background = BackgroundBrush,
                Foreground = ForegroundBrush,
                HorizontalAlignment = HorizontalAlignment.Stretch,

            };
            var guidePanel = new StackPanel { Spacing = 11 };
            void RenderGuided()
            {
                guidePanel.Children.Clear();
                guidePanel.Children.Add(Text(UiLanguage.Translate("Guided settings").ToUpperInvariant(),
                    12, AccentBrush, FontWeight.Bold));
                guidePanel.Children.Add(Text(
                    "Only supported keys already present under [DlssNr] appear here. " +
                    "Changes update the preview below; nothing is written until SAVE CONFIGURATION. " +
                    "Unknown INI lines and comments are preserved.",
                    12, MutedBrush));
                var known = GuidedIniEditor.Read(editor.Text ?? "");
                if (known.Count == 0)
                {
                    guidePanel.Children.Add(Text(
                        "No supported existing neural settings detected in this INI. " +
                        "The raw editor remains available. No unsupported settings will be inserted.",
                        13, MutedBrush));
                }
                foreach (var setting in known)
                {
                    var settingRow = new StackPanel { Spacing = 6 };
                    settingRow.Children.Add(Text(setting.Key, 14, ForegroundBrush, FontWeight.SemiBold));
                    settingRow.Children.Add(Text(setting.Description, 12, MutedBrush));
                    var choices = new ComboBox
                    {
                        ItemsSource = setting.Choices,
                        SelectedItem = setting.Value,
                        MinWidth = 160,
                        HorizontalAlignment = HorizontalAlignment.Left,
                    };
                    settingRow.Children.Add(choices);
                    var apply = Button("PREVIEW THIS CHANGE");
                    apply.Click += (_, _) =>
                    {
                        try
                        {
                            var updated = GuidedIniEditor.PreviewChange(editor.Text ?? "",
                                setting, choices.SelectedItem?.ToString() ?? setting.Value);
                            editor.Text = updated;
                            _status.Text = "Preview updated. Review the INI and press Save to write with backup.";
                            RenderGuided();
                        }
                        catch (Exception ex) { _status.Text = "Guided edit refused: " + ex.Message; }
                    };
                    settingRow.Children.Add(apply);
                    guidePanel.Children.Add(Panel(settingRow, new Thickness(12)));
                }
            }
            RenderGuided();
            panel.Children.Add(guidePanel);
            panel.Children.Add(Text(UiLanguage.Translate("Raw INI editor").ToUpperInvariant(),
                12, AccentBrush, FontWeight.Bold));
            panel.Children.Add(editor);
            var outcome = Text("No changes saved.", 12, MutedBrush);
            var buttons = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
            var save = Button("SAVE CONFIGURATION", true);
            save.Click += async (_, _) =>
            {
                if (_backend is null || _busy) return;
                _busy = true;
                save.IsEnabled = false;
                try
                {
                    var result = await _backend.SaveIniAsync(exe, snapshot.Sha256,
                        editor.Text ?? "");
                    _status.Text = result.Status == "saved"
                        ? "INI saved. Backup: " + result.Backup
                        : "INI unchanged.";
                    outcome.Text = _status.Text;
                    if (result.Status == "saved")
                    {
                        // A fresh checksum is required for subsequent edits.
                        var latest = await _backend.ReadIniAsync(exe);
                        snapshot = latest;
                    }
                }
                catch (Exception ex)
                {
                    outcome.Text = "Save refused: " + ex.Message;
                    _status.Text = outcome.Text;
                }
                finally { _busy = false; save.IsEnabled = true; }
            };
            buttons.Children.Add(save);
            var reload = Button("RELOAD FROM DISK");
            reload.Click += async (_, _) =>
            {
                if (_backend is null) return;
                try
                {
                    snapshot = await _backend.ReadIniAsync(exe);
                    editor.Text = snapshot.Text;
                    RenderGuided();
                    outcome.Text = "Reloaded configuration from disk.";
                }
                catch (Exception ex) { outcome.Text = "Reload failed: " + ex.Message; }
            };
            buttons.Children.Add(reload);
            panel.Children.Add(buttons);
            panel.Children.Add(outcome);
        }
        catch (Exception ex)
        {
            panel.Children.Clear();
            panel.Children.Add(Text("Unable to open configuration: " + ex.Message, 14, MutedBrush));
            panel.Children.Add(Text("The editor requires a regular UTF-8 OptiScaler.ini " +
                "beside the selected game executable.", 13, MutedBrush));
        }
    }

    private async void ShowSettings()
    {
        Clear("Settings");
        _content.Children.Add(Text("Settings", 30, ForegroundBrush, FontWeight.Bold));
        _content.Children.Add(Text("Persistent Linux launcher preferences. " +
            "Nothing here changes the original Windows launcher.", 14, MutedBrush));
        var panel = new StackPanel { Spacing = 12 };
        panel.Children.Add(Text("Loading preferences…", 14, MutedBrush));
        _content.Children.Add(Panel(panel));
        if (_backend is null) return;
        try
        {
            var config = await _backend.SettingsAsync();
            if (_currentSection != "Settings") return;
            _launcherSettings = config;
            _launcherSettingsLoaded = true;
            panel.Children.Clear();
            var general = new StackPanel { Spacing = 13 };
            var credits = new StackPanel { Spacing = 12 };
            var updates = new StackPanel { Spacing = 12 };
            var columns = new Grid
            {
                ColumnDefinitions = new ColumnDefinitions("*,*"),
                RowDefinitions = new RowDefinitions("Auto,Auto"),
                ColumnSpacing = 16,
                RowSpacing = 16,
            };
            var leftColumn = new StackPanel { Spacing = 16 };
            leftColumn.Children.Add(Panel(general));
            leftColumn.Children.Add(Panel(credits));
            var rightColumn = new StackPanel { Spacing = 16 };
            rightColumn.Children.Add(Panel(updates));
            columns.Children.Add(leftColumn);
            Grid.SetColumn(rightColumn, 1);
            columns.Children.Add(rightColumn);
            columns.SizeChanged += (_, e) =>
            {
                var compact = e.NewSize.Width < 790;
                columns.ColumnDefinitions[1].Width = compact
                    ? new GridLength(0) : new GridLength(1, GridUnitType.Star);
                Grid.SetColumn(rightColumn, compact ? 0 : 1);
                Grid.SetRow(rightColumn, compact ? 1 : 0);
            };
            panel.Children.Add(columns);
            general.Children.Add(Text("GENERAL / DOWNLOADS",
                12, AccentBrush, FontWeight.Bold));
            var languagePicker = new ComboBox
            {
                ItemsSource = new[] { "English", "Polski" },
                SelectedIndex = UiLanguage.Current == "pl" ? 1 : 0,
                MinWidth = 210,
                HorizontalAlignment = HorizontalAlignment.Left,
            };
            general.Children.Add(Text(UiLanguage.Translate("Language").ToUpperInvariant(),
                12, AccentBrush, FontWeight.Bold));
            general.Children.Add(languagePicker);
            general.Children.Add(Text("Language choice affects launcher navigation, the library and core controls. " +
                "Detailed diagnostics and upstream package names remain in their original language.",
                12, MutedBrush));
            var applyLanguage = Button("APPLY LANGUAGE");
            applyLanguage.Click += (_, _) =>
            {
                try
                {
                    UiLanguage.Set(languagePicker.SelectedIndex == 1 ? "pl" : "en");
                    ApplyLanguage();
                }
                catch (Exception ex) { _status.Text = "Language preference not saved: " + ex.Message; }
            };
            general.Children.Add(applyLanguage);
            general.Children.Add(Text("DEFAULT PROXY DLL", 12, AccentBrush, FontWeight.Bold));
            var aliases = new[] { "dxgi.dll", "version.dll", "winmm.dll", "winhttp.dll",
                "wininet.dll", "dbghelp.dll", "d3d12.dll", "OptiScaler.asi" };
            var choice = new ComboBox
            {
                ItemsSource = aliases,
                SelectedItem = config.DefaultAlias,
                Width = 235,
                HorizontalAlignment = HorizontalAlignment.Left,
            };
            general.Children.Add(choice);
            general.Children.Add(Text("RELEASE DOWNLOAD DIRECTORY", 12, AccentBrush, FontWeight.Bold));
            var download = new TextBox
            {
                Text = config.DownloadDirectory,
                Background = BackgroundBrush,
                Foreground = ForegroundBrush,
                HorizontalAlignment = HorizontalAlignment.Stretch,
            };
            general.Children.Add(download);
            var prerelease = new CheckBox
            {
                Content = "Show prerelease builds in the release picker",
                IsChecked = config.ShowPrereleases,
                Foreground = ForegroundBrush,
            };
            general.Children.Add(prerelease);
            general.Children.Add(Text("Downloads remain manual and checksum-verified. " +
                "Settings are saved under your XDG configuration directory.", 12, MutedBrush));
            var save = Button("SAVE PREFERENCES", true);
            save.Click += async (_, _) =>
            {
                if (_busy || _backend is null) return;
                _busy = true;
                save.IsEnabled = false;
                try
                {
                    _launcherSettings = await _backend.SaveSettingsAsync(new LauncherSettings(
                        choice.SelectedItem?.ToString() ?? config.DefaultAlias,
                        download.Text ?? "",
                        prerelease.IsChecked == true));
                    _alias = _launcherSettings.DefaultAlias;
                    _status.Text = "Launcher preferences saved.";
                }
                catch (Exception ex) { _status.Text = "Preferences not saved: " + ex.Message; }
                finally { _busy = false; save.IsEnabled = true; }
            };
            general.Children.Add(save);
            general.Children.Add(Text("GETTING STARTED", 12, AccentBrush, FontWeight.Bold));
            general.Children.Add(Text(
                "The introduction explains the library, user-confirmed setup, recovery and Linux compatibility.",
                12, MutedBrush));
            var introButton = Button("REPLAY INTRODUCTION");
            introButton.Click += async (_, _) => await ShowOnboardingAsync(replay: true);
            general.Children.Add(introButton);
            credits.Children.Add(Text("OPEN SOURCE & ACKNOWLEDGEMENTS",
                12, AccentBrush, FontWeight.Bold));
            credits.Children.Add(Text(
                "Thanks to hassanm0301 and AMDNR-Linux contributors for their public ROCm/HIP " +
                "bridge research and Proton compatibility findings. This project has informed " +
                "our Linux investigation; no AMDNR-Linux code or bridge binaries are " +
                "integrated into this launcher. AMDNR-Linux is licensed GPL-3.0; " +
                "any future code reuse requires license compliance and explicit attribution. " +
                "See Launcher/Avalonia/THIRD_PARTY_ACKNOWLEDGEMENTS.md in our source repository.",
                12, MutedBrush));
            var researchCredits = Button("VIEW AMDNR-LINUX RESEARCH");
            researchCredits.Click += (_, _) =>
            {
                try
                {
                    Process.Start(new ProcessStartInfo
                    {
                        FileName = "https://github.com/hassanm0301/AMDNR-Linux",
                        UseShellExecute = true,
                    });
                }
                catch (Exception ex) { _status.Text = "Could not open credits: " + ex.Message; }
            };
            credits.Children.Add(researchCredits);
            updates.Children.Add(Text("LINUX LAUNCHER UPDATES", 12, AccentBrush, FontWeight.Bold));
            updates.Children.Add(Text(
                "Checks independent Linux launcher releases from your fork. AMDNR game files still " +
                "download exclusively from official upstream. Packages are SHA-256 verified; " +
                "AppImage replacement is opt-in and preserves a previous launcher copy.",
                12, MutedBrush));
            var checkUpdate = Button("CHECK FOR LAUNCHER UPDATES");
            var getUpdate = Button("DOWNLOAD VERIFIED APPIMAGE");
            var applyUpdate = Button("INSTALL DOWNLOADED APPIMAGE");
            getUpdate.IsEnabled = false;
            applyUpdate.IsEnabled = false;
            var updateSummary = Text("No update check performed.", 12, MutedBrush);
            var updateActions = new WrapPanel { ItemSpacing = 10, LineSpacing = 8 };
            updateActions.Children.Add(checkUpdate);
            updateActions.Children.Add(getUpdate);
            updateActions.Children.Add(applyUpdate);
            updates.Children.Add(updateActions);
            updates.Children.Add(updateSummary);
            string? verifiedDownloaded = null;
            checkUpdate.Click += async (_, _) =>
            {
                if (_busy || _backend is null) return;
                _busy = true;
                checkUpdate.IsEnabled = false;
                try
                {
                    var (exit, output) = await _backend.RunAsync(new[]
                        { "--check-launcher-updates" });
                    if (exit != 0) throw new InvalidOperationException(output);
                    using var doc = JsonDocument.Parse(output);
                    var root = doc.RootElement;
                    var available = root.GetProperty("available").GetBoolean();
                    var latest = root.GetProperty("latest");
                    updateSummary.Text = "Installed: " + root.GetProperty("current").GetString() +
                        " · Latest: " + (latest.ValueKind == JsonValueKind.Null
                            ? "No packaged release yet" : latest.GetProperty("tag").GetString()) +
                        (available ? " · Verified update available" : " · No newer release found");
                    getUpdate.IsEnabled = available;
                    applyUpdate.IsEnabled = false;
                    verifiedDownloaded = null;
                }
                catch (Exception ex) { _status.Text = "Launcher update lookup failed: " + ex.Message; }
                finally { _busy = false; checkUpdate.IsEnabled = true; }
            };
            getUpdate.Click += async (_, _) =>
            {
                if (_busy || _backend is null) return;
                _busy = true;
                getUpdate.IsEnabled = false;
                try
                {
                    var (exit, output) = await _backend.RunAsync(new[]
                        { "--download-launcher-update" });
                    if (exit != 0) throw new InvalidOperationException(output);
                    using var doc = JsonDocument.Parse(output);
                    var data = doc.RootElement;
                    if (data.GetProperty("status").GetString() != "downloaded")
                        throw new InvalidOperationException("No newer published package.");
                    verifiedDownloaded = data.GetProperty("file").GetString();
                    updateSummary.Text = "Verified launcher update downloaded: " + verifiedDownloaded +
                        ". Installation only works for a user-owned AppImage.";
                    applyUpdate.IsEnabled = !string.IsNullOrWhiteSpace(verifiedDownloaded);
                }
                catch (Exception ex) { _status.Text = "Verified update download failed: " + ex.Message; }
                finally { _busy = false; getUpdate.IsEnabled = true; }
            };
            applyUpdate.Click += async (_, _) =>
            {
                if (_busy || _backend is null || string.IsNullOrWhiteSpace(verifiedDownloaded)) return;
                _busy = true;
                applyUpdate.IsEnabled = false;
                try
                {
                    var (exit, output) = await _backend.RunAsync(new[]
                        { "--apply-launcher-update", verifiedDownloaded,
                          "--accept-launcher-update" });
                    if (exit != 0) throw new InvalidOperationException(output);
                    updateSummary.Text = "Update applied. Quit and restart the AppImage. " +
                        "Your previous executable was preserved as .amdnr-previous.";
                    _status.Text = "Launcher update applied; restart required.";
                }
                catch (Exception ex) { _status.Text = "Launcher update not applied: " + ex.Message; }
                finally { _busy = false; }
            };
        }
        catch (Exception ex)
        {
            panel.Children.Clear();
            panel.Children.Add(Text("Preferences unavailable: " + ex.Message, 13, MutedBrush));
        }
    }

    private async Task ReloadGamesAsync()
    {
        if (_backend is null) return;
        var current = await _backend.DifferentialGamesAsync();
        _games = current.Select(item => item.Game).ToList();
        _indexedExecutables.Clear();
        foreach (var item in current)
            if (item.Executable is not null)
                _indexedExecutables[Path.GetFullPath(item.Game.Folder)] = item.Executable;
        // New / removed Steam entries are reconciled via manifests; no binary
        // scan occurs here. Temporarily missing custom folders are retained.
        // Prune stale readiness rows even when the library changes via custom
        // game add/remove instead of the Refresh button.
        var currentFolders = new HashSet<string>(
            _games.Select(g => Path.GetFullPath(g.Folder)), StringComparer.Ordinal);
        foreach (var old in _libraryAudit.Keys.Where(p => !currentFolders.Contains(p)).ToList())
            _libraryAudit.Remove(old);
        // Preserve the saved audit snapshot across ordinary Library refreshes.
        // Newly discovered games simply show no readiness label until Rescan.
    }

    private async Task RefreshGamesAsync()
    {
        if (_busy || _backend is null) return;
        _busy = true;
        _status.Text = "Checking saved library against Steam manifests…";
        try
        {
            await ReloadGamesAsync();
            if (!_auditSnapshotLoaded)
            {
                _auditSnapshotLoaded = true;
                try
                {
                    var saved = await _backend.SavedLibraryAuditAsync();
                    foreach (var item in saved)
                        _libraryAudit[Path.GetFullPath(item.Folder)] = item;
                }
                catch (Exception ex)
                {
                    _status.Text = "Saved audit unavailable: " + ex.Message;
                }
            }
            _status.Text = $"Differential update: {_games.Count} entries ({_games.Count(g => g.Custom)} custom)" +
                (_libraryAudit.Count > 0 ? $" · {_libraryAudit.Count} saved audit results" : "");
            // Scan changes should update the list, not navigate to a selected game.
            // Keep this deterministic even if the previous page was Game Details.
            if (_currentSection == "Library")
                ShowLibrary();
        }
        catch (Exception ex) { _status.Text = $"Steam scan failed: {ex.Message}"; }
        finally { _busy = false; }
    }
}
