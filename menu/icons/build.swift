// Package the approved square vector at every standard macOS icon resolution.
import AppKit

let source = URL(fileURLWithPath:CommandLine.arguments[1])
let iconset = URL(fileURLWithPath:CommandLine.arguments[2])
guard let mark = NSImage(contentsOf:source), mark.size.width == mark.size.height else {
    fatalError("Missing square T32X logo")
}
try FileManager.default.createDirectory(at:iconset, withIntermediateDirectories:false)
let space = CGColorSpace(name:CGColorSpace.sRGB)!
for points in [16, 32, 128, 256, 512] {
    for scale in [1,2] {
        let pixels = points * scale
        let size = CGFloat(pixels)
        let context = CGContext(data:nil, width:pixels, height:pixels, bitsPerComponent:8,
            bytesPerRow:0, space:space, bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(cgContext:context, flipped:false)
        // Leave the transparent margin used by macOS. Increase coverage on small icons.
        let margin = (size * (pixels <= 32 ? 0.0625 : 0.09765625)).rounded()
        let tile = CGRect(x:0,y:0,width:size,height:size).insetBy(dx:margin,dy:margin)
        let radius = tile.width * 0.223
        let outline = CGPath(roundedRect:tile,cornerWidth:radius,cornerHeight:radius,transform:nil)
        context.setFillColor(red:18.0/255,green:17.0/255,blue:26.0/255,alpha:1)
        context.addPath(outline)
        context.fillPath()
        let padding = tile.width * (pixels <= 32 ? 0.09 : 0.117)
        mark.draw(in:tile.insetBy(dx:padding,dy:padding))
        NSGraphicsContext.restoreGraphicsState()
        let image = NSBitmapImageRep(cgImage:context.makeImage()!)
        let suffix = scale == 1 ? "" : "@2x"
        let name = "icon_\(points)x\(points)\(suffix).png"
        try image.representation(using:.png,properties:[:])!.write(
            to:iconset.appendingPathComponent(name),options:.withoutOverwriting)
    }
}
