import SwiftUI

/// One connected board: mode controls on top, the live view below.
struct DeviceView: View {
    let device: OGDevice

    @Environment(OGDeviceManager.self) private var manager
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 12) {
            ModeControlsView(device: device)
            LiveView(device: device)
        }
        .padding([.horizontal, .bottom])
        .navigationTitle(device.name)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .toolbar {
            Button("Disconnect", systemImage: "link.badge.plus") {
                manager.disconnect(device)
            }
            .labelStyle(.titleOnly)
        }
        .onChange(of: device.connectionState) { _, state in
            if state == .disconnected { dismiss() }
        }
        .alert("OpenGUT Live", isPresented: errorBinding) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(device.errorMessage ?? "")
        }
    }

    private var errorBinding: Binding<Bool> {
        Binding(get: { device.errorMessage != nil }, set: { if !$0 { device.errorMessage = nil } })
    }
}
