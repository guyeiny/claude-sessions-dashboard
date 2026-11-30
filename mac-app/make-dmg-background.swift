// Draws the DMG window background (660×400 pt) at a given scale: warm paper, the icon's green/amber/red
// gauge arc as the drag arrow from the app (left) to Applications (right), and a one-line hint.
// Usage: swift mac-app/make-dmg-background.swift <scale 1|2> out.png
import AppKit

let args = CommandLine.arguments
let k = CGFloat(Double(args[1])!), out = args[2]
let W: CGFloat = 660, H: CGFloat = 400
let cs = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(data: nil, width: Int(W * k), height: Int(H * k), bitsPerComponent: 8, bytesPerRow: 0, space: cs,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.scaleBy(x: k, y: k)
// Work top-down like Finder's icon positions (make-dmg.sh puts the icons at y = 245).
ctx.translateBy(x: 0, y: H); ctx.scaleBy(x: 1, y: -1)
func rgb(_ h: UInt32, _ a: CGFloat = 1) -> CGColor {
    CGColor(red: CGFloat(h >> 16 & 255) / 255, green: CGFloat(h >> 8 & 255) / 255, blue: CGFloat(h & 255) / 255, alpha: a)
}

// Paper background, a touch darker at the bottom.
ctx.drawLinearGradient(CGGradient(colorsSpace: cs, colors: [rgb(0xFBF8F3), rgb(0xF1EBE2)] as CFArray, locations: [0, 1])!,
                       start: .zero, end: CGPoint(x: 0, y: H), options: [])

// Gauge arc over the icons: green → amber → red, left to right, as in the app icon.
let c = CGPoint(x: 330, y: 250), r: CGFloat = 175
func pt(_ deg: CGFloat, _ rad: CGFloat = r) -> CGPoint {
    CGPoint(x: c.x + rad * cos(deg * .pi / 180), y: c.y - rad * sin(deg * .pi / 180))  // y flipped: degrees go up
}
ctx.setLineWidth(10); ctx.setLineCap(.butt)
for (from, to, col) in [(150.0, 106.0, 0x5FD38D), (103.0, 77.0, 0xFFC23D), (74.0, 34.0, 0xFF6B5B)] as [(CGFloat, CGFloat, UInt32)] {
    ctx.setStrokeColor(rgb(col))
    ctx.addArc(center: c, radius: r, startAngle: -from * .pi / 180, endAngle: -to * .pi / 180, clockwise: false)
    ctx.strokePath()
}
// Arrowhead at the right end, pointing along the arc (clockwise tangent) toward Applications.
let tipA: CGFloat = 26, tip = pt(tipA), back = pt(36, r - 16), back2 = pt(36, r + 16)
ctx.setFillColor(rgb(0xFF6B5B))
ctx.move(to: tip); ctx.addLine(to: back); ctx.addLine(to: back2); ctx.closePath(); ctx.fillPath()
// Faint ticks inside the arc, like the icon's dial.
ctx.setStrokeColor(rgb(0x3A332D, 0.18)); ctx.setLineWidth(2); ctx.setLineCap(.round)
for i in 0...8 {
    let a = 150 - CGFloat(i) * 15
    ctx.move(to: pt(a, r - 16)); ctx.addLine(to: pt(a, r - 26)); ctx.strokePath()
}

// Hint line at the bottom.
let hint = NSAttributedString(string: "Drag to Applications to install", attributes: [
    .font: NSFont.systemFont(ofSize: 13, weight: .medium),
    .foregroundColor: NSColor(cgColor: rgb(0x3A332D, 0.55))!,
])
NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: true)
let size = hint.size()
hint.draw(at: CGPoint(x: (W - size.width) / 2, y: 368))

let img = ctx.makeImage()!
let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: out) as CFURL, "public.png" as CFString, 1, nil)!
CGImageDestinationAddImage(dest, img, [kCGImagePropertyDPIWidth: 72 * k, kCGImagePropertyDPIHeight: 72 * k] as CFDictionary)
CGImageDestinationFinalize(dest)
