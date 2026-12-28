import Foundation

/// A session, as the plugin's engine describes it: `session_view` in sessions.py, which has more
/// for the page. What it is doing is decided there. This app only shows it.
struct Session: Decodable, Identifiable {
    let sid, pid, cwd, repo, origin, name, state: String
    let ask, need, failure, stop: String
    let finishedTs: Double
    let pinned: Bool
    /// What its background commands do, and those of their processes that the engine found.
    let commands: [String]
    let processes: [Command]

    var id: String { sid }
    /// Only a live session in an app has a tab to go to. The page decides it alike.
    var hasTab: Bool { state != "ended" && stop.isEmpty && !origin.isEmpty }
}

/// What the plugin writes to sessions.json: `as_data` in sessions.py.
struct Snapshot: Decodable {
    var live: [Session] = []
    var left: [Session] = []
    var ended: [Session] = []
    var keptHours = 0
    var theme = ""
    /// The command that changes one of the plugin's settings, once told which.
    var settings = ""
    /// The command that pins a session, once told which.
    var pin = ""
    /// Claude Code's own folder, for the session that did something last.
    var claudeDir: String?

    static let folder = FileManager.default.homeDirectoryForCurrentUser
        .appending(path: ".claude/ambertile-data")

    static func text(_ folder: URL) throws -> String {
        try String(contentsOf: folder.appending(path: "sessions.json"), encoding: .utf8)
    }

    static func parse(_ text: String) throws -> Snapshot {
        try JSONDecoder().decode(Snapshot.self, from: Data(text.utf8))
    }

    /// The sessions that need the user, for the icon. The order and the rest are the page's job.
    var needsUser: [Session] { live.filter { $0.state == "waiting" || $0.state == "asked" } }
    func session(_ sid: String) -> Session? { (live + left + ended).first { $0.sid == sid } }
    var isRunning: Bool { live.contains { $0.state == "running" } }
}

/// Calls `changed` when a file in a folder is added, replaced or removed.
@MainActor
final class FolderWatcher {
    private let folder: URL
    private let changed: () -> Void
    private var source: DispatchSourceFileSystemObject?

    init(_ folder: URL, changed: @escaping () -> Void) {
        self.folder = folder
        self.changed = changed
        start()
    }

    deinit { source?.cancel() }

    private func start() {
        let fd = open(folder.path, O_EVTONLY)
        guard fd >= 0 else {
            // The plugin makes the folder when a session first does something.
            Task { [weak self] in
                try? await Task.sleep(for: .seconds(5))
                self?.start()
            }
            return
        }
        let source = DispatchSource.makeFileSystemObjectSource(
            fileDescriptor: fd, eventMask: [.write, .delete, .rename], queue: .main)
        source.setEventHandler { [weak self] in
            MainActor.assumeIsolated { self?.handle() }
        }
        source.setCancelHandler { close(fd) }
        source.resume()
        self.source = source
        changed()           // for what changed before the watch began
    }

    private func handle() {
        changed()
        guard let source, !source.data.isDisjoint(with: [.delete, .rename]) else { return }
        source.cancel()
        start()
    }
}

struct ProcessRow {
    let parent: Int
    let tty: String
    let path: String

    /// Every running process, by pid.
    static func all() -> [Int: ProcessRow] {
        // Without a language, `ps` writes an app's name in its own way unless it is plain ASCII.
        let out = run("/usr/bin/env", ["LC_ALL=en_US.UTF-8", "/bin/ps", "-axo", "pid=,ppid=,tty=,comm="]).output
        var rows: [Int: ProcessRow] = [:]
        for line in out.split(separator: "\n") {
            let parts = line.split(separator: " ", maxSplits: 3, omittingEmptySubsequences: true)
            guard parts.count == 4, let pid = Int(parts[0]), let parent = Int(parts[1]) else { continue }
            rows[pid] = ProcessRow(parent: parent, tty: String(parts[2]),
                                   path: parts[3].trimmingCharacters(in: .whitespaces))
        }
        return rows
    }
}

/// What came of running a program.
struct Finished {
    /// Nil if it couldn't be started, or was stopped as it took too long.
    var status: Int32?
    var output = ""
}

/// Runs a program and returns its output. It blocks, so call it off the main thread.
///
/// The output goes to a file, not a pipe. A pipe only ends once every program that has it is gone, and a
/// login shell can start some that stay.
@discardableResult
func run(_ path: String, _ arguments: [String], timeout: TimeInterval = 15) -> Finished {
    let file = FileManager.default.temporaryDirectory.appending(path: "ambertile-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: file) }
    guard FileManager.default.createFile(atPath: file.path, contents: nil, attributes: [.posixPermissions: 0o600]),
          let output = try? FileHandle(forWritingTo: file) else { return Finished() }
    defer { try? output.close() }
    let process = Process(), ended = DispatchSemaphore(value: 0)
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = arguments
    process.standardInput = FileHandle.nullDevice
    process.standardOutput = output
    process.standardError = FileHandle.nullDevice
    process.terminationHandler = { _ in ended.signal() }
    do { try process.run() } catch { return Finished() }
    guard ended.wait(timeout: .now() + timeout) == .success else {
        // With what it started, as a shell can wait for a program that hangs. It leads a group of its own.
        let pid = process.processIdentifier
        kill(getpgid(pid) == pid ? -pid : pid, SIGKILL)
        _ = ended.wait(timeout: .now() + 1)
        return Finished()
    }
    return Finished(status: process.terminationStatus,
                    output: (try? String(decoding: Data(contentsOf: file), as: UTF8.self)) ?? "")
}

/// Does work that blocks on a thread of its own. Swift's shared ones are few, and must not wait.
func blocking<T: Sendable>(_ work: @escaping @Sendable () -> T) async -> T {
    await withCheckedContinuation { continuation in
        DispatchQueue.global(qos: .userInitiated).async { continuation.resume(returning: work()) }
    }
}
