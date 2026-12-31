import AppKit
import Combine

/// One of the two limits that Claude Code reports. Each starts again when it resets.
enum LimitWindow: String, CaseIterable {
    case fiveHour = "five_hour"
    case sevenDay = "seven_day"

    var title: String { self == .fiveHour ? "5-Hour" : "7-Day" }
    var length: TimeInterval { self == .fiveHour ? 5 * 3600 : 7 * 86_400 }
    /// Its ring has one for each hour or day.
    var parts: Int { self == .fiveHour ? 5 : 7 }
    /// Where UserDefaults keeps when the menu bar shows it.
    var setting: String { "menubar.\(rawValue)" }
}

/// What one session last heard about a limit.
struct Observation: Equatable {
    var percentage: Double
    var resetsAt: Date
    /// When the session got its last reply, or 1970 if the bridge can't tell.
    var heard = Date(timeIntervalSince1970: 0)

    /// Replies of sessions that work at once can arrive in another order than Anthropic counted them. So a number
    /// this little lower, this soon after, is a late reply and not a reset.
    static let late = (points: 5.0, seconds: 600.0)

    /// Limits count for the whole account, but a session only knows the values from its own last
    /// reply, and saves them again while idle. So the time of saving never decides: the latest window
    /// does, then the session that heard last, as a reset by Anthropic lowers the numbers within a window.
    static func merge(_ all: [Observation], now: Date) -> Observation? {
        // No window is as long as 30 days. A corrupt date would otherwise win for good.
        let live = all.filter { $0.resetsAt > now && $0.resetsAt.timeIntervalSince(now) < 30 * 86_400 }
        guard let latest = live.map(\.resetsAt).max() else { return nil }
        let window = live.filter { $0.isSameWindow(as: latest) }
        let newest = window.max { ($0.heard, $0.percentage) < ($1.heard, $1.percentage) }!
        let percentage = window.filter {
            newest.heard.timeIntervalSince($0.heard) <= late.seconds && $0.percentage - newest.percentage <= late.points
        }.map(\.percentage).max()!
        return Observation(percentage: percentage, resetsAt: latest, heard: newest.heard)
    }

    /// Claude Code's times for the same window differ by some seconds.
    func isSameWindow(as other: Date) -> Bool { abs(resetsAt.timeIntervalSince(other)) <= 60 }

    /// What the bridge saved for one session. A limit it can't read is left out.
    static func parse(_ data: Data) -> [LimitWindow: Observation] {
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
        let heard = Date(timeIntervalSince1970: number(root["heard"]) ?? 0)
        var found: [LimitWindow: Observation] = [:]
        for window in LimitWindow.allCases {
            guard let entry = root[window.rawValue] as? [String: Any], let resetsAt = number(entry["resets_at"]),
                  let percentage = number(entry["used_percentage"]), percentage >= 0 else { continue }
            // 0.29 * 100 is 28.999999999999996, which would be shown as 28.
            found[window] = Observation(percentage: (percentage * 10_000).rounded() / 10_000,
                                        resetsAt: Date(timeIntervalSince1970: resetsAt),
                                        heard: heard)
        }
        return found
    }

    static func number(_ value: Any?) -> Double? {
        guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              number.doubleValue.isFinite else { return nil }
        return number.doubleValue
    }
}

/// A limit as it is shown, or the usage credits.
struct Limit: Equatable {
    /// From here it is red, and the user is told.
    static let high = 90.0

    /// Nil for the usage credits, which count no hours or days.
    let window: LimitWindow?
    /// Nil until it is known.
    var percentage: Double?
    /// It has reset, and no session has heard anything newer.
    var hasReset = false
    var resetsAt: Date?
    var resets = "No data yet"
    /// Only if it would be reached before it resets.
    var runsOut = ""
    /// A week has ended since the history started, so there is something to compare.
    var hasHistory = false

    var title: String { window?.title ?? "Usage credits" }
    /// Where UserDefaults keeps when the menu bar shows it.
    var setting: String { window?.setting ?? Credits.setting }

    /// Rounded down, so that it never says 90 before it is red.
    var number: String { percentage.map { "\(Int(min($0, 100)))" } ?? "–" }
    var isHigh: Bool { (percentage ?? 0) >= Self.high }

    init(_ window: LimitWindow, _ usage: Observation?, seen: Bool, now: Date,
         calendar: Calendar = .current, locale: Locale = .autoupdatingCurrent) {
        self.window = window
        if let usage {
            percentage = usage.percentage
            resetsAt = usage.resetsAt
            resets = "Resets " + Times.text(usage.resetsAt, now: now, calendar: calendar, locale: locale)
            if usage.percentage >= 100 {
                runsOut = "Limit reached"
            } else if let end = Self.end(usage, window, now: now) {
                let date = Times.rounded(end, now: now, timeZone: calendar.timeZone)
                // Rounded up, it can be past the reset.
                if date < usage.resetsAt {
                    runsOut = "Runs out ~" + Times.text(date, now: now, calendar: calendar, locale: locale)
                }
            }
        } else if seen {
            percentage = 0
            hasReset = true
            resets = "It has reset"
        }
    }

