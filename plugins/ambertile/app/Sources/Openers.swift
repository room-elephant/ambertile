import AppKit
import os

/// Shows the window or tab a session runs in. Add a case in `open` to support another app.
enum Opener {
    /// What was brought to the front. The page knows these words.
    enum Found: String {
        case tab, app, none
        /// Only the app, as macOS doesn't let this one look for the tab.
        case denied
    }

    /// Blocks, so call it off the main thread.
    static func open(_ session: Session) -> Found {
        let processes = ProcessRow.all()
        var ancestors: [Int] = []
        let own = Int(session.pid) ?? 0
        var pid = own
        while let row = processes[pid], pid > 1, !ancestors.contains(pid) {
            ancestors.append(pid)
            pid = row.parent
        }
        guard let app = runningApp(session, ancestors.compactMap { processes[$0]?.path }),
              let bundle = app.bundleURL, let id = app.bundleIdentifier else { return .none }

        let result: String      // "selected", or why not
        switch id {
        case "com.googlecode.iterm2":
            result = selectITermTab(tty: processes[own]?.tty ?? "")
        case "com.apple.Terminal":
            result = selectTerminalTab(tty: processes[own]?.tty ?? "")
        case "com.mitchellh.ghostty":
            result = selectGhosttyTab(tty: processes[own]?.tty ?? "")
        case "com.microsoft.VSCode":
            return openVSCodeWindow(session.cwd, bundle)
        case "com.anthropic.claudefordesktop":
            return openClaudeSession(session.sid, bundle)
        case _ where id.hasPrefix("com.jetbrains.") || id == "com.google.android.studio":
            result = selectJetBrainsTab(ancestors, bundle)
        default:
            result = "no tab support for \(id)"
        }
        // Last, so the right tab is already showing. It also runs when no tab was found.
        return shown(result, [], bundle)
    }

    private static func shown(_ result: String, _ urls: [URL], _ bundle: URL) -> Found {
        if result != "selected" { log.notice("No tab: \(result, privacy: .public)") }
        guard show(urls, bundle) else { return .none }
        return result == "selected" ? .tab : result == "denied" ? .denied : .app
    }

    private static let log = Logger(subsystem: "com.roomelephant.ambertile", category: "open")

    /// The outermost app among the session's parents, as helpers are apps too. iTerm's
    /// sessions belong to a server outside its bundle, so the recorded name is the fallback.
    private static func runningApp(_ session: Session, _ paths: [String]) -> NSRunningApplication? {
        let running = NSWorkspace.shared.runningApplications
        for path in paths.reversed() {
            guard let end = path.range(of: ".app/") else { continue }
            let bundle = String(path[..<end.lowerBound]) + ".app"
            if let app = running.first(where: { $0.bundleURL?.path == bundle }) { return app }
        }
        return running.first { $0.bundleURL?.deletingPathExtension().lastPathComponent == session.origin }
    }

    // MARK: JetBrains

    private static func selectJetBrainsTab(_ ancestors: [Int], _ bundle: URL) -> String {
        guard let executable = Bundle(url: bundle)?.executablePath,
              let source = Bundle.main.url(forResource: "select-tab", withExtension: "groovy"),
              let template = try? String(contentsOf: source, encoding: .utf8) else { return "files missing" }
        let folder = FileManager.default.temporaryDirectory.appending(path: "ambertile-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: folder) }
        let script = folder.appending(path: "select-tab.groovy")
        let answer = folder.appending(path: "result")
        let pids = ancestors.map { "\($0)L" }.joined(separator: ", ")
        let quoted = answer.path.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "'", with: "\\'")
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try template.replacingOccurrences(of: "@PIDS@", with: pids)
                .replacingOccurrences(of: "@RESULT@", with: quoted)
                .write(to: script, atomically: true, encoding: .utf8)
        } catch { return error.localizedDescription }

