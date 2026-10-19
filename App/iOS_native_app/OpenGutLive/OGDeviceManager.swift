import Foundation
import Observation

/// Scanning and connection state for every board. Owns the app's single `OGCentral` (and so the
/// one `CBCentralManager`) and one `OGDevice` per peripheral, keyed by its identifier, so several
/// boards can be connected at once.
@MainActor
@Observable
final class OGDeviceManager {
    private(set) var bluetoothState: OGBluetoothState = .unknown
    private(set) var isScanning = false
    private(set) var devices: [OGDevice] = []
    /// A notice for the device list (connection failed, board went away). Cleared by the UI.
    var message: String?

    @ObservationIgnored private let central = OGCentral()
    @ObservationIgnored private var eventTask: Task<Void, Never>?

    init() {
        bluetoothState = central.state
        eventTask = Task { [weak self, events = central.events] in
            for await event in events {
                self?.handle(event)
            }
        }
    }

    // MARK: Scanning

    func startScan() {
        // Boards that are not connected are re-found by the scan; connected ones stay listed.
        devices.removeAll { $0.connectionState == .disconnected }
        isScanning = true
        central.startScan()
    }

    func stopScan() {
        central.stopScan()
    }

    // MARK: Connecting

    func connect(_ device: OGDevice) async {
        guard device.connectionState == .disconnected else { return }
        device.markConnecting()
        isScanning = false

        do {
            let transport = try await central.connect(device.id)
            device.attach(transport)
            try await transport.setUp()
            device.markConnected()
        } catch {
            central.disconnect(device.id)
            device.detach()
            message = "Could not connect to \(device.name): \(error.localizedDescription)"
        }
    }

    func disconnect(_ device: OGDevice) {
        central.disconnect(device.id)
        device.detach()
    }

    // MARK: Events

    private func handle(_ event: OGCentralEvent) {
        switch event {
        case .stateChanged(let state):
            bluetoothState = state

        case .discovered(let found):
            if let known = devices.first(where: { $0.id == found.id }) {
                known.name = found.name
                known.rssi = found.rssi
            } else {
                devices.append(OGDevice(discovered: found))
            }

        case .scanFinished:
            isScanning = false

        case .disconnected(let id, let error):
            guard let device = devices.first(where: { $0.id == id }) else { return }
            let wasConnected = device.connectionState == .connected
            device.detach()
            if wasConnected {
                message = "Disconnected from \(device.name)" + (error.map { ": \($0)" } ?? ".")
            }
        }
    }
}
