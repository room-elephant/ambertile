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
    typealias Window = (number: Int, frame: CGRect)
    private static let log = Logger(subsystem: "com.roomelephant.ambertile", category: "behind")
    private var places: [Place] = []
    /// The app that the user was in.
    private var previous: NSRunningApplication?
    private var watching: AnyCancellable?
    private var held = false
    /// How long it may take to be known. Nothing tells of Cmd-Tab, and a notification mostly takes 30 ms.
    private let wait: Duration
    private var timer: Task<Void, Never>?
    private var activeAt = Date.distantPast
    private var shownAt = Date.distantPast
    private var clickedAt = Date.distantPast

    /// Made as the app starts, to know from then on which app the user is in.
    init(wait: Duration = .milliseconds(100)) {
        self.wait = wait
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
            let all = ours.isEmpty ? [] : Self.onScreen()
            places = Self.places(of: ours, in: all.map(\.number))
            guard !places.isEmpty, !(clicked ?? Self.isClicked()), Self.canHold(places.map(\.window), in: all) else { return }
            held = true
            for place in places { window(place)?.level = NSWindow.Level(NSWindow.Level.normal.rawValue - 1) }
        }
        timer?.cancel()
        timer = Task {
            try? await Task.sleep(for: wait)
            if !Task.isCancelled { letGo() }
        }
    }

    /// Called once it is known that a notification was clicked, even if the windows were let go by then.
    func putBack() {
        clickedAt = Date()
        // An older order is from another time the app became active.
        guard Self.isRecent(activeAt), !Self.isRecent(shownAt) else { return }
        restore()
        for place in places { window(place)?.order(.below, relativeTo: place.above) }
        places = []
    }

    /// Called before the session's tab is opened, as the app before could otherwise come in front of the session's.
    /// macOS can tell of the notification first, so this waits until the app is active and its windows are back.
    func goesToTab() async {
        let end = ContinuousClock.now + wait
        while !Self.isRecent(clickedAt), ContinuousClock.now < end { try? await Task.sleep(for: .milliseconds(5)) }
        clickedAt = .distantPast
        giveBack()
    }

    /// The user is to see a window after all.
    func show() {
        shownAt = Date()
        if held { letGo() }
        places = []
    }

    /// Brings the windows to the front in their own order, as macOS does for Cmd-Tab.
    private func letGo() {
        restore()
        for place in places.reversed() { window(place)?.orderFront(nil) }
        NSApp.keyWindow?.orderFront(nil)
    }

    private func restore() {
        timer?.cancel()
        guard held else { return }
        held = false
        for place in places { window(place)?.level = .normal }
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

    /// Whether nobody sees it when ours go under all others: no window under them may be where they show.
    nonisolated static func canHold(_ ours: [Int], in all: [Window]) -> Bool {
        for (index, own) in all.enumerated() where ours.contains(own.number) {
            var shows = [own.frame]
            for above in all[..<index] { shows = shows.flatMap { cut(above.frame, outOf: $0) } }
            for under in all[(index + 1)...] where !ours.contains(under.number) {
                if shows.contains(where: { !$0.intersection(under.frame).isEmpty }) { return false }
            }
        }
        return true
    }

    /// What is left of a rectangle, in at most four parts.
    private nonisolated static func cut(_ hole: CGRect, outOf whole: CGRect) -> [CGRect] {
        let hole = hole.intersection(whole)
        guard !hole.isEmpty else { return [whole] }
        return [CGRect(x: whole.minX, y: whole.minY, width: whole.width, height: hole.minY - whole.minY),
                CGRect(x: whole.minX, y: hole.maxY, width: whole.width, height: whole.maxY - hole.maxY),
                CGRect(x: whole.minX, y: hole.minY, width: hole.minX - whole.minX, height: hole.height),
                CGRect(x: hole.maxX, y: hole.minY, width: whole.maxX - hole.maxX, height: hole.height)].filter { !$0.isEmpty }
    }

    /// The ordinary windows of all apps, from front to back. This needs no permission.
    private static func onScreen() -> [Window] {
        let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        return (windows ?? []).compactMap { window in
            guard window[kCGWindowLayer as String] as? Int == 0, let number = window[kCGWindowNumber as String] as? Int,
                  let bounds = window[kCGWindowBounds as String] as? NSDictionary,
                  let frame = CGRect(dictionaryRepresentation: bounds) else { return nil }
            return (number, frame)
        }
    }
}
