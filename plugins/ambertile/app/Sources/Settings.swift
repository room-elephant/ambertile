import AppKit
import Combine
import ServiceManagement
import SwiftUI

/// The Settings window, made each time it is opened so that it never shows an old state. It also
/// applies the theme to the whole app.
@MainActor
final class Settings: NSObject, NSWindowDelegate {
    private let model: Model
    private let usage: Usage
    private let awake: Awake
    private let notices: Notices
    private let history: HistoryWindow
    private(set) var window: NSWindow?

    private var watching: AnyCancellable?

    init(_ model: Model, _ usage: Usage, _ awake: Awake, _ notices: Notices, _ history: HistoryWindow) {
        self.model = model
        self.usage = usage
        self.awake = awake
        self.notices = notices
        self.history = history
        super.init()
        // The menu bar has its own appearance, so the icon isn't affected.
        watching = model.$sessions.map(\.theme).removeDuplicates().sink { theme in
            NSApp.appearance = theme == "dark" ? NSAppearance(named: .darkAqua)
                : theme == "light" ? NSAppearance(named: .aqua) : nil
        }
    }

    @objc func open() {
        if window == nil {
            let tabs = NSTabViewController()
            tabs.tabStyle = .toolbar
            tabs.canPropagateSelectedChildViewControllerTitle = false
            tabs.tabViewItems = [
                Self.tab("General", "gearshape", GeneralSettings(model: model, awake: awake)),
                Self.tab("Menu bar", "menubar.rectangle", MenuBarSettings(usage: usage, history: history)),
                Self.tab("Notifications", "bell", NoticeSettings(usage: usage, notices: notices)),
            ]
            let window = NSWindow(contentViewController: tabs)
            window.title = "Ambertile Settings"
            window.toolbarStyle = .preference
            window.styleMask = [.titled, .closable]
            window.isReleasedWhenClosed = false
            window.delegate = self
            window.center()
            self.window = window
        }
        NSApp.bringToFront(window!)
    }

    private static func tab(_ title: String, _ symbol: String, _ content: some View) -> NSTabViewItem {
        let page = NSHostingController(rootView: content.formStyle(.grouped).scrollDisabled(true).frame(width: 480)
            .fixedSize(horizontal: false, vertical: true))
        page.sizingOptions = .preferredContentSize
        let item = NSTabViewItem(viewController: page)
        item.label = title
        item.image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)
        return item
    }

    func windowWillClose(_ notification: Notification) {
        window = nil
        NSApp.windowCloses(notification)
    }
}

/// The theme and the time are the plugin's, as they count in a browser too.
struct GeneralSettings: View {
    @ObservedObject var model: Model
    @ObservedObject var awake: Awake
    @AppStorage(NSApplication.dock) private var dock = true
    @State private var login = SMAppService.mainApp.status
    @State private var loginProblem = ""

    private var kept: Int { model.sessions.keptHours }
    /// Whatever the plugin says is among them, or the picker would show nothing.
    private var times: [Int] { Set([24, 72, 168, 720] + (kept > 0 ? [kept] : [])).sorted() }

    var body: some View {
        Form {
            Section {
                Toggle(isOn: Binding(get: { login == .enabled }, set: { setLogin($0) })) {
                    Text("Open at login")
                    if login == .requiresApproval {
                        Text("macOS has this turned off. Allow it in System Settings, under Login Items.")
                    }
                    if !loginProblem.isEmpty { Text(loginProblem) }
                }
                Toggle(isOn: $dock) {
                    Text("Show in the Dock")
                    Text("While a window is open. Without it, Cmd-Tab doesn't find the app either, and you open it from the menu bar.")
                }
                .onChange(of: dock) { NSApp.dockChanged() }
            }
            Section {
                Toggle(isOn: Binding(get: { awake.state.isAllowed }, set: { awake.allow($0) })) {
                    Text("Let sessions keep the Mac awake")
                    Text("Adds a cup to every session. Click one, and the Mac stays awake while a background command of that session runs.\nFor at most 2 hours per command, and not on battery below 20%. Closing the lid still puts the Mac to sleep.")
                }
            }
            Section {
                PluginSetting(model: model, setting: "theme", title: "Theme",
                              about: "For the app and for the page in your browser.",
                              choices: [("system", "System"), ("light", "Light"), ("dark", "Dark")],
                              value: model.sessions.theme)
                PluginSetting(model: model, setting: "kept-hours", title: "Keep ended sessions for",
                              about: "How long you can resume them from here and from the page in your browser. A shorter time removes older ones from the list for good, but their conversations stay.",
                              choices: times.map { (String($0), Self.name($0)) }, value: String(kept))
            } footer: {
                HStack {
                    Text("Version \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")")
                        .font(.callout).foregroundStyle(.secondary)
                    Spacer()
                    Button("Quit Ambertile") { NSApp.terminate(nil) }
                }
                .padding(.top, 8)
            }
        }
        // It can be changed in System Settings too.
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            login = SMAppService.mainApp.status
        }
    }

    private func setLogin(_ on: Bool) {
        loginProblem = ""
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            loginProblem = error.localizedDescription
        }
        login = SMAppService.mainApp.status
    }

    static func name(_ hours: Int) -> String {
        hours >= 48 && hours % 24 == 0 ? "\(hours / 24) days" : hours == 1 ? "1 hour" : "\(hours) hours"
    }
}