    /// When the limit is reached if usage goes on at its average rate so far. Nil if it lasts until the
    /// reset, or if it is too early to tell: in the first tenth, one reply can swing the estimate.
    static func end(_ usage: Observation, _ window: LimitWindow, now: Date) -> Date? {
        let passed = window.length - usage.resetsAt.timeIntervalSince(now)
        guard passed >= window.length / 10, usage.percentage > 0 else { return nil }
        let left = (100 - usage.percentage) / usage.percentage * passed
        return now.addingTimeInterval(left) < usage.resetsAt ? now.addingTimeInterval(left) : nil
    }

    /// What the page draws.
    var forPage: [String: Any] {
        ["id": window?.rawValue ?? "usage_credits", "title": title, "number": number, "percentage": min(percentage ?? 0, 100),
         "high": isHigh, "reset": hasReset, "resets": resets, "runsOut": runsOut, "history": hasHistory]
    }
}

enum Times {
    /// "18:00", or "Thu, Dec 24, 06:00" on another day, as the user's Mac writes them. The same for both
    /// times of a limit, as they are there to be compared.
    static func text(_ date: Date, now: Date, calendar: Calendar, locale: Locale) -> String {
        let style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone)
        let time = date.formatted(style.hour().minute())
        if calendar.isDate(date, inSameDayAs: now) { return time }
        return "\(date.formatted(style.weekday(.abbreviated).month(.abbreviated).day())), \(time)"
    }

    /// Up to 5 minutes, or to a whole hour if it is far off, as it is an estimate.
    static func rounded(_ date: Date, now: Date, timeZone: TimeZone) -> Date {
        let step: TimeInterval = date.timeIntervalSince(now) < 6 * 3600 ? 300 : 3600
        // Some places are half an hour off from UTC.
        let offset = TimeInterval(timeZone.secondsFromGMT(for: date))
        let local = date.timeIntervalSinceReferenceDate + offset
        return Date(timeIntervalSinceReferenceDate: (local / step).rounded(.up) * step - offset)
    }
}

/// How much of Claude's limits is used. Claude Code only tells its status line, so a bridge in front of
/// the user's own saves it here. The plugin has no part in it.
@MainActor
final class Usage: ObservableObject {
    /// The usage credits if the user wants them, then both limits. None while this is turned off.
    @Published private(set) var limits: [Limit] = []
    @Published private(set) var isOn: Bool
    /// Whether Claude Code still runs the bridge. Anything can change the status line later.
    @Published private(set) var isConnected = false
    /// Why the last change failed.
    @Published private(set) var problem = ""
    @Published private(set) var hasHistory = false

    let credits: Credits
    private static let command = "~/.claude/ambertile-usage/statusline-bridge"
    private let home: URL
    private let script: URL?
    private let defaults: UserDefaults
    private let claudeDir: () -> String?
    /// Whose status line is connected. It stays the same while this is on, whatever Claude Code uses next.
    private var connected: String {
        defaults.string(forKey: "usage.folder") ?? home.appending(path: ".claude").path
    }
    private var folder: URL { home.appending(path: ".claude/ambertile-usage") }
    private var watcher: FolderWatcher?
    private var timer: AnyCancellable?
    private var isWaiting = false
    private var watching: AnyCancellable?

    /// The others are for trying it without the user's own files.
    init(home: URL = FileManager.default.homeDirectoryForCurrentUser, defaults: UserDefaults = .standard,
         claudeDir: @escaping () -> String? = { nil }, credits: Credits? = nil,
         script: URL? = Bundle.main.url(forResource: "statusline", withExtension: "py")) {
        self.home = home
        self.claudeDir = claudeDir
        self.script = script
        self.defaults = defaults
        self.credits = credits ?? Credits(defaults: defaults)
        isOn = defaults.bool(forKey: "usage")
        // It is told before they change, and on the next turn of the main queue they have.
        watching = self.credits.objectWillChange.receive(on: DispatchQueue.main).sink { [weak self] in
            MainActor.assumeIsolated { self?.load() }
        }
        start()
        // The app may be newer than the bridge it once installed.
        if isOn, isConnected { Task { await statusLine("connect") } }
    }

    /// Connects the status line, or puts the user's own back.
    func turn(_ on: Bool) async {
        if on, !isOn { defaults.set(claudeDir(), forKey: "usage.folder") }
        guard await statusLine(on ? "connect" : "disconnect") else { return }
        isOn = on
        defaults.set(on, forKey: "usage")
        start()
    }

    func turnCredits(_ on: Bool) {
        credits.turn(on)
        askForCredits()
    }

    /// The panel or the window was opened or closed.
    func isShown(_ view: Page.View, _ shown: Bool) {
        if shown { credits.watched.insert(view) } else { credits.watched.remove(view) }
        askForCredits()
    }

    private func askForCredits() {
        guard isOn else { return }
        let moved = URL(fileURLWithPath: connected).standardizedFileURL.path
            != home.appending(path: ".claude").standardizedFileURL.path
        Task { await credits.refresh(moved: moved) }
    }

