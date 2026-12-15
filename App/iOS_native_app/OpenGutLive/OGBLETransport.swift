import CoreBluetooth
import Foundation
import OSLog

// The only file that imports CoreBluetooth. Two types:
//  - OGCentral: the app's single CBCentralManager (scan, connect), exposed as plain Swift.
//  - OGPeripheralTransport: one connected board (discover, subscribe, write), exposed as AsyncStreams.
// Everything runs on the main queue, so both are @MainActor; the CoreBluetooth callbacks are
// nonisolated and hop in with `MainActor.assumeIsolated`.

private let log = Logger(subsystem: "org.opengut.live", category: "ble")

private let serviceCBUUID = CBUUID(string: OGUUID.service)
private let audioCBUUID = CBUUID(string: OGUUID.audio)
private let controlCBUUID = CBUUID(string: OGUUID.control)
private let statusCBUUID = CBUUID(string: OGUUID.status)
private let responseCBUUID = CBUUID(string: OGUUID.response)
private let audioInCBUUID = CBUUID(string: OGUUID.audioIn)

// MARK: - Plain types shared with the rest of the app

enum OGBluetoothState: Equatable {
    case unknown, resetting, unsupported, unauthorized, poweredOff, poweredOn
}

struct OGDiscoveredDevice: Identifiable, Equatable {
    enum FoundBy: Equatable {
        case serviceUUID
        case namePrefix
    }

    let id: UUID
    var name: String
    var rssi: Int
    var foundBy: FoundBy
}

enum OGCentralEvent {
    case stateChanged(OGBluetoothState)
    case discovered(OGDiscoveredDevice)
    case scanFinished
    case disconnected(id: UUID, error: String?)
}

struct OGLinkInfo: Equatable {
    /// `maximumWriteValueLength(for: .withoutResponse)`: the MTU diagnostic. iOS cannot request an MTU.
    var writeWithoutResponseLength: Int
    var writeWithResponseLength: Int
}

// MARK: - Central

@MainActor
final class OGCentral: NSObject, CBCentralManagerDelegate {
    let events: AsyncStream<OGCentralEvent>
    private let eventContinuation: AsyncStream<OGCentralEvent>.Continuation

    private var manager: CBCentralManager!
    private var peripherals: [UUID: CBPeripheral] = [:]
    private var transports: [UUID: OGPeripheralTransport] = [:]
    private var connectWaiters: [UUID: CheckedContinuation<OGPeripheralTransport, Error>] = [:]
    private var connectTimeouts: [UUID: Task<Void, Never>] = [:]
    private var scanTask: Task<Void, Never>?
    private var scanFoundAny = false
    private var scanIsUnfiltered = false

    /// Creates the one CBCentralManager; the Bluetooth permission prompt appears now.
    override init() {
        (events, eventContinuation) = AsyncStream.makeStream(of: OGCentralEvent.self)
        super.init()
        manager = CBCentralManager(delegate: self, queue: nil)
    }

    var state: OGBluetoothState { Self.map(manager.state) }

    // MARK: Scanning

    /// Scans filtered by the OpenGUT service UUID. If nothing turns up after `fallbackAfter`, rescans
    /// unfiltered and accepts devices named `OpenGUT-*` (each device records which way it was found).
    func startScan(duration: Duration = .seconds(10), fallbackAfter: Duration = .seconds(4)) {
        stopScan()
        guard manager.state == .poweredOn else {
            eventContinuation.yield(.scanFinished)
            return
        }

        scanFoundAny = false
        scanIsUnfiltered = false
        manager.scanForPeripherals(withServices: [serviceCBUUID], options: nil)

        scanTask = Task { [weak self] in
            try? await Task.sleep(for: fallbackAfter)
            guard let self, !Task.isCancelled else { return }
            if !self.scanFoundAny {
                log.info("No board found by service UUID; scanning for the \(OGUUID.namePrefix, privacy: .public) name prefix")
                self.manager.stopScan()
                self.scanIsUnfiltered = true
                self.manager.scanForPeripherals(withServices: nil, options: nil)
            }
            try? await Task.sleep(for: duration - fallbackAfter)
            guard !Task.isCancelled else { return }
            self.finishScan()
        }
    }

    func stopScan() {
        guard scanTask != nil else { return }
        finishScan()
    }

    private func finishScan() {
        scanTask?.cancel()
        scanTask = nil
        manager.stopScan()
        eventContinuation.yield(.scanFinished)
    }

