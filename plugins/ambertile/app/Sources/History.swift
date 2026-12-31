import AppKit
import SwiftUI

/// What the bridge once heard about the 7-day limit: a line of its history.
struct Reading: Equatable, Sendable {
    let at: Date
    let percentage: Double
    let resetsAt: Date
    /// It may be from a much older reply.
    var isUnsure = false

    /// A line that can't be read is left out, as a full disk can cut one short.
    static func parse(_ data: Data) -> [Reading] {
        data.split(separator: UInt8(ascii: "\n")).compactMap { line in
            guard let root = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                  let entry = root[LimitWindow.sevenDay.rawValue] as? [String: Any], let at = Observation.number(root["at"]),
                  let resetsAt = Observation.number(entry["resets_at"]),
                  let percentage = Observation.number(entry["used_percentage"]), percentage >= 0 else { return nil }
            return Reading(at: Date(timeIntervalSince1970: at), percentage: min(percentage, 100),
                           resetsAt: Date(timeIntervalSince1970: resetsAt), isUnsure: root["unsure"] != nil)
        }
    }
}

/// One window of the 7-day limit.
struct Week: Equatable, Sendable, Identifiable {
    let start: Date
    let end: Date
    /// The most that was heard, or in the current week what counts now: Anthropic can reset it early.
    var used = 0.0
    /// How much was added on each of its days, or nil for one that is still to come or wasn't recorded.
    var days: [Double?] = Array(repeating: nil, count: 7)
    var reachedAt: Date?
    /// The last time that Anthropic reset it before its end, and how much was used until then.
    var early: Early?
    /// When the history starts, if that is on a later day of this week.
    var recordedFrom: Date?
    var isNow = false

    struct Early: Equatable, Sendable {
        let at: Date
        let used: Double
    }

    var id: Date { end }
    var isHigh: Bool { used >= Limit.high }

    static func all(_ readings: [Reading], now: Date, calendar: Calendar = .current) -> [Week] {
        let length = LimitWindow.sevenDay.length
        // A corrupt date would make a week that never was.
        let sound = readings.filter {
            $0.resetsAt.timeIntervalSince(now) < 30 * 86_400 && $0.at >= $0.resetsAt - length - 60 && $0.at <= min(now, $0.resetsAt) + 60
        }
        var groups: [[Reading]] = []
        for reading in sound.sorted(by: { $0.resetsAt < $1.resetsAt }) {
            // Claude Code's times for the same window differ by some seconds.
            if let last = groups.last?.last, reading.resetsAt.timeIntervalSince(last.resetsAt) <= 60 {
                groups[groups.count - 1].append(reading)
            } else {
                groups.append([reading])
            }
        }
        return groups.enumerated().map { index, group in
            week(group.sorted { $0.at < $1.at }, isFirst: index == 0, now: now, calendar: calendar)
        }
    }

    /// `readings` are of one window, oldest first.
    private static func week(_ readings: [Reading], isFirst: Bool, now: Date, calendar: Calendar) -> Week {
        let end = readings.last!.resetsAt
        // By the calendar, as a day has 23 or 25 hours when the clock changes.
        let starts = (0..<7).map { calendar.date(byAdding: .day, value: $0 - 7, to: end)! }
        func day(_ date: Date) -> Int { max(starts.lastIndex { $0 <= date } ?? 0, 0) }
        var week = Week(start: starts[0], end: end, isNow: end > now)
        var rest = readings[...]
        var level = 0.0
        let sure = readings.firstIndex { !$0.isUnsure } ?? readings.count - 1
        let first = day(readings[sure].at)
        if isFirst, first > 0 {
            // What was used before it can't be told apart by day.
            week.recordedFrom = readings[sure].at
            level = readings[...sure].map(\.percentage).max()!
            rest = readings[(sure + 1)...]
        }
        week.used = level
        // The clock can have been set back since the last reading.
        let last = week.isNow ? max(day(now), day(readings.last!.at)) : 6
        for n in (week.recordedFrom == nil ? 0 : first)...last { week.days[n] = 0 }
        for (index, reading) in zip(rest.indices, rest) {
            var added = reading.percentage - level
            if added < 0 {
                // A session can say a little less than another did, even much later. An early reset takes away more,
                // and the next reading is low too.
                func isLow(_ reading: Reading) -> Bool { level - reading.percentage > Observation.late.points }
                guard !reading.isUnsure, isLow(reading), rest[(index + 1)...].first(where: { !$0.isUnsure }).map(isLow) ?? true
                else { continue }
                week.early = Early(at: reading.at, used: level)
                added = reading.percentage
            }
            week.days[day(reading.at)]! += added
            level = reading.percentage
            week.used = max(week.used, level)
        }
        week.reachedAt = readings.first { $0.percentage >= 100 }?.at
        if week.isNow { week.used = level }
        return week
    }

