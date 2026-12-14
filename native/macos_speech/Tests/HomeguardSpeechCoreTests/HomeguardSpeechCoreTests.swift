import AVFoundation
import Foundation
import XCTest
@testable import HomeguardSpeechCore

private final class MockSpeechSession: SpeechRecognizerSessionPort, @unchecked Sendable {
    var healthResult = NativeHealthResponse(
        ok: true,
        locale: "en-US",
        micAuth: .authorized,
        speechAuth: .authorized,
        recognizerAvailable: true,
        supportsOnDevice: true,
        hwSampleRate: 44_100.0,
        hwChannels: 1
    )
    var nextBufferOutcome = RecognitionOutcome(ok: true, text: "yes i have", confidence: 0.94, partialCount: 2, finalCount: 1)
    var nextCaptureResult: (Double, RecognitionOutcome) = (
        1250.0,
        RecognitionOutcome(ok: true, text: "all done", confidence: 0.91, partialCount: 1, finalCount: 1)
    )
    private(set) var receivedSampleRate: Double = 0
    private(set) var receivedChannels: AVAudioChannelCount = 0
    private(set) var receivedFrames: AVAudioFrameCount = 0

    func checkCapabilities(localeIdentifier: String) -> NativeHealthResponse {
        var copy = healthResult
        copy.locale = localeIdentifier
        return copy
    }

    func recognizeBuffer(
        _ buffer: AVAudioPCMBuffer,
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool
    ) -> RecognitionOutcome {
        _ = config
        receivedSampleRate = buffer.format.sampleRate
        receivedChannels = buffer.format.channelCount
        receivedFrames = buffer.frameLength
        defer { AudioBufferZeroizer.zeroize(buffer) }

        if isCancelled() {
            return RecognitionOutcome(ok: false, cancelled: true, errorCode: .cancelled)
        }
        return nextBufferOutcome
    }

    func captureAndRecognize(
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool
    ) -> (durationMs: Double, outcome: RecognitionOutcome) {
        _ = config
        if isCancelled() {
            return (0.0, RecognitionOutcome(ok: false, cancelled: true, errorCode: .cancelled))
        }
        return nextCaptureResult
    }
}

final class HomeguardSpeechCoreTests: XCTestCase {
    func testConvert44100Float32MonoTo16kPCM16MonoInMemory() throws {
        guard let srcFormat = AVAudioFormat(
            commonFormat: .pcmFormatFloat32,
            sampleRate: 44_100.0,
            channels: 1,
            interleaved: false
        ),
        let srcBuf = AVAudioPCMBuffer(pcmFormat: srcFormat, frameCapacity: 44_100) else {
            XCTFail("Failed to allocate 44.1 kHz test buffer")
            return
        }

        srcBuf.frameLength = 44_100 // 1.0 second
        let ptr = try XCTUnwrap(srcBuf.floatChannelData?[0])
        for i in 0..<44_100 {
            ptr[i] = Float(0.25 * sin(2.0 * Double.pi * 440.0 * (Double(i) / 44_100.0)))
        }

        var pcm16Data = try AudioFormatConverter.convert44100Float32MonoToPCM16Mono16k(srcBuf)
        XCTAssertGreaterThan(pcm16Data.count, 31_000)
        XCTAssertLessThanOrEqual(pcm16Data.count, 32_500)
        XCTAssertEqual(pcm16Data.count % 2, 0)

        // Confirm signal contains non-zero PCM16 energy (not silent zero-fill).
        let hasNonZero = pcm16Data.contains { $0 != 0 }
        XCTAssertTrue(hasNonZero)

        AudioBufferZeroizer.zeroize(&pcm16Data)
        XCTAssertTrue(pcm16Data.isEmpty)
        AudioBufferZeroizer.zeroize(srcBuf)
        XCTAssertEqual(srcBuf.frameLength, 0)
    }

    func testEmptyOddAndOversizedInputsRejectedAndBytesZeroized() {
        let coordinator = NativeSpeechCoordinator(session: MockSpeechSession())
        let cfg = NativeSpeechConfig()

        var empty: [UInt8] = []
        let emptyResp = coordinator.transcribePCM16Mono16k(bytes: &empty, config: cfg)
        XCTAssertFalse(emptyResp.ok)
        XCTAssertTrue(emptyResp.degraded)
        XCTAssertEqual(emptyResp.errorCode, NativeSpeechErrorCode.invalidAudioInput.rawValue)

        var oddBytes: [UInt8] = [0x11, 0x22, 0x33]
        let oddResp = coordinator.transcribePCM16Mono16k(bytes: &oddBytes, config: cfg)
        XCTAssertFalse(oddResp.ok)
        XCTAssertEqual(oddResp.errorCode, NativeSpeechErrorCode.invalidAudioInput.rawValue)
        XCTAssertTrue(oddBytes.isEmpty)

        var oversized = [UInt8](repeating: 0x01, count: AudioFormatConverter.maxPCM16Bytes + 2)
        let overResp = coordinator.transcribePCM16Mono16k(bytes: &oversized, config: cfg)
        XCTAssertFalse(overResp.ok)
        XCTAssertEqual(overResp.errorCode, NativeSpeechErrorCode.invalidAudioInput.rawValue)
        XCTAssertTrue(oversized.isEmpty)
    }

