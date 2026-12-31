import AppKit
import Combine

/// The window with the whole dashboard. Its title bar is macOS's own, the rest is the page.
@MainActor
final class Dashboard: NSObject, NSWindowDelegate, NSToolbarDelegate, NSSearchFieldDelegate {
    private static let search = NSToolbarItem.Identifier("filter")
    private let model: Model
    private let usage: Usage
    private let awake: Awake
    private let history: HistoryWindow
    private(set) var window: NSWindow?
    private(set) var page: Page?
    private let note = NSTextField(wrappingLabelWithString: "")
    private var searchItem: NSSearchToolbarItem?
    private var watching: Set<AnyCancellable> = []

    init(_ model: Model, _ usage: Usage, _ awake: Awake, _ history: HistoryWindow) {
        self.model = model
        self.usage = usage
        self.awake = awake
        self.history = history
    }

    func open() {
        if window == nil { build() }
        usage.isShown(.window, true)
        NSApp.bringToFront(window!)
    }

    func build() {
        let page = Page(model, usage, awake, .window) { [weak self] in
            if $0["find"] != nil { self?.find(nil) } else if $0["history"] != nil { self?.history.open() }
        }
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 800),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "Ambertile"
        window.backgroundColor = .page
        window.contentMinSize = NSSize(width: 480, height: 300)
        window.isReleasedWhenClosed = false
        window.delegate = self
        let toolbar = NSToolbar(identifier: "dashboard")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        toolbar.allowsUserCustomization = false
        window.toolbar = toolbar
        window.toolbarStyle = .unified
        window.center()
        window.setFrameAutosaveName("dashboard")

        let content = NSView(frame: window.contentLayoutRect)
        window.contentView = content
        page.web.frame = content.bounds
        page.web.autoresizingMask = [.width, .height]
        note.alignment = .center
        note.textColor = .secondaryLabelColor
        note.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(page.web)
        content.addSubview(note)
        NSLayoutConstraint.activate([
            note.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            note.centerYAnchor.constraint(equalTo: content.centerYAnchor),
            note.widthAnchor.constraint(lessThanOrEqualToConstant: 360),
        ])
        self.page = page
        self.window = window
        page.$problem.sink { [weak self] problem in
            self?.page?.web.isHidden = !problem.isEmpty
            self?.note.isHidden = problem.isEmpty
            self?.note.stringValue = problem
        }.store(in: &watching)
        // Without any sessions the note above says it.
        model.$problem.sink { [weak self] problem in
            self?.window?.subtitle = self?.model.json.isEmpty == false ? problem : ""
        }.store(in: &watching)
    }

    func windowWillClose(_ notification: Notification) {
        usage.isShown(.window, false)
        watching = []
        page?.close()
        page = nil
        window = nil
        searchItem = nil
        NSApp.windowCloses(notification)
    }

    // MARK: The filter

    @objc func find(_ sender: Any?) { searchItem?.beginSearchInteraction() }

    func controlTextDidChange(_ notification: Notification) {
        page?.filter(searchItem?.searchField.stringValue ?? "")
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar inserted: Bool) -> NSToolbarItem? {
        guard id == Self.search else { return nil }
        let item = NSSearchToolbarItem(itemIdentifier: id)
        item.label = "Filter"
        item.searchField.placeholderString = "Filter sessions"
        item.searchField.delegate = self
        item.preferredWidthForSearchField = 220
        searchItem = item
        return item
    }

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { [.flexibleSpace, Self.search] }
    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] { [.flexibleSpace, Self.search] }
}
