// Рисует иконку приложения в .iconset (затем iconutil -c icns). Аргумент: путь к папке .iconset.
import Cocoa

let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon.iconset"
try? FileManager.default.createDirectory(atPath: out, withIntermediateDirectories: true)

func render(_ px: Int) -> Data? {
    let s = CGFloat(px)
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8,
                                     samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                     colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let inset = s * 0.09
    let rect = NSRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset)
    let path = NSBezierPath(roundedRect: rect, xRadius: rect.width * 0.225, yRadius: rect.width * 0.225)
    NSGradient(colors: [NSColor(calibratedRed: 0.25, green: 0.48, blue: 0.95, alpha: 1),
                        NSColor(calibratedRed: 0.36, green: 0.27, blue: 0.80, alpha: 1)])!.draw(in: path, angle: -60)
    let conf = NSImage.SymbolConfiguration(pointSize: s * 0.42, weight: .semibold)
    if let sym = NSImage(systemSymbolName: "text.bubble.fill", accessibilityDescription: nil)?
        .withSymbolConfiguration(conf) {
        let tinted = NSImage(size: sym.size)
        tinted.lockFocus()
        sym.draw(in: NSRect(origin: .zero, size: sym.size))
        NSColor.white.set()
        NSRect(origin: .zero, size: sym.size).fill(using: .sourceAtop)
        tinted.unlockFocus()
        let r = NSRect(x: (s - sym.size.width) / 2, y: (s - sym.size.height) / 2 - s * 0.01,
                       width: sym.size.width, height: sym.size.height)
        tinted.draw(in: r)
    }
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])
}

for base in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let name = scale == 1 ? "icon_\(base)x\(base).png" : "icon_\(base)x\(base)@2x.png"
        if let d = render(base * scale) { try? d.write(to: URL(fileURLWithPath: "\(out)/\(name)")) }
    }
}
