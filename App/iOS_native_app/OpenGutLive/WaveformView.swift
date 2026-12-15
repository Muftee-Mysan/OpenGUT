import SwiftUI

/// One channel of the rolling buffer as a min/max envelope per pixel column, oldest on the left.
/// Plain `Canvas` (no Swift Charts); it renders asynchronously, so the decimation of the
/// 20,000 samples happens off the main thread. Dropped-packet gaps get a red band.
struct WaveformView: View {
    let buffer: LiveSignalBuffer
    let channel: OGChannel
    let color: Color
    /// Vertical zoom: 1 shows the full 16-bit range, 8 shows ±1/8 of it, and so on.
    let zoom: Int
    /// Redraw continuously while true (the stream is running); freeze otherwise.
    let isLive: Bool

    @Environment(\.displayScale) private var displayScale

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30.0, paused: !isLive)) { timeline in
            // The canvas must depend on the timeline date, or SwiftUI sees identical inputs and
            // skips the redraw: the buffer is a reference type it cannot compare.
            let tick = timeline.date
            Canvas(rendersAsynchronously: true) { context, size in
                _ = tick
                draw(into: &context, size: size)
            }
        }
        .accessibilityHidden(true)
    }

    private func draw(into context: inout GraphicsContext, size: CGSize) {
        guard size.width > 0, size.height > 0 else { return }

        let columns = max(1, Int(size.width * displayScale))
        let envelope = buffer.envelope(channel: channel, columns: columns)
        let columnWidth = size.width / CGFloat(columns)
        let mid = size.height / 2
        // Fixed scale: quiet stays flat, loud stays loud. Peaks beyond it clip at the edge.
        let scale = mid / (32768.0 / CGFloat(zoom))

        // Dropped audio: merge neighbouring columns into bands.
        var x = 0
        while x < columns {
            guard envelope.gaps[x] else { x += 1; continue }
            var end = x
            while end + 1 < columns, envelope.gaps[end + 1] { end += 1 }
            let band = CGRect(x: CGFloat(x) * columnWidth, y: 0,
                              width: CGFloat(end - x + 1) * columnWidth, height: size.height)
            context.fill(Path(band), with: .color(.red.opacity(0.2)))
            x = end + 1
        }

        var midline = Path()
        midline.move(to: CGPoint(x: 0, y: mid))
        midline.addLine(to: CGPoint(x: size.width, y: mid))
        context.stroke(midline, with: .color(color.opacity(0.25)), lineWidth: 1 / displayScale)

        var wave = Path()
        let minimumHeight = 1 / displayScale
        for column in 0 ..< columns {
            let top = min(max(mid - CGFloat(envelope.maxs[column]) * scale, 0), size.height)
            var bottom = min(max(mid - CGFloat(envelope.mins[column]) * scale, 0), size.height)
            bottom = max(bottom, top + minimumHeight)
            let columnX = (CGFloat(column) + 0.5) * columnWidth
            wave.move(to: CGPoint(x: columnX, y: top))
            wave.addLine(to: CGPoint(x: columnX, y: bottom))
        }
        context.stroke(wave, with: .color(color), lineWidth: 1 / displayScale)
    }
}