    // MARK: Its words

    func name(calendar: Calendar = .current, locale: Locale = .autoupdatingCurrent) -> String {
        if calendar.component(.year, from: start) != calendar.component(.year, from: end) {
            // An interval would name both years, which there is no room for.
            let style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone).month(.abbreviated).day()
            return "\(start.formatted(style)) – \(end.formatted(style))"
        }
        return (start..<end).formatted(Date.IntervalFormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone)
            .month(.abbreviated).day())
    }

    func about(now: Date, calendar: Calendar = .current, locale: Locale = .autoupdatingCurrent) -> String {
        func text(_ date: Date) -> String { Times.text(date, now: now, calendar: calendar, locale: locale) }
        var parts: [String] = []
        if let reachedAt {
            parts.append("Limit reached \(text(reachedAt)).")
        } else if isNow {
            parts.append("\(Int(used))% used so far.")
        } else if recordedFrom != nil {
            parts.append("\(Int(used))% used, as far as it was recorded.")
        } else {
            parts.append("\(Int(used))% used, \(100 - Int(used))% left when it reset.")
        }
        if let early { parts.append("Anthropic reset it early, \(text(early.at)), at \(Int(early.used))%.") }
        if isNow { parts.append("Resets \(text(end)).") }
        if let recordedFrom { parts.append("Recorded from \(text(recordedFrom)).") }
        return parts.joined(separator: " ")
    }

    func dayName(_ day: Int, calendar: Calendar = .current, locale: Locale = .autoupdatingCurrent) -> String {
        let date = calendar.date(byAdding: .day, value: day, to: start)!
        let style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone)
        return "\(date.formatted(style.weekday(.abbreviated))) \(calendar.component(.day, from: date))"
    }
}

/// The window with how much was used in each week.
@MainActor
final class HistoryWindow: NSObject, NSWindowDelegate {
    private let usage: Usage
    private(set) var window: NSWindow?

    init(_ usage: Usage) { self.usage = usage }

    @objc func open() {
        if window == nil {
            let content = NSHostingController(rootView: HistoryView(usage: usage))
            content.sizingOptions = .preferredContentSize
            let window = NSWindow(contentViewController: content)
            window.title = "Usage History"
            window.styleMask = [.titled, .closable, .miniaturizable]
            window.backgroundColor = .page
            window.isReleasedWhenClosed = false
            window.delegate = self
            window.center()
            self.window = window
        }
        NSApp.bringToFront(window!)
    }

    func windowWillClose(_ notification: Notification) {
        window = nil
        NSApp.windowCloses(notification)
    }
}

struct HistoryView: View {
    /// What has to change for the history to be read again.
    private struct Stamp: Equatable {
        let limits: [Limit]
        let hasHistory: Bool
    }

    @ObservedObject var usage: Usage
    /// Nil until it is read.
    @State private var weeks: [Week]?
    @State private var picked: Date?

    var body: some View {
        VStack(spacing: 12) {
            if let weeks, let shown = Self.shown(weeks, picked) {
                Card {
                    WeekBars(weeks: weeks, shown: shown) { picked = $0.id }
                }
                Card { WeekDays(week: shown) }
            } else {
                Text(weeks == nil ? "" : usage.noHistory)
                    .foregroundStyle(.secondary).frame(maxWidth: .infinity, minHeight: 200)
            }
        }
        .padding(20)
        .frame(width: 680)
        .fixedSize(horizontal: false, vertical: true)
        .background(Color(nsColor: .page))
        .task(id: Stamp(limits: usage.limits, hasHistory: usage.hasHistory)) {
            let read = await usage.weeks()
            // Reading goes on when this is cancelled, and can end after a newer one.
            if !Task.isCancelled { weeks = read }
        }
    }

