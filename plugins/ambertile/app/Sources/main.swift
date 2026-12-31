import AppKit

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var panel: Panel?
    private var dashboard: Dashboard?

    func applicationDidFinishLaunching(_ notification: Notification) {
        _ = Behind.shared
        let model = Model(), usage = Usage(claudeDir: { model.sessions.claudeDir }), awake = Awake(model.$sessions)
        let history = HistoryWindow(usage)
        let dashboard = Dashboard(model, usage, awake, history)
        let notices = Notices(model, usage, dashboard, .current())
        let settings = Settings(model, usage, awake, notices, history)
        NSApp.mainMenu = mainMenu(settings)
        panel = Panel(model, usage, awake, dashboard, settings, history)
        self.dashboard = dashboard
    }

    func applicationWillBecomeActive(_: Notification) { Behind.shared.hold() }

    /// Opening the app again, from Finder for example. macOS hides the icon when the menu bar is full,
    /// and then there is no other way in. A click on a notification gets here too, and opens what it is about by itself,
    /// so a window that is behind others stays there.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        let sender = NSAppleEventManager.shared().currentAppleEvent?.attributeDescriptor(forKeyword: AEKeyword(keySenderPIDAttr))
        if Notices.areSent(by: sender?.int32Value ?? 0) { Behind.shared.putBack() } else { dashboard?.open() }
        return false
    }

    /// Only shown with the window, but its shortcuts work in the panel too.
    private func mainMenu(_ settings: Settings) -> NSMenu {
        func submenu(_ title: String, _ items: [(String, Selector, String)]) -> NSMenuItem {
            let menu = NSMenu(title: title), item = NSMenuItem()
            for (name, action, key) in items { menu.addItem(withTitle: name, action: action, keyEquivalent: key) }
            item.submenu = menu
            return item
        }
        let edit = submenu("Edit", [
            ("Undo", Selector(("undo:")), "z"), ("Redo", Selector(("redo:")), "Z"),
            ("Cut", #selector(NSText.cut), "x"), ("Copy", #selector(NSText.copy), "c"),
            ("Paste", #selector(NSText.paste), "v"), ("Select All", #selector(NSText.selectAll), "a"),
            // Without a target it goes to the panel or the window, whichever has the keyboard.
            ("Filter Sessions", #selector(Dashboard.find), "f")])
        let app = submenu("Ambertile", [("Settings…", #selector(Settings.open), ","),
                                              ("Hide Ambertile", #selector(NSApplication.hide), "h"),
                                              ("Quit Ambertile", #selector(NSApplication.terminate), "q")])
        app.submenu?.items.first?.target = settings
        app.submenu?.insertItem(.separator(), at: 1)
        let menu = NSMenu()
        menu.items = [
            app,
            edit,
            submenu("Window", [("Close", #selector(NSWindow.performClose), "w"),
                               ("Minimize", #selector(NSWindow.performMiniaturize), "m")])]
        return menu
    }
}

// `--icon <folder>` is for build.sh.
let arguments = CommandLine.arguments
if let flag = arguments.firstIndex(of: "--icon"), flag + 1 < arguments.count {
    try Icon.writeApp(to: URL(fileURLWithPath: arguments[flag + 1]))
} else {
    let delegate = AppDelegate()
    NSApplication.shared.delegate = delegate
    NSApplication.shared.setActivationPolicy(.accessory)
    // The application doesn't keep its delegate.
    withExtendedLifetime(delegate) { NSApplication.shared.run() }
}
