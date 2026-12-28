import AppKit
import Combine

/// The sessions, as of the last time the plugin wrote them.
@MainActor
final class Model: ObservableObject {
    @Published private(set) var sessions = Snapshot()
    /// The same sessions as the plugin wrote them, for the page.
    @Published private(set) var json = ""
    @Published private(set) var problem = ""
    /// A session's id, and what came of opening it.
    let opened = PassthroughSubject<(sid: String, found: Opener.Found), Never>()
    /// The id of a session that could not be stopped.
    let notStopped = PassthroughSubject<String, Never>()
    /// The id of a session that could not be pinned or unpinned.
    let notPinned = PassthroughSubject<String, Never>()
    let folder: URL
    private var watcher: FolderWatcher?
    private var readAt: Date?
    /// When the plugin last replaced the page, which can be just after the sessions.
    @Published private(set) var pageChangedAt: Date?

    init(_ folder: URL = Snapshot.folder) {
        self.folder = folder
        watcher = FolderWatcher(folder) { [weak self] in
            MainActor.assumeIsolated { self?.load() }
        }
        load()
    }

    /// Other files in the folder change too, so it first checks which one did.
    private func load() {
        let page = modified(folder.appending(path: "index.html"))
        if page != pageChangedAt { pageChangedAt = page }
        guard let changedAt = modified(folder.appending(path: "sessions.json")) else {
            readAt = nil
            sessions = Snapshot()
            json = ""
            problem = "No sessions yet. This needs the Ambertile plugin, and shows them once any session does something."
            return
        }
        guard changedAt != readAt else { return }
        readAt = changedAt
        do {
            let text = try Snapshot.text(folder)
            sessions = try Snapshot.parse(text)
            json = text
            problem = ""
        } catch {
            problem = "Can't read sessions.json. The plugin and this app may be of different versions."
        }
    }

    func hasTab(_ sid: String) -> Bool { sessions.live.contains { $0.sid == sid && $0.hasTab } }

    /// The page sends only an id, and only a session that has a tab is opened.
    @discardableResult
    func open(_ sid: String) async -> Opener.Found {
        var found = Opener.Found.none
        if let session = sessions.live.first(where: { $0.sid == sid && $0.hasTab }) {
            found = await blocking { Opener.open(session) }
        }
        opened.send((sid, found))
        return found
    }

    /// Runs the plugin's own stop command, which leaves a newer process with the same pid alone
    /// and then rebuilds. Only for a session without a terminal, as no other has the command.
    func stop(_ sid: String) {
        guard let command = sessions.left.first(where: { $0.sid == sid })?.stop, !command.isEmpty else {
            notStopped.send(sid)
            return
        }
        Task {
            // A login shell, as an app's own PATH may lack the user's python3.
            _ = await blocking { run("/bin/zsh", ["-lc", command]) }
            // The command's status is the rebuild's, so see whether the session is gone.
            load()
            if sessions.left.contains(where: { $0.sid == sid }) { notStopped.send(sid) }
        }
    }

    /// Pins a session, or unpins it. The plugin saves that on the session and then rebuilds.
    func pin(_ sid: String, _ on: Bool) {
        guard sessions.session(sid) != nil, !sessions.pin.isEmpty else {
            notPinned.send(sid)
            return
        }
        // The id is an argument, so the shell never reads it as code.
        let arguments = ["-lc", sessions.pin + #" "$@""#, "zsh"] + (on ? [] : ["--off"]) + [sid]
        Task {
            _ = await blocking { run("/bin/zsh", arguments) }
            load()
            if let session = sessions.session(sid), session.pinned != on { notPinned.send(sid) }
        }
    }

    /// Changes a setting of the plugin, and returns whether that worked. The plugin saves its own,
    /// as it works without the app too.
    func change(_ setting: String, to value: String) async -> Bool {
        guard !sessions.settings.isEmpty else { return false }
        let command = "\(sessions.settings) --\(setting) \(value)"
        let status = await blocking { run("/bin/zsh", ["-lc", command]).status }
        load()
        return status == 0
    }
}

func modified(_ file: URL) -> Date? {
    (try? FileManager.default.attributesOfItem(atPath: file.path))?[.modificationDate] as? Date
}