    func testMockedRecognitionSuccessAndInputZeroization() {
        let mock = MockSpeechSession()
        let coordinator = NativeSpeechCoordinator(session: mock)
        var pcm = [UInt8](repeating: 0x05, count: 3_200) // 100 ms of 16 kHz PCM16 mono

        let resp = coordinator.transcribePCM16Mono16k(bytes: &pcm, config: NativeSpeechConfig())
        XCTAssertTrue(resp.ok)
        XCTAssertFalse(resp.degraded)
        XCTAssertEqual(resp.text, "yes i have")
        XCTAssertEqual(resp.partialCount, 2)
        XCTAssertEqual(resp.finalCount, 1)
        XCTAssertEqual(resp.durationMs, 100.0, accuracy: 0.01)
        XCTAssertEqual(mock.receivedSampleRate, 16_000.0)
        XCTAssertEqual(mock.receivedChannels, 1)
        XCTAssertEqual(mock.receivedFrames, 1_600)
        XCTAssertTrue(pcm.isEmpty)
    }

    func testPermissionDenialDeviceDisconnectTimeoutFailureAndCancellation() {
        let mock = MockSpeechSession()
        let coordinator = NativeSpeechCoordinator(session: mock)
        let cfg = NativeSpeechConfig()

        // Permission denial
        mock.nextCaptureResult = (0.0, RecognitionOutcome(ok: false, errorCode: .permissionDenied))
        let denied = coordinator.captureAndTranscribe(config: cfg)
        XCTAssertFalse(denied.ok)
        XCTAssertEqual(denied.errorCode, NativeSpeechErrorCode.permissionDenied.rawValue)

        // Device disconnection
        mock.nextCaptureResult = (0.0, RecognitionOutcome(ok: false, errorCode: .deviceDisconnected, errorDomain: "AVFoundation", osErrorCode: -10851))
        let disconnected = coordinator.captureAndTranscribe(config: cfg)
        XCTAssertFalse(disconnected.ok)
        XCTAssertEqual(disconnected.errorCode, NativeSpeechErrorCode.deviceDisconnected.rawValue)
        XCTAssertEqual(disconnected.osErrorCode, -10851)

        // Timeout
        var pcm1 = [UInt8](repeating: 0x02, count: 640)
        mock.nextBufferOutcome = RecognitionOutcome(ok: false, timedOut: true, errorCode: .timeout)
        let timedOut = coordinator.transcribePCM16Mono16k(bytes: &pcm1, config: cfg)
        XCTAssertFalse(timedOut.ok)
        XCTAssertTrue(timedOut.timedOut)
        XCTAssertEqual(timedOut.errorCode, NativeSpeechErrorCode.timeout.rawValue)
        XCTAssertTrue(pcm1.isEmpty)

        // Recognition failure
        var pcm2 = [UInt8](repeating: 0x02, count: 640)
        mock.nextBufferOutcome = RecognitionOutcome(ok: false, errorCode: .recognitionFailed, errorDomain: "kAFAssistantErrorDomain", osErrorCode: 203)
        let failed = coordinator.transcribePCM16Mono16k(bytes: &pcm2, config: cfg)
        XCTAssertFalse(failed.ok)
        XCTAssertEqual(failed.errorCode, NativeSpeechErrorCode.recognitionFailed.rawValue)
        XCTAssertEqual(failed.osErrorCode, 203)

        // Cancellation
        var pcm3 = [UInt8](repeating: 0x02, count: 640)
        let cancelled = coordinator.transcribePCM16Mono16k(bytes: &pcm3, config: cfg, isCancelled: { true })
        XCTAssertFalse(cancelled.ok)
        XCTAssertTrue(cancelled.cancelled)
        XCTAssertEqual(cancelled.errorCode, NativeSpeechErrorCode.cancelled.rawValue)
        XCTAssertTrue(pcm3.isEmpty)
    }

    func testHealthCheckReturnsStructuredCapabilityReport() {
        let mock = MockSpeechSession()
        let coordinator = NativeSpeechCoordinator(session: mock)
        let health = coordinator.health(config: NativeSpeechConfig(localeIdentifier: "en-US"))
        XCTAssertTrue(health.ok)
        XCTAssertTrue(health.supportsOnDevice)
        XCTAssertEqual(health.micAuth, .authorized)
        XCTAssertEqual(health.speechAuth, .authorized)
    }
}
