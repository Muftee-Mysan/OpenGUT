import SwiftUI

/// Two stacked plots on one time axis and one vertical scale: ambient (MK1, left) on top, body
/// (MK2, right) below. The live view is independent of the board's modes.
struct LiveView: View {
    let device: OGDevice

    /// Fixed vertical zoom steps; the same scale for both channels so they can be compared.
    private static let zoomSteps = [1, 2, 4, 8, 16, 32, 64]
    @AppStorage("liveZoomIndex") private var zoomIndex = 3

    var body: some View {
        let streaming = device.status?.streaming ?? false
        let zoom = Self.zoomSteps[min(max(zoomIndex, 0), Self.zoomSteps.count - 1)]

        VStack(spacing: 8) {
            plot("Ambient mic (MK1 · left)", channel: .ambient, color: .accentColor, zoom: zoom, live: streaming)
            plot("Body mic (MK2 · right)", channel: .body, color: .orange, zoom: zoom, live: streaming)

            StreamCaption(device: device, zoom: zoom, live: streaming)

            HStack {
                Button {
                    Task { streaming ? await device.stopLiveView() : await device.startLiveView() }
                } label: {
                    Label(streaming ? "Stop live view" : "Start live view",
                          systemImage: streaming ? "eye.slash" : "eye")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
                .disabled(device.isBusy || device.status == nil)

                Button("Zoom out", systemImage: "minus.magnifyingglass") { zoomIndex -= 1 }
                    .labelStyle(.iconOnly)
                    .buttonStyle(.bordered)
                    .disabled(zoomIndex <= 0)
                Text("×\(zoom)").monospacedDigit().frame(minWidth: 40)
                Button("Zoom in", systemImage: "plus.magnifyingglass") { zoomIndex += 1 }
                    .labelStyle(.iconOnly)
                    .buttonStyle(.bordered)
                    .disabled(zoomIndex >= Self.zoomSteps.count - 1)
            }
        }
    }

    private func plot(_ title: String, channel: OGChannel, color: Color, zoom: Int, live: Bool) -> some View {
        GroupBox {
            WaveformView(buffer: device.buffer, channel: channel, color: color, zoom: zoom, isLive: live)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } label: {
            Text(title).font(.subheadline)
        }
        .frame(maxHeight: .infinity)
    }
}

/// Window, scale, how much has arrived and how much was lost, plus the link diagnostics. Polls the
/// buffer twice a second rather than observing it per packet.
private struct StreamCaption: View {
    let device: OGDevice
    let zoom: Int
    let live: Bool

    var body: some View {
        TimelineView(.periodic(from: .now, by: 0.5)) { _ in
            let stats = device.buffer.stats
            VStack(spacing: 2) {
                Text(streamText(stats))
                Text(linkText)
            }
            .font(.footnote)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
        }
    }

    private func streamText(_ stats: LiveSignalBuffer.Stats) -> String {
        let scale = String(format: zoom > 4 ? "%.1f" : "%.0f", 100.0 / Double(zoom))
        let seconds = stats.receivedFrames / ogStreamSampleRate
        let lost = String(format: "%.1f", stats.lostPercent)
        return "Last 5 s · ±\(scale) % full scale · \(seconds) s received · lost \(lost) %"
    }

    private var linkText: String {
        var parts: [String] = []
        if let link = device.linkInfo { parts.append("write ≤ \(link.writeWithoutResponseLength) B") }
        if let bytes = device.lastAudioPacketBytes { parts.append("audio packet \(bytes) B (\((bytes - 4) / 4) frames)") }
        if let dropped = device.status?.droppedPackets, live { parts.append("board dropped \(dropped)") }
        return parts.isEmpty ? " " : parts.joined(separator: " · ")
    }
}
