import AppKit

/// The menu bar icon: the page's shapes, with how many sessions need the user.
enum Icon {
    enum Look: Equatable {
        case waiting(Int)       // solid amber: a session can't go on without the user
        case asked(Int)         // only an outline, as they have finished their turn
        case running
        case still              // faded
    }

    static func look(_ sessions: Snapshot) -> Look {
        let count = sessions.needsUser.count
        if count > 0 { return sessions.needsUser.contains { $0.state == "waiting" } ? .waiting(count) : .asked(count) }
        return sessions.isRunning ? .running : .still
    }

    private static let amber = NSColor(srgbRed: 1, green: 0.745, blue: 0.102, alpha: 1)
    private static let onAmber = NSColor(srgbRed: 0.09, green: 0.09, blue: 0.102, alpha: 1)
    private static let amberEdge = NSColor(srgbRed: 0.659, green: 0.455, blue: 0, alpha: 1)

    /// The mark, with the number in its badge unless the user turned that off, then the cup, and then the limits.
    /// The cup is full while the Mac is kept awake, and empty while a session would but none does.
    static func image(_ look: Look, number: Bool = true, limits: [Limit] = [], cup: Bool? = nil) -> NSImage {
        let font = NSFont.systemFont(ofSize: 13, weight: .bold)
        let count: Int? = switch look { case .waiting(let count), .asked(let count): count; case .running, .still: nil }
        let text = (number ? count.map { "\($0)" } ?? "" : "") as NSString
        let size = text.size(withAttributes: [.font: font])
        let mark = count == nil ? 16 : 7 + 14 + (text.length > 0 ? 5 + ceil(size.width) : 0) + 7
        let end = mark + (cup == nil ? 0 : 3 + cupSide)
        let width = end + (limits.isEmpty ? 0 : 6 + Rings.width(limits.count))
        // Only one colour, so macOS can choose it for the menu bar.
        let isTemplate = count == nil && limits.isEmpty
        // Drawn again for each appearance, as a menu bar can be dark in the light theme.
        let image = NSImage(size: NSSize(width: width, height: 20), flipped: true) { _ in
            let dark = !isTemplate && NSAppearance.currentDrawing().isDark
            let coloured: NSColor = dark ? .white : onAmber
            let plain: NSColor = isTemplate ? .black : coloured
            var ink = plain
            let badge = NSRect(x: 0, y: 0, width: mark, height: 20)
            switch look {
            case .waiting:
                ink = onAmber
                amber.setFill()
                NSBezierPath(roundedRect: badge, xRadius: 6, yRadius: 6).fill()
            case .asked:
                (dark ? amber : amberEdge).setStroke()
                let edge = NSBezierPath(roundedRect: badge.insetBy(dx: 0.75, dy: 0.75), xRadius: 5.25, yRadius: 5.25)
                edge.lineWidth = 1.5
                edge.stroke()
            case .running: break
            case .still: ink = ink.withAlphaComponent(0.45)
            }
            ink.setFill()
            Self.mark(count == nil ? NSPoint(x: 0, y: 2) : NSPoint(x: 7, y: 3), count == nil ? 16 : 14).forEach { $0.fill() }
            text.draw(at: NSPoint(x: 26, y: (20 - size.height) / 2), withAttributes: [.font: font, .foregroundColor: ink])
            Rings.draw(limits, at: NSPoint(x: end + 6, y: 1), dark: dark)
            // Never amber, nor faded: it says nothing about the user being needed.
            if let cup { Self.cup(cup, at: NSPoint(x: mark + 3, y: 2), plain) }
            return true
        }
        image.isTemplate = isTemplate
        return image
    }

    private static let cupSide: CGFloat = 15