    // MARK: Connecting

    /// Connects and returns the transport, which still needs `setUp()`.
    func connect(_ id: UUID, timeout: Duration = .seconds(15)) async throws -> OGPeripheralTransport {
        guard let peripheral = peripherals[id] else {
            throw OGError.bluetooth("The board is no longer available: scan again.")
        }
        stopScan()

        let transport = OGPeripheralTransport(peripheral: peripheral)
        transports[id] = transport

        return try await withCheckedThrowingContinuation { continuation in
            connectWaiters[id] = continuation
            connectTimeouts[id] = Task { [weak self] in
                try? await Task.sleep(for: timeout)
                guard let self, !Task.isCancelled else { return }
                self.failConnect(id, with: OGError.timeout)
                self.manager.cancelPeripheralConnection(peripheral)
            }
            manager.connect(peripheral, options: nil)
        }
    }

    func disconnect(_ id: UUID) {
        guard let peripheral = peripherals[id] else { return }
        manager.cancelPeripheralConnection(peripheral)
    }

    private func completeConnect(_ id: UUID) {
        connectTimeouts.removeValue(forKey: id)?.cancel()
        if let waiter = connectWaiters.removeValue(forKey: id), let transport = transports[id] {
            waiter.resume(returning: transport)
        }
    }

    private func failConnect(_ id: UUID, with error: Error) {
        connectTimeouts.removeValue(forKey: id)?.cancel()
        transports.removeValue(forKey: id)
        connectWaiters.removeValue(forKey: id)?.resume(throwing: error)
    }

    // MARK: CBCentralManagerDelegate

    nonisolated func centralManagerDidUpdateState(_ central: CBCentralManager) {
        MainActor.assumeIsolated {
            let state = Self.map(central.state)
            if state != .poweredOn {
                // CoreBluetooth drops every link when the radio goes away.
                for id in Array(transports.keys) {
                    transports.removeValue(forKey: id)?.handleDisconnect()
                    eventContinuation.yield(.disconnected(id: id, error: "Bluetooth is not available."))
                }
            }
            eventContinuation.yield(.stateChanged(state))
        }
    }

    nonisolated func centralManager(_ central: CBCentralManager,
                                    didDiscover peripheral: CBPeripheral,
                                    advertisementData: [String: Any],
                                    rssi RSSI: NSNumber) {
        let advertisedName = advertisementData[CBAdvertisementDataLocalNameKey] as? String
        let services = advertisementData[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID] ?? []
        let rssi = RSSI.intValue

        MainActor.assumeIsolated {
            let name = advertisedName ?? peripheral.name ?? ""
            let foundBy: OGDiscoveredDevice.FoundBy
            if services.contains(serviceCBUUID) || !scanIsUnfiltered {
                foundBy = .serviceUUID
            } else if name.hasPrefix(OGUUID.namePrefix) {
                foundBy = .namePrefix
            } else {
                return
            }

            scanFoundAny = true
            peripherals[peripheral.identifier] = peripheral
            log.info("Found \(name, privacy: .public) (\(rssi) dBm) by \(foundBy == .serviceUUID ? "service UUID" : "name prefix", privacy: .public)")
            eventContinuation.yield(.discovered(OGDiscoveredDevice(
                id: peripheral.identifier,
                name: name.isEmpty ? "OpenGUT board" : name,
                rssi: rssi == 127 ? 0 : rssi,
                foundBy: foundBy
            )))
        }
    }

    nonisolated func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        let id = peripheral.identifier
        MainActor.assumeIsolated { completeConnect(id) }
    }

    nonisolated func centralManager(_ central: CBCentralManager,
                                    didFailToConnect peripheral: CBPeripheral,
                                    error: Error?) {
        let id = peripheral.identifier
        let message = error?.localizedDescription ?? "The connection failed."
        MainActor.assumeIsolated { failConnect(id, with: OGError.bluetooth(message)) }
    }

    nonisolated func centralManager(_ central: CBCentralManager,
                                    didDisconnectPeripheral peripheral: CBPeripheral,
                                    error: Error?) {
        let id = peripheral.identifier
        let message = error?.localizedDescription
        MainActor.assumeIsolated {
            if connectWaiters[id] != nil {
                failConnect(id, with: OGError.bluetooth(message ?? "The connection failed."))
            }
            transports.removeValue(forKey: id)?.handleDisconnect()
            eventContinuation.yield(.disconnected(id: id, error: message))
        }
    }

    private static func map(_ state: CBManagerState) -> OGBluetoothState {
        switch state {
        case .unknown: .unknown
        case .resetting: .resetting
        case .unsupported: .unsupported
        case .unauthorized: .unauthorized
        case .poweredOff: .poweredOff
        case .poweredOn: .poweredOn
        @unknown default: .unknown
        }
    }
}