/// What the menu bar shows, and whether the limits are read at all.
struct MenuBarSettings: View {
    @ObservedObject var usage: Usage
    let history: HistoryWindow
    @AppStorage(MenuBar.number) private var number = true
    /// What was just chosen, until the status line has changed.
    @State private var turning: Bool?
    @State private var deleting = false

    var body: some View {
        Form {
            Section("Sessions") {
                Toggle(isOn: $number) {
                    Text("Show how many need you")
                    Text("Without the number, the icon still turns amber when a session needs you.")
                }
            }
            Section("Claude usage") {
                Toggle(isOn: Binding(get: { turning ?? usage.isOn }, set: { turn($0) })) {
                    Text("Read the 5-hour and 7-day limits")
                    Text("For the menu bar, the panel and the window. Claude Code only gives them to its status line, so this adds a step in front of yours in its settings. Yours looks the same, and turning this off puts it back. If you have none, Claude Code hides its hints below the prompt meanwhile.")
                    if !usage.problem.isEmpty { Text(usage.problem).foregroundStyle(.primary) }
                }
                .disabled(turning != nil)
                if usage.isOn, !usage.isConnected, turning == nil {
                    HStack {
                        Text("Your status line no longer goes through this app.")
                        Spacer()
                        Button("Connect Again") { turn(true) }
                    }
                }
                if usage.isOn || usage.hasHistory { historySetting }
                ForEach(LimitWindow.allCases, id: \.self) {
                    CircleSetting(title: $0 == .fiveHour ? "Show the 5-hour limit" : "Show the 7-day limit", setting: $0.setting)
                }
                .disabled(!usage.isOn)
                CreditsSetting(usage: usage, credits: usage.credits).disabled(!usage.isOn)
            }
        }
        // The status line can be changed anywhere.
        .onAppear { usage.check() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in usage.check() }
    }

    /// It stays when the limits are turned off, so it can be deleted then too.
    private var historySetting: some View {
        LabeledContent {
            if usage.hasHistory {
                Button("Show…") { history.open() }
                Button("Delete…") { deleting = true }
            }
        } label: {
            Text("Usage history")
            Text(usage.hasHistory ? "How much you used in each 7-day window. It stays on this Mac." : usage.noHistory)
        }
        .alert("Delete the usage history?", isPresented: $deleting) {
            Button("Cancel", role: .cancel) { /* It only closes the question. */ }
            Button("Delete", role: .destructive) { usage.deleteHistory() }
        } message: {
            Text("You can’t get the past weeks back. A new history starts " + (usage.isOn ? "as you use Claude." : "once the limits are on again."))
        }
    }

    private func turn(_ on: Bool) {
        turning = on
        Task {
            await usage.turn(on)
            turning = nil
        }
    }
}

/// Whether the app asks Anthropic for the usage credits. Turning it on says first what that sends.
struct CreditsSetting: View {
    let usage: Usage
    @ObservedObject var credits: Credits
    @State private var asking = false

    var body: some View {
        Toggle(isOn: Binding(get: { credits.isOn }, set: { if $0 { asking = true } else { usage.turnCredits(false) } })) {
            Text("Show your usage credits")
            Text("In the panel, the window and, if you want, the menu bar. This makes a request to Anthropic with your Claude Code login, at most every 5 minutes. Without it, the app never goes online.")
            if credits.isOn, let problem = credits.problem { Text(problem.rawValue).foregroundStyle(.primary) }
        }
        .alert("Let the app make requests to Anthropic?", isPresented: $asking) {
            Button("Cancel", role: .cancel) {}
            Button("Turn On") { usage.turnCredits(true) }
        } message: {
            Text("""
                To read your usage credits, it takes your Claude Code login from your Keychain and sends it to api.anthropic.com, \
                at most every 5 minutes. It sends nothing about your sessions.

                With the circle in the menu bar it keeps asking. Without it, only while the panel or the window is open.

                Anthropic doesn’t document this, so it can stop working.
                """)
        }
        if credits.isOn { CircleSetting(title: "Show the usage credits", setting: Credits.setting) }
    }
}

