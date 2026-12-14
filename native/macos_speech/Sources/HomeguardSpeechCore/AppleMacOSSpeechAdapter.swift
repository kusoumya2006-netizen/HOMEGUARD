import AVFoundation
import Foundation
import Speech

private final class _SpeechCallbackTaskDelegate: NSObject, SFSpeechRecognitionTaskDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var outcome = RecognitionOutcome(ok: false)
    private var latestText: String = ""
    private var latestConfidence: Double = 0.0
    private var completed = false

    func wait(timeoutSec: Double, isCancelled: @escaping @Sendable () -> Bool) -> RecognitionOutcome {
        let deadline = Date(timeIntervalSinceNow: timeoutSec)
        while Date() < deadline {
            if isCancelled() {
                lock.lock()
                if !completed {
                    outcome.cancelled = true
                    outcome.errorCode = .cancelled
                }
                lock.unlock()
                return snapshot(timedOut: false)
            }
            lock.lock()
            let done = completed
            lock.unlock()
            if done {
                return snapshot(timedOut: false)
            }
            RunLoop.current.run(mode: .default, before: Date(timeIntervalSinceNow: 0.05))
        }
        return snapshot(timedOut: true)
    }

    private func snapshot(timedOut: Bool) -> RecognitionOutcome {
        lock.lock()
        defer { lock.unlock() }
        var copy = outcome
        if timedOut && !completed {
            copy.ok = false
            copy.timedOut = true
            copy.errorCode = .timeout
        }
        if copy.ok {
            copy.text = latestText
            copy.confidence = latestConfidence
        }
        return copy
    }

    func speechRecognitionTask(
        _ task: SFSpeechRecognitionTask,
        didHypothesizeTranscription transcription: SFTranscription
    ) {
        _ = transcription
        lock.lock()
        outcome.partialCount += 1
        lock.unlock()
    }

    func speechRecognitionTask(
        _ task: SFSpeechRecognitionTask,
        didFinishRecognition recognitionResult: SFSpeechRecognitionResult
    ) {
        let isFinal = recognitionResult.isFinal
        let text = recognitionResult.bestTranscription.formattedString
        let segments = recognitionResult.bestTranscription.segments
        let avgConf: Double
        if segments.isEmpty {
            avgConf = isFinal && !text.isEmpty ? 0.85 : 0.0
        } else {
            let sum = segments.reduce(0.0) { $0 + Double($1.confidence) }
            avgConf = sum / Double(segments.count)
        }

        lock.lock()
        if isFinal {
            outcome.finalCount += 1
            latestText = text
            latestConfidence = avgConf
        } else {
            outcome.partialCount += 1
        }
        lock.unlock()
    }

    func speechRecognitionTaskWasCancelled(_ task: SFSpeechRecognitionTask) {
        lock.lock()
        outcome.cancelled = true
        outcome.ok = false
        outcome.errorCode = .cancelled
        if let err = task.error as NSError? {
            outcome.errorDomain = err.domain
            outcome.osErrorCode = err.code
        }
        completed = true
        lock.unlock()
    }

    func speechRecognitionTask(_ task: SFSpeechRecognitionTask, didFinishSuccessfully successfully: Bool) {
        lock.lock()
        if successfully {
            outcome.ok = true
        } else if let err = task.error as NSError?,
                  err.domain == "kAFAssistantErrorDomain" && err.code == 1110 {
            // Apple Speech code 1110 indicates no speech detected in valid audio; treat as empty transcript cleanly.
            outcome.ok = true
            latestText = ""
            latestConfidence = 0.0
            outcome.errorDomain = err.domain
            outcome.osErrorCode = err.code
        } else {
            outcome.ok = false
            outcome.errorCode = .recognitionFailed
            if let err = task.error as NSError? {
                outcome.errorDomain = err.domain
                outcome.osErrorCode = err.code
            }
        }
        completed = true
        lock.unlock()
    }
}

