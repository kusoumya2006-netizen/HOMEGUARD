import AVFoundation
import CoreGraphics
import CoreText
import Foundation

struct ChapterSpec {
    let number: String
    let title: String
    let subtitle: String
    let bullets: [String]
    let nodes: [String]
    let accentR: CGFloat
    let accentG: CGFloat
    let accentB: CGFloat
}

let chapters: [ChapterSpec] = [
    ChapterSpec(
        number: "CHAPTER 01",
        title: "Understanding HOMEGUARD",
        subtitle: "Local-First Household Intelligence & Ecosystem Architecture",
        bullets: [
            "Privacy-preserving household companion guided by a deterministic 15-state FSM",
            "Encrypted SQLCipher ledger stays on your home Mac or appliance",
            "Coordinates doors, lights, switches, Matter nodes, and voice routines"
        ],
        nodes: ["Physical Hardware", "Local Gateway", "FSM + SQLCipher", "Smart Routines"],
        accentR: 0.78, accentG: 0.45, accentB: 0.30
    ),
    ChapterSpec(
        number: "CHAPTER 02",
        title: "Hardware Installation",
        subtitle: "Smart Hub, Local Network, Entry Sensors & Room Lighting",
        bullets: [
            "Place Home Assistant / Matter hub on trusted private LAN / VLAN",
            "Mount Smart Door Lock & contact sensor for non-authoritative arrival detection",
            "Install Matter / HA dimmable lighting and occupancy sensors in key rooms"
        ],
        nodes: ["Mac Host / Hub", "Private Home LAN", "Hallway Entry", "Room Lighting"],
        accentR: 0.76, accentG: 0.56, accentB: 0.31
    ),
    ChapterSpec(
        number: "CHAPTER 03",
        title: "Hardware Integration",
        subtitle: "Home Assistant Pairing, Matter QR Commissioning & Room Mapping",
        bullets: [
            "Scan 11-digit Matter QR payload or bind local Home Assistant long-lived token",
            "Sync capability metadata: on/off, brightness scaling, Kelvin color temperature",
            "Explicitly assign rooms and approve devices before automation control"
        ],
        nodes: ["Matter QR Pair", "HA REST / WS", "Device Discovery", "Room Assignment"],
        accentR: 0.45, accentG: 0.65, accentB: 0.52
    ),
    ChapterSpec(
        number: "CHAPTER 04",
        title: "Voice & Intelligence",
        subtitle: "On-Device Speech Pipeline & Contextual Multi-Signal Reasoning",
        bullets: [
            "Local speech processing guides children through after-school steps",
            "Voice confirmation marks CHILD_REPORTED — never bypasses safety identity checks",
            "Correlates door telemetry, prerequisite rules, and hardware health"
        ],
        nodes: ["Local Mic / TTS", "Intent Classifier", "Context Engine", "Safety Guards"],
        accentR: 0.78, accentG: 0.45, accentB: 0.30
    ),
    ChapterSpec(
        number: "CHAPTER 05",
        title: "Automation",
        subtitle: "Arrival Lighting, Night Routine Overrides & Emergency Priority",
        bullets: [
            "Door opening activates parent-approved Hallway arrival lighting safely",
            "Night Routine gently dims rooms while respecting manual parent overrides",
            "Emergency triggers force full visibility lighting — never unlocks exterior doors"
        ],
        nodes: ["Door Trigger", "Arrival Light", "Manual Override", "Emergency 100%"],
        accentR: 0.80, accentG: 0.52, accentB: 0.25
    ),
    ChapterSpec(
        number: "CHAPTER 06",
        title: "Security & Privacy",
        subtitle: "Parent Step-Up Authorization, Local Egress Blocking & Immutable Audits",
        bullets: [
            "New automations and caregiver controls remain disabled until parent step-up approval",
            "IntegrationGateway blocks non-LAN device traffic and omits credentials from UI",
            "Zero cloud video, zero transcript retention, full SQLCipher audit trail"
        ],
        nodes: ["Argon2id + TOTP", "LAN-Only Policy", "No Auto-Unlock", "Audit Ledger"],
        accentR: 0.45, accentG: 0.65, accentB: 0.52
    )
]