        // The IDE is running, so this hands the script over to it and exits.
        run(executable, ["ideScript", script.path])
        // The script's last step runs on the IDE's UI thread, which may come after the exit.
        let deadline = Date().addingTimeInterval(3)
        while Date() < deadline {
            if let text = try? String(contentsOf: answer, encoding: .utf8), text.hasSuffix("\n") {
                return text.trimmingCharacters(in: .newlines)
            }
            Thread.sleep(forTimeInterval: 0.02)
        }
        return "the IDE didn't answer"
    }

    // MARK: Terminals

    /// Each gets the terminal's device, and says "selected", "denied" or why not.
    private static func selectTab(of app: String, tty: String, _ search: String) -> String {
        guard tty.wholeMatch(of: #/ttys\d+/#) != nil else { return "no terminal" }
        // In a process of its own: AppleScript may only run on the main thread, and would block it. The
        // time limit leaves room for macOS to ask the user for permission.
        let script = """
            on run argv
                set device to item 1 of argv
                try
                    with timeout of 30 seconds
                        tell application id "\(app)"
            \(search)
                        end tell
                    end timeout
                on error message number code
                    if code is -1743 then return "denied"
                    return "AppleScript: " & message
                end try
                return "no tab has this session"
            end run
            """
        let answer = run("/usr/bin/osascript", ["-e", script, "/dev/" + tty], timeout: 35)
        return answer.status == 0 ? answer.output.trimmingCharacters(in: .newlines) : "AppleScript failed"
    }

    private static func selectITermTab(tty: String) -> String {
        selectTab(of: "com.googlecode.iterm2", tty: tty, """
            repeat with w in windows
                repeat with t in tabs of w
                    repeat with s in sessions of t
                        if tty of s is device then
                            select w
                            select t
                            select s
                            return "selected"
                        end if
                    end repeat
                end repeat
            end repeat
            """)
    }

    private static func selectTerminalTab(tty: String) -> String {
        selectTab(of: "com.apple.Terminal", tty: tty, """
            repeat with w in windows
                repeat with t in tabs of w
                    if tty of t is device then
                        set selected of t to true
                        set index of w to 1
                        return "selected"
                    end if
                end repeat
            end repeat
            """)
    }

    /// Needs Ghostty 1.4, as older ones don't tell a terminal's device. A split behind a zoomed one can't
    /// get the focus, and Ghostty doesn't say so. So the tab is selected first, and the zoom undone if the
    /// focus stays elsewhere. It can arrive late, and undoing a zoom that isn't there would make one.
    private static func selectGhosttyTab(tty: String) -> String {
        selectTab(of: "com.mitchellh.ghostty", tty: tty, """
            repeat with w in windows
                repeat with b in tabs of w
                    repeat with t in terminals of b
                        if tty of t is device then
                            -- By id, as selecting a tab changes the order of the windows.
                            set found to terminal id (id of t as text)
                            set itsTab to tab id (id of b as text) of window id (id of w as text)
                            select tab itsTab
                            focus found
                            repeat 10 times
                                if id of focused terminal of itsTab is id of found then return "selected"
                                delay 0.05
                            end repeat
                            perform action "toggle_split_zoom" on (focused terminal of itsTab)
                            delay 0.1
                            focus found
                            return "selected"
                        end if
                    end repeat
                end repeat
            end repeat
            -- One that no window lists.
            repeat with t in terminals
                if tty of t is device then
                    focus t
                    return "selected"
                end if
            end repeat
            """)
    }

    // MARK: VS Code

    /// Opening a folder that a window already has shows that window. Any other folder would
    /// open a new one, so look for the window the session's folder is in.
    private static func openVSCodeWindow(_ cwd: String, _ bundle: URL) -> Found {
        struct Storage: Decodable {
            struct Window: Decodable { let folder: String? }
            struct State: Decodable { let openedWindows: [Window]?; let lastActiveWindow: Window? }
            let windowsState: State
        }
        let file = FileManager.default.homeDirectoryForCurrentUser
            .appending(path: "Library/Application Support/Code/User/globalStorage/storage.json")
        let state = (try? JSONDecoder().decode(Storage.self, from: Data(contentsOf: file)))?.windowsState
        let windows = (state?.openedWindows ?? []) + [state?.lastActiveWindow].compactMap { $0 }
        let folder = windows.compactMap { $0.folder.flatMap(URL.init(string:)) }
            .filter { $0.isFileURL && (cwd + "/").hasPrefix($0.path + "/") }
            .max { $0.path.count < $1.path.count }
        guard let folder else { return shown("no window has \(cwd)", [], bundle) }
        return shown("selected", [folder], bundle)
    }

    // MARK: Claude

    /// The link the app's own Dock menu uses to go to a session. Not `claude://resume`, which
    /// imports a copy. The app has ids of its own, saved beside the id Claude Code reports.
    private static func openClaudeSession(_ sid: String, _ bundle: URL) -> Found {
        struct Saved: Decodable {
            let sessionId: String
            let cliSessionId: String?
            let lastActivityAt: Double?
        }
        let folder = FileManager.default.homeDirectoryForCurrentUser
            .appending(path: "Library/Application Support/Claude/claude-code-sessions")
        let files = FileManager.default.enumerator(at: folder, includingPropertiesForKeys: nil)?
            .compactMap { $0 as? URL } ?? []
        let saved = files.filter { $0.pathExtension == "json" && $0.lastPathComponent.hasPrefix("local_") }
            .compactMap { try? JSONDecoder().decode(Saved.self, from: Data(contentsOf: $0)) }
            .filter { $0.cliSessionId == sid }
            .max { ($0.lastActivityAt ?? 0) < ($1.lastActivityAt ?? 0) }
        var link = URLComponents(string: "claude://code/continue")!
        link.queryItems = [URLQueryItem(name: "session", value: saved?.sessionId)]
        guard saved != nil, let url = link.url else { return shown("the app has no such session", [], bundle) }
        return shown("selected", [url], bundle)
    }

    // MARK: -

    /// Brings an app to the front, with the given folders or links if any. Returns whether it did.
    private static func show(_ urls: [URL], _ bundle: URL) -> Bool {
        let done = DispatchSemaphore(value: 0), failed = OSAllocatedUnfairLock(initialState: false)
        let finish: @Sendable (NSRunningApplication?, Error?) -> Void = { _, error in
            if let error {
                log.error("\(error.localizedDescription, privacy: .public)")
                failed.withLock { $0 = true }
            }
            done.signal()
        }
        let configuration = NSWorkspace.OpenConfiguration()
        if urls.isEmpty {
            NSWorkspace.shared.openApplication(at: bundle, configuration: configuration, completionHandler: finish)
        } else {
            NSWorkspace.shared.open(urls, withApplicationAt: bundle, configuration: configuration, completionHandler: finish)
        }
        return done.wait(timeout: .now() + 10) == .success && !failed.withLock { $0 }
    }
}