/// Real Apple AVFoundation + on-device SFSpeechRecognizer implementation (never writes audio/text to disk or logs).
public final class AppleMacOSSpeechSession: SpeechRecognizerSessionPort, @unchecked Sendable {
    public init() {}

    private static func mapAVAuth(_ status: AVAuthorizationStatus) -> NativeAuthorizationState {
        switch status {
        case .authorized: return .authorized
        case .denied: return .denied
        case .restricted: return .restricted
        case .notDetermined: return .notDetermined
        @unknown default: return .denied
        }
    }

    private static func mapSpeechAuth(_ status: SFSpeechRecognizerAuthorizationStatus) -> NativeAuthorizationState {
        switch status {
        case .authorized: return .authorized
        case .denied: return .denied
        case .restricted: return .restricted
        case .notDetermined: return .notDetermined
        @unknown default: return .denied
        }
    }

    public func checkCapabilities(localeIdentifier: String) -> NativeHealthResponse {
        let micAuth = Self.mapAVAuth(AVCaptureDevice.authorizationStatus(for: .audio))
        let speechAuth = Self.mapSpeechAuth(SFSpeechRecognizer.authorizationStatus())
        let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeIdentifier))
        let engine = AVAudioEngine()
        let hwFormat = engine.inputNode.outputFormat(forBus: 0)
        let available = recognizer?.isAvailable ?? false
        let onDevice = recognizer?.supportsOnDeviceRecognition ?? false

        return NativeHealthResponse(
            ok: available && onDevice && micAuth != .denied && speechAuth != .denied,
            locale: localeIdentifier,
            micAuth: micAuth,
            speechAuth: speechAuth,
            recognizerAvailable: available,
            supportsOnDevice: onDevice,
            hwSampleRate: hwFormat.sampleRate,
            hwChannels: hwFormat.channelCount
        )
    }

    private func buildOnDeviceRecognizer(localeIdentifier: String) -> (SFSpeechRecognizer?, NativeSpeechErrorCode?) {
        let speechAuth = Self.mapSpeechAuth(SFSpeechRecognizer.authorizationStatus())
        if speechAuth == .denied || speechAuth == .restricted {
            return (nil, .permissionDenied)
        }
        guard let rec = SFSpeechRecognizer(locale: Locale(identifier: localeIdentifier)) else {
            return (nil, .recognizerUnavailable)
        }
        guard rec.isAvailable else {
            return (nil, .recognizerUnavailable)
        }
        guard rec.supportsOnDeviceRecognition else {
            return (nil, .onDeviceUnsupported)
        }
        let queue = OperationQueue()
        queue.name = "homeguard.macos.speech.callbacks"
        queue.maxConcurrentOperationCount = 1
        queue.qualityOfService = .userInitiated
        rec.queue = queue
        return (rec, nil)
    }

    public func recognizeBuffer(
        _ buffer: AVAudioPCMBuffer,
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool
    ) -> RecognitionOutcome {
        defer { AudioBufferZeroizer.zeroize(buffer) }

        if isCancelled() {
            return RecognitionOutcome(ok: false, cancelled: true, errorCode: .cancelled)
        }
        let (recOpt, errCode) = buildOnDeviceRecognizer(localeIdentifier: config.localeIdentifier)
        guard let recognizer = recOpt else {
            return RecognitionOutcome(ok: false, errorCode: errCode ?? .recognizerUnavailable)
        }

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = config.requirePartialResults
        request.requiresOnDeviceRecognition = true
        request.taskHint = .dictation

        let delegate = _SpeechCallbackTaskDelegate()
        let task = recognizer.recognitionTask(with: request, delegate: delegate)

        defer {
            recognizer.queue.waitUntilAllOperationsAreFinished()
        }

        request.append(buffer)
        request.endAudio()

        let outcome = delegate.wait(timeoutSec: config.recognitionTimeoutSec, isCancelled: isCancelled)
        if outcome.timedOut || outcome.cancelled {
            task.cancel()
        }
        return outcome
    }

    public func captureAndRecognize(
        config: NativeSpeechConfig,
        isCancelled: @escaping @Sendable () -> Bool
    ) -> (durationMs: Double, outcome: RecognitionOutcome) {
        let micAuth = Self.mapAVAuth(AVCaptureDevice.authorizationStatus(for: .audio))
        guard micAuth == .authorized else {
            return (0.0, RecognitionOutcome(ok: false, errorCode: .micPermissionDenied))
        }

        let (recOpt, errCode) = buildOnDeviceRecognizer(localeIdentifier: config.localeIdentifier)
        guard let recognizer = recOpt else {
            return (0.0, RecognitionOutcome(ok: false, errorCode: errCode ?? .recognizerUnavailable))
        }

        let engine = AVAudioEngine()
        let inputNode = engine.inputNode
        let hwFormat = inputNode.outputFormat(forBus: 0)
        guard hwFormat.sampleRate > 0, hwFormat.channelCount > 0 else {
            return (0.0, RecognitionOutcome(ok: false, errorCode: .deviceDisconnected))
        }

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = config.requirePartialResults
        request.requiresOnDeviceRecognition = true
        request.taskHint = .dictation

        let delegate = _SpeechCallbackTaskDelegate()
        let task = recognizer.recognitionTask(with: request, delegate: delegate)

        let stateLock = NSLock()
        var tapInstalled = false
        var stopped = false
        var capturedFrames: UInt64 = 0
        var convCache: AVAudioConverter?
        var outFmtCache: AVAudioFormat?

        inputNode.installTap(onBus: 0, bufferSize: 1024, format: hwFormat) { buffer, _ in
            stateLock.lock()
            let alreadyStopped = stopped
            stateLock.unlock()
            guard !alreadyStopped else { return }

            capturedFrames += UInt64(buffer.frameLength)
            request.append(buffer)

            // Validate/exercise real-time 44.1 kHz Float32 -> 16 kHz PCM16 mono path in RAM, then zeroize immediately.
            stateLock.lock()
            if var pcm16 = try? AudioFormatConverter.convertBufferToPCM16Mono16k(
                buffer,
                converterCache: &convCache,
                outputFormatCache: &outFmtCache
            ) {
                AudioBufferZeroizer.zeroize(&pcm16)
            }
            stateLock.unlock()
        }
        stateLock.lock()
        tapInstalled = true
        stateLock.unlock()

        func stopCapture() {
            stateLock.lock()
            stopped = true
            let hadTap = tapInstalled
            tapInstalled = false
            stateLock.unlock()

            if hadTap {
                inputNode.removeTap(onBus: 0)
            }
            if engine.isRunning {
                engine.stop()
            }
            request.endAudio()
        }

        defer {
            stopCapture()
            convCache = nil
            outFmtCache = nil
            recognizer.queue.waitUntilAllOperationsAreFinished()
        }

        do {
            engine.prepare()
            try engine.start()
        } catch let nsErr as NSError {
            task.cancel()
            return (
                0.0,
                RecognitionOutcome(
                    ok: false,
                    errorCode: .deviceDisconnected,
                    errorDomain: nsErr.domain,
                    osErrorCode: nsErr.code
                )
            )
        }

        let captureDeadline = Date(timeIntervalSinceNow: config.captureTimeoutSec)
        while Date() < captureDeadline {
            if isCancelled() {
                stopCapture()
                task.cancel()
                let ms = (Double(capturedFrames) / hwFormat.sampleRate) * 1000.0
                return (ms, RecognitionOutcome(ok: false, cancelled: true, errorCode: .cancelled))
            }
            RunLoop.current.run(mode: .default, before: Date(timeIntervalSinceNow: 0.05))
        }

        stopCapture()
        let durationMs = ((Double(capturedFrames) / hwFormat.sampleRate) * 1000.0 * 100.0).rounded() / 100.0
        let outcome = delegate.wait(timeoutSec: config.recognitionTimeoutSec, isCancelled: isCancelled)
        if outcome.timedOut || outcome.cancelled {
            task.cancel()
        }
        return (durationMs, outcome)
    }
}