    /// The one that was clicked, or else the last full week, as this one has only begun.
    static func shown(_ weeks: [Week], _ picked: Date?) -> Week? {
        // Its end can move by some seconds with a new reply.
        weeks.first { week in picked.map { abs($0.timeIntervalSince(week.end)) <= 60 } ?? false } ?? weeks.last { !$0.isNow } ?? weeks.last
    }
}

private struct Card<Content: View>: View {
    @Environment(\.colorScheme) private var scheme
    @ViewBuilder let content: Content

    var body: some View {
        content
            .padding(.horizontal, 20).padding(.vertical, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(scheme == .dark ? Color(red: 0.165, green: 0.165, blue: 0.18) : .white, in: .rect(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.primary.opacity(0.18), lineWidth: 0.5) }
    }
}

private struct WeekBars: View {
    @Environment(\.colorScheme) private var scheme
    let weeks: [Week]
    let shown: Week
    let pick: (Week) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text("7-day limit, week by week").font(.system(size: 15, weight: .bold))
                Spacer()
                if weeks.count > 1 { Text("Click a week to see its days").font(.system(size: 12)).foregroundStyle(.secondary) }
            }
            ScrollView(.horizontal) {
                HStack(spacing: 6) { ForEach(weeks) { bar($0) } }
            }
            .defaultScrollAnchor(weeks.count > 6 ? .trailing : .leading)
            .scrollIndicators(weeks.count > 6 ? .automatic : .never)
        }
    }

    private func note(_ week: Week) -> String {
        if week.isNow { return "so far" }
        return week.recordedFrom == nil ? " " : "in part"
    }

    private func bar(_ week: Week) -> some View {
        Button { pick(week) } label: {
            VStack(spacing: 0) {
                Text("\(Int(week.used))%").font(.system(size: 13, weight: .semibold)).monospacedDigit()
                ZStack(alignment: .bottom) {
                    Rectangle().fill(.gray.opacity(scheme == .dark ? 0.3 : 0.18))
                    Rectangle().fill(Color(nsColor: Rings.colour(.sevenDay, high: week.isHigh, scheme == .dark)))
                        .frame(height: 130 * week.used / 100)
                }
                .frame(width: 36, height: 130).clipShape(.rect(cornerRadius: 6))
                .padding(.top, 4).padding(.bottom, 6)
                Text(week.name()).font(.system(size: 12)).lineLimit(1).minimumScaleFactor(0.8).frame(height: 16)
                Text(note(week)).font(.system(size: 11)).foregroundStyle(.secondary)
            }
            .padding(.vertical, 6).padding(.horizontal, 3)
            .frame(width: 94)
            .background(week == shown ? AnyShapeStyle(.primary.opacity(scheme == .dark ? 0.11 : 0.07)) : AnyShapeStyle(.clear), in: .rect(cornerRadius: 8))
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(week.name()), \(Int(week.used))% used\(week.isNow ? " so far" : "")")
        .accessibilityAddTraits(week == shown ? .isSelected : [])
    }
}

private struct WeekDays: View {
    @Environment(\.colorScheme) private var scheme
    let week: Week

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(week.name()).font(.system(size: 15, weight: .bold))
            Text(week.about(now: Date())).font(.system(size: 13)).foregroundStyle(.secondary).padding(.top, 2).padding(.bottom, 12)
            VStack(spacing: 6) { ForEach(0..<7, id: \.self) { row($0) } }
        }
    }

    /// The longest bar is the day with the most, but at least a quarter of the limit, so that a quiet week looks quiet.
    private var scale: Double { max(25, week.days.compactMap { $0 }.max() ?? 0) }

    private func row(_ day: Int) -> some View {
        HStack(spacing: 12) {
            Text(week.dayName(day)).foregroundStyle(.secondary).frame(width: 64, alignment: .leading)
            GeometryReader { space in
                Capsule().fill(.gray.opacity(scheme == .dark ? 0.3 : 0.18))
                Capsule().fill(Color(nsColor: Rings.colour(.sevenDay, high: false, scheme == .dark)))
                    .frame(width: space.size.width * (week.days[day] ?? 0) / scale)
            }
            .frame(height: 10)
            Text(week.days[day].map { "\(Int($0.rounded()))%" } ?? "–").fontWeight(.semibold).monospacedDigit()
                .frame(width: 40, alignment: .trailing)
        }
        .font(.system(size: 13))
        .accessibilityElement(children: .combine)
    }
}
