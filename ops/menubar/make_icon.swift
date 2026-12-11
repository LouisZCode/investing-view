// Draws the app icon (Finder / Spotlight) as a 1024 px PNG: dark rounded square + blue chart symbol.
// Used by ops/install_app.sh: swift ops/menubar/make_icon.swift <out.png>
import Cocoa

let out = CommandLine.arguments[1]
let size = 1024.0
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size), bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let inset = size * 0.1
let box = NSRect(x: inset, y: inset, width: size - 2 * inset, height: size - 2 * inset)
NSColor(calibratedRed: 0.09, green: 0.09, blue: 0.1, alpha: 1).setFill()
NSBezierPath(roundedRect: box, xRadius: box.width * 0.225, yRadius: box.width * 0.225).fill()
let cfg = NSImage.SymbolConfiguration(pointSize: size * 0.42, weight: .semibold)
    .applying(.init(paletteColors: [NSColor(calibratedRed: 0.16, green: 0.38, blue: 1, alpha: 1)]))
if let sym = NSImage(systemSymbolName: "chart.line.uptrend.xyaxis", accessibilityDescription: nil)?.withSymbolConfiguration(cfg) {
    let s = sym.size
    sym.draw(in: NSRect(x: (size - s.width) / 2, y: (size - s.height) / 2, width: s.width, height: s.height))
}
NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
