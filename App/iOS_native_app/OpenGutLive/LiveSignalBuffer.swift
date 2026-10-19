import Foundation

/// Min/max per column for one channel, plus which columns cover dropped audio.
struct OGEnvelope {
    var mins: [Int16]
    var maxs: [Int16]
    var gaps: [Bool]
}

/// Rolling stereo buffer for the live view. Missing packets, detected from the packet's frame
/// counter, are filled with silence and flagged so the time axis stays true and the gap is visible.
/// Thread-safe: packets arrive on one thread while the plots read on another. No UI types.
final class LiveSignalBuffer: @unchecked Sendable {
    struct Stats: Equatable {
        var receivedFrames = 0
        var lostFrames = 0
        /// Incremented on every change.
        var version = 0

        var lostPercent: Double {
            let total = receivedFrames + lostFrames
            return total == 0 ? 0 : 100 * Double(lostFrames) / Double(total)
        }
    }

    let capacity: Int
    let sampleRate: Int

    private let lock = NSLock()
    private var left: [Int16]
    private var right: [Int16]
    private var gap: [Bool]
    private var writeIndex = 0
    private var filled = 0
    private var expectedFrame: UInt32?
    private var counters = Stats()

    init(seconds: Int = 5, sampleRate: Int = ogStreamSampleRate) {
        self.sampleRate = sampleRate
        capacity = sampleRate * seconds
        left = [Int16](repeating: 0, count: capacity)
        right = [Int16](repeating: 0, count: capacity)
        gap = [Bool](repeating: false, count: capacity)
    }

    var stats: Stats {
        lock.lock()
        defer { lock.unlock() }
        return counters
    }

    func clear() {
        lock.lock()
        defer { lock.unlock() }
        for i in 0 ..< capacity {
            left[i] = 0
            right[i] = 0
            gap[i] = false
        }
        writeIndex = 0
        filled = 0
        expectedFrame = nil
        counters.receivedFrames = 0
        counters.lostFrames = 0
        counters.version += 1
    }

    /// Continuity rule (same as the Android app; the firmware restarts `first_frame` at 0 on each
    /// stream start and advances it by the frames per packet): the next packet should start at
    /// previous first_frame + previous frame count. Higher means dropped frames; lower means the
    /// board restarted its stream, so just continue.
    func append(_ packet: OGAudioPacket) {
        lock.lock()
        defer { lock.unlock() }

        if let expected = expectedFrame, packet.firstFrame > expected {
            let lost = Int(packet.firstFrame - expected)
            counters.lostFrames += lost
            for _ in 0 ..< min(lost, capacity) {
                push(0, 0, isGap: true)
            }
        }

        let samples = packet.interleaved
        var i = 0
        while i + 1 < samples.count {
            push(samples[i], samples[i + 1], isGap: false)
            i += 2
        }

        counters.receivedFrames += packet.frameCount
        expectedFrame = packet.firstFrame &+ UInt32(packet.frameCount)
        counters.version += 1
    }

    /// Min/max per column over the whole window, oldest on the left. Until the buffer fills, the
    /// left side is padded with silence.
    func envelope(channel: OGChannel, columns: Int) -> OGEnvelope {
        lock.lock()
        defer { lock.unlock() }

        let columns = max(1, columns)
        var env = OGEnvelope(
            mins: [Int16](repeating: 0, count: columns),
            maxs: [Int16](repeating: 0, count: columns),
            gaps: [Bool](repeating: false, count: columns)
        )
        let samples = channel == .ambient ? left : right
        let padding = capacity - filled
        let oldest = filled < capacity ? 0 : writeIndex
        let perColumn = Double(capacity) / Double(columns)

        for x in 0 ..< columns {
            let start = Int(Double(x) * perColumn)
            let end = max(start + 1, Int(Double(x + 1) * perColumn))
            var lo = Int16.max
            var hi = Int16.min
            var hasGap = false
            for i in start ..< min(end, capacity) {
                if i < padding {
                    lo = min(lo, 0)
                    hi = max(hi, 0)
                } else {
                    let index = (oldest + i - padding) % capacity
                    let s = samples[index]
                    lo = min(lo, s)
                    hi = max(hi, s)
                    if gap[index] { hasGap = true }
                }
            }
            env.mins[x] = lo
            env.maxs[x] = hi
            env.gaps[x] = hasGap
        }
        return env
    }

    private func push(_ l: Int16, _ r: Int16, isGap: Bool) {
        left[writeIndex] = l
        right[writeIndex] = r
        gap[writeIndex] = isGap
        writeIndex = (writeIndex + 1) % capacity
        if filled < capacity { filled += 1 }
    }
}
