import AppKit

/// Keeps the app's windows where they are when a notification is clicked. macOS makes the app active for that,
/// which brings an open window to the front, before it tells the app why. So a window that is behind others
/// is held under them until that is known.
@MainActor
final class Behind {
    static let shared = Behind()
    typealias Place = (window: Int, above: Int)
    private var places: [Place] = []
    /// The app that the user was in.
    private var previous: NSRunningApplication?
    private var held = false
    private var savedAt = Date.distantPast
    private var shownAt = Date.distantPast

    /// Called as the app becomes active, while its windows are still where they were.
    func hold() {
        // Showing a window can itself make the app active.
        guard Date().timeIntervalSince(shownAt) > 1 else { return }
        let ours = NSApp.windows.filter { $0.styleMask.contains(.titled) && $0.isVisible }.map(\.windowNumber)
        let all = Self.onScreen()
        places = Self.places(of: ours, in: all.map(\.window))
        previous = all.first { $0.pid != getpid() }.flatMap { NSRunningApplication(processIdentifier: $0.pid) }
        savedAt = Date()
        // With the mouse button down, the user is clicking the window itself.
        guard !places.isEmpty, NSEvent.pressedMouseButtons == 0 else { return }
        held = true
        for place in places { window(place)?.level = NSWindow.Level(NSWindow.Level.normal.rawValue - 1) }
        // Nothing tells of Cmd-Tab. A notification is known within 30 ms or so.
        Task {
            try? await Task.sleep(for: .milliseconds(100))
            if held { letGo() }
        }
    }

    /// Called once it is known that a notification was clicked. Gives the keyboard back to the app that had it,
    /// as finding the session's tab can take a second.
    func putBack() {
        // An older order is from another time the app became active.
        guard Date().timeIntervalSince(savedAt) < 1, Date().timeIntervalSince(shownAt) > 1 else { return }
        held = false
        for place in places {
            window(place)?.level = .normal
            window(place)?.order(.below, relativeTo: place.above)
        }
        places = []
        previous?.activate(from: .current)
    }

    /// The user is to see a window after all.
    func show() {
        shownAt = Date()
        if held { letGo() }
    }

    private func letGo() {
        held = false
        for place in places.reversed() {
            window(place)?.level = .normal
            window(place)?.orderFront(nil)
        }
        NSApp.keyWindow?.orderFront(nil)
    }

    private func window(_ place: Place) -> NSWindow? { NSApp.window(withWindowNumber: place.window) }

    /// Which window is right above each of ours, from front to back. The frontmost of all has none and stays there.
    nonisolated static func places(of ours: [Int], in all: [Int]) -> [Place] {
        zip(all.dropFirst(), all).filter { ours.contains($0.0) }.map { (window: $0.0, above: $0.1) }
    }

    /// The ordinary windows of all apps, from front to back. Neither number needs a permission.
    private static func onScreen() -> [(window: Int, pid: pid_t)] {
        let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        return (windows ?? []).filter { $0[kCGWindowLayer as String] as? Int == 0 }.compactMap {
            guard let window = $0[kCGWindowNumber as String] as? Int, let pid = $0[kCGWindowOwnerPID as String] as? Int else { return nil }
            return (window, pid_t(pid))
        }
    }
}
