import SwiftUI

@main
struct OpenGutLiveApp: App {
    @State private var manager = OGDeviceManager()

    var body: some Scene {
        WindowGroup {
            DeviceListView()
                .environment(manager)
        }
    }
}
