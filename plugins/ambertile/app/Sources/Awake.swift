import Combine
import Foundation
import IOKit.ps
import IOKit.pwr_mgt

/// A process, by its pid and its start time, as macOS uses a pid again.
struct Command: Decodable, Hashable {
    let pid: pid_t
    let started: Int

    /// Whether it still runs. One that has exited but isn't removed yet doesn't.
    var isAlive: Bool {
        var info = kinfo_proc(), size = MemoryLayout<kinfo_proc>.stride
        var name = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        guard sysctl(&name, UInt32(name.count), &info, &size, nil, 0) == 0, size > 0 else { return false }
        return info.kp_proc.p_starttime.tv_sec == started && Int32(info.kp_proc.p_stat) != SZOMB
    }
}

/// Keeps the Mac awake while a background command runs, for the sessions the user chose.
///
/// Claude Code does so itself only during a turn. The engine says which processes are commands, and macOS says
/// when one exits. Nothing here polls.
@MainActor
final class Awake: ObservableObject {
    /// For the page and the menu bar.
    struct State: Equatable {
        struct Cup: Equatable {
            /// Whether one of its commands keeps the Mac awake now.
            var isFull: Bool
            var line: String
        }
        var isAllowed = false
        /// The sessions that have it on, by id.
        var cups: [String: Cup] = [:]

        /// The menu bar's: full, empty, or none.
        var isFull: Bool? { cups.isEmpty ? nil : cups.values.contains(where: \.isFull) }
        /// The page's, or nil if the user doesn't want cups at all.
        var forPage: [String: [String: Any]]? {
            isAllowed ? cups.mapValues { ["full": $0.isFull, "line": $0.line] } : nil
        }
    }

    private struct Listened {
        let sid: String
        /// When it no longer keeps the Mac awake, though it may go on.
        let until: Date
        let source: DispatchSourceProcess
    }

    static let setting = "awake.allowed"
    /// For commands that never end, such as a dev server.
    static let limit: TimeInterval = 2 * 3600
    /// After a command ends, so that Claude Code can pick up again and keep the Mac awake itself.
    static let handover: TimeInterval = 60
    static let lowBattery = 20

    @Published private(set) var state: State
    private let defaults: UserDefaults
    private let now: () -> Date
    private let isBatteryLow: @MainActor () -> Bool
    private let hold: @MainActor (Bool) -> Bool
    private var sessions = Snapshot()
    /// When the user turned each session's on. Only in memory, so all are off after a restart.
    private var chosen: [String: Date] = [:]
    private var commands: [Command: Listened] = [:]
    /// The sessions with a command that ended just now, and until when they still keep the Mac awake.
    private var handingOver: [String: Date] = [:]
    private var timer: Timer?
    private var watching: AnyCancellable?

    /// `hold` starts or stops keeping the Mac awake, and returns whether it is kept awake.
    init(_ sessions: some Publisher<Snapshot, Never>, defaults: UserDefaults = .standard, now: @escaping () -> Date = Date.init,
         isBatteryLow: @escaping @MainActor () -> Bool = Power.isBatteryLow, hold: (@MainActor (Bool) -> Bool)? = nil) {
        self.defaults = defaults
        self.now = now
        self.isBatteryLow = isBatteryLow
        let assertion = Assertion()
        self.hold = hold ?? assertion.hold
        state = State(isAllowed: defaults.bool(forKey: Self.setting))
        watching = sessions.sink { [weak self] in
            self?.sessions = $0
            self?.update()
        }
        Power.changed = { [weak self] in self?.update() }
    }

    /// The setting. Turning it off lets go of everything, and turns off every session's cup.
    func allow(_ on: Bool) {
        defaults.set(on, forKey: Self.setting)
        if !on { chosen = [:] }
        update()
    }

    /// The page sends only an id, and only a live session can have it on.
    func turn(_ sid: String, _ on: Bool) {
        if !on { chosen[sid] = nil } else if chosen[sid] == nil { chosen[sid] = now() }
        update()
    }

    /// Works out what to listen to, whether to keep the Mac awake, and what to show.
    func update() {
        let isAllowed = defaults.bool(forKey: Self.setting), live = sessions.live + sessions.left, now = now()
        chosen = chosen.filter { sid, _ in isAllowed && live.contains { $0.sid == sid } }
        for (command, listened) in commands where chosen[listened.sid] == nil { forget(command) }
        handingOver = handingOver.filter { sid, until in chosen[sid] != nil && until > now }
        for session in live {
            guard let since = chosen[session.sid] else { continue }
            // One that is no longer listed stays, as the list is empty during a turn. Its exit is what counts.
            for command in session.processes where commands[command] == nil && command.isAlive {
                listen(command, session.sid, since)
            }
        }
        let isLow = isBatteryLow(), holding = commands.values.map(\.until).filter { $0 > now } + handingOver.values
        let isHeld = hold(!isLow && !holding.isEmpty)

        var next = State(isAllowed: isAllowed)
        for session in live where chosen[session.sid] != nil {
            let all = commands.values.filter { $0.sid == session.sid }, held = all.filter { $0.until > now }
            let isHandingOver = handingOver[session.sid] != nil
            next.cups[session.sid] = State.Cup(isFull: isHeld && (!held.isEmpty || isHandingOver),
                                               line: Self.line(session, held: held.count, of: all.count, isHandingOver: isHandingOver,
                                                               isLow: isLow, isHeld: isHeld))
        }
        if next != state { state = next }

        look(again: holding.min())
    }

