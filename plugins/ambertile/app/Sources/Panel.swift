import AppKit
import Combine

/// The menu bar icon, and the panel that a click on it shows.
@MainActor
final class Panel: NSObject, NSWindowDelegate {
    /// Takes the keyboard without making the app active, so the user's app stays in front.
    private final class KeyPanel: NSPanel {
        override var canBecomeKey: Bool { true }
    }

    static let width: CGFloat = 400
    static let maxHeight: CGFloat = 800
    let window: NSPanel
    private(set) var page: Page!
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let model: Model
    private let usage: Usage
    private let dashboard: Dashboard
    private let settings: Settings
    private let history: HistoryWindow
    private var height: CGFloat = 300
    /// Its left edge, from when it opened until it closes.
    private var left: CGFloat?
    private var closedAt = Date.distantPast
    private var watching: Set<AnyCancellable> = []

    init(_ model: Model, _ usage: Usage, _ awake: Awake, _ dashboard: Dashboard, _ settings: Settings,
         _ history: HistoryWindow) {
        self.model = model
        self.usage = usage
        self.dashboard = dashboard
        self.settings = settings
        self.history = history
        window = KeyPanel(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: 300),
                          styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        super.init()
        window.level = .popUpMenu
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.isReleasedWhenClosed = false
        window.delegate = self
        // Kept for as long as the app runs, so that the panel opens at once.
        page = Page(model, usage, awake, .panel) { [weak self] in self?.received($0) }
        let content = NSView(frame: window.contentLayoutRect)
        content.wantsLayer = true
        content.layer?.cornerRadius = 14
        content.layer?.masksToBounds = true
        page.web.frame = content.bounds
        page.web.autoresizingMask = [.width, .height]
        content.addSubview(page.web)
        window.contentView = content

        item.button?.target = self
        item.button?.action = #selector(clicked)
        item.button?.sendAction(on: [.leftMouseDown, .rightMouseDown])
        let chosen = NotificationCenter.default.publisher(for: UserDefaults.didChangeNotification).map { _ in }.prepend(())
            .receive(on: DispatchQueue.main)
        model.$sessions.combineLatest(usage.$limits, awake.$state, chosen).sink { [weak self] in self?.draw($0.0, $0.1, $0.2.isFull) }
            .store(in: &watching)
        // The opened app is in front by now. The panel stays if nothing could be opened.
        model.opened.sink { [weak self] in if $0.found == .tab || $0.found == .app { self?.close() } }.store(in: &watching)
    }

    private struct Drawing: Equatable {
        let look: Icon.Look
        let number: Bool
        let limits: [Limit]
        let cup: Bool?
    }
    private var drawn: Drawing?

    private func draw(_ sessions: Snapshot, _ limits: [Limit], _ cup: Bool?) {
        let now = Drawing(look: Icon.look(sessions), number: MenuBar.showsNumber(), limits: MenuBar.shown(limits),
                          cup: cup)
        let count = sessions.needsUser.count
        guard now != drawn else { return }
        drawn = now
        item.button?.image = Icon.image(now.look, number: now.number, limits: now.limits, cup: cup)
        item.button?.setAccessibilityLabel("Ambertile, " + (count == 0 ? "nothing needs you"
            : count == 1 ? "1 session needs you" : "\(count) sessions need you")
            + (cup.map { $0 ? ", keeping the Mac awake" : ", not keeping the Mac awake now" } ?? "")
            + now.limits.map { ", \($0.title)\($0.window == nil ? "" : " limit") \($0.number)%" }.joined())
    }

    @objc private func clicked() {
        if NSApp.currentEvent?.type == .rightMouseDown || !page.problem.isEmpty {
            close()
            menu(page.problem).popUp(positioning: nil, at: NSPoint(x: 0, y: -6), in: item.button)
        } else if window.isVisible {
            close()
        } else if Date().timeIntervalSince(closedAt) > 0.2 {     // this very click may have closed it
            open()
        }
    }

    private func open() {
        place()
        window.makeKeyAndOrderFront(nil)
        item.button?.highlight(true)
        usage.isShown(.panel, true)
    }

    private func close() {
        guard window.isVisible else { return }
        closedAt = Date()
        window.orderOut(nil)
        left = nil
        item.button?.highlight(false)
        usage.isShown(.panel, false)
    }

    /// Edit > Filter Sessions, while the panel has the keyboard.
    @objc func find(_ sender: Any?) { page.find() }

    func windowDidResignKey(_ notification: Notification) { close() }

    /// Under the icon, as high as its content, and never off the screen. Once open it doesn't move sideways:
    /// the icon gets wider with a cup or a number, often from a click in the panel itself.
    private func place() {
        guard let icon = item.button?.window, let screen = icon.screen else { return }
        let top = icon.frame.minY - 6, area = screen.visibleFrame
        let size = NSSize(width: Self.width, height: min(height, Self.maxHeight, top - area.minY - 10))
        let x = left ?? Self.left(icon.frame, area)
        left = x
        window.setFrame(NSRect(x: x, y: top - size.height, width: size.width, height: size.height),
                        display: true)
        window.invalidateShadow()
    }

    static func left(_ icon: NSRect, _ area: NSRect) -> CGFloat {
        max(min(icon.minX, area.maxX - width - 8), area.minX + 8)
    }

    private func received(_ message: [String: Any]) {
        if let height = message["height"] as? Double {
            self.height = height
            if window.isVisible { place() }
        } else if message["window"] != nil {
            close()
            dashboard.open()
        } else if message["settings"] != nil {
            close()
            settings.open()
        } else if message["history"] != nil {
            close()
            history.open()
        } else if message["close"] != nil {
            close()
        }
    }

    // MARK: The menu

    private func menu(_ problem: String) -> NSMenu {
        let menu = NSMenu()
        if !problem.isEmpty {
            let text = NSMenuItem(title: "", action: nil, keyEquivalent: "")
            text.title = problem
            text.isEnabled = false
            menu.addItem(text)
            menu.addItem(.separator())
        }
        menu.addItem(withTitle: "Settings…", action: #selector(Settings.open), keyEquivalent: ",").target = settings
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Ambertile", action: #selector(NSApplication.terminate), keyEquivalent: "")
        return menu
    }
}