    /// The page's `cup-icon`, which is drawn in a square of 12.
    private static func cup(_ isFull: Bool, at origin: NSPoint, _ ink: NSColor) {
        let body = NSBezierPath(), lines = NSBezierPath()
        func p(_ x: CGFloat, _ y: CGFloat) -> NSPoint { NSPoint(x: x, y: y) }
        body.move(to: p(1.6, 4.6))
        body.line(to: p(8.4, 4.6))
        body.line(to: p(8.4, 7.7))
        body.appendArc(withCenter: p(5.8, 7.7), radius: 2.6, startAngle: 0, endAngle: 90)
        body.appendArc(withCenter: p(4.2, 7.7), radius: 2.6, startAngle: 90, endAngle: 180)
        body.close()
        lines.move(to: p(8.4, 5.4))
        lines.appendArc(withCenter: p(9.1, 6.8), radius: 1.4, startAngle: -90, endAngle: 90)
        lines.line(to: p(8.3, 8.2))
        for x in [3.6, 6.4] as [CGFloat] {
            lines.move(to: p(x, 1.2))
            lines.line(to: p(x, 2.7))
        }
        var move = AffineTransform(translationByX: origin.x, byY: origin.y)
        move.scale(cupSide / 12)
        ink.set()
        for path in [body, lines] {
            path.transform(using: move)
            path.lineWidth = 1.1 * cupSide / 12
            path.lineCapStyle = .round
            path.lineJoinStyle = .round
            path.stroke()
        }
        if isFull { body.fill() }
    }

    /// The app's own icon, which its notifications show, in every size that `iconutil` wants.
    static func writeApp(to folder: URL) throws {
        // Colours the page gives to repos. Not amber, which says that a session needs the user.
        let colours = [(59, 110, 240), (226, 80, 60), (23, 150, 107), (130, 87, 207)].map { red, green, blue in
            NSColor(srgbRed: CGFloat(red) / 255, green: CGFloat(green) / 255, blue: CGFloat(blue) / 255, alpha: 1)
        }
        for points in [16, 32, 128, 256, 512] {
            for scale in [1, 2] {
                let pixels = points * scale, side = CGFloat(pixels)
                let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
                                             samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                             bytesPerRow: 0, bitsPerPixel: 0)!
                let context = NSGraphicsContext(bitmapImageRep: image)!
                NSGraphicsContext.saveGraphicsState()
                NSGraphicsContext.current = NSGraphicsContext(cgContext: context.cgContext, flipped: true)
                context.cgContext.translateBy(x: 0, y: side)
                context.cgContext.scaleBy(x: 1, y: -1)
                // macOS leaves a margin around the tile.
                let tile = NSRect(x: 0, y: 0, width: side, height: side).insetBy(dx: side * 0.1, dy: side * 0.1)
                NSColor(srgbRed: 0.98, green: 0.98, blue: 0.985, alpha: 1).setFill()
                NSBezierPath(roundedRect: tile, xRadius: side * 0.18, yRadius: side * 0.18).fill()
                for (shape, colour) in zip(mark(NSPoint(x: side * 0.23, y: side * 0.23), side * 0.54), colours) {
                    colour.setFill()
                    shape.fill()
                }
                NSGraphicsContext.restoreGraphicsState()
                let name = "icon_\(points)x\(points)\(scale == 2 ? "@2x" : "").png"
                try image.representation(using: .png, properties: [:])!.write(to: folder.appending(path: name))
            }
        }
    }

    /// Two quarters, a dot and a leaf, drawn in a square of 40.
    private static func mark(_ origin: NSPoint, _ side: CGFloat) -> [NSBezierPath] {
        let top = NSBezierPath(), dot = NSBezierPath(), bottom = NSBezierPath(), leaf = NSBezierPath()
        func p(_ x: CGFloat, _ y: CGFloat) -> NSPoint { NSPoint(x: x, y: y) }
        let k: CGFloat = 16 * 0.5523        // makes a curve a quarter of a circle of 16
        top.move(to: p(2, 18))
        top.curve(to: p(18, 2), controlPoint1: p(2, 18 - k), controlPoint2: p(18 - k, 2))
        top.line(to: p(18, 18))
        top.close()
        dot.appendOval(in: NSRect(x: 23, y: 3, width: 14, height: 14))
        bottom.move(to: p(2, 22))
        bottom.line(to: p(18, 22))
        bottom.line(to: p(18, 38))
        bottom.curve(to: p(2, 22), controlPoint1: p(18 - k, 38), controlPoint2: p(2, 22 + k))
        bottom.close()
        leaf.move(to: p(22, 38))
        leaf.curve(to: p(38, 22), controlPoint1: p(22, 38 - k), controlPoint2: p(38 - k, 22))
        leaf.curve(to: p(22, 38), controlPoint1: p(38, 22 + k), controlPoint2: p(22 + k, 38))
        leaf.close()
        var move = AffineTransform(translationByX: origin.x, byY: origin.y)
        move.scale(side / 40)
        let shapes = [top, dot, bottom, leaf]
        shapes.forEach { $0.transform(using: move) }
        return shapes
    }
}
