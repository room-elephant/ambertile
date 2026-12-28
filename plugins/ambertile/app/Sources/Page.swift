import Combine
import WebKit

/// The plugin's own index.html in a web view, so a plugin update changes the app too. The page
/// never reads the sessions here. It gets them whenever the model has new ones.
@MainActor
final class Page: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    enum View: String { case panel, window }

    let web: WKWebView
    /// Why there is nothing to show, or empty when the page is ready.
    @Published private(set) var problem = "Loading sessions"
    private let model: Model
    private let usage: Usage
    private let awake: Awake
    private let view: View
    private let file: URL
    private let received: ([String: Any]) -> Void
    private var changedAt: Date?
    private var loaded = false
    private var shown = (json: "", problem: "")
    private var filterText = ""
    private var watching: Set<AnyCancellable> = []

    /// `received` gets what the page asks for, except for what it asks about one session.
    init(_ model: Model, _ usage: Usage, _ awake: Awake, _ view: View, received: @escaping ([String: Any]) -> Void) {
        self.model = model
        self.usage = usage
        self.awake = awake
        self.view = view
        self.received = received
        file = model.folder.appending(path: "index.html")
        let configuration = WKWebViewConfiguration()
        web = WKWebView(frame: NSRect(x: 0, y: 0, width: 400, height: 300), configuration: configuration)
        super.init()
        configuration.userContentController.add(self, name: "ambertile")
        web.navigationDelegate = self
        web.underPageBackgroundColor = .page
        // It is told before the model changes, and on the next turn of the main queue it has.
        model.objectWillChange.receive(on: DispatchQueue.main).sink { [weak self] in
            MainActor.assumeIsolated { self?.refresh() }
        }.store(in: &watching)
        model.opened.sink { [weak self] result in
            self?.call("opened(sid, found)", ["sid": result.sid, "found": result.found.rawValue])
        }.store(in: &watching)
        model.notPinned.sink { [weak self] in self?.call("notPinned(sid)", ["sid": $0]) }.store(in: &watching)
        model.notStopped.sink { [weak self] in self?.call("notStopped(sid)", ["sid": $0]) }.store(in: &watching)
        usage.$limits.sink { [weak self] in self?.show($0) }.store(in: &watching)
        awake.$state.sink { [weak self] in self?.show($0) }.store(in: &watching)
        refresh()
    }

    /// Without this, the web view and its handler would keep each other.
    func close() {
        watching = []
        web.configuration.userContentController.removeAllScriptMessageHandlers()
        web.removeFromSuperview()
    }

    func filter(_ text: String) {
        filterText = text
        call("filter(text)", ["text": text])
    }

    /// Shows the panel's filter, as "/" does.
    func find() { call("find()", [:]) }

    private func refresh() {
        guard let now = model.pageChangedAt, !model.json.isEmpty else {
            problem = model.problem.isEmpty ? "Loading sessions" : model.problem
            return
        }
        if now != changedAt {
            changedAt = now
            loaded = false
            var address = URLComponents(url: file, resolvingAgainstBaseURL: false)!
            address.queryItems = [URLQueryItem(name: "view", value: view.rawValue)]
            web.loadFileURL(address.url!, allowingReadAccessTo: model.folder)
        } else if loaded, shown != (model.json, model.problem) {
            show()
        }
    }

    private func show() {
        shown = (model.json, model.problem)
        call("show(JSON.parse(json), problem)", ["json": shown.json, "problem": shown.problem])
    }

    private func show(_ limits: [Limit]) { call("usage(limits)", ["limits": limits.map(\.forPage)]) }

    private func show(_ state: Awake.State) { call("awake(cups)", ["cups": state.forPage ?? NSNull()]) }

    /// Values go in as arguments, so nothing in the sessions is ever run as code.
    private func call(_ function: String, _ arguments: [String: Any]) {
        guard loaded else { return }
        web.callAsyncJavaScript("window.ambertile." + function, arguments: arguments, in: nil, in: .page)
    }

    /// Only the page itself: it can stop sessions, so nothing else may ever take its place.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        action.request.url?.isFileURL == true && action.request.url?.path == file.path ? .allow : .cancel
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        web.evaluateJavaScript("typeof window.ambertile?.awake === 'function'") { [weak self] fits, _ in
            guard let self else { return }
            guard fits as? Bool == true else {
                self.problem = "This needs version 0.2.0 of the Ambertile plugin or later."
                return
            }
            self.loaded = true
            self.show(self.awake.state)      // first, or every session would be drawn twice
            self.show()
            self.show(self.usage.limits)
            if !self.filterText.isEmpty { self.filter(self.filterText) }
            self.problem = ""
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        changedAt = nil
        refresh()
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any] else { return }
        if let sid = body["open"] as? String {
            Task { await model.open(sid) }
        } else if let sid = body["stop"] as? String {
            model.stop(sid)
        } else if let sid = body["pin"] as? String, let on = body["on"] as? Bool {
            model.pin(sid, on)
        } else if let sid = body["awake"] as? String, let on = body["on"] as? Bool {
            awake.turn(sid, on)
        } else {
            received(body)
        }
    }
}

extension NSColor {
    /// The page's own background, for where it isn't drawn yet.
    static let page = NSColor(name: nil) { appearance in
        appearance.isDark ? NSColor(srgbRed: 0.122, green: 0.122, blue: 0.133, alpha: 1)
            : NSColor(srgbRed: 0.961, green: 0.961, blue: 0.969, alpha: 1)
    }
}

extension NSAppearance {
    var isDark: Bool { bestMatch(from: [.aqua, .darkAqua]) == .darkAqua }
}
