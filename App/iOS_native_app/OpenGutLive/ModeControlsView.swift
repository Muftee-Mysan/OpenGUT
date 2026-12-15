import SwiftUI

func formatElapsed(_ ms: Int) -> String {
    let seconds = ms / 1000
    return String(format: "%02d:%02d", seconds / 60, seconds % 60)
}

/// Mode selector and Start/Stop, mirroring the PCB buttons. The board's Status is the source of
/// truth, so a press on the PCB shows up here too.
struct ModeControlsView: View {
    let device: OGDevice

    var body: some View {
        let status = device.status
        let running = status?.modeRunning ?? false
        let mode = status?.mode ?? .record

        GroupBox {
            VStack(spacing: 10) {
                Picker("Mode", selection: Binding(
                    get: { mode },
                    set: { selected in Task { await device.selectMode(selected) } }
                )) {
                    ForEach(OGBoardMode.allCases) { Text($0.label).tag($0) }
                }
                .pickerStyle(.segmented)
                .disabled(running || device.isBusy || status == nil)

                Text(description(mode: mode, status: status))
                    .font(.footnote)
                    .foregroundStyle(.secondary)

                Button {
                    Task { running ? await device.stopMode() : await device.startMode() }
                } label: {
                    Label(buttonTitle(running: running, mode: mode, status: status),
                          systemImage: running ? "stop.fill" : (mode == .record ? "record.circle" : "play.fill"))
                        .monospacedDigit()
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .tint(running ? .red : .accentColor)
                .disabled(device.isBusy || status == nil)

                if !running, let status, status.lastResult < 0 {
                    Text("Last run failed: \(OGError.board(status.lastResult).localizedDescription)")
                        .font(.footnote)
                        .foregroundStyle(.red)
                }
            }
        }
    }

    private func description(mode: OGBoardMode, status: OGStatus?) -> String {
        if mode == .playback, let file = status?.playbackFile, !file.isEmpty {
            return "\(mode.summary): \(file)"
        }
        return mode.summary
    }

    private func buttonTitle(running: Bool, mode: OGBoardMode, status: OGStatus?) -> String {
        if running { return "Stop \(mode.label.lowercased()) · \(formatElapsed(status?.modeElapsedMs ?? 0))" }
        return "Start \(mode.label.lowercased())"
    }
}
