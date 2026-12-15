import Foundation
import Observation

/// One OpenGUT board as the UI sees it: connection state, the latest Status, the live buffer and
/// the commands. Status from the board is the source of truth; a command never assumes it worked.
@MainActor
@Observable
final class OGDevice: Identifiable {
    enum ConnectionState: Equatable {
        case disconnected
        case connecting
        case connected
    }

    let id: UUID
    var name: String
    var rssi: Int
    var foundBy: OGDiscoveredDevice.FoundBy

    private(set) var connectionState: ConnectionState = .disconnected
    private(set) var status: OGStatus?
    private(set) var linkInfo: OGLinkInfo?
    /// Size of the most recent Audio notification (diagnostic: shows the MTU actually in use).
    private(set) var lastAudioPacketBytes: Int?
    private(set) var isBusy = false
    var errorMessage: String?

    /// Not observed: the plots poll it on a timer instead of invalidating views per packet.
    @ObservationIgnored let buffer = LiveSignalBuffer()
    @ObservationIgnored private var transport: OGPeripheralTransport?
    @ObservationIgnored private var streamTasks: [Task<Void, Never>] = []

    init(discovered: OGDiscoveredDevice) {
        id = discovered.id
        name = discovered.name
        rssi = discovered.rssi
        foundBy = discovered.foundBy
    }

    // MARK: Link lifecycle (driven by OGDeviceManager)

    func markConnecting() {
        connectionState = .connecting
    }

    func attach(_ transport: OGPeripheralTransport) {
        self.transport = transport
        buffer.clear()
        lastAudioPacketBytes = nil

        streamTasks = [
            Task { [weak self] in
                for await status in transport.status {
                    self?.status = status
                }
            },
            Task { [weak self] in
                for await packet in transport.audio {
                    guard let self else { return }
                    buffer.append(packet)
                    if lastAudioPacketBytes != packet.byteCount { lastAudioPacketBytes = packet.byteCount }
                }
            },
        ]
    }

    func markConnected() {
        linkInfo = transport?.linkInfo
        connectionState = .connected
    }

    func detach() {
        streamTasks.forEach { $0.cancel() }
        streamTasks = []
        transport = nil
        status = nil
        linkInfo = nil
        isBusy = false
        connectionState = .disconnected
    }

    // MARK: Commands

    func selectMode(_ mode: OGBoardMode) async {
        await run { try await $0.send(.selectMode, args: [UInt8(mode.rawValue)]) }
    }

    func startMode() async {
        await run { try await $0.send(.startMode) }
    }

    func stopMode() async {
        await run { try await $0.send(.stopMode) }
    }

    func startLiveView() async {
        buffer.clear()
        await run { try await $0.send(.streamStart) }
    }

    func stopLiveView() async {
        await run { try await $0.send(.streamStop) }
    }

    private func run(_ command: (OGPeripheralTransport) async throws -> Void) async {
        guard let transport else { return }
        isBusy = true
        defer { isBusy = false }
        do {
            try await command(transport)
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

extension OGDevice: Hashable {
    nonisolated static func == (lhs: OGDevice, rhs: OGDevice) -> Bool { lhs.id == rhs.id }
    nonisolated func hash(into hasher: inout Hasher) { hasher.combine(id) }
}