let width = 1280
let height = 720
let fps: Int32 = 24
let chapterDurationSec = 15.0
let framesPerChapter = Int(Double(fps) * chapterDurationSec)
let totalFrames = framesPerChapter * chapters.count

let outPath = CommandLine.arguments.count > 1
    ? CommandLine.arguments[1]
    : "frontend/public/media/homeguard-walkthrough.mp4"
let outURL = URL(fileURLWithPath: outPath)
let parentDir = outURL.deletingLastPathComponent()
try FileManager.default.createDirectory(at: parentDir, withIntermediateDirectories: true)
if FileManager.default.fileExists(atPath: outURL.path) {
    try FileManager.default.removeItem(at: outURL)
}

func drawText(
    _ ctx: CGContext,
    text: String,
    x: CGFloat,
    yTop: CGFloat,
    maxWidth: CGFloat,
    fontSize: CGFloat,
    boldWeight: CGFloat = 0.0,
    color: CGColor
) {
    let fontDescriptor = CTFontDescriptorCreateWithAttributes([
        kCTFontFamilyNameAttribute: "Helvetica Neue",
        kCTFontTraitsAttribute: [kCTFontWeightTrait: boldWeight]
    ] as CFDictionary)
    let font = CTFontCreateWithFontDescriptor(fontDescriptor, fontSize, nil)
    let attr: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
        NSAttributedString.Key(kCTForegroundColorAttributeName as String): color
    ]
    let nsAttr = NSAttributedString(string: text, attributes: attr)
    let framesetter = CTFramesetterCreateWithAttributedString(nsAttr)
    let boxHeight: CGFloat = 240
    let cgRect = CGRect(x: x, y: CGFloat(height) - yTop - boxHeight, width: maxWidth, height: boxHeight)
    let path = CGMutablePath()
    path.addRect(cgRect)
    let frame = CTFramesetterCreateFrame(framesetter, CFRange(location: 0, length: nsAttr.length), path, nil)
    ctx.saveGState()
    ctx.textMatrix = .identity
    CTFrameDraw(frame, ctx)
    ctx.restoreGState()
}

func fillRoundedRect(_ ctx: CGContext, rect: CGRect, radius: CGFloat, color: CGColor) {
    let path = CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
    ctx.saveGState()
    ctx.addPath(path)
    ctx.setFillColor(color)
    ctx.fillPath()
    ctx.restoreGState()
}

func strokeRoundedRect(_ ctx: CGContext, rect: CGRect, radius: CGFloat, color: CGColor, lineWidth: CGFloat = 1.5) {
    let path = CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
    ctx.saveGState()
    ctx.addPath(path)
    ctx.setStrokeColor(color)
    ctx.setLineWidth(lineWidth)
    ctx.strokePath()
    ctx.restoreGState()
}

let cs = CGColorSpaceCreateDeviceRGB()
let charcoalBg = CGColor(red: 0.11, green: 0.12, blue: 0.13, alpha: 1.0)
let cardBg = CGColor(red: 0.16, green: 0.17, blue: 0.19, alpha: 1.0)
let nodeBg = CGColor(red: 0.20, green: 0.21, blue: 0.23, alpha: 1.0)
let ivory = CGColor(red: 0.97, green: 0.95, blue: 0.92, alpha: 1.0)
let mutedStone = CGColor(red: 0.78, green: 0.75, blue: 0.70, alpha: 1.0)
let subtleBorder = CGColor(red: 0.30, green: 0.31, blue: 0.33, alpha: 1.0)

let writer = try AVAssetWriter(outputURL: outURL, fileType: .mp4)
let videoSettings: [String: Any] = [
    AVVideoCodecKey: AVVideoCodecType.h264,
    AVVideoWidthKey: width,
    AVVideoHeightKey: height,
    AVVideoCompressionPropertiesKey: [
        AVVideoAverageBitRateKey: 1_800_000,
        AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel
    ]
]
let writerInput = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
writerInput.expectsMediaDataInRealTime = false

let pbAttrs: [String: Any] = [
    kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
    kCVPixelBufferWidthKey as String: width,
    kCVPixelBufferHeightKey as String: height,
    kCVPixelBufferCGImageCompatibilityKey as String: true,
    kCVPixelBufferCGBitmapContextCompatibilityKey as String: true
]
let adaptor = AVAssetWriterInputPixelBufferAdaptor(
    assetWriterInput: writerInput,
    sourcePixelBufferAttributes: pbAttrs
)

