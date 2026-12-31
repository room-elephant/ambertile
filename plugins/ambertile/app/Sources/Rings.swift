import AppKit

/// The limits as rings in the menu bar: five parts for the five hours, seven for the seven days, and the
/// usage credits in one piece. The page draws the same ones in `ring()`.
enum Rings {
    static let side: CGFloat = 18
    private static let between: CGFloat = 4
    private static let thickness: CGFloat = 3
    /// Between two parts, along the middle of the line.
    private static let gap: CGFloat = 1.4

    static func width(_ count: Int) -> CGFloat { CGFloat(count) * (side + between) - between }

    /// In an image whose y axis points down.
    static func draw(_ limits: [Limit], at origin: NSPoint, dark: Bool) {
        var box = NSRect(origin: origin, size: NSSize(width: side, height: side))
        for limit in limits {
            ring(limit, in: box, dark)
            number(limit, in: box, dark)
            box.origin.x += side + between
        }
    }

    private static func ring(_ limit: Limit, in box: NSRect, _ dark: Bool) {
        let radius = (side - thickness) / 2, parts = limit.window?.parts ?? 1
        let turn = 360 / CGFloat(parts), space = parts > 1 ? gap / radius * 180 / .pi : 0
        // How many parts are used, so that the gaps don't count.
        let used = CGFloat(min(limit.percentage ?? 0, 100) / 100) * CGFloat(parts)
        for part in 0..<parts {
            let start = -90 + CGFloat(part) * turn + space / 2, full = min(max(used - CGFloat(part), 0), 1)
            for (share, colour) in [(1, NSColor.gray.withAlphaComponent(dark ? 0.5 : 0.35)), (full, colour(limit, dark))] where share > 0 {
                let line = NSBezierPath()
                line.appendArc(withCenter: NSPoint(x: box.midX, y: box.midY), radius: radius,
                               startAngle: start, endAngle: start + (turn - space) * share)
                line.lineWidth = thickness
                colour.setStroke()
                line.stroke()
            }
        }
    }

    private static func number(_ limit: Limit, in box: NSRect, _ dark: Bool) {
        let ink = (dark ? NSColor.white : .black).withAlphaComponent(limit.hasReset ? 0.5 : 1)
        let font = NSFont.systemFont(ofSize: limit.number.count > 2 ? 5.5 : 7.5, weight: .bold)
        let text = NSAttributedString(string: limit.number, attributes: [.font: font, .foregroundColor: ink])
        // By the height of the digits, as the line also has room for what hangs below.
        text.draw(at: NSPoint(x: box.midX - text.size().width / 2, y: box.midY + font.capHeight / 2 - font.ascender))
    }

    /// The same colours as on the page, with lighter ones for the dark theme. Never amber,
    /// which says that a session needs the user.
    private static func colour(_ limit: Limit, _ dark: Bool) -> NSColor { colour(limit.window, high: limit.isHigh, dark) }

    static func colour(_ window: LimitWindow?, high: Bool, _ dark: Bool) -> NSColor {
        let rgb = if high { dark ? 0xff5a50 : 0xe0281e } else {
            switch window {
            case .fiveHour: dark ? 0x3cc4d4 : 0x1597a5
            case .sevenDay: dark ? 0xab8cf2 : 0x8257cf
            case nil: dark ? 0xa6d65c : 0x6a9a1f
            }
        }
        return NSColor(srgbRed: CGFloat(rgb >> 16) / 255, green: CGFloat(rgb >> 8 & 255) / 255, blue: CGFloat(rgb & 255) / 255, alpha: 1)
    }
}