/// When the menu bar shows a circle.
struct CircleSetting: View {
    let title: String
    @AppStorage private var when: MenuBar.When

    init(title: String, setting: String) {
        self.title = title
        _when = AppStorage(wrappedValue: .always, setting)
    }

    var body: some View {
        Picker(title, selection: $when) {
            ForEach(MenuBar.When.allCases, id: \.self) { Text($0.title) }
        }
    }
}

struct NoticeSettings: View {
    @ObservedObject var usage: Usage
    @ObservedObject var notices: Notices

    var body: some View {
        Form {
            Section("Notify me when a session") {
                ForEach(Notices.Kind.allCases, id: \.self) {
                    NoticeSetting(setting: $0.setting, title: $0.title, about: $0.about, notices: notices)
                }
                if notices.areOff {
                    HStack {
                        Text("macOS has notifications turned off for this app.")
                        Spacer()
                        Button("Open System Settings") { notices.openSystemSettings() }
                    }
                }
            }
            Section("Claude usage") {
                NoticeSetting(setting: Notices.limit, title: "Notify me when a limit is at 90%",
                              about: usage.isOn ? "Once for each limit, until it resets."
                                  : "This needs the limits, which you can turn on under Menu bar.", notices: notices)
                    .disabled(!usage.isOn)
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in notices.check() }
    }
}

struct NoticeSetting: View {
    let title, about: String
    let notices: Notices
    @AppStorage private var on: Bool

    init(setting: String, title: String, about: String, notices: Notices) {
        self.title = title
        self.about = about
        self.notices = notices
        _on = AppStorage(wrappedValue: true, setting)
    }

    var body: some View {
        Toggle(isOn: $on) {
            Text(title)
            Text(about)
        }
        .onChange(of: on) { if on { notices.ask() } }
    }
}

/// A choice that the plugin saves. `setting` is its option in change_settings.py.
struct PluginSetting: View {
    @ObservedObject var model: Model
    let setting, title, about: String
    let choices: [(value: String, name: String)]
    let value: String
    /// What was just picked, until the plugin has saved it.
    @State private var saving: String?
    @State private var failed = false

    private var hasPlugin: Bool { !model.sessions.settings.isEmpty }

    var body: some View {
        Picker(selection: Binding(get: { saving ?? value }, set: { save($0) })) {
            ForEach(choices, id: \.value) { Text($0.name) }
        } label: {
            Text(title)
            Text(hasPlugin ? about : "This needs the Ambertile plugin.")
            if failed { Text("The plugin couldn't save this.").foregroundStyle(.primary) }
        }
        .disabled(!hasPlugin || saving != nil)
    }

    private func save(_ picked: String) {
        guard picked != value else { return }
        saving = picked
        Task {
            failed = await !model.change(setting, to: picked)
            saving = nil
        }
    }
}

extension NSApplication {
    /// Where UserDefaults keeps whether the app goes in the Dock while it has a window. It does until turned off.
    static let dock = "show-in-dock"
    private static var showsInDock: Bool { UserDefaults.standard.object(forKey: dock) as? Bool ?? true }

    /// With a window it is an app like any other, so that Cmd-Tab and the Dock can find it, unless the user chose not to.
    func bringToFront(_ window: NSWindow) {
        Behind.shared.show()
        if Self.showsInDock { setActivationPolicy(.regular) }
        activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        // It is seen even if macOS refuses to make the app active.
        window.orderFrontRegardless()
    }

    /// The setting is changed in a window, so it counts at once.
    func dockChanged() {
        setActivationPolicy(Self.showsInDock ? .regular : .accessory)
        activate(ignoringOtherApps: true)
    }

    /// Back to only the menu bar, once the last window goes. The panel has no title.
    func windowCloses(_ notification: Notification) {
        let closing = notification.object as? NSWindow
        let left = windows.contains {
            $0 !== closing && $0.styleMask.contains(.titled) && ($0.isVisible || $0.isMiniaturized)
        }
        if !left { setActivationPolicy(.accessory) }
    }
}
