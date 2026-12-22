import Foundation

/// How much of the account's usage credits is used. Claude Code's status line doesn't tell, so this asks
/// Anthropic, with Claude Code's own login. It is the only thing in the app that goes online, and it is off
/// until the user turns it on.
@MainActor
final class Credits: ObservableObject {
    /// What Anthropic last said, and when.
    struct Reading: Equatable {
        var used: Decimal
        /// Nil if the account has none.
        var limit: Decimal?
        var currency: String
        var at: Date
    }

    enum Login: Equatable {
        case token(String)
        case expired, missing, refused
    }

    /// Why there is no reading. Settings shows the text.
    enum Problem: String, Error {
        case expired = "Your Claude Code login has expired. Use Claude Code once to renew it."
        case missing = "There is no Claude Code login in your Keychain."
        case refused = "macOS didn’t let the app read your Claude Code login."
        case moved = "This doesn’t work with CLAUDE_CONFIG_DIR."
        case offline = "Anthropic couldn’t be reached. The app keeps trying."
        case failed = "Anthropic answered with an error. The app keeps trying."
        case unknown = "Anthropic’s answer has changed, so this version of the app can’t read it."
        case off = "Usage credits are off in your Claude account."
    }

    typealias Answer = (status: Int, body: Data)

    nonisolated static let setting = "menubar.usage_credits"
    private static let key = "usage.credits"
    /// Between two requests, whatever came of the first.
    static let pause: TimeInterval = 300

    @Published private(set) var isOn: Bool
    @Published private(set) var reading: Reading?
    @Published private(set) var problem: Problem?
    /// Where the user can see them right now.
    var watched: Set<Page.View> = []
    private var askedAt: Date?
    private var isBusy = false
    private let defaults: UserDefaults
    private let login: @Sendable () -> Login
    private let ask: @Sendable (String) async throws -> Answer

    /// The others are for trying it without a login or a request.
    init(defaults: UserDefaults = .standard, login: @escaping @Sendable () -> Login = { Credits.savedLogin() },
         ask: @escaping @Sendable (String) async throws -> Answer = { try await Credits.request($0) }) {
        self.defaults = defaults
        self.login = login
        self.ask = ask
        isOn = defaults.bool(forKey: Self.key)
    }

    func turn(_ on: Bool) {
        defaults.set(on, forKey: Self.key)
        isOn = on
    }

    /// Asks, if the user sees the credits somewhere and the last time is long enough ago.
    func refresh(moved: Bool, now: Date = Date()) async {
        guard isOn, !isBusy, !watched.isEmpty || MenuBar.When.chosen(Self.setting, defaults) != .never,
              askedAt.map({ abs(now.timeIntervalSince($0)) >= Self.pause }) ?? true else { return }
        isBusy = true
        defer { isBusy = false }
        do {
            let token = try await token(moved)
            // Turned off while macOS asked about the Keychain.
            guard isOn else { return }
            askedAt = now
            let answer: Answer
            do { answer = try await ask(token) } catch { throw Problem.offline }
            let next = try Self.parse(answer, at: now)
            if next != reading { reading = next }
            if problem != nil { problem = nil }
        } catch {
            let found = error as? Problem ?? .failed
            if found == .off { reading = nil }
            if found != problem { problem = found }
        }
    }

    private func token(_ moved: Bool) async throws -> String {
        guard !moved else { throw Problem.moved }
        let login = login
        switch await blocking({ login() }) {
        case .token(let token): return token
        case .expired: throw Problem.expired
        case .missing: throw Problem.missing
        case .refused: throw Problem.refused
        }
    }

