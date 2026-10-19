import SwiftUI

/// Scan, connect and disconnect boards. Tapping a connected board opens its controls and live view.
struct DeviceListView: View {
    @Environment(OGDeviceManager.self) private var manager
    @State private var selected: OGDevice?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Button {
                        manager.startScan()
                    } label: {
                        HStack {
                            Label(manager.isScanning ? "Scanning…" : "Find OpenGUT board", systemImage: "dot.radiowaves.left.and.right")
                            Spacer()
                            if manager.isScanning { ProgressView() }
                        }
                    }
                    .disabled(manager.isScanning || manager.bluetoothState != .poweredOn)
                } footer: {
                    if let notice = bluetoothNotice { Text(notice) }
                }

                if manager.bluetoothState == .unauthorized { settingsSection }

                Section("Boards") {
                    if sortedDevices.isEmpty {
                        Text(manager.isScanning ? "Looking for boards…" : "Turn the PCB on, then tap “Find OpenGUT board”.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(sortedDevices) { device in
                        DeviceRow(device: device) { open(device) }
                            .swipeActions {
                                if device.connectionState == .connected {
                                    Button("Disconnect", role: .destructive) { manager.disconnect(device) }
                                }
                            }
                    }
                }
            }
            .navigationTitle("OpenGUT Live")
            .navigationDestination(item: $selected) { DeviceView(device: $0) }
            .alert("OpenGUT Live", isPresented: messageBinding) {
                Button("OK", role: .cancel) {}
            } message: {
                Text(manager.message ?? "")
            }
        }
    }

    private var sortedDevices: [OGDevice] {
        manager.devices.sorted {
            ($0.connectionState == .connected ? 0 : 1, $0.name) < ($1.connectionState == .connected ? 0 : 1, $1.name)
        }
    }

    private var messageBinding: Binding<Bool> {
        Binding(get: { manager.message != nil }, set: { if !$0 { manager.message = nil } })
    }

    private var bluetoothNotice: String? {
        switch manager.bluetoothState {
        case .poweredOn: nil
        case .poweredOff: "Bluetooth is off. Turn it on to find the board."
        case .unauthorized: "Bluetooth access is off for OpenGUT Live."
        case .unsupported: "This device does not support Bluetooth LE."
        case .unknown, .resetting: "Waiting for Bluetooth…"
        }
    }

    @ViewBuilder
    private var settingsSection: some View {
        #if canImport(UIKit)
        Section {
            Button("Open Settings") {
                if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
            }
        }
        #endif
    }

    private func open(_ device: OGDevice) {
        switch device.connectionState {
        case .connected:
            selected = device
        case .disconnected:
            Task {
                await manager.connect(device)
                if device.connectionState == .connected { selected = device }
            }
        case .connecting:
            break
        }
    }
}

private struct DeviceRow: View {
    let device: OGDevice
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack {
                Image(systemName: "waveform").foregroundStyle(Color.accentColor)
                VStack(alignment: .leading) {
                    Text(device.name).foregroundStyle(.primary)
                    Text(subtitle).font(.footnote).foregroundStyle(.secondary)
                }
                Spacer()
                switch device.connectionState {
                case .connecting: ProgressView()
                case .connected: Image(systemName: "link").foregroundStyle(.secondary)
                case .disconnected: Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                }
            }
        }
    }

    private var subtitle: String {
        switch device.connectionState {
        case .connected: "Connected"
        case .connecting: "Connecting…"
        case .disconnected: "\(device.rssi) dBm" + (device.foundBy == .namePrefix ? " · found by name" : "")
        }
    }
}
