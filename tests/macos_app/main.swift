import AppKit
import Combine

// Run by test.sh, which passes the path of statusline.py, a folder to use as the home, and the mock
// dashboard's folder.
setvbuf(stdout, nil, _IONBF, 0)
var failed = 0
@MainActor func check(_ what: String, _ ok: Bool) {
    if !ok { failed += 1 }
    print(ok ? "ok  " : "FAIL", what)
}

let now = Date(timeIntervalSince1970: 1_800_000_000)
@MainActor func seen(_ percentage: Double, _ resetsIn: TimeInterval, heardAgo: TimeInterval = 600) -> Observation {
    Observation(percentage: percentage, resetsAt: now + resetsIn, heard: now - heardAgo)
}
@MainActor func merged(_ all: Observation...) -> Double? { Observation.merge(all, now: now)?.percentage }

// Which session to believe
check("the highest wins within a window", merged(seen(20, 3600), seen(62, 3600)) == 62)
check("within a window, the session that heard last wins: a reset lowers the numbers",
      merged(seen(99, 86_400, heardAgo: 3600), seen(1, 86_400, heardAgo: 60)) == 1)
check("a reset counts at once", merged(seen(99, 86_400, heardAgo: 61), seen(1, 86_400, heardAgo: 60)) == 1)
check("a late reply doesn't lower it", merged(seen(90, 3600, heardAgo: 61), seen(89, 3600, heardAgo: 60)) == 90)
check("5 points and 10 minutes are still late", merged(seen(90, 3600, heardAgo: 660), seen(85, 3600, heardAgo: 60)) == 90)
check("6 points aren't", merged(seen(90, 3600, heardAgo: 61), seen(84, 3600, heardAgo: 60)) == 84)
check("nor is a number from before a reset that usage comes near again",
      merged(seen(99, 3600, heardAgo: 661), seen(95, 3600, heardAgo: 60)) == 95)
check("a session that can't tell when it heard loses",
      merged(seen(1, 3600), seen(99, 3600, heardAgo: now.timeIntervalSince1970)) == 1)
check("a newer window wins over a higher percentage", merged(seen(95, 600), seen(3, 18_000)) == 3)
check("60 seconds apart is the same window", merged(seen(40, 3600), seen(10, 3660)) == 40)
check("61 seconds apart isn't", merged(seen(40, 3600), seen(10, 3661)) == 10)
check("a window that has reset doesn't count", merged(seen(99, -1), seen(99, 0)) == nil && merged(seen(99, -1), seen(4, 100)) == 4)
check("a corrupt date doesn't win", merged(seen(1, 1e12), seen(30, 60)) == 30)