writer.add(writerInput)
if !writer.startWriting() {
    fatalError("startWriting failed: \(String(describing: writer.error))")
}
writer.startSession(atSourceTime: .zero)

for frameIdx in 0..<totalFrames {
    while !writerInput.isReadyForMoreMediaData {
        Thread.sleep(forTimeInterval: 0.005)
    }
    var pbOut: CVPixelBuffer?
    let status = CVPixelBufferCreate(
        kCFAllocatorDefault,
        width,
        height,
        kCVPixelFormatType_32BGRA,
        pbAttrs as CFDictionary,
        &pbOut
    )
    guard status == kCVReturnSuccess, let pb = pbOut else {
        fatalError("Pixel buffer creation failed (\(status))")
    }

    CVPixelBufferLockBaseAddress(pb, [])
    guard let baseAddr = CVPixelBufferGetBaseAddress(pb) else {
        fatalError("Missing base address")
    }
    let bytesPerRow = CVPixelBufferGetBytesPerRow(pb)
    let bitmapInfo = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
    guard let ctx = CGContext(
        data: baseAddr,
        width: width,
        height: height,
        bitsPerComponent: 8,
        bytesPerRow: bytesPerRow,
        space: cs,
        bitmapInfo: bitmapInfo
    ) else {
        fatalError("Could not create CGContext")
    }

    let chapIndex = frameIdx / framesPerChapter
    let localFrame = frameIdx % framesPerChapter
    let progress = CGFloat(localFrame) / CGFloat(framesPerChapter)
    let chapter = chapters[chapIndex]
    let accent = CGColor(red: chapter.accentR, green: chapter.accentG, blue: chapter.accentB, alpha: 1.0)
    let accentSoft = CGColor(red: chapter.accentR, green: chapter.accentG, blue: chapter.accentB, alpha: 0.22)

    // Background
    ctx.setFillColor(charcoalBg)
    ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))

    // Ambient subtle glow orb on top-right (non-flashy)
    let orbX = CGFloat(width) - 240 + sin(progress * .pi * 2) * 24
    let orbY = CGFloat(height) - 150 + cos(progress * .pi * 2) * 14
    ctx.saveGState()
    ctx.setFillColor(accentSoft)
    ctx.fillEllipse(in: CGRect(x: orbX - 180, y: orbY - 180, width: 360, height: 360))
    ctx.restoreGState()

    // Top Header Bar
    drawText(ctx, text: "HOMEGUARD AI  ·  LOCAL-FIRST SMART HOME SYSTEM", x: 72, yTop: 46, maxWidth: 720, fontSize: 15, boldWeight: 0.25, color: mutedStone)
    fillRoundedRect(ctx, rect: CGRect(x: 72, y: CGFloat(height) - 118, width: 148, height: 32), radius: 16, color: accentSoft)
    strokeRoundedRect(ctx, rect: CGRect(x: 72, y: CGFloat(height) - 118, width: 148, height: 32), radius: 16, color: accent, lineWidth: 1.2)
    drawText(ctx, text: chapter.number, x: 92, yTop: 93, maxWidth: 120, fontSize: 14, boldWeight: 0.45, color: ivory)

    // Chapter Title & Subtitle
    drawText(ctx, text: chapter.title, x: 72, yTop: 142, maxWidth: 1080, fontSize: 44, boldWeight: 0.45, color: ivory)
    drawText(ctx, text: chapter.subtitle, x: 72, yTop: 204, maxWidth: 1080, fontSize: 21, boldWeight: 0.0, color: accent)

    // Left Card: Technical Key Points (progressive reveal)
    let cardRect = CGRect(x: 72, y: 186, width: 640, height: 286)
    fillRoundedRect(ctx, rect: cardRect, radius: 18, color: cardBg)
    strokeRoundedRect(ctx, rect: cardRect, radius: 18, color: subtleBorder, lineWidth: 1.2)

    for (idx, line) in chapter.bullets.enumerated() {
        let revealStart = CGFloat(idx) * 0.14
        let alpha = max(0.25, min(1.0, (progress - revealStart) * 5.0))
        let bulletColor = CGColor(red: 0.97, green: 0.95, blue: 0.92, alpha: alpha)
        let dotColor = CGColor(red: chapter.accentR, green: chapter.accentG, blue: chapter.accentB, alpha: alpha)
        let yTop = 278 + CGFloat(idx) * 82
        ctx.setFillColor(dotColor)
        ctx.fillEllipse(in: CGRect(x: 100, y: CGFloat(height) - yTop - 16, width: 12, height: 12))
        drawText(ctx, text: line, x: 126, yTop: yTop - 4, maxWidth: 556, fontSize: 19, boldWeight: 0.0, color: bulletColor)
    }

    // Right Card: Animated Pipeline Flow Visualization
    let pipeRect = CGRect(x: 748, y: 186, width: 460, height: 286)
    fillRoundedRect(ctx, rect: pipeRect, radius: 18, color: cardBg)
    strokeRoundedRect(ctx, rect: pipeRect, radius: 18, color: subtleBorder, lineWidth: 1.2)
    drawText(ctx, text: "LIVE SIGNAL PIPELINE", x: 778, yTop: 266, maxWidth: 380, fontSize: 13, boldWeight: 0.45, color: mutedStone)

    let activeStep = Int(floor(progress * 4.0)) % chapter.nodes.count
    for (idx, nodeLabel) in chapter.nodes.enumerated() {
        let nyTop = 304 + CGFloat(idx) * 56
        let box = CGRect(x: 778, y: CGFloat(height) - nyTop - 42, width: 400, height: 42)
        let isActive = idx == activeStep
        fillRoundedRect(ctx, rect: box, radius: 10, color: isActive ? accentSoft : nodeBg)
        strokeRoundedRect(ctx, rect: box, radius: 10, color: isActive ? accent : subtleBorder, lineWidth: isActive ? 2.0 : 1.0)
        drawText(ctx, text: "0\(idx + 1)  \(nodeLabel)", x: 798, yTop: nyTop + 10, maxWidth: 350, fontSize: 16, boldWeight: isActive ? 0.25 : 0.0, color: ivory)

        if idx < chapter.nodes.count - 1 {
            let lineX: CGFloat = 978
            let y1 = CGFloat(height) - nyTop - 42
            let y2 = CGFloat(height) - nyTop - 56
            ctx.setStrokeColor(isActive ? accent : subtleBorder)
            ctx.setLineWidth(2.0)
            ctx.move(to: CGPoint(x: lineX, y: y1))
            ctx.addLine(to: CGPoint(x: lineX, y: y2))
            ctx.strokePath()
        }
    }

    // Bottom Chapter Progress Track
    let trackBg = CGRect(x: 72, y: 74, width: 1136, height: 8)
    fillRoundedRect(ctx, rect: trackBg, radius: 4, color: nodeBg)
    let overallFrac = CGFloat(frameIdx + 1) / CGFloat(totalFrames)
    let trackFill = CGRect(x: 72, y: 74, width: max(12, 1136 * overallFrac), height: 8)
    fillRoundedRect(ctx, rect: trackFill, radius: 4, color: accent)

    let totalSec = frameIdx / Int(fps)
    let mm = String(format: "%02d", totalSec / 60)
    let ss = String(format: "%02d", totalSec % 60)
    drawText(ctx, text: "Chapter \(chapIndex + 1) of \(chapters.count)  ·  \(mm):\(ss) / 01:30  ·  Privacy-First Local Architecture", x: 72, yTop: 658, maxWidth: 960, fontSize: 14, boldWeight: 0.0, color: mutedStone)

    CVPixelBufferUnlockBaseAddress(pb, [])
    let pts = CMTime(value: CMTimeValue(frameIdx), timescale: fps)
    adaptor.append(pb, withPresentationTime: pts)
}

writerInput.markAsFinished()
let sem = DispatchSemaphore(value: 0)
writer.finishWriting {
    sem.signal()
}
sem.wait()

if writer.status == .completed {
    print("WROTE_VIDEO", outURL.path)
} else {
    fatalError("Video export failed: \(String(describing: writer.error))")
}
