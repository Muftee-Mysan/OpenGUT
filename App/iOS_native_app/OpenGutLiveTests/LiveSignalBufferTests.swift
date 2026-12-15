import XCTest
@testable import OpenGutLive

final class LiveSignalBufferTests: XCTestCase {
    private func packet(first: UInt32, frames: Int, left: Int16 = 100, right: Int16 = -100) -> OGAudioPacket {
        OGAudioPacket(firstFrame: first,
                      interleaved: (0 ..< frames).flatMap { _ in [left, right] },
                      byteCount: 4 + frames * 4)
    }

    func testContiguousPacketsLoseNothing() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        buffer.append(packet(first: 0, frames: 44))
        buffer.append(packet(first: 44, frames: 44))
        XCTAssertEqual(buffer.stats.receivedFrames, 88)
        XCTAssertEqual(buffer.stats.lostFrames, 0)
    }

    func testGapIsCountedAndFilledWithFlaggedSilence() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        buffer.append(packet(first: 0, frames: 10))
        buffer.append(packet(first: 30, frames: 10)) // 20 frames missing
        XCTAssertEqual(buffer.stats.lostFrames, 20)
        XCTAssertEqual(buffer.stats.receivedFrames, 20)
        XCTAssertEqual(buffer.stats.lostPercent, 50, accuracy: 0.0001)

        let env = buffer.envelope(channel: .ambient, columns: 100) // one column per sample
        // Window is 100 frames, 40 written: 60 padding, then 10 audio, 20 gap, 10 audio.
        XCTAssertEqual(env.gaps.filter { $0 }.count, 20)
        XCTAssertTrue(env.gaps[70...89].allSatisfy { $0 })
        XCTAssertEqual(env.maxs[65], 100)
        XCTAssertEqual(env.maxs[75], 0) // silence
    }

    func testLowerFirstFrameMeansRestartAndIsNotALoss() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        buffer.append(packet(first: 0, frames: 10))
        buffer.append(packet(first: 0, frames: 10)) // stream restarted
        buffer.append(packet(first: 10, frames: 10)) // and continues from the new counter
        XCTAssertEqual(buffer.stats.lostFrames, 0)
        XCTAssertEqual(buffer.stats.receivedFrames, 30)
    }

    func testEnvelopeMinMaxPerChannelAndPadding() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        buffer.append(packet(first: 0, frames: 50, left: 300, right: -200))

        let ambient = buffer.envelope(channel: .ambient, columns: 2)
        XCTAssertEqual(ambient.mins, [0, 300]) // first half: padding only; second half: audio
        XCTAssertEqual(ambient.maxs, [0, 300])
        let body = buffer.envelope(channel: .body, columns: 2)
        XCTAssertEqual(body.mins, [0, -200])
        XCTAssertEqual(body.maxs, [0, -200])
    }

    func testWrapAroundKeepsNewestSamplesOnTheRight() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        buffer.append(packet(first: 0, frames: 100, left: 1))
        buffer.append(packet(first: 100, frames: 50, left: 2))
        let env = buffer.envelope(channel: .ambient, columns: 2)
        XCTAssertEqual(env.maxs, [1, 2])
        XCTAssertEqual(env.mins, [1, 2])
    }

    func testHugeGapFillsOnlyOneWindow() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        buffer.append(packet(first: 0, frames: 10))
        buffer.append(packet(first: 100_000, frames: 10))
        XCTAssertEqual(buffer.stats.lostFrames, 99_990)
        XCTAssertEqual(buffer.envelope(channel: .ambient, columns: 1).gaps, [true])
    }

    func testClearResetsEverything() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        buffer.append(packet(first: 0, frames: 10))
        buffer.append(packet(first: 50, frames: 10))
        let before = buffer.stats.version
        buffer.clear()
        XCTAssertEqual(buffer.stats.receivedFrames, 0)
        XCTAssertEqual(buffer.stats.lostFrames, 0)
        XCTAssertGreaterThan(buffer.stats.version, before)
        buffer.append(packet(first: 7, frames: 5)) // no gap reported against the old counter
        XCTAssertEqual(buffer.stats.lostFrames, 0)
        XCTAssertFalse(buffer.envelope(channel: .ambient, columns: 10).gaps.contains(true))
    }

    func testVersionChangesOnEveryAppend() {
        let buffer = LiveSignalBuffer(seconds: 1, sampleRate: 100)
        let v0 = buffer.stats.version
        buffer.append(packet(first: 0, frames: 4))
        XCTAssertNotEqual(buffer.stats.version, v0)
    }
}