// MARK: - One peripheral

@MainActor
final class OGPeripheralTransport: NSObject, CBPeripheralDelegate {
    static let responseTimeout: Duration = .seconds(8)

    let audio: AsyncStream<OGAudioPacket>
    let status: AsyncStream<OGStatus>
    /// Responses nobody is waiting for (for example credits pushed by the board, later).
    let unsolicitedResponses: AsyncStream<OGResponse>

    private let audioContinuation: AsyncStream<OGAudioPacket>.Continuation
    private let statusContinuation: AsyncStream<OGStatus>.Continuation
    private let unsolicitedContinuation: AsyncStream<OGResponse>.Continuation

    private let peripheral: CBPeripheral
    private var controlCharacteristic: CBCharacteristic?
    private(set) var linkInfo: OGLinkInfo?

    private var servicesWaiter: CheckedContinuation<Void, Error>?
    private var characteristicsWaiter: CheckedContinuation<Void, Error>?
    private var notifyWaiters: [CBUUID: CheckedContinuation<Void, Error>] = [:]

    private struct PendingKey: Hashable {
        let opcode: UInt8
        let requestID: UInt8
    }

    private struct Pending {
        var continuation: CheckedContinuation<[OGResponse], Error>
        var replies: [OGResponse] = []
        var timeout: Task<Void, Never>
    }

    private var pending: [PendingKey: Pending] = [:]
    private var nextRequestID: UInt8 = 1

    init(peripheral: CBPeripheral) {
        self.peripheral = peripheral
        (audio, audioContinuation) = AsyncStream.makeStream(of: OGAudioPacket.self)
        (status, statusContinuation) = AsyncStream.makeStream(of: OGStatus.self)
        (unsolicitedResponses, unsolicitedContinuation) = AsyncStream.makeStream(of: OGResponse.self)
        super.init()
        peripheral.delegate = self
    }

    var name: String { peripheral.name ?? "OpenGUT board" }

    var isConnected: Bool { peripheral.state == .connected }

    // MARK: Set-up

