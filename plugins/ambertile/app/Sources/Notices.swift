import AppKit
import Combine
@preconcurrency import UserNotifications

/// macOS notifications, for what the page shows as needing the user, for turns that ended, and for a limit
/// that is almost reached.
/// It only compares the sessions with the ones before. What they are doing is the plugin's call.
@MainActor
final class Notices: NSObject, ObservableObject, UNUserNotificationCenterDelegate {
    enum Kind: String, CaseIterable {
        case waiting, asked, finished, failed

        /// Where UserDefaults keeps whether the user wants it. It is on until turned off.
        var setting: String { "notify.\(rawValue)" }
        var isOn: Bool { UserDefaults.standard.object(forKey: setting) as? Bool ?? true }

        var title: String {
            switch self {
            case .waiting: "Waits for you"
            case .asked: "Asks you something"
            case .finished: "Finishes"
            case .failed: "Stops with an error"
            }
        }

        /// Done, the user is needed, or something went wrong. build.sh copies these into the app.
        var sound: String {
            switch self {
            case .finished: "Glass.aiff"
            case .waiting, .asked: "Blow.aiff"
            case .failed: "Hero.aiff"
            }
        }

        var about: String {
            switch self {
            case .waiting: "It can’t go on without you, such as when it needs your permission."
            case .asked: "Its reply ended with a question."
            case .finished: "Its turn is over and it asked nothing. Not when you interrupt it."
            case .failed: "Such as a rate limit."
            }
        }
    }

    /// Where UserDefaults keeps whether the user wants to hear about a limit.
    static let limit = "notify.limit"
    private static var limitIsOn: Bool { UserDefaults.standard.object(forKey: limit) as? Bool ?? true }

    private static let withTab = "tab"
    /// Whether macOS refuses to show any, though some are turned on here.
    @Published private(set) var areOff = false
    private let model: Model
    private let dashboard: Dashboard
    /// Only an app in a bundle has one, so there is none when its code is tried out alone.
    private let center: UNUserNotificationCenter?
    private var before: Snapshot?
    /// The last notification of each session, until it is out of date.
    private var shown: [String: (kind: Kind, id: String)] = [:]
    private var limitsBefore: [Limit] = []
    private var watching: Set<AnyCancellable> = []

    init(_ model: Model, _ usage: Usage, _ dashboard: Dashboard, _ center: UNUserNotificationCenter?) {
        self.model = model
        self.dashboard = dashboard
        self.center = center
        super.init()
        center?.delegate = self
        let open = UNNotificationAction(identifier: "open", title: "Open", options: .foreground)
        center?.setNotificationCategories([UNNotificationCategory(
            identifier: Self.withTab, actions: [open], intentIdentifiers: [])])
        // Nobody keeps those of an earlier run up to date.
        center?.removeAllDeliveredNotifications()
        model.$sessions.sink { [weak self] in self?.update($0) }.store(in: &watching)
        usage.$limits.sink { [weak self] in self?.update($0) }.store(in: &watching)
        ask()
    }

    /// macOS asks the user the first time only. Later it just tells what they chose.
    func ask() {
        guard let center, Self.limitIsOn || Kind.allCases.contains(where: \.isOn) else { return }
        Task {
            _ = try? await center.requestAuthorization(options: [.alert, .sound])
            check()
        }
    }

    func check() {
        guard let center else { return }
        Task { areOff = await center.notificationSettings().authorizationStatus == .denied }
    }

    func openSystemSettings() {
        let id = Bundle.main.bundleIdentifier ?? ""
        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension?id=\(id)")!)
    }

    // MARK: What is new

    /// What a session has for the user right now.
    static func kind(_ session: Session) -> Kind? {
        switch session.state {
        case "waiting": .waiting
        case "asked": .asked
        case "idle" where session.finishedTs > 0: session.failure.isEmpty ? .finished : .failed
        default: nil
        }
    }

    /// What happened between two versions of the sessions.
    static func news(_ before: Snapshot, _ now: Snapshot) -> [(session: Session, kind: Kind)] {
        let old = Dictionary((before.live + before.left).map { ($0.sid, $0) }) { first, _ in first }
        return now.live.compactMap { session in
            guard let kind = kind(session) else { return nil }
            let was = old[session.sid]
            let isNew = if kind == .waiting {
                // It can need a second permission before anything tells that it got the first.
                was?.state != "waiting" || !session.ask.isEmpty && session.ask != was?.ask
            } else {
                was != nil && was?.finishedTs != session.finishedTs
            }
            return isNew ? (session, kind) : nil
        }
    }