    /// Nothing else says when a time is over.
    private func look(again at: Date?) {
        timer?.invalidate()
        timer = nil
        guard let at else { return }
        let next = Timer(fire: at, interval: 0, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.update() }
        }
        RunLoop.main.add(next, forMode: .common)
        timer = next
    }

    static func line(_ session: Session, held: Int, of all: Int, isHandingOver: Bool, isLow: Bool, isHeld: Bool) -> String {
        if isLow { return "Not keeping the Mac awake: battery below \(lowBattery)%" }
        if held > 0 || isHandingOver, !isHeld { return "macOS didn’t let Ambertile keep the Mac awake" }
        if held > 0 { return held == all ? "Keeping the Mac awake while the lid is open" : "Keeping the Mac awake for \(held) of \(all) commands" }
        if isHandingOver { return "Keeping the Mac awake for a minute after its command" }
        if all > 0 { return (all == 1 ? "Its command has" : "Its commands have") + " run for 2 hours, so the Mac may sleep" }
        // During a turn the list of commands is the last turn's, so it says nothing about now.
        let isBetweenTurns = session.state == "idle" || session.state == "asked"
        if isBetweenTurns, !session.commands.isEmpty, session.processes.isEmpty {
            return "Can’t tell when its command ends, so the Mac may sleep"
        }
        return "Will keep the Mac awake for its commands"
    }

    private func listen(_ command: Command, _ sid: String, _ since: Date) {
        let source = DispatchSource.makeProcessSource(identifier: command.pid, eventMask: .exit, queue: .main)
        source.setEventHandler { [weak self] in MainActor.assumeIsolated { self?.exited(command) } }
        // It can have exited just before macOS began to listen, and its pid can be another's by now.
        source.setRegistrationHandler { [weak self] in
            MainActor.assumeIsolated { if !command.isAlive { self?.exited(command) } }
        }
        let start = max(since, Date(timeIntervalSince1970: TimeInterval(command.started)))
        commands[command] = Listened(sid: sid, until: start + Self.limit, source: source)
        source.activate()
    }

    private func exited(_ command: Command) {
        guard let listened = commands[command] else { return }
        // Not after one that was let go already.
        if listened.until > now() { handingOver[listened.sid] = now() + Self.handover }
        forget(command)
        update()
    }

    private func forget(_ command: Command) { commands.removeValue(forKey: command)?.source.cancel() }
}

/// One for all commands. macOS drops it by itself if the app quits or dies. The display can still turn off.
@MainActor
private final class Assertion {
    private var id: IOPMAssertionID?

    func hold(_ on: Bool) -> Bool {
        if on, id == nil {
            var new = IOPMAssertionID(0)
            // Any user of the Mac can read the reason, so it says nothing about the session.
            if IOPMAssertionCreateWithName(kIOPMAssertPreventUserIdleSystemSleep as CFString, IOPMAssertionLevel(kIOPMAssertionLevelOn),
                                           "A Claude Code session runs a command" as CFString, &new) == kIOReturnSuccess { id = new }
        } else if !on, let old = id {
            IOPMAssertionRelease(old)
            id = nil
        }
        return id != nil
    }
}

/// The Mac's battery, if it has one.
@MainActor
enum Power {
    /// Called whenever macOS says that something about it changed.
    static var changed: (() -> Void)? {
        didSet { _ = listening }
    }

    private static let listening: Void = listen()

    private static func listen() {
        let tell: IOPowerSourceCallbackType = { _ in MainActor.assumeIsolated { Power.changed?() } }
        guard let source = IOPSNotificationCreateRunLoopSource(tell, nil)?.takeRetainedValue() else { return }
        CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
    }

    static func isBatteryLow() -> Bool {
        guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
              let list = IOPSCopyPowerSourcesList(info)?.takeRetainedValue() as? [CFTypeRef] else { return false }
        return list.contains { one in
            let about = IOPSGetPowerSourceDescription(info, one)?.takeUnretainedValue() as? [String: Any]
            return isLow(about ?? [:])
        }
    }

    /// Only the Mac's own battery counts, not that of a UPS.
    static func isLow(_ about: [String: Any]) -> Bool {
        guard about[kIOPSTypeKey] as? String == kIOPSInternalBatteryType,
              about[kIOPSPowerSourceStateKey] as? String == kIOPSBatteryPowerValue,
              let current = (about[kIOPSCurrentCapacityKey] as? NSNumber)?.doubleValue,
              let most = (about[kIOPSMaxCapacityKey] as? NSNumber)?.doubleValue, most > 0
        else { return false }
        return current / most * 100 < Double(Awake.lowBattery)
    }
}
