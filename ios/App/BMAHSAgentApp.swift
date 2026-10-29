import SwiftUI

@main
struct BMAHSAgentApp: App {
    @StateObject private var model = ChatViewModel()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var model: ChatViewModel
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if model.showSettings {
                SettingsView()
            } else if model.isSimpleMode {
                SimpleModeView()
            } else {
                ChatView()
            }
        }
        .preferredColorScheme(model.settings.app.theme == "day" ? .light : .dark)
        .tint(model.isSimpleMode ? Theme.simplePalette(night: model.settings.app.theme != "day").brand : Theme.gold)
        .onChange(of: scenePhase) { phase in
            if phase == .active {
                model.armWake()
            } else {
                model.disarmWake()
            }
        }
    }
}
