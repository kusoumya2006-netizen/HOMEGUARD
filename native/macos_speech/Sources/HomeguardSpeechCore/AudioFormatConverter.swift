import AVFoundation
import Foundation

public enum AudioConversionError: Error, Equatable, Sendable {
    case emptyInput
    case invalidPCM16ByteLength
    case exceedsMaxDuration(maxBytes: Int)
    case invalidSourceFormat
    case converterInitializationFailed
    case conversionFailed
}

/// Strictly in-memory audio format validators and converters matching HOMEGUARD's 16 kHz PCM16 mono contract.
public enum AudioFormatConverter {
    public static let targetSampleRateHz: Double = 16_000.0
    public static let targetChannels: AVAudioChannelCount = 1
    public static let sampleWidthBytes: Int = 2
    public static let maxDurationSeconds: Double = 30.0
    public static let maxPCM16Bytes: Int = Int(targetSampleRateHz) * sampleWidthBytes * Int(maxDurationSeconds)

    /// Validate that raw stdin bytes match 16 kHz PCM16 mono bounds without persisting anything to disk.
    public static func validatePCM16Mono16k(byteCount: Int) throws {
        if byteCount <= 0 {
            throw AudioConversionError.emptyInput
        }
        if byteCount % sampleWidthBytes != 0 {
            throw AudioConversionError.invalidPCM16ByteLength
        }
        if byteCount > maxPCM16Bytes {
            throw AudioConversionError.exceedsMaxDuration(maxBytes: maxPCM16Bytes)
        }
    }

    /// Compute audio duration in milliseconds from a 16 kHz PCM16 mono byte count.
    public static func durationMsForPCM16Mono16k(byteCount: Int) -> Double {
        let bytesPerSec = targetSampleRateHz * Double(sampleWidthBytes)
        return ((Double(byteCount) / bytesPerSec) * 1000.0 * 100.0).rounded() / 100.0
    }

    /// Convert raw little-endian PCM16 16 kHz mono bytes into an in-RAM Float32 16 kHz mono AVAudioPCMBuffer.
    public static func makeFloat32BufferFromPCM16Mono16k(_ pcmBytes: [UInt8]) throws -> AVAudioPCMBuffer {
        try validatePCM16Mono16k(byteCount: pcmBytes.count)
        let frameCount = pcmBytes.count / sampleWidthBytes
        guard let format = AVAudioFormat(
            commonFormat: .pcmFormatFloat32,
            sampleRate: targetSampleRateHz,
            channels: targetChannels,
            interleaved: false
        ),
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(frameCount)) else {
            throw AudioConversionError.converterInitializationFailed
        }

        buffer.frameLength = AVAudioFrameCount(frameCount)
        guard let dst = buffer.floatChannelData?[0] else {
            throw AudioConversionError.conversionFailed
        }

        for i in 0..<frameCount {
            let lo = UInt16(pcmBytes[i * 2])
            let hi = UInt16(pcmBytes[i * 2 + 1]) << 8
            let signed = Int16(bitPattern: lo | hi)
            dst[i] = Float(signed) / 32768.0
        }
        return buffer
    }

    /// Convert an arbitrary Float32/Int16 input AVAudioPCMBuffer (e.g. 44.1 kHz mono Float32) to 16 kHz PCM16 mono bytes in RAM.
    public static func convertBufferToPCM16Mono16k(
        _ inputBuffer: AVAudioPCMBuffer,
        converterCache: inout AVAudioConverter?,
        outputFormatCache: inout AVAudioFormat?
    ) throws -> Data {
        guard inputBuffer.frameLength > 0 else {
            throw AudioConversionError.emptyInput
        }
        guard inputBuffer.format.sampleRate > 0, inputBuffer.format.channelCount > 0 else {
            throw AudioConversionError.invalidSourceFormat
        }

        let targetFmt: AVAudioFormat
        if let cached = outputFormatCache {
            targetFmt = cached
        } else {
            guard let created = AVAudioFormat(
                commonFormat: .pcmFormatInt16,
                sampleRate: targetSampleRateHz,
                channels: targetChannels,
                interleaved: true
            ) else {
                throw AudioConversionError.converterInitializationFailed
            }
            outputFormatCache = created
            targetFmt = created
        }

        let activeConverter: AVAudioConverter
        if let existing = converterCache,
           existing.inputFormat.sampleRate == inputBuffer.format.sampleRate,
           existing.inputFormat.channelCount == inputBuffer.format.channelCount,
           existing.inputFormat.commonFormat == inputBuffer.format.commonFormat {
            activeConverter = existing
        } else {
            guard let created = AVAudioConverter(from: inputBuffer.format, to: targetFmt) else {
                throw AudioConversionError.converterInitializationFailed
            }
            converterCache = created
            activeConverter = created
        }

        let ratio = targetSampleRateHz / inputBuffer.format.sampleRate
        let capacity = AVAudioFrameCount(ceil(Double(inputBuffer.frameLength) * ratio)) + 16
        guard let outBuf = AVAudioPCMBuffer(pcmFormat: targetFmt, frameCapacity: capacity) else {
            throw AudioConversionError.converterInitializationFailed
        }

        var inputConsumed = false
        var convError: NSError?
        let status = activeConverter.convert(to: outBuf, error: &convError) { _, outStatus in
            if inputConsumed {
                outStatus.pointee = .noDataNow
                return nil
            }
            inputConsumed = true
            outStatus.pointee = .haveData
            return inputBuffer
        }

        if status == .error || convError != nil {
            AudioBufferZeroizer.zeroize(outBuf)
            throw AudioConversionError.conversionFailed
        }

        let outFrames = Int(outBuf.frameLength)
        guard outFrames > 0, let int16Ptr = outBuf.int16ChannelData?[0] else {
            AudioBufferZeroizer.zeroize(outBuf)
            return Data()
        }

        let byteCount = outFrames * sampleWidthBytes
        var result = Data(count: byteCount)
        result.withUnsafeMutableBytes { dstRaw in
            if let base = dstRaw.baseAddress {
                memcpy(base, int16Ptr, byteCount)
            }
        }
        AudioBufferZeroizer.zeroize(outBuf)
        return result
    }

    /// Convenience converter for a single 44.1 kHz Float32 mono buffer to 16 kHz PCM16 mono bytes in RAM.
    public static func convert44100Float32MonoToPCM16Mono16k(_ inputBuffer: AVAudioPCMBuffer) throws -> Data {
        var conv: AVAudioConverter?
        var outFmt: AVAudioFormat?
        return try convertBufferToPCM16Mono16k(inputBuffer, converterCache: &conv, outputFormatCache: &outFmt)
    }
}
