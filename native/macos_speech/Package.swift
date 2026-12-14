// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "HomeguardMacOSSpeech",
    platforms: [
        .macOS(.v14),
    ],
    products: [
        .library(
            name: "HomeguardSpeechCore",
            targets: ["HomeguardSpeechCore"]
        ),
        .executable(
            name: "homeguard-macos-speech",
            targets: ["HomeguardMacOSSpeech"]
        ),
    ],
    targets: [
        .target(
            name: "HomeguardSpeechCore",
            path: "Sources/HomeguardSpeechCore"
        ),
        .executableTarget(
            name: "HomeguardMacOSSpeech",
            dependencies: ["HomeguardSpeechCore"],
            path: "Sources/HomeguardMacOSSpeech"
        ),
        .testTarget(
            name: "HomeguardSpeechCoreTests",
            dependencies: ["HomeguardSpeechCore"],
            path: "Tests/HomeguardSpeechCoreTests"
        ),
    ]
)
