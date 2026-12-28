import AppKit
import Combine
import os

/// Keeps the app's windows where they are when a notification is clicked. macOS makes the app active for that,
/// which brings an open window to the front, before it tells the app why. So a window that is behind others
/// is held under them until that is known.
@MainActor
final class Behind {
    static let shared = Behind()
    typealias Place = (window: Int, above: Int)
    private static let log = Logger(subsystem: "com.roomelephant.ambertile", category: "behind")
    private var places: [Place] = []
    /// The app that the user was in.
    private var previous: NSRunningApplication?
    private var watching: AnyCancellable?
    private var held = false
    private var timer: Task<Void, Never>?
    private var activeAt = Date.distantPast
    private var shownAt = Date.distantPast
    private var tabAt = Date.distantPast

    /// Made as the app starts, to know from then on which app the user is in.
    init() {
        let workspace = NSWorkspace.shared
        previous = workspace.frontmostApplication.flatMap { $0 == .current ? nil : $0 }
        watching = workspace.notificationCenter.publisher(for: NSWorkspace.didActivateApplicationNotification)
            .compactMap { $0.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication }
            .filter { $0 != .current }
            .sink { [weak self] in self?.previous = $0 }
    }

    /// Called as the app becomes active, while its windows are still where they were.
    func hold(clicked: Bool? = nil) {
        // Showing a window can itself make the app active.
        guard !Self.isRecent(shownAt) else { return }
        activeAt = Date()
        // Windows that are still held aren't where they were, so their places stay as saved.
        if !held {
            let ours = NSApp.windows.filter { $0.styleMask.contains(.titled) && $0.isVisible }.map(\.windowNumber)
            places = ours.isEmpty ? [] : Self.places(of: ours, in: Self.onScreen())
            guard !places.isEmpty, !(clicked ?? Self.isClicked()) else { return }
            held = true
            for place in places { window(place)?.level = NSWindow.Level(NSWindow.Level.normal.rawValue - 1) }
        }
        // Nothing tells of Cmd-Tab. A notification is known within 30 ms or so.
        timer?.cancel()
        timer = Task {
            try? await Task.sleep(for: .milliseconds(100))
            if !Task.isCancelled { letGo() }
        }
    }

    /// Called once it is known that a notification was clicked.
    func putBack() {
        // An older order is from another time the app became active.
        guard Self.isRecent(activeAt), !Self.isRecent(shownAt) else { return }
        restore()
        if Self.isRecent(tabAt) { giveBack() }
    }

    /// The clicked notification goes to a session's tab. macOS can tell this before or after the rest.
    func goesToTab() {
        tabAt = Date()
        if !held { giveBack() }
    }

    /// The user is to see a window after all.
    func show() {
        shownAt = Date()
        if held { letGo() }
    }

    /// Brings only the window to the front that macOS would have.
    private func letGo() {
        restore()
        NSApp.keyWindow?.orderFront(nil)
    }

    private func restore() {
        timer?.cancel()
        held = false
        for place in places {
            window(place)?.level = .normal
            window(place)?.order(.below, relativeTo: place.above)
        }
        places = []
    }

    /// The app that the user was in gets the keyboard back, as finding a tab can take a second.
    private func giveBack() {
        guard NSApp.isActive, Self.isRecent(activeAt), let previous else { return }
        NSApp.yieldActivation(to: previous)
        if !previous.activate(from: .current) { Self.log.notice("The app before didn't get the keyboard back") }
    }

    private func window(_ place: Place) -> NSWindow? { NSApp.window(withWindowNumber: place.window) }

    private static func isRecent(_ date: Date) -> Bool { Date().timeIntervalSince(date) < 1 }

    /// Whether the pointer is on one of the app's own windows, and not on a notification above it. The mouse button
    /// can't tell, as it may be up again by now.
    private static func isClicked() -> Bool {
        NSApp.window(withWindowNumber: NSWindow.windowNumber(at: NSEvent.mouseLocation, belowWindowWithWindowNumber: 0)) != nil
    }

    /// Which window is right above each of ours, from front to back. The frontmost of all has none and stays there.
    nonisolated static func places(of ours: [Int], in all: [Int]) -> [Place] {
        zip(all.dropFirst(), all).filter { ours.contains($0.0) }.map { (window: $0.0, above: $0.1) }
    }

    /// The ordinary windows of all apps, from front to back. Their numbers need no permission.
    private static func onScreen() -> [Int] {
        let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        return (windows ?? []).filter { $0[kCGWindowLayer as String] as? Int == 0 }
            .compactMap { $0[kCGWindowNumber as String] as? Int }
    }
}
