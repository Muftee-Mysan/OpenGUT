import XCTest
@testable import OpenGutLive

final class OGProtocolTests: XCTestCase {
    // MARK: Status

    private func statusV2(fileName: String = "playback.wav") -> Data {
        var bytes: [UInt8] = [
            2,                      // version
            0b0001_1001,            // flags: streaming, mode running, phone audio
            2,                      // selected mode: playback
            2,                      // channels
            0xA0, 0x0F,             // stream rate 4000
            0x80, 0x3E,             // capture rate 16000
            0x10, 0x27, 0x00, 0x00, // sent 10000
            0x05, 0x00, 0x00, 0x00, // dropped 5
            0xE8, 0x03, 0x00, 0x00, // elapsed 1000 ms
            0xF0,                   // last result -16
            0xF4, 0x01,             // progress 500 -> 0.5
            UInt8(fileName.utf8.count),
        ]
        bytes += Array(fileName.utf8)
        return Data(bytes)
    }

    func testStatusV2() throws {
        let s = try XCTUnwrap(OGStatus.parse(statusV2()))
        XCTAssertEqual(s.version, 2)
        XCTAssertTrue(s.streaming)
        XCTAssertFalse(s.recording)
        XCTAssertFalse(s.loopback)
        XCTAssertTrue(s.modeRunning)
        XCTAssertTrue(s.phoneStream)
        XCTAssertEqual(s.mode, .playback)
        XCTAssertEqual(s.channels, 2)
        XCTAssertEqual(s.streamRate, 4000)
        XCTAssertEqual(s.captureRate, 16000)
        XCTAssertEqual(s.sentPackets, 10000)
        XCTAssertEqual(s.droppedPackets, 5)
        XCTAssertEqual(s.modeElapsedMs, 1000)
        XCTAssertEqual(s.lastResult, -16)
        XCTAssertEqual(s.playbackProgress, 0.5, accuracy: 0.0001)
        XCTAssertEqual(s.playbackFile, "playback.wav")
    }

    func testStatusV1SixteenBytesKeepsDefaults() throws {
        let s = try XCTUnwrap(OGStatus.parse(statusV2().prefix(16)))
        XCTAssertEqual(s.sentPackets, 10000)
        XCTAssertEqual(s.modeElapsedMs, 0)
        XCTAssertEqual(s.lastResult, 0)
        XCTAssertEqual(s.playbackFile, "")
    }

    func testStatusBetween16And24BytesKeepsDefaults() throws {
        let s = try XCTUnwrap(OGStatus.parse(statusV2().prefix(20)))
        XCTAssertEqual(s.droppedPackets, 5)
        XCTAssertEqual(s.lastResult, 0)
    }

    func testStatusUnder16BytesRejected() {
        XCTAssertNil(OGStatus.parse(statusV2().prefix(15)))
        XCTAssertNil(OGStatus.parse(Data()))
    }

    func testStatusTruncatedFileNameIsIgnored() throws {
        let s = try XCTUnwrap(OGStatus.parse(statusV2().dropLast(3)))
        XCTAssertEqual(s.playbackFile, "")
    }

    func testStatusUnknownModeHasNoMode() throws {
        var bytes = [UInt8](statusV2())
        bytes[2] = 9
        XCTAssertNil(try XCTUnwrap(OGStatus.parse(Data(bytes))).mode)
    }

    // MARK: Audio

    private func audioPacket(firstFrame: UInt32, frames: Int) -> Data {
        var bytes = [UInt8]()
        for shift in stride(from: 0, to: 32, by: 8) { bytes.append(UInt8((firstFrame >> UInt32(shift)) & 0xFF)) }
        for frame in 0 ..< frames {
            for sample in [Int16(frame), Int16(-frame - 1)] {
                let u = UInt16(bitPattern: sample)
                bytes += [UInt8(u & 0xFF), UInt8(u >> 8)]
            }
        }
        return Data(bytes)
    }

    func testAudioPacketLengthsDeriveFrameCount() throws {
        for frames in [1, 44, 60] {
            let packet = try XCTUnwrap(OGAudioPacket.parse(audioPacket(firstFrame: 1234, frames: frames)))
            XCTAssertEqual(packet.frameCount, frames)
            XCTAssertEqual(packet.firstFrame, 1234)
            XCTAssertEqual(packet.byteCount, 4 + frames * 4)
            XCTAssertEqual(packet.interleaved.count, frames * 2)
        }
    }

    func testAudioSamplesAreSignedLittleEndianLeftThenRight() throws {
        let packet = try XCTUnwrap(OGAudioPacket.parse(audioPacket(firstFrame: 0, frames: 3)))
        XCTAssertEqual(packet.interleaved, [0, -1, 1, -2, 2, -3])
    }

    func testAudioFirstFrameUsesAllFourBytes() throws {
        let packet = try XCTUnwrap(OGAudioPacket.parse(audioPacket(firstFrame: 0x0102_0304, frames: 1)))
        XCTAssertEqual(packet.firstFrame, 0x0102_0304)
    }

    func testAudioPartialFrameIsDropped() throws {
        var data = audioPacket(firstFrame: 0, frames: 2)
        data.append(0xFF) // stray byte
        XCTAssertEqual(try XCTUnwrap(OGAudioPacket.parse(data)).frameCount, 2)
    }

    func testAudioTooShortRejected() {
        XCTAssertNil(OGAudioPacket.parse(Data(count: 7)))
    }

    // MARK: Response and commands

    func testResponseParse() throws {
        let r = try XCTUnwrap(OGResponse.parse(Data([0x11, 7, 0xF0, 1, 2])))
        XCTAssertEqual(r.opcode, 0x11)
        XCTAssertEqual(r.requestID, 7)
        XCTAssertEqual(r.result, -16)
        XCTAssertTrue(r.isError)
        XCTAssertEqual(r.payload, [1, 2])
    }

    func testResponseResultKinds() throws {
        XCTAssertTrue(try XCTUnwrap(OGResponse.parse(Data([0x20, 1, 1]))).isEntry)
        let done = try XCTUnwrap(OGResponse.parse(Data([0x20, 1, 0])))
        XCTAssertFalse(done.isEntry)
        XCTAssertFalse(done.isError)
    }

    func testResponseClampedErrnoIsNegative() throws {
        XCTAssertEqual(try XCTUnwrap(OGResponse.parse(Data([0x12, 1, 0x80]))).result, -128)
    }

    func testResponseTooShortRejected() {
        XCTAssertNil(OGResponse.parse(Data([0x11, 1])))
    }

    func testCommandFrame() {
        XCTAssertEqual(OGCommand.frame(opcode: .selectMode, requestID: 3, args: [1]), Data([0x10, 3, 1]))
        XCTAssertEqual(OGCommand.frame(opcode: .startMode, requestID: 4), Data([0x11, 4]))
    }

    func testRequestIDsCycleFromOneTo255() {
        XCTAssertEqual(OGCommand.nextRequestID(after: 1), 2)
        XCTAssertEqual(OGCommand.nextRequestID(after: 254), 255)
        XCTAssertEqual(OGCommand.nextRequestID(after: 255), 1)
    }

    func testBoardErrorMessages() {
        XCTAssertEqual(OGError.board(-16).errorDescription, "The board is busy: stop the running mode first.")
        XCTAssertEqual(OGError.board(-13).errorDescription, "Turn on the stream notifications first.")
        XCTAssertEqual(OGError.board(-99).errorDescription, "The board reported error -99.")
    }
}
