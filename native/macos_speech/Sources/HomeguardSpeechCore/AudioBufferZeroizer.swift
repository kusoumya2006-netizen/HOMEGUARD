import AVFoundation
import Foundation

/// Explicit in-memory zeroization utilities ensuring temporary audio buffers do not persist.
public enum AudioBufferZeroizer {
    public static func zeroize(_ bytes: inout [UInt8]) {
        guard !bytes.isEmpty else { return }
        bytes.withUnsafeMutableBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            _ = memset(base, 0, rawBuf.count)
        }
        bytes.removeAll(keepingCapacity: false)
    }

    public static func zeroize(_ samples: inout [Float]) {
        guard !samples.isEmpty else { return }
        samples.withUnsafeMutableBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            _ = memset(base, 0, rawBuf.count)
        }
        samples.removeAll(keepingCapacity: false)
    }

    public static func zeroize(_ data: inout Data) {
        guard !data.isEmpty else { return }
        data.withUnsafeMutableBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            _ = memset(base, 0, rawBuf.count)
        }
        data = Data()
    }

    public static func zeroize(_ buffer: AVAudioPCMBuffer) {
        let frames = Int(buffer.frameLength)
        let channels = Int(buffer.format.channelCount)
        guard frames > 0, channels > 0 else { return }

        if let floatData = buffer.floatChannelData {
            for ch in 0..<channels {
                _ = memset(floatData[ch], 0, frames * MemoryLayout<Float>.size)
            }
        }
        if let int16Data = buffer.int16ChannelData {
            for ch in 0..<channels {
                _ = memset(int16Data[ch], 0, frames * MemoryLayout<Int16>.size)
            }
        }
        buffer.frameLength = 0
    }
}