    private func statusLine(_ verb: String) async -> Bool {
        guard let script else { return false }
        let home = home.path, connected = connected
        let result = await blocking {
            // A login shell, as an app's own PATH may lack the user's python3.
            run("/usr/bin/env", ["HOME=\(home)", "/bin/zsh", "-lc", "python3 \"$0\" \"$1\" \"$2\"",
                                 script.path, verb, connected])
        }
        problem = Self.problem(result)
        check()
        return result.status == 0
    }

    /// Why the script failed, or "". Only its last line is its own: the user's login shell can print too.
    static func problem(_ result: Finished) -> String {
        switch result.status {
        case 0: ""
        case refused: result.output.split(separator: "\n").last.map(String.init) ?? ""
        case nil: "Your login shell didn\u{2019}t answer, so nothing was changed. Try again."
        case 127: "This needs Python 3."
        case let status?: "The script that changes your status line failed with status \(status)."
        }
    }

    /// The status with which statusline.py says why it changed nothing.
    private static let refused: Int32 = 3

    func check() {
        let settings = (try? Data(contentsOf: URL(fileURLWithPath: connected).appending(path: "settings.json")))
            .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        let command = (settings?["statusLine"] as? [String: Any])?["command"] as? String
        let now = command == Self.command
            && FileManager.default.isExecutableFile(atPath: folder.appending(path: "statusline-bridge").path)
        if now != isConnected { isConnected = now }
        lookForHistory()
    }

    // MARK: The history, which the bridge writes

    private var history: URL { folder.appending(path: "history.jsonl") }

    /// Its first lines are enough to tell when it started, as it grows with nearly every reply.
    @discardableResult
    private func lookForHistory() -> [Reading] {
        let file = try? FileHandle(forReadingFrom: history)
        defer { try? file?.close() }
        let first = Reading.parse((try? file?.read(upToCount: 4096)) ?? Data())
        if hasHistory == first.isEmpty { hasHistory = !first.isEmpty }
        return first
    }

    func weeks() async -> [Week] {
        let history = history
        return await blocking { Week.all(Reading.parse((try? Data(contentsOf: history)) ?? Data()), now: Date()) }
    }

    /// What to say while there is none.
    var noHistory: String { "Nothing yet. " + (isOn ? "It starts as you use Claude." : "It starts once the limits are on.") }

    /// Emptied and not removed: for a new file, every open session would write its last numbers again, however old.
    func deleteHistory() {
        let file = try? FileHandle(forWritingTo: history)
        try? file?.truncate(atOffset: 0)
        try? file?.close()
        check()
        load()
    }

    private func start() {
        check()
        guard isOn else {
            watcher = nil
            timer = nil
            limits = []
            return
        }
        guard watcher == nil else { return }
        watcher = FolderWatcher(folder.appending(path: "sessions")) { [weak self] in self?.changed() }
        // A limit also resets, and its estimate moves, when no session says anything.
        timer = Timer.publish(every: 60, tolerance: 5, on: .main, in: .common).autoconnect().map { _ in }
            .merge(with: NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didWakeNotification).map { _ in })
            .sink { [weak self] in
                self?.check()
                self?.load()
                self?.askForCredits()
            }
        load()
        askForCredits()
    }

    /// Several sessions can save at the same moment, so it reads them once.
    private func changed() {
        guard !isWaiting else { return }
        isWaiting = true
        Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(250))
            self?.isWaiting = false
            self?.load()
        }
    }

    private func load() {
        guard isOn else { return }
        let now = Date()
        let hasFullWeek = lookForHistory().contains { $0.resetsAt < now }
        let saved = Self.read(folder.appending(path: "sessions"), now: now)
        let known = credits.isOn ? [Limit(credits.reading, problem: credits.problem, now: now)] : []
        let next = known + LimitWindow.allCases.map { window in
            let seen = saved.compactMap { $0[window] }, key = "usage.seen.\(window.rawValue)"
            // Claude Code leaves a limit out once it has reset, so the files can't tell that from never.
            if !seen.isEmpty, !defaults.bool(forKey: key) { defaults.set(true, forKey: key) }
            var limit = Limit(window, Observation.merge(seen, now: now), seen: defaults.bool(forKey: key), now: now)
            limit.hasHistory = window == .sevenDay && hasFullWeek
            return limit
        }
        if next != limits { limits = next }
    }

    /// Reads what the bridge saved. Files of sessions that said nothing for longer than a window go, and so
    /// do the ones left behind by a bridge that was stopped while writing.
    static func read(_ folder: URL, now: Date) -> [[LimitWindow: Observation]] {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
        return names.compactMap { name in
            let file = folder.appending(path: name)
            guard ["json", "tmp"].contains(file.pathExtension) else { return nil }
            if let date = modified(file), now.timeIntervalSince(date) > 8 * 86_400 {
                try? FileManager.default.removeItem(at: file)
                return nil
            }
            guard file.pathExtension == "json", let data = try? Data(contentsOf: file) else { return nil }
            return Observation.parse(data)
        }
    }
}