    private func update(_ now: Snapshot) {
        // Nothing was read yet. What is there when it is isn't news.
        guard !now.settings.isEmpty else { before = nil; return }
        defer { before = now }
        guard let before else { return }
        let kinds = Dictionary(now.live.map { ($0.sid, Self.kind($0)) }) { first, _ in first }
        for (sid, notice) in shown where kinds[sid] != notice.kind { withdraw(sid) }
        for (session, kind) in Self.news(before, now) {
            withdraw(session.sid)
            if kind.isOn { show(session, kind) }
        }
    }

    /// The limits that are now almost reached. Each is news once, until it resets. The usage credits never are,
    /// as nothing tells when they reset.
    static func news(_ before: [Limit], _ now: [Limit]) -> [Limit] {
        now.filter { limit in
            guard limit.isHigh, let resetsAt = limit.resetsAt,
                  let was = before.first(where: { $0.window == limit.window }) else { return false }
            guard was.isHigh, let old = was.resetsAt else { return true }
            return !Observation(percentage: 0, resetsAt: old).isSameWindow(as: resetsAt)
        }
    }

    private func update(_ now: [Limit]) {
        let news = Self.news(limitsBefore, now)
        limitsBefore = now
        // It stays until the limit resets, or until usage is turned off.
        let over = LimitWindow.allCases.filter { window in !now.contains { $0.window == window && $0.isHigh } }
        center?.removeDeliveredNotifications(withIdentifiers: over.map(\.rawValue))
        guard Self.limitIsOn else { return }
        for limit in news {
            guard let window = limit.window else { continue }
            center?.add(UNNotificationRequest(identifier: window.rawValue, content: Self.content(limit), trigger: nil))
        }
    }

    /// Whether this process is the part of macOS that handles notifications.
    static func areSent(by pid: pid_t) -> Bool {
        var name = [UInt8](repeating: 0, count: 64)
        let length = proc_name(pid, &name, UInt32(name.count))
        return String(decoding: name.prefix(Int(max(length, 0))), as: UTF8.self) == "usernoted"
    }

    // MARK: Showing them

    static func content(_ limit: Limit) -> UNMutableNotificationContent {
        let content = UNMutableNotificationContent()
        content.title = "Claude · \(limit.title.lowercased()) limit"
        content.body = "⚠️ \(limit.number)% used"
        content.sound = UNNotificationSound(named: UNNotificationSoundName(Kind.failed.sound))
        return content
    }

    /// Only a clue to see and hear: always one of these four lines, and one of three sounds.
    static func content(_ session: Session, _ kind: Kind) -> UNMutableNotificationContent {
        let content = UNMutableNotificationContent()
        content.title = [session.repo, session.name].filter { !$0.isEmpty }.joined(separator: " · ")
        content.body = switch kind {
        // Without a permission it is a question, a plan or a menu.
        case .waiting where !session.need.isEmpty: "⏳ Needs your permission"
        case .waiting, .asked: "❓ Needs your answer"
        case .finished: "✅ Finished"
        case .failed: "⚠️ Stopped with an error"
        }
        content.sound = UNNotificationSound(named: UNNotificationSoundName(kind.sound))
        content.userInfo = ["sid": session.sid]
        if session.hasTab { content.categoryIdentifier = withTab }
        return content
    }

    private func show(_ session: Session, _ kind: Kind) {
        let id = UUID().uuidString
        shown[session.sid] = (kind, id)
        center?.add(UNNotificationRequest(identifier: id, content: Self.content(session, kind), trigger: nil))
    }

    private func withdraw(_ sid: String) {
        guard let notice = shown.removeValue(forKey: sid) else { return }
        center?.removeDeliveredNotifications(withIdentifiers: [notice.id])
    }

    /// Goes to the session's tab, or to the dashboard if there is none to show.
    func open(_ sid: String) async {
        if model.hasTab(sid) { await Behind.shared.goesToTab() }
        if await model.open(sid) == .none { dashboard.open() }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        // One about a limit has no session, so it opens the dashboard.
        await open(response.notification.request.content.userInfo["sid"] as? String ?? "")
    }

    /// Without this, macOS shows none while one of the app's windows is in front.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions { [.banner, .list, .sound] }
}
