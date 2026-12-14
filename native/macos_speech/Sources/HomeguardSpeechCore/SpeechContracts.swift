import AVFoundation
import Foundation

public enum NativeAuthorizationState: String, Codable, Sendable {
    case authorized
    case denied
    case restricted
    case notDetermined
}

public enum NativeSpeechErrorCode: String, Codable, Sendable {
    case permissionDenied = "MACOS_SPEECH_PERMISSION_DENIED"
    case micPermissionDenied = "MACOS_MIC_PERMISSION_DENIED"
    case recognizerUnavailable = "MACOS_RECOGNIZER_UNAVAILABLE"
    case onDeviceUnsupported = "MACOS_ON_DEVICE_UNSUPPORTED"
    case deviceDisconnected = "MACOS_AUDIO_DEVICE_DISCONNECTED"
    case invalidAudioInput = "MACOS_INVALID_AUDIO_INPUT"
    case timeout = "MACOS_SPEECH_TIMEOUT"
    case cancelled = "MACOS_SPEECH_CANCELLED"
    case recognitionFailed = "MACOS_SPEECH_RECOGNITION_FAILED"
}

public struct NativeSpeechConfig: Sendable, Equatable {
    public var localeIdentifier: String
    public var captureTimeoutSec: Double
    public var recognitionTimeoutSec: Double
    public var requirePartialResults: Bool

    public init(
        localeIdentifier: String = "en-US",
        captureTimeoutSec: Double = 4.0,
        recognitionTimeoutSec: Double = 10.0,
        requirePartialResults: Bool = true
    ) {
        self.localeIdentifier = localeIdentifier
        self.captureTimeoutSec = max(0.5, min(captureTimeoutSec, 20.0))
        self.recognitionTimeoutSec = max(1.0, min(recognitionTimeoutSec, 25.0))
        self.requirePartialResults = requirePartialResults
    }
}

public struct NativeHealthResponse: Codable, Sendable, Equatable {
    public var ok: Bool
    public var locale: String
    public var micAuth: NativeAuthorizationState
    public var speechAuth: NativeAuthorizationState
    public var recognizerAvailable: Bool
    public var supportsOnDevice: Bool
    public var hwSampleRate: Double
    public var hwChannels: UInt32
}

public struct NativeSpeechResponse: Codable, Sendable, Equatable {
    public var ok: Bool
    public var text: String
    public var language: String
    public var confidence: Double
    public var durationMs: Double
    public var degraded: Bool
    public var partialCount: Int
    public var finalCount: Int
    public var timedOut: Bool
    public var cancelled: Bool
    public var errorCode: String?
    public var errorDomain: String?
    public var osErrorCode: Int?

    public init(
        ok: Bool,
        text: String,
        language: String,
        confidence: Double,
        durationMs: Double,
        degraded: Bool,
        partialCount: Int,
        finalCount: Int,
        timedOut: Bool,
        cancelled: Bool,
        errorCode: String? = nil,
        errorDomain: String? = nil,
        osErrorCode: Int? = nil
    ) {
        self.ok = ok
        self.text = text
        self.language = language
        self.confidence = confidence
        self.durationMs = durationMs
        self.degraded = degraded
        self.partialCount = partialCount
        self.finalCount = finalCount
        self.timedOut = timedOut
        self.cancelled = cancelled
        self.errorCode = errorCode
        self.errorDomain = errorDomain
        self.osErrorCode = osErrorCode
    }
}

public struct RecognitionOutcome: Sendable, Equatable {
    public var ok: Bool
    public var text: String
    public var confidence: Double
    public var partialCount: Int
    public var finalCount: Int
    public var timedOut: Bool
    public var cancelled: Bool
    public var errorCode: NativeSpeechErrorCode?
    public var errorDomain: String?
    public var osErrorCode: Int?

    public init(
        ok: Bool,
        text: String = "",
        confidence: Double = 0.0,
        partialCount: Int = 0,
        finalCount: Int = 0,
        timedOut: Bool = false,
        cancelled: Bool = false,
        errorCode: NativeSpeechErrorCode? = nil,
        errorDomain: String? = nil,
        osErrorCode: Int? = nil
    ) {
        self.ok = ok
        self.text = text
        self.confidence = confidence
        self.partialCount = partialCount
        self.finalCount = finalCount
        self.timedOut = timedOut
        self.cancelled = cancelled
        self.errorCode = errorCode
        self.errorDomain = errorDomain
        self.osErrorCode = osErrorCode
    }
}

/// Abstract on-device recognition session boundary so unit tests can mock timeouts/errors/cancellation cleanly.
public protocol SpeechRecognizerSessionPort: AnyObject, Sendable {
    func checkCapabilities(localeIdentifier: String) -> NativeHealthResponse
    func recognizeBuffer(
        _ buffer: AVAudioPCMBuffer,
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool
    ) -> RecognitionOutcome
    func captureAndRecognize(
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool
    ) -> (durationMs: Double, outcome: RecognitionOutcome)
}
