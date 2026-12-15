import Foundation

// OpenGUT BLE protocol. Foundation only, no state: UUIDs, opcodes, command builders and
// parsers. Verified against Firmware/src/ble.c (protocol version 2). All values are little-endian.

enum OGUUID {
    static let service = "4f470001-7e2b-4c5e-9b3a-2d6f70656e47"
    static let audio = "4f470002-7e2b-4c5e-9b3a-2d6f70656e47"
    static let control = "4f470003-7e2b-4c5e-9b3a-2d6f70656e47"
    static let status = "4f470004-7e2b-4c5e-9b3a-2d6f70656e47"
    static let response = "4f470005-7e2b-4c5e-9b3a-2d6f70656e47"
    static let audioIn = "4f470006-7e2b-4c5e-9b3a-2d6f70656e47"

    /// Advertised name is `OpenGUT-XXXX`; used as a fallback when the service UUID filter finds nothing.
    static let namePrefix = "OpenGUT-"
}

/// Live-stream sample rate (Status `stream rate`), per channel.
let ogStreamSampleRate = 4000

enum OGOpcode: UInt8 {
    case streamStart = 0x01
    case streamStop = 0x02
    case selectMode = 0x10
    case startMode = 0x11
    case stopMode = 0x12

    // Later (not used by v1): SD file browser, phone-to-actuator streaming, board clock.
    case listFiles = 0x20
    case selectFile = 0x21
    case phoneStart = 0x30
    case phoneCredits = 0x31
    case phoneEnd = 0x32
    case setTime = 0x40
}

/// Board modes, same numbering as the firmware and LED1-3.
enum OGBoardMode: Int, CaseIterable, Identifiable {
    case record = 0
    case loopback = 1
    case playback = 2

    var id: Int { rawValue }

    var label: String {
        switch self {
        case .record: "Record"
        case .loopback: "Loopback"
        case .playback: "Playback"
        }
    }

    var summary: String {
        switch self {
        case .record: "Mics → SD card"
        case .loopback: "Mics → actuator, live"
        case .playback: "SD file → actuator"
        }
    }
}

/// Which side of the stereo live stream: left = MK1 (ambient), right = MK2 (body).
enum OGChannel {
    case ambient
    case body
}

enum OGError: LocalizedError, Equatable {
    /// A command the board refused; the code is a negative errno from the firmware.
    case board(Int)
    case timeout
    case notConnected
    case missingService
    case missingCharacteristic(String)
    case bluetooth(String)

    var errorDescription: String? {
        switch self {
        case .board(let code):
            switch code {
            case -16: "The board is busy: stop the running mode first."
            case -2: "File not found on the SD card."
            case -22: "Invalid request."
            case -13: "Turn on the stream notifications first."
            case -134: "Only .wav files can be played."
            case -128: "SD card error: is a card inserted?"
            default: "The board reported error \(code)."
            }
        case .timeout: "The board did not answer in time."
        case .notConnected: "Not connected to the board."
        case .missingService: "This device has no OpenGUT service."
        case .missingCharacteristic(let uuid): "OpenGUT characteristic \(uuid) is missing: update the firmware."
        case .bluetooth(let message): message
        }
    }
}

// MARK: - Little-endian reads (callers check the length first)

private extension Array where Element == UInt8 {
    func u16(_ i: Int) -> UInt16 { UInt16(self[i]) | UInt16(self[i + 1]) << 8 }
    func u32(_ i: Int) -> UInt32 { UInt32(u16(i)) | UInt32(u16(i + 2)) << 16 }
    func i16(_ i: Int) -> Int16 { Int16(bitPattern: u16(i)) }
}

// MARK: - Status

/// Decoded Status characteristic: 16 bytes in protocol v1, 24+ in v2.
struct OGStatus: Equatable {
    var version: Int
    var streaming: Bool
    var recording: Bool
    var loopback: Bool
    var modeRunning: Bool
    var phoneStream: Bool
    var selectedMode: Int
    var channels: Int
    var streamRate: Int
    var captureRate: Int
    var sentPackets: Int
    var droppedPackets: Int
    var modeElapsedMs: Int = 0
    var lastResult: Int = 0
    var playbackProgress: Double = 0 // 0.0-1.0
    var playbackFile: String = ""

    var mode: OGBoardMode? { OGBoardMode(rawValue: selectedMode) }

    /// Shorter than 16 bytes is rejected; between 16 and 23 the v2 fields keep their defaults.
    static func parse(_ data: Data) -> OGStatus? {
        let b = [UInt8](data)
        guard b.count >= 16 else { return nil }

        var status = OGStatus(
            version: Int(b[0]),
            streaming: b[1] & 0x01 != 0,
            recording: b[1] & 0x02 != 0,
            loopback: b[1] & 0x04 != 0,
            modeRunning: b[1] & 0x08 != 0,
            phoneStream: b[1] & 0x10 != 0,
            selectedMode: Int(b[2]),
            channels: Int(b[3]),
            streamRate: Int(b.u16(4)),
            captureRate: Int(b.u16(6)),
            sentPackets: Int(b.u32(8)),
            droppedPackets: Int(b.u32(12))
        )

        if b.count >= 24 {
            status.modeElapsedMs = Int(b.u32(16))
            status.lastResult = Int(Int8(bitPattern: b[20]))
            status.playbackProgress = Double(b.u16(21)) / 1000.0
            let nameLength = Int(b[23])
            if b.count >= 24 + nameLength {
                status.playbackFile = String(decoding: b[24 ..< 24 + nameLength], as: UTF8.self)
            }
        }
        return status
    }
}

// MARK: - Audio

/// One Audio notification: `[u32 first_frame][int16 L, int16 R] x N`, with N derived from the length.
struct OGAudioPacket: Equatable {
    let firstFrame: UInt32
    /// L, R, L, R, ...
    let interleaved: [Int16]
    /// Length of the notification as received (diagnostic: shows what the link carries).
    let byteCount: Int

    var frameCount: Int { interleaved.count / 2 }

    static func parse(_ data: Data) -> OGAudioPacket? {
        let b = [UInt8](data)
        guard b.count >= 8 else { return nil }

        let frames = (b.count - 4) / 4
        var samples = [Int16]()
        samples.reserveCapacity(frames * 2)
        for i in 0 ..< frames * 2 {
            samples.append(b.i16(4 + i * 2))
        }
        return OGAudioPacket(firstFrame: b.u32(0), interleaved: samples, byteCount: b.count)
    }
}

// MARK: - Control and Response

enum OGCommand {
    /// `[opcode][request id][args]`. The firmware's bare single-byte form is legacy; always send this one.
    static func frame(opcode: OGOpcode, requestID: UInt8, args: [UInt8] = []) -> Data {
        Data([opcode.rawValue, requestID] + args)
    }

    /// Request ids cycle 1...255.
    static func nextRequestID(after id: UInt8) -> UInt8 {
        id == 255 ? 1 : id + 1
    }
}

/// One Response notification: `[u8 opcode][u8 request id][i8 result][payload]`.
struct OGResponse: Equatable {
    let opcode: UInt8
    let requestID: UInt8
    /// 0 = done, 1 = list entry (more follow), negative = errno (clamped to -128).
    let result: Int
    let payload: [UInt8]

    var isEntry: Bool { result == 1 }
    var isError: Bool { result < 0 }

    static func parse(_ data: Data) -> OGResponse? {
        let b = [UInt8](data)
        guard b.count >= 3 else { return nil }
        return OGResponse(opcode: b[0], requestID: b[1], result: Int(Int8(bitPattern: b[2])), payload: Array(b[3...]))
    }
}
