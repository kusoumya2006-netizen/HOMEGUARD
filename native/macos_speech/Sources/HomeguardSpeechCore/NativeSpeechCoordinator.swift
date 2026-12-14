import AVFoundation
import Foundation

/// Privacy-preserving coordinator executing on-device speech turns behind SpeechRecognizerSessionPort.
public final class NativeSpeechCoordinator: Sendable {
    private let session: SpeechRecognizerSessionPort

    public init(session: SpeechRecognizerSessionPort = AppleMacOSSpeechSession()) {
        self.session = session
    }

    public func health(config: NativeSpeechConfig) -> NativeHealthResponse {
        session.checkCapabilities(localeIdentifier: config.localeIdentifier)
    }

    public func transcribePCM16Mono16k(
        bytes: inout [UInt8],
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool = { false }
    ) -> NativeSpeechResponse {
        defer { AudioBufferZeroizer.zeroize(&bytes) }

        if isCancelled() {
            return NativeSpeechResponse(
                ok: false,
                text: "",
                language: config.localeIdentifier,
                confidence: 0.0,
                durationMs: 0.0,
                degraded: true,
                partialCount: 0,
                finalCount: 0,
                timedOut: false,
                cancelled: true,
                errorCode: NativeSpeechErrorCode.cancelled.rawValue
            )
        }

        let durationMs = AudioFormatConverter.durationMsForPCM16Mono16k(byteCount: bytes.count)
        let buffer: AVAudioPCMBuffer
        do {
            buffer = try AudioFormatConverter.makeFloat32BufferFromPCM16Mono16k(bytes)
        } catch {
            return NativeSpeechResponse(
                ok: false,
                text: "",
                language: config.localeIdentifier,
                confidence: 0.0,
                durationMs: durationMs,
                degraded: true,
                partialCount: 0,
                finalCount: 0,
                timedOut: false,
                cancelled: false,
                errorCode: NativeSpeechErrorCode.invalidAudioInput.rawValue
            )
        }

        let outcome = session.recognizeBuffer(buffer, config: config, isCancelled: isCancelled)
        return NativeSpeechResponse(
            ok: outcome.ok,
            text: outcome.text,
            language: config.localeIdentifier,
            confidence: outcome.confidence,
            durationMs: durationMs,
            degraded: !outcome.ok,
            partialCount: outcome.partialCount,
            finalCount: outcome.finalCount,
            timedOut: outcome.timedOut,
            cancelled: outcome.cancelled,
            errorCode: outcome.errorCode?.rawValue,
            errorDomain: outcome.errorDomain,
            osErrorCode: outcome.osErrorCode
        )
    }

    public func captureAndTranscribe(
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool = { false }
    ) -> NativeSpeechResponse {
        let (durationMs, outcome) = session.captureAndRecognize(config: config, isCancelled: isCancelled)
        return NativeSpeechResponse(
            ok: outcome.ok,
            text: outcome.text,
            language: config.localeIdentifier,
            confidence: outcome.confidence,
            durationMs: durationMs,
            degraded: !outcome.ok,
            partialCount: outcome.partialCount,
            finalCount: outcome.finalCount,
            timedOut: outcome.timedOut,
            cancelled: outcome.cancelled,
            errorCode: outcome.errorCode?.rawValue,
            errorDomain: outcome.errorDomain,
            osErrorCode: outcome.osErrorCode
        )
    }
}