    /// Discovers the service and its five characteristics, subscribes to Response, Status and Audio
    /// (in that order), and asks for the Status once. Audio only flows after the stream is started.
    func setUp() async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            servicesWaiter = continuation
            peripheral.discoverServices([serviceCBUUID])
        }
        guard let service = peripheral.services?.first(where: { $0.uuid == serviceCBUUID }) else {
            throw OGError.missingService
        }

        let wanted = [audioCBUUID, controlCBUUID, statusCBUUID, responseCBUUID, audioInCBUUID]
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            characteristicsWaiter = continuation
            peripheral.discoverCharacteristics(wanted, for: service)
        }

        func find(_ uuid: CBUUID) throws -> CBCharacteristic {
            guard let found = service.characteristics?.first(where: { $0.uuid == uuid }) else {
                throw OGError.missingCharacteristic(uuid.uuidString)
            }
            return found
        }
        let audio = try find(audioCBUUID)
        let control = try find(controlCBUUID)
        let status = try find(statusCBUUID)
        let response = try find(responseCBUUID)
        _ = try find(audioInCBUUID) // Later: phone-to-actuator audio. Fail early on old firmware.
        controlCharacteristic = control

        for characteristic in [response, status, audio] {
            try await setNotify(characteristic)
        }
        peripheral.readValue(for: status) // the value arrives like a notification

        let info = OGLinkInfo(
            writeWithoutResponseLength: peripheral.maximumWriteValueLength(for: .withoutResponse),
            writeWithResponseLength: peripheral.maximumWriteValueLength(for: .withResponse)
        )
        linkInfo = info
        log.info("Link ready: max write without response \(info.writeWithoutResponseLength) B, with response \(info.writeWithResponseLength) B")
    }

    private func setNotify(_ characteristic: CBCharacteristic) async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            notifyWaiters[characteristic.uuid] = continuation
            peripheral.setNotifyValue(true, for: characteristic)
        }
    }

    // MARK: Commands

    /// Sends `[opcode][request id][args]` and returns every reply up to the final one. Throws
    /// `OGError.board` for a negative result and `OGError.timeout` after `responseTimeout`.
    @discardableResult
    func send(_ opcode: OGOpcode, args: [UInt8] = []) async throws -> [OGResponse] {
        guard isConnected, let control = controlCharacteristic else { throw OGError.notConnected }

        let requestID = nextRequestID
        nextRequestID = OGCommand.nextRequestID(after: requestID)
        let key = PendingKey(opcode: opcode.rawValue, requestID: requestID)
        let frame = OGCommand.frame(opcode: opcode, requestID: requestID, args: args)

        return try await withCheckedThrowingContinuation { continuation in
            let timeout = Task { [weak self] in
                try? await Task.sleep(for: Self.responseTimeout)
                guard !Task.isCancelled else { return }
                self?.complete(key, with: .failure(OGError.timeout))
            }
            pending[key] = Pending(continuation: continuation, timeout: timeout)
            peripheral.writeValue(frame, for: control, type: .withResponse)
        }
    }

    private func complete(_ key: PendingKey, with result: Result<[OGResponse], Error>) {
        guard let entry = pending.removeValue(forKey: key) else { return }
        entry.timeout.cancel()
        entry.continuation.resume(with: result)
    }

    private func handle(_ response: OGResponse) {
        let key = PendingKey(opcode: response.opcode, requestID: response.requestID)
        guard var entry = pending[key] else {
            unsolicitedContinuation.yield(response)
            return
        }

        if response.isError {
            complete(key, with: .failure(OGError.board(response.result)))
        } else if response.isEntry {
            entry.replies.append(response)
            pending[key] = entry
        } else {
            entry.replies.append(response)
            complete(key, with: .success(entry.replies))
        }
    }

    // MARK: Disconnect

    /// The link is gone: fail everything in flight and end the streams.
    func handleDisconnect() {
        servicesWaiter?.resume(throwing: OGError.notConnected)
        servicesWaiter = nil
        characteristicsWaiter?.resume(throwing: OGError.notConnected)
        characteristicsWaiter = nil
        for waiter in notifyWaiters.values { waiter.resume(throwing: OGError.notConnected) }
        notifyWaiters.removeAll()
        for key in Array(pending.keys) { complete(key, with: .failure(OGError.notConnected)) }

        audioContinuation.finish()
        statusContinuation.finish()
        unsolicitedContinuation.finish()
    }

    // MARK: CBPeripheralDelegate

    nonisolated func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        let message = error?.localizedDescription
        MainActor.assumeIsolated {
            servicesWaiter?.resume(with: Self.result(message))
            servicesWaiter = nil
        }
    }

    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didDiscoverCharacteristicsFor service: CBService,
                                error: Error?) {
        let message = error?.localizedDescription
        MainActor.assumeIsolated {
            characteristicsWaiter?.resume(with: Self.result(message))
            characteristicsWaiter = nil
        }
    }

    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didUpdateNotificationStateFor characteristic: CBCharacteristic,
                                error: Error?) {
        let uuid = characteristic.uuid
        let message = error?.localizedDescription
        MainActor.assumeIsolated {
            notifyWaiters.removeValue(forKey: uuid)?.resume(with: Self.result(message))
        }
    }

    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didUpdateValueFor characteristic: CBCharacteristic,
                                error: Error?) {
        let uuid = characteristic.uuid
        let value = characteristic.value
        if let error {
            log.error("Value update for \(uuid.uuidString, privacy: .public) failed: \(error.localizedDescription, privacy: .public)")
            return
        }
        guard let value else { return }

        MainActor.assumeIsolated {
            switch uuid {
            case audioCBUUID:
                if let packet = OGAudioPacket.parse(value) { audioContinuation.yield(packet) }
            case statusCBUUID:
                if let parsed = OGStatus.parse(value) { statusContinuation.yield(parsed) }
            case responseCBUUID:
                if let response = OGResponse.parse(value) { handle(response) }
            default:
                break
            }
        }
    }

    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didWriteValueFor characteristic: CBCharacteristic,
                                error: Error?) {
        guard let error else { return }
        let message = error.localizedDescription
        MainActor.assumeIsolated {
            for key in Array(pending.keys) { complete(key, with: .failure(OGError.bluetooth(message))) }
        }
    }

    private nonisolated static func result(_ errorMessage: String?) -> Result<Void, Error> {
        if let errorMessage { .failure(OGError.bluetooth(errorMessage)) } else { .success(()) }
    }
}