// Reading what the bridge saved
@MainActor func parsed(_ json: String) -> [LimitWindow: Observation] { Observation.parse(Data(json.utf8)) }
check("one window", parsed(#"{"seven_day":{"used_percentage":41.2,"resets_at":1800000500},"heard":1799999400}"#) == [.sevenDay: seen(41.2, 500)])
for bad in ["", "{", "[]", "null", "{}", #"{"five_hour":{"used_percentage":5}}"#, #"{"five_hour":{"used_percentage":"5","resets_at":9}}"#,
            #"{"five_hour":{"used_percentage":true,"resets_at":9}}"#, #"{"five_hour":{"used_percentage":-1,"resets_at":9}}"#] {
    check("nothing in \(bad)", parsed(bad).isEmpty)
}
for unknown in ["", #","heard":null"#, #","heard":"9""#] {
    check("still counts without when it heard: \(unknown)", parsed(#"{"five_hour":{"used_percentage":5,"resets_at":1800000500}"# + unknown + "}")
        == [.fiveHour: seen(5, 500, heardAgo: now.timeIntervalSince1970)])
}
check("a bad one leaves the other", parsed(#"{"five_hour":null,"seven_day":{"used_percentage":5,"resets_at":1800000500},"heard":1799999400}"#) == [.sevenDay: seen(5, 500)])
check("29% isn't shown as 28", parsed(#"{"five_hour":{"used_percentage":28.999999999999996,"resets_at":9}}"#)[.fiveHour]?.percentage == 29)

// When it runs out
@MainActor func end(_ percentage: Double, hoursLeft: Double, _ window: LimitWindow = .fiveHour) -> Date? { Limit.end(seen(percentage, hoursLeft * 3600), window, now: now) }
check("80% in 2 hours leaves 30 minutes", abs((end(80, hoursLeft: 3) ?? .distantPast).timeIntervalSince(now) - 1800) < 1)
check("slow enough lasts", end(30, hoursLeft: 3) == nil && end(0, hoursLeft: 3) == nil && end(84, hoursLeft: 15, .sevenDay) == nil)
check("too early to tell", end(9, hoursLeft: 4.8) == nil)
check("a clock that is off is no estimate", end(9, hoursLeft: 6) == nil)

// The words
var utc = Calendar(identifier: .gregorian)
utc.timeZone = TimeZone(identifier: "UTC")!
@MainActor func day(_ day: Int, _ hour: Int, _ minute: Int = 0) -> Date {
    utc.date(from: DateComponents(year: 2026, month: 9, day: day, hour: hour, minute: minute))!
}
@MainActor func plain(_ text: String) -> String { text.replacingOccurrences(of: "\u{202F}", with: " ") }
@MainActor func words(_ date: Date, _ locale: String = "en_US") -> String {
    plain(Times.text(date, now: day(20, 15), calendar: utc, locale: Locale(identifier: locale)))
}
@MainActor func runOut(_ date: Date) -> String { words(Times.rounded(date, now: day(20, 15), timeZone: utc.timeZone)) }
check("today is only a time", words(day(20, 18)) == "6:00 PM")
check("another day has the weekday and the date", words(day(21, 1, 30)) == "Mon, Sep 21, 1:30 AM" && words(day(24, 9)) == "Thu, Sep 24, 9:00 AM")
check("with 24 hours", words(day(24, 9), "en_GB") == "Thu 24 Sep, 09:00")
check("an estimate is rounded up", runOut(day(20, 16, 8)) == "4:10 PM" && runOut(day(20, 15, 1)) == "3:05 PM"
    && runOut(day(22, 0, 20)) == "Tue, Sep 22, 1:00 AM")

let india = TimeZone(identifier: "Asia/Kolkata")!
check("to a whole hour where the clock is half an hour off",
      Times.rounded(day(22, 0, 20), now: day(20, 15), timeZone: india) == day(22, 0, 30))

@MainActor func limit(_ percentage: Double?, _ window: LimitWindow = .fiveHour, resetsIn: TimeInterval = 3600, seen before: Bool = true) -> Limit {
    Limit(window, percentage.map { seen($0, resetsIn) }, seen: before, now: now)
}
check("never heard of", limit(nil, seen: false).number == "–" && limit(nil, seen: false).resets == "No data yet")
check("reset since", limit(nil).number == "0" && limit(nil).hasReset)
check("89.9% isn't 90 yet", limit(89.9).number == "89" && !limit(89.9).isHigh && limit(90).isHigh)
check("no estimate that is past the reset once rounded", limit(99.5, resetsIn: 180).runsOut.isEmpty
    && end(99.5, hoursLeft: 0.05) != nil)
check("over the limit", limit(120).number == "100" && limit(120).runsOut == "Limit reached")

// The history: `line` is a reading, some days after a week began
let thursday = day(24, 6)
@MainActor func line(_ days: Double, _ percentage: Double, week: Int = 0, unsure: Bool = false) -> String {
    let start = thursday.timeIntervalSince1970 + Double(week) * 7 * 86_400
    return "{\"at\":\(Int(start + days * 86_400)),\"seven_day\":{\"resets_at\":\(Int(start) + 7 * 86_400),\"used_percentage\":\(percentage)}\(unsure ? ",\"unsure\":1" : "")}"
}
@MainActor func weeks(_ lines: [String], after days: Double = 100) -> [Week] {
    Week.all(Reading.parse(Data(lines.joined(separator: "\n").utf8)), now: thursday + days * 86_400, calendar: utc)
}
let english = Locale(identifier: "en_US")
let usual = weeks([line(0.1, 4), line(1.5, 15), line(1.6, 13), line(6.9, 89), line(0.2, 2, week: 1)], after: 8.5)
check("a week has what was added on each day", usual[0].days == [4, 11, 0, 0, 0, 0, 74] && usual[0].used == 89 && !usual[0].isHigh)
check("its words", usual[0].about(now: now, calendar: utc, locale: english) == "89% used, 11% left when it reset."
    && usual[0].dayName(0, calendar: utc, locale: english) == "Thu 24")
check("no year in a week's name, also at New Year", plain(usual[0].name(calendar: utc, locale: english)).filter { !$0.isWhitespace } == "Sep24–Oct1"
    && Week(start: utc.date(from: DateComponents(year: 2026, month: 12, day: 31))!, end: utc.date(from: DateComponents(year: 2027, month: 1, day: 7))!)
        .name(calendar: utc, locale: english) == "Dec 31 – Jan 7")
check("days to come have no number", usual[1].isNow && usual[1].days == [2, 0, nil, nil, nil, nil, nil])
check("the last full week shows first", HistoryView.shown(usual, nil) == usual[0] && HistoryView.shown(usual, usual[1].id) == usual[1]
    && HistoryView.shown([usual[1]], nil) == usual[1] && HistoryView.shown([], nil) == nil)
let late = weeks([line(3.5, 40), line(4.5, 50), line(2.5, 9, week: 1)])
check("a history that starts within a week doesn't guess its days", late[0].days == [nil, nil, nil, 0, 10, 0, 0] && late[0].used == 50
    && late[0].about(now: now, calendar: utc, locale: english).contains("as far as it was recorded"))
check("a later week that starts quietly is known", late[1].days == [0, 0, 9, 0, 0, 0, 0] && late[1].recordedFrom == nil)
let full = weeks([line(0.1, 50), line(5.5, 100), line(5.6, 100)])[0]
let begun = weeks([line(3.1, 10, unsure: true), line(3.2, 60), line(4.5, 65)])[0]
check("nor takes an old number for the start of one", begun.days == [nil, nil, nil, 0, 5, 0, 0] && begun.used == 65)
let early = [line(0.1, 0), line(4.5, 99), line(4.6, 40, unsure: true), line(5.1, 1), line(5.2, 30), line(5.201, 29), line(6.5, 60)]
check("an early reset counts on from the new number", weeks(early)[0].days == [0, 0, 0, 0, 99, 30, 30] && weeks(early)[0].used == 99
    && weeks(early)[0].about(now: now, calendar: utc, locale: english).contains("Anthropic reset it early, Tue, Sep 29")
    && weeks(early, after: 6.6)[0].used == 60)
check("a session that says less is no early reset", weeks([line(0.1, 0), line(1.1, 48), line(1.2, 47), line(1.3, 48), line(2.1, 20), line(2.2, 50)])[0].days
    == [0, 48, 2, 0, 0, 0, 0])
check("a clock set back just after a day began is no crash", weeks([line(0.1, 4), line(2.0002, 9)], after: 1.9999)[0].days == [4, 0, 5, nil, nil, nil, nil])
check("the week that was clicked stays when its end moves by a second", HistoryView.shown(usual, usual[1].end + 1) == usual[1])
check("when the limit was reached", full.isHigh && full.reachedAt == thursday + 5.5 * 86_400
    && full.about(now: now, calendar: utc, locale: english).hasPrefix("Limit reached Tue, Sep 29"))
check("the same window some seconds off is one week", weeks([line(0.1, 4), line(0.2, 5).replacingOccurrences(of: "\"resets_at\":", with: "\"resets_at\":1").replacingOccurrences(of: "\"resets_at\":11", with: "\"resets_at\":1")]).count == 1)
check("lines that make no sense are left out", weeks(["{\"at\":17", "", "[]", line(0.1, -1), line(9, 5), line(-1, 5), line(0.1, 5, week: 30), "{\"at\":1790000000,\"seven_day\":{\"resets_at\":0,\"used_percentage\":3}}", line(0.1, 7)]).map(\.used) == [7])
var lisbon = Calendar(identifier: .gregorian)
lisbon.timeZone = TimeZone(identifier: "Europe/Lisbon")!
let change = lisbon.date(from: DateComponents(year: 2027, month: 4, day: 1, hour: 0, minute: 30))!
let spring = Week.all([Reading(at: change - 60, percentage: 5, resetsAt: change)], now: change + 60, calendar: lisbon)[0]
check("a week in which the clock changes has seven days", (0..<7).map { spring.dayName($0, calendar: lisbon, locale: english) }
    == ["Thu 25", "Fri 26", "Sat 27", "Sun 28", "Mon 29", "Tue 30", "Wed 31"])

// The menu bar
let chosen = UserDefaults(suiteName: "ambertile-tests")!
chosen.removePersistentDomain(forName: "ambertile-tests")
let both = [limit(74), limit(80, .sevenDay)]
check("both unless told otherwise", MenuBar.shown(both, chosen) == both && MenuBar.showsNumber(chosen))
LimitWindow.allCases.forEach { chosen.set("high", forKey: $0.setting) }
check("from 75%", MenuBar.shown(both, chosen) == [both[1]] && MenuBar.shown([limit(75), limit(nil, .sevenDay)], chosen) == [limit(75)])
chosen.set("never", forKey: LimitWindow.sevenDay.setting)
check("never", MenuBar.shown(both, chosen).isEmpty)

// What is worth a notification
@MainActor func news(_ before: Limit?, _ after: Limit) -> Bool { !Notices.news(before.map { [$0] } ?? [], [after]).isEmpty }
MainActor.assumeIsolated {
    check("crossing 90%", news(limit(89), limit(91)))
    check("only once", !news(limit(91), limit(95)) && !news(limit(91), limit(95, resetsIn: 3630)))
    check("again after a reset", news(limit(91, resetsIn: 60), limit(90, resetsIn: 18_000)) && news(limit(nil), limit(93)))
    check("below isn't", !news(limit(50), limit(89.9)))
    check("what is there at the start isn't", !news(nil, limit(95)))
    let content = Notices.content(limit(92.7, .sevenDay))
    check("its words", content.title == "Claude · 7-day limit" && content.body == "⚠️ 92% used" && content.sound != nil)
}

// The usage credits: what Anthropic answers
@MainActor func answered(_ extra: String, status: Int = 200) -> Result<Credits.Reading, Error> {
    Result { try Credits.parse((status, Data("{\"five_hour\":null,\"extra_usage\":\(extra)}".utf8)), at: now) }
}
@MainActor func refusal(_ extra: String, status: Int = 200) -> Credits.Problem? {
    if case .failure(let error) = answered(extra, status: status) { error as? Credits.Problem } else { nil }
}
let euros = #"{"is_enabled":true,"monthly_limit":1000,"used_credits":400.0,"utilization":40.0,"currency":"EUR","decimal_places":2}"#
let fourOfTen = Credits.Reading(used: 4, limit: 10, currency: "EUR", at: now)
MainActor.assumeIsolated {
    check("in the account's currency", (try? answered(euros).get()) == fourOfTen)
    check("one without cents", (try? answered(#"{"is_enabled":true,"monthly_limit":1000,"used_credits":5,"currency":"JPY","decimal_places":0}"#).get())?.used == 5)
    check("without a monthly limit", (try? answered(#"{"is_enabled":true,"monthly_limit":null,"used_credits":5,"currency":"USD","decimal_places":2}"#).get())?.limit == .some(nil))
    check("off in the account", refusal("null") == .off && refusal(#"{"is_enabled":false}"#) == .off)
    check("a login that no longer counts", refusal(euros, status: 401) == .expired)
    check("an error", refusal(euros, status: 429) == .failed && refusal(euros, status: 302) == .failed)
    for bad in [#"{"is_enabled":true}"#, #"{"is_enabled":true,"monthly_limit":1000,"used_credits":"4","currency":"EUR","decimal_places":2}"#,
                #"{"is_enabled":true,"monthly_limit":1000,"used_credits":4,"currency":"EUR","decimal_places":99}"#,
                #"{"is_enabled":true,"used_credits":4,"currency":"EUR","decimal_places":2}"#] {
        check("not guessed from \(bad)", refusal(bad) == .unknown)
    }
    check("not JSON, or without them", (try? Credits.parse((200, Data("<html>".utf8)), at: now)) == nil
        && (try? Credits.parse((200, Data("{}".utf8)), at: now)) == nil)

    @MainActor func shown(_ reading: Credits.Reading?, _ problem: Credits.Problem? = nil, later: TimeInterval = 0) -> Limit {
        Limit(reading, problem: problem, now: now + later, calendar: utc, locale: Locale(identifier: "en_GB"))
    }
    let credits = shown(fourOfTen)
    check("its words", credits.number == "40" && credits.title == "Usage credits" && credits.resets == "€4.00 of €10.00 used, as of 08:00")
    check("all of it used", shown(.init(used: 10, limit: 10, currency: "EUR", at: now)).runsOut == "Limit reached")
    check("a limit of nothing", shown(.init(used: 0, limit: 0, currency: "EUR", at: now)).number == "100")
    check("no limit is no percentage", shown(.init(used: 4, limit: nil, currency: "USD", at: now)).number == "–")
    check("the last answer counts for an hour", shown(fourOfTen, .offline, later: 3500).number == "40" && shown(fourOfTen, .offline, later: 3700).number == "–")
    check("never read", shown(nil).resets == "No data yet" && shown(nil, .expired).resets.contains("Settings"))
    check("never a notification", !news(shown(fourOfTen), shown(.init(used: 10, limit: 10, currency: "EUR", at: now))))
    check("in the menu bar by default, unless turned off there", MenuBar.shown([credits], chosen) == [credits])
    chosen.set("never", forKey: Credits.setting)
    check("turned off there", MenuBar.shown([credits], chosen).isEmpty)
    chosen.removeObject(forKey: Credits.setting)
    check("three circles are drawn", Icon.image(.running, limits: [credits] + both).size.width == Icon.image(.running, limits: both).size.width + 22)
}

// Claude Code's login
@MainActor func login(_ text: String, status: Int32 = 0) -> Credits.Login { Credits.login(status, Data(text.utf8), now: now) }
check("a login", login(#"{"claudeAiOauth":{"accessToken":"t","expiresAt":1800000001000}}"#) == .token("t"))
check("one that has expired", login(#"{"claudeAiOauth":{"accessToken":"t","expiresAt":1800000000000}}"#) == .expired)
check("none", login("", status: 44) == .missing && login("{}") == .missing && login("{}", status: 51) == .refused)

// Running a program
check("its output and status", { let done = run("/bin/sh", ["-c", "echo hi; exit 3"]); return done.status == 3 && done.output == "hi\n" }())
check("one that isn't there", run("/no/such/program", []).status == nil)
check("a long output", run("/bin/sh", ["-c", "yes | head -c 300000"]).output.count == 300_000)
@MainActor func timed(_ command: String, timeout: TimeInterval) -> (done: Finished, seconds: TimeInterval) {
    let start = Date(), done = run("/bin/sh", ["-c", command], timeout: timeout)
    return (done, Date().timeIntervalSince(start))
}
let leaves = timed("sleep 4 & echo left", timeout: 3)
check("it doesn't wait for what a program leaves running", leaves.done.status == 0 && leaves.done.output == "left\n" && leaves.seconds < 2)
let marker = FileManager.default.temporaryDirectory.appending(path: "ambertile-test-\(UUID().uuidString)")
let hangs = timed("(sleep 2; touch '\(marker.path)') ; echo never", timeout: 0.5)
check("one that takes too long is stopped", hangs.done.status == nil && hangs.seconds < 1.8)
Thread.sleep(forTimeInterval: 2)
check("with what it had started", !FileManager.default.fileExists(atPath: marker.path))

// What the plugin's engine really writes
let engine = try! Snapshot.parse(Snapshot.text(URL(fileURLWithPath: CommandLine.arguments[3], isDirectory: true)))
check("its sessions are read", !engine.live.isEmpty && !engine.left.isEmpty && !engine.settings.isEmpty)
check("and some can be gone to", engine.live.contains { $0.hasTab } && engine.left.allSatisfy { !$0.hasTab })

check("and which ones are pinned", engine.ended.contains { $0.pinned } && engine.ended.contains { !$0.pinned } && !engine.pin.isEmpty)

// What is worth a notification about a session
@MainActor func snapshot(_ state: String, ask: String = "", finished: Double = 0, failure: String = "", left: Bool = false) -> Snapshot {
    let file = URL(fileURLWithPath: CommandLine.arguments[3]).appending(path: "sessions.json")
    var all = try! JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    var one = (all["live"] as! [[String: Any]])[0]
    one.merge(["sid": "one", "state": state, "ask": ask, "finishedTs": finished, "failure": failure, "stop": left ? "stop" : ""]) { $1 }
    all["live"] = left ? [] : [one]
    all["left"] = left ? [one] : []
    return try! Snapshot.parse(String(decoding: JSONSerialization.data(withJSONObject: all), as: UTF8.self))
}
MainActor.assumeIsolated {
    @MainActor func news(_ before: Snapshot, _ now: Snapshot) -> [Notices.Kind] { Notices.news(before, now).map(\.kind) }
    let running = snapshot("running")
    check("it waits", news(running, snapshot("waiting", ask: "Allow?")) == [.waiting])
    check("once", news(snapshot("waiting", ask: "Allow?"), snapshot("waiting", ask: "Allow?")).isEmpty)
    check("and for something else", news(snapshot("waiting", ask: "Allow?"), snapshot("waiting", ask: "And this?")) == [.waiting])
    check("it asks", news(running, snapshot("asked", ask: "Which?", finished: 5)) == [.asked])
    check("it finishes", news(running, snapshot("idle", finished: 5)) == [.finished])
    check("it fails", news(running, snapshot("idle", finished: 5, failure: "Rate limit")) == [.failed])
    check("an interrupted turn isn't news", news(running, snapshot("idle")).isEmpty
        && news(snapshot("running", finished: 5), snapshot("idle", finished: 5)).isEmpty)
    check("nor is one without a terminal", news(running, snapshot("waiting", ask: "Allow?", left: true)).isEmpty)
}

// Keeping the Mac awake
MainActor.assumeIsolated {
    @MainActor func low(_ percentage: Int, _ source: String = "Battery Power", _ type: String = "InternalBattery") -> Bool {
        Power.isLow(["Type": type, "Power Source State": source, "Current Capacity": percentage, "Max Capacity": 100])
    }
    check("only on its own battery, below 20%", low(19) && !low(20) && !low(5, "AC Power") && !low(5, "Battery Power", "UPS")
        && !Power.isLow([:]))
    let empty = Awake.State.Cup(isFull: false, line: ""), full = Awake.State.Cup(isFull: true, line: "")
    @MainActor func cup(_ cups: [String: Awake.State.Cup]) -> Bool? { Awake.State(isAllowed: true, cups: cups).isFull }
    check("the menu bar's cup", cup([:]) == nil && cup(["a": empty]) == false && cup(["a": empty, "b": full]) == true)
    check("it widens the icon", Icon.image(.running, cup: true).size.width == Icon.image(.running).size.width + 18
        && Icon.image(.running, cup: false).isTemplate)
}

// Where the panel opens
MainActor.assumeIsolated {
    let screen = NSRect(x: 0, y: 0, width: 1500, height: 900)
    @MainActor func left(_ icon: CGFloat) -> CGFloat { Panel.left(NSRect(x: icon, y: 900, width: 40, height: 24), screen) }
    check("under the icon, and never off the screen", left(700) == 700 && left(1400) == 1092 && left(2) == 8)
}

// Who asked the app to open again
let service = pid_t(run("/usr/bin/pgrep", ["-x", "usernoted"]).output.split(separator: "\n").first ?? "")
if let service { check("a click on a notification", Notices.areSent(by: service)) }
check("another program, or one that is gone", !Notices.areSent(by: getpid()) && !Notices.areSent(by: 0))

// Where the app's windows go back to after a click on a notification
MainActor.assumeIsolated {
    func places(_ ours: [Int], _ all: [Int]) -> [[Int]] { Behind.places(of: ours, in: all).map { [$0.window, $0.above] } }
    check("a window behind others", places([3], [1, 2, 3, 4]) == [[3, 2]])
    check("the frontmost stays", places([1], [1, 2]).isEmpty)
    check("two, from front to back", places([4, 3], [1, 3, 4]) == [[3, 1], [4, 3]])
    check("one that isn't on screen", places([9], [1, 2]).isEmpty && places([9], []).isEmpty)

    let left = CGRect(x: 0, y: 0, width: 50, height: 100), right = CGRect(x: 50, y: 0, width: 50, height: 100), all = left.union(right)
    let elsewhere = all.offsetBy(dx: 200, dy: 0)
    check("one that is covered can go under all others", Behind.canHold([2], in: [(1, all), (2, all), (3, all)]))
    check("also by two together", Behind.canHold([3], in: [(1, left), (2, right), (3, all), (4, all)]))
    check("one that shows can't, as it would blink", !Behind.canHold([2], in: [(1, left), (2, all), (3, all)]))
    check("such as on another display", !Behind.canHold([2], in: [(1, elsewhere), (2, all), (3, all)]))
    check("unless nothing is under that part", Behind.canHold([2], in: [(1, left), (2, all), (3, left), (4, elsewhere)]))
    check("and its own windows go with it", Behind.canHold([2, 3], in: [(1, left), (2, all), (3, all)]))

    // With windows, as only macOS can tell where they are
    NSApplication.shared.setActivationPolicy(.accessory)
    @MainActor func window() -> NSWindow {
        let window = NSWindow(contentRect: NSRect(x: 80, y: 80, width: 120, height: 60), styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.orderFrontRegardless()
        return window
    }
    func order() -> [Int] {
        let all = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] ?? []
        return all.compactMap { $0[kCGWindowNumber as String] as? Int }
    }
    func wait(_ seconds: Double) { RunLoop.main.run(until: Date() + seconds) }
    let covered = window(), cover = window(), behind = Behind(wait: .seconds(1))
    @MainActor func isBehind() -> Bool {
        guard let under = order().firstIndex(of: covered.windowNumber), let over = order().firstIndex(of: cover.windowNumber) else { return false }
        return covered.level == .normal && over < under
    }
    @MainActor func isHeld() -> Bool { covered.level.rawValue < NSWindow.Level.normal.rawValue }
    wait(0.1)
    check("a window behind another, to begin with", isBehind())
    behind.hold(clicked: false)
    check("it is held as the app becomes active", isHeld())
    behind.putBack()
    wait(0.1)
    check("a click on a notification leaves it there", isBehind())
    behind.hold(clicked: false)
    behind.hold(clicked: false)
    behind.putBack()
    wait(0.1)
    check("also when the app becomes active twice", isBehind())
    behind.hold(clicked: false)
    wait(0.5)
    behind.hold(clicked: false)
    wait(0.7)
    check("which holds it for longer", isHeld())
    wait(0.7)
    check("and not for ever", !isHeld())

    // Letting go can have swapped them, if another app came to the front meanwhile.
    cover.orderFrontRegardless()
    wait(0.1)
    let quick = Behind(wait: .milliseconds(50))
    quick.hold(clicked: false)
    wait(0.3)
    // This isn't the active app, and macOS lets no other bring a window to the front in the usual way.
    covered.orderFrontRegardless()
    wait(0.1)
    check("one that was let go and came to the front", !isBehind())
    quick.putBack()
    wait(0.1)
    check("still goes back for a late notification", isBehind())

    var opens = false
    behind.hold(clicked: false)
    Task { await behind.goesToTab(); opens = true }
    wait(0.2)
    check("a tab isn't opened before the windows are back", !opens)
    behind.putBack()
    wait(0.2)
    check("but then it is", opens && isBehind())
    behind.hold(clicked: true)
    check("one that the user clicks isn't held", !isHeld())
    behind.show()
    behind.hold(clicked: false)
    check("nor is one that is to be shown", !isHeld())
    covered.close()
    cover.close()
}

// Why the status line wasn't changed
MainActor.assumeIsolated {
    check("the script's own reason, after what the shell printed", Usage.problem(Finished(status: 3, output: "hello\n\nNot now.\n")) == "Not now.")
    check("no Python", Usage.problem(Finished(status: 127, output: "hello")).contains("Python 3"))
    check("anything else isn't blamed on Python", !Usage.problem(Finished(status: 1)).contains("Python") && !Usage.problem(Finished()).contains("Python"))
    check("no reason when it worked", Usage.problem(Finished(status: 0, output: "hello")).isEmpty)
}

// All of it, with a home of its own
let home = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true), script = URL(fileURLWithPath: CommandLine.arguments[1])
let settings = home.appending(path: ".claude/settings.json"), sessions = home.appending(path: ".claude/ambertile-usage/sessions")
try! FileManager.default.createDirectory(at: home.appending(path: ".claude"), withIntermediateDirectories: true)
let original = "{\n  \"statusLine\": {\"type\": \"command\", \"command\": \"echo mine\"}\n}\n"
try! Data(original.utf8).write(to: settings)
@MainActor func text() -> String { (try? String(contentsOf: settings, encoding: .utf8)) ?? "" }
@MainActor func save(_ name: String, _ percentage: Double, daysOld: Double = 0) {
    let file = sessions.appending(path: name), resets = Date().timeIntervalSince1970 + 3600
    try! Data("{\"five_hour\":{\"used_percentage\":\(percentage),\"resets_at\":\(resets)}}".utf8).write(to: file, options: .atomic)
    try! FileManager.default.setAttributes([.modificationDate: Date() - daysOld * 86_400], ofItemAtPath: file.path)
}
Task { @MainActor in
    @MainActor func until(_ what: String, _ test: () -> Bool) async {
        for _ in 0..<200 where !test() { try? await Task.sleep(nanoseconds: 25_000_000) }
        check(what, test())
    }
    let usage = Usage(home: home, defaults: chosen, script: script)
    check("off at first, and nothing is touched", !usage.isOn && usage.limits.isEmpty && text() == original)
    await usage.turn(true)
    check("turned on", usage.isOn && usage.isConnected && usage.problem.isEmpty && text().contains("ambertile-usage/statusline-bridge"))
    check("without numbers yet", usage.limits.map(\.number) == ["–", "–"])
    save("a.json", 41)
    await until("a saved limit shows", { usage.limits.map(\.number) == ["41", "–"] })
    save("b.json", 43)
    save("old.json", 99, daysOld: 8.1)
    await until("so does a higher one, and an old file goes", {
        usage.limits[0].number == "43" && !FileManager.default.fileExists(atPath: sessions.appending(path: "old.json").path) })
    let past = home.appending(path: ".claude/ambertile-usage/history.jsonl"), aWeek = 7 * 86_400.0
    @MainActor func remember(_ endings: [Double]) {
        try! Data(endings.map { "{\"at\":\($0 - aWeek + 60),\"seven_day\":{\"resets_at\":\($0),\"used_percentage\":5}}\n" }.joined().utf8).write(to: past)
        save("a.json", Double.random(in: 1...40))
    }
    let soon = Date().timeIntervalSince1970 + 3600
    check("no history yet", !usage.hasHistory)
    remember([soon])
    await until("one that began this week has nothing to compare", { usage.hasHistory && !usage.limits[1].hasHistory })
    remember([soon - aWeek, soon])
    await until("one with a full week shows the button", { usage.limits.map(\.hasHistory) == [false, true] })
    let read = await usage.weeks()
    check("and has both", read.map(\.isNow) == [false, true])
    usage.deleteHistory()
    let none = await usage.weeks()
    check("deleted, it is gone, and so is the button", !usage.hasHistory && none.isEmpty && !usage.limits[1].hasHistory
        && (try? Data(contentsOf: past))?.isEmpty == true)
    let bridge = script.deletingLastPathComponent().appending(path: "statusline-bridge")
    @MainActor func reply(_ api: Int, _ percentage: Int) {
        let process = Process(), input = Pipe()
        process.executableURL = bridge
        process.environment = ["HOME": home.path]
        process.standardInput = input
        process.standardOutput = FileHandle.nullDevice
        try! process.run()
        input.fileHandleForWriting.write(Data("{\"session_id\":\"z\",\"cost\":{\"total_api_duration_ms\":\(api)},\"rate_limits\":{\"seven_day\":{\"used_percentage\":\(percentage),\"resets_at\":\(Int(soon))}}}".utf8))
        try! input.fileHandleForWriting.close()
        process.waitUntilExit()
    }
    @MainActor func heard() async -> [Double] {
        try? await Task.sleep(nanoseconds: 300_000_000)      // the bridge saves in the background
        return Reading.parse((try? Data(contentsOf: past)) ?? Data()).map(\.percentage)
    }
    reply(10, 7)
    reply(20, 8)
    let two = await heard()
    usage.deleteHistory()
    reply(20, 8)
    let idle = await heard()
    reply(30, 9)
    let next = await heard()
    check("an idle session doesn't bring it back, but the next number starts it", two == [7, 8] && idle.isEmpty && next == [9])
    try! Data(#"{"statusLine": {"type": "command", "command": "echo other"}}"#.utf8).write(to: settings)
    usage.check()
    check("another status line is noticed", usage.isOn && !usage.isConnected)
    await usage.turn(true)
    check("and connected again", usage.isConnected)
    await usage.turn(false)
    check("turned off, that one is back", !usage.isOn && usage.limits.isEmpty && text().contains("echo other"))
    try! Data("{oops".utf8).write(to: settings)
    await usage.turn(true)
    check("a broken file is left alone, and the reason shown", !usage.isOn && usage.problem.contains("valid JSON") && text() == "{oops")

    // Pinning runs the plugin's command with the id as an argument, and says if nothing came of it
    let pins = home.appending(path: "pins"), told = home.appending(path: "told")
    try! FileManager.default.createDirectory(at: pins, withIntermediateDirectories: true)
    let file = URL(fileURLWithPath: CommandLine.arguments[3]).appending(path: "sessions.json")
    var data = try! JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
    var one = (data["live"] as! [[String: Any]])[0]
    one.merge(["sid": "a$(b)", "pinned": false]) { $1 }
    data["live"] = [one]
    data["pin"] = "printf '%s,' >> '\(told.path)'"
    try! JSONSerialization.data(withJSONObject: data).write(to: pins.appending(path: "sessions.json"))
    let model = Model(pins)
    var refused: [String] = []
    let listening = model.notPinned.sink { refused.append($0) }
    model.pin("a$(b)", true)
    await until("a session that stays unpinned is reported", { refused == ["a$(b)"] })
    model.pin("a$(b)", false)
    await until("the command gets the id as it is, and whether to unpin", {
        (try? String(contentsOf: told, encoding: .utf8)) == "a$(b),--off,a$(b)," })
    model.pin("unknown", true)
    check("nothing is run for an unknown one", refused == ["a$(b)", "unknown"])
    listening.cancel()

    // Commands that keep the Mac awake: real processes, with the clock and the battery made up
    @MainActor final class Mac { var now = Date(); var low = false; var held = false; var refuses = false }
    let mac = Mac()
    @MainActor func start() -> (process: Process, command: Command) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sleep")
        process.arguments = ["60"]
        try! process.run()
        var info = kinfo_proc(), size = MemoryLayout<kinfo_proc>.stride, name = [CTL_KERN, KERN_PROC, KERN_PROC_PID, process.processIdentifier]
        sysctl(&name, 4, &info, &size, nil, 0)
        return (process, Command(pid: process.processIdentifier, started: info.kp_proc.p_starttime.tv_sec))
    }
    @MainActor func session(_ state: String = "idle", _ found: [Command] = [], words: [String] = []) -> Snapshot {
        var one = one
        one.merge(["sid": "a", "state": state, "stop": "", "commands": words,
                   "processes": found.map { ["pid": Int($0.pid), "started": $0.started] }]) { $1 }
        return try! Snapshot.parse(String(decoding: JSONSerialization.data(withJSONObject: data.merging(["live": [one]]) { $1 }), as: UTF8.self))
    }
    let written = CurrentValueSubject<Snapshot, Never>(session("running"))
    @MainActor func makeAwake() -> Awake {
        Awake(written, defaults: chosen, now: { mac.now }, isBatteryLow: { mac.low }, hold: { mac.held = $0 && !mac.refuses; return mac.held })
    }
    let awake = makeAwake()
    @MainActor func line() -> String { awake.state.cups["a"]?.line ?? "-" }
    awake.turn("a", true)
    check("off at first, and then no session can", !awake.state.isAllowed && awake.state.forPage == nil && line() == "-")
    awake.allow(true)
    check("allowed, but none has it on", awake.state.forPage?.isEmpty == true && makeAwake().state.isAllowed)
    awake.turn("unknown", true)
    check("nor can an unknown one", awake.state.cups.isEmpty)
    awake.turn("a", true)
    check("on, it holds nothing yet", !mac.held && awake.state.isFull == false && line() == "Will keep the Mac awake for its commands")
    let build = start(), serve = start()
    written.send(session("idle", [build.command], words: ["Build"]))
    check("a command keeps the Mac awake", mac.held && awake.state.isFull == true && line() == "Keeping the Mac awake while the lid is open")
    written.send(session("running"))
    check("also in the next turn, when it isn't listed", mac.held)
    mac.low = true
    awake.update()
    check("not with a low battery", !mac.held && awake.state.isFull == false && line().hasSuffix("battery below 20%"))
    mac.low = false
    awake.update()
    check("but again once it is plugged in", mac.held)
    mac.refuses = true
    awake.update()
    check("never full if macOS refuses", awake.state.isFull == false && line().contains("didn’t let"))
    mac.refuses = false
    mac.now += 3600
    awake.turn("a", false)
    check("turned off, it lets go", !mac.held && awake.state.cups.isEmpty)
    written.send(session("idle", [build.command], words: ["Build"]))
    awake.turn("a", true)
    mac.now += 7199
    awake.update()
    check("2 hours count from the click if it ran already", mac.held)
    mac.now += 1
    awake.update()
    check("then the Mac may sleep", !mac.held && line() == "Its command has run for 2 hours, so the Mac may sleep")
    awake.turn("a", true)
    check("a second message to turn it on changes nothing", !mac.held)
    awake.turn("a", false)
    awake.turn("a", true)
    check("off and on gives it 2 more", mac.held)
    awake.turn("a", false)
    mac.now = Date(timeIntervalSince1970: Double(build.command.started)) - 3600
    awake.turn("a", true)
    mac.now += 3600 + 7200
    let later = start()
    written.send(session("idle", [build.command, Command(pid: later.command.pid, started: later.command.started)], words: ["Build", "Serve"]))
    check("and from its start if it began later", !mac.held && line() == "Its commands have run for 2 hours, so the Mac may sleep")
    later.process.terminate()
    serve.process.terminate()
    awake.turn("a", false)
    mac.now = Date()
    awake.turn("a", true)
    check("both hold", mac.held)
    await until("one that exits is let go", { !later.process.isRunning && line() == "Keeping the Mac awake while the lid is open" && mac.held })
    build.process.terminate()
    await until("after the last one, Claude Code has a minute to take over", {
        mac.held && awake.state.isFull == true && line() == "Keeping the Mac awake for a minute after its command" })
    mac.low = true
    awake.update()
    check("but not with a low battery", !mac.held && awake.state.isFull == false)
    mac.low = false
    mac.now += 59
    awake.update()
    check("all of that minute", mac.held)
    mac.now += 1
    awake.update()
    check("and then the Mac may sleep", !mac.held && line() == "Will keep the Mac awake for its commands")
    mac.now = Date()
    let short = start(), old = start()
    written.send(session("idle", [short.command], words: ["Build"]))
    short.process.terminate()
    await until("another minute", { line().contains("for a minute") })
    awake.turn("a", false)
    check("turned off, it lets go at once", !mac.held)
    awake.turn("a", true)
    check("and the minute is over", !mac.held)
    written.send(session("idle", [old.command], words: ["Build"]))
    mac.now += 7300
    awake.update()
    old.process.terminate()
    await until("none after one that was let go already", { !mac.held && line().hasPrefix("Will keep") })
    mac.now = Date()
    written.send(session("idle", [build.command], words: ["Build"]))
    check("one that is gone is never held, though still listed", !mac.held)
    written.send(session("idle", [Command(pid: getpid(), started: 1)], words: ["Build"]))
    check("nor one whose pid is another's by now", !mac.held)
    written.send(session("idle", [], words: ["Build"]))
    check("one that wasn't found is said so", !mac.held && awake.state.isFull == false && line().hasPrefix("Can’t tell when"))
    written.send(session("running", [], words: ["Build"]))
    check("but not during a turn, when the list is an old one", line().hasPrefix("Will keep"))
    let last = start()
    written.send(session("idle", [last.command], words: ["Build"]))
    check("held again", mac.held)
    written.send(Snapshot())
    check("a session that ends lets go", !mac.held && awake.state.cups.isEmpty)
    written.send(session("idle", [last.command], words: ["Build"]))
    check("and is off if it is resumed", !mac.held)
    awake.turn("a", true)
    awake.allow(false)
    check("turning the setting off lets go of all", !mac.held && awake.state == Awake.State())
    awake.allow(true)
    check("and all are off when it is on again", awake.state.cups.isEmpty)

    // The real assertion, as macOS lists it
    @MainActor func isListed() -> Bool {
        run("/usr/bin/pmset", ["-g", "assertions"]).output.split(separator: "\n").contains {
            $0.contains("pid \(getpid())(") && $0.contains("PreventUserIdleSystemSleep") }
    }
    let real = Awake(written, defaults: chosen, now: { mac.now }, isBatteryLow: { false })
    check("macOS knows of nothing yet", !isListed())
    real.turn("a", true)
    check("macOS keeps the Mac awake", isListed())
    last.process.terminate()
    await until("until the command exits", { real.state.cups["a"]?.line.contains("for a minute") == true })
    check("and a minute more", isListed())
    mac.now += 60
    real.update()
    check("then macOS may let it sleep", !isListed())

    // When it asks for the usage credits
    final class Asked: @unchecked Sendable { var tokens: [String] = []; var logins = 0; var fails = false }
    let asked = Asked(), body = Data("{\"extra_usage\":\(euros)}".utf8)
    @MainActor func make() -> Credits {
        Credits(defaults: chosen, login: { asked.logins += 1; return .token("t") }, ask: { token in
            asked.tokens.append(token)
            if asked.fails { throw URLError(.notConnectedToInternet) }
            return (200, body)
        })
    }
    let credits = make()
    credits.watched = [.panel]
    await credits.refresh(moved: false, now: now)
    check("off at first, so no login is read and nothing sent", !credits.isOn && asked.logins == 0 && asked.tokens.isEmpty)
    credits.turn(true)
    await credits.refresh(moved: false, now: now)
    check("turned on, it asks with the login", asked.tokens == ["t"] && credits.reading == fourOfTen && make().isOn)
    credits.turn(false)
    credits.turn(true)
    await credits.refresh(moved: false, now: now + 299)
    check("not again within 5 minutes", asked.tokens.count == 1 && asked.logins == 1)
    asked.fails = true
    await credits.refresh(moved: false, now: now + 300)
    check("a failure keeps the last answer", asked.tokens.count == 2 && credits.problem == .offline && credits.reading == fourOfTen)
    await credits.refresh(moved: false, now: now + 400)
    check("and waits as long", asked.tokens.count == 2)
    asked.fails = false
    chosen.set("never", forKey: Credits.setting)
    credits.watched = []
    await credits.refresh(moved: false, now: now + 900)
    check("not while nobody can see it", asked.tokens.count == 2 && asked.logins == 2)
    credits.watched = [.window]
    await credits.refresh(moved: false, now: now + 900)
    check("but with the window open", asked.tokens.count == 3 && credits.problem == nil)
    await credits.refresh(moved: true, now: now + 1800)
    check("never with the login of another folder", asked.tokens.count == 3 && credits.problem == .moved)
    chosen.removeObject(forKey: Credits.setting)

    try! Data(original.utf8).write(to: settings)
    let all = Usage(home: home, defaults: chosen, credits: make(), script: script)
    all.isShown(.panel, true)
    check("none without the limits", all.limits.isEmpty)
    await all.turn(true)
    await until("with them, they come first", { all.limits.map(\.title) == ["Usage credits", "5-Hour", "7-Day"] && all.limits[0].number == "40" })
    all.turnCredits(false)
    await until("turned off, they go", { all.limits.map(\.title) == ["5-Hour", "7-Day"] })
    await all.turn(false)
    try! Data("{oops".utf8).write(to: settings)

    // With CLAUDE_CONFIG_DIR, Claude Code's settings are somewhere else. The plugin says where.
    let other = home.appending(path: "my claude"), theirs = other.appending(path: "settings.json")
    try! FileManager.default.createDirectory(at: other, withIntermediateDirectories: true)
    try! Data(original.utf8).write(to: theirs)
    var latest = other.path
    let moved = Usage(home: home, defaults: chosen, claudeDir: { latest }, script: script)
    @MainActor func there() -> String { (try? String(contentsOf: theirs, encoding: .utf8)) ?? "" }
    await moved.turn(true)
    check("connected in Claude Code's own folder", moved.isConnected && there().contains("statusline-bridge") && text() == "{oops")
    latest = home.appending(path: ".claude").path
    moved.check()
    check("and stays so when another folder is used next", moved.isConnected)
    await moved.turn(false)
    check("and is put back there", there() == original)
    chosen.removePersistentDomain(forName: "ambertile-tests")
    print(failed == 0 ? "All passed" : "\(failed) failed")
    exit(failed == 0 ? 0 : 1)
}
RunLoop.main.run()