    /// Amounts come in the currency's smallest unit, such as cents.
    static func parse(_ answer: Answer, at now: Date) throws -> Reading {
        if answer.status == 401 { throw Problem.expired }
        guard answer.status == 200 else { throw Problem.failed }
        guard let root = try? JSONSerialization.jsonObject(with: answer.body) as? [String: Any] else { throw Problem.unknown }
        guard let extra = root["extra_usage"] as? [String: Any], extra["is_enabled"] as? Bool == true else {
            // An account without them has null here.
            throw root["extra_usage"] == nil ? Problem.unknown : .off
        }
        guard let currency = extra["currency"] as? String, let places = extra["decimal_places"] as? Int, (0...4).contains(places),
              let used = extra["used_credits"] as? NSNumber, used.doubleValue >= 0, let limit = extra["monthly_limit"] else {
            throw Problem.unknown
        }
        func amount(_ number: NSNumber) -> Decimal { number.decimalValue / pow(10, places) }
        guard limit is NSNull || limit is NSNumber else { throw Problem.unknown }
        return Reading(used: amount(used), limit: (limit as? NSNumber).map(amount), currency: currency, at: now)
    }

    /// Claude Code's login. Its tool `security` made the entry, so macOS lets that read it without asking.
    /// Not with `run`, which would write the login to a file.
    nonisolated static func savedLogin() -> Login {
        let process = Process(), output = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/security")
        process.arguments = ["find-generic-password", "-s", "Claude Code-credentials", "-w"]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return .refused }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return login(process.terminationStatus, data, now: Date())
    }

    nonisolated static func login(_ status: Int32, _ data: Data, now: Date) -> Login {
        // What `security` ends with when there is no such entry.
        if status == 44 { return .missing }
        guard status == 0 else { return .refused }
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let login = root["claudeAiOauth"] as? [String: Any],
              let token = login["accessToken"] as? String, !token.isEmpty else { return .missing }
        // Only Claude Code renews it. If the app did, Claude Code's own would stop working.
        if let expires = login["expiresAt"] as? Double, expires / 1000 <= now.timeIntervalSince1970 { return .expired }
        return .token(token)
    }

    /// The address that Claude Code's /usage asks. It isn't documented.
    nonisolated static func request(_ token: String) async throws -> Answer {
        var request = URLRequest(url: URL(string: "https://api.anthropic.com/api/oauth/usage")!, timeoutInterval: 15)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("oauth-2025-04-20", forHTTPHeaderField: "anthropic-beta")
        request.setValue("ambertile", forHTTPHeaderField: "User-Agent")
        // It keeps no cookies and saves no answers.
        let session = URLSession(configuration: .ephemeral)
        defer { session.finishTasksAndInvalidate() }
        let (body, response) = try await session.data(for: request, delegate: NoRedirects())
        return ((response as? HTTPURLResponse)?.statusCode ?? 0, body)
    }

    /// The login goes to the one address above, and nowhere else.
    private final class NoRedirects: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest) async -> URLRequest? { nil }
    }
}

extension Limit {
    /// The credits, drawn like the limits. They have no reset, as Anthropic doesn't tell when the month starts.
    init(_ reading: Credits.Reading?, problem: Credits.Problem?, now: Date,
         calendar: Calendar = .current, locale: Locale = .autoupdatingCurrent) {
        window = nil
        // A failed request doesn't make the last answer wrong, but it doesn't count for long.
        guard let reading, problem == nil || abs(now.timeIntervalSince(reading.at)) < 3600 else {
            if problem != nil { resets = "Can’t be read. Settings says why." }
            return
        }
        func money(_ amount: Decimal) -> String { amount.formatted(.currency(code: reading.currency).locale(locale)) }
        let time = Times.text(reading.at, now: now, calendar: calendar, locale: locale)
        if let limit = reading.limit {
            percentage = limit > 0 ? NSDecimalNumber(decimal: reading.used / limit * 100).doubleValue : 100
            resets = "\(money(reading.used)) of \(money(limit)) used, as of \(time)"
            if reading.used >= limit { runsOut = "Limit reached" }
        } else {
            resets = "\(money(reading.used)) used, with no monthly limit, as of \(time)"
        }
    }
}
