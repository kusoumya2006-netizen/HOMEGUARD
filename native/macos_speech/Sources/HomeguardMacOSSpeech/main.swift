import Foundation
import HomeguardSpeechCore

enum CLIMode: String {
    case health
    case transcribePCM16 = "transcribe-pcm16"
    case captureAndTranscribe = "capture-and-transcribe"
}

private func readBoundedStdinBytes(maxBytes: Int) -> [UInt8] {
    var result: [UInt8] = []
    let stdinHandle = FileHandle.standardInput
    while result.count < maxBytes {
        let chunk = stdinHandle.readData(ofLength: min(65_536, maxBytes - result.count))
        if chunk.isEmpty {
            break
        }
        result.append(contentsOf: chunk)
    }
    return result
}

private func writeJSONResponse<T: Encodable>(_ value: T) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    guard let data = try? encoder.encode(value),
          let json = String(data: data, encoding: .utf8) else {
        print("{\"ok\":false,\"errorCode\":\"MACOS_JSON_ENCODE_FAILED\"}")
        return
    }
    print(json)
}

var mode: CLIMode = .health
var localeId = "en-US"
var captureSec = 4.0
var recognitionTimeoutSec = 10.0

let args = CommandLine.arguments
var idx = 1
while idx < args.count {
    let arg = args[idx]
    if arg == "--mode", idx + 1 < args.count, let parsed = CLIMode(rawValue: args[idx + 1]) {
        mode = parsed
        idx += 2
    } else if arg == "--locale", idx + 1 < args.count {
        localeId = args[idx + 1]
        idx += 2
    } else if arg == "--capture-sec", idx + 1 < args.count, let val = Double(args[idx + 1]) {
        captureSec = val
        idx += 2
    } else if arg == "--timeout-sec", idx + 1 < args.count, let val = Double(args[idx + 1]) {
        recognitionTimeoutSec = val
        idx += 2
    } else {
        idx += 1
    }
}

let config = NativeSpeechConfig(
    localeIdentifier: localeId,
    captureTimeoutSec: captureSec,
    recognitionTimeoutSec: recognitionTimeoutSec
)
let coordinator = NativeSpeechCoordinator()

switch mode {
case .health:
    writeJSONResponse(coordinator.health(config: config))
case .transcribePCM16:
    var inputBytes = readBoundedStdinBytes(maxBytes: AudioFormatConverter.maxPCM16Bytes + 2)
    let response = coordinator.transcribePCM16Mono16k(bytes: &inputBytes, config: config)
    writeJSONResponse(response)
case .captureAndTranscribe:
    let response = coordinator.captureAndTranscribe(config: config)
    writeJSONResponse(response)
}
