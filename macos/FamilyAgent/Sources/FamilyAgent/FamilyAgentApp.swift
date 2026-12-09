import AppKit
import FamilyAgentKit
import SwiftUI

@main
@MainActor
struct FamilyAgentApp: App {
    @State private var model = AppModel()

    var body: some Scene {
        // Always-present menu bar item; the app has no Dock icon until a window is open.
        MenuBarExtra {
            MenuBarView()
                .environment(model)
        } label: {
            MenuBarLabel(reviewCount: model.status?.reviewCount ?? 0, engineUp: model.engineUp)
        }
        .menuBarExtraStyle(.window)

        Window("Family Agent", id: "main") {
            MainWindow()
                .environment(model)
                .frame(minWidth: 900, minHeight: 600)
                .onAppear { DockPolicy.windowOpened() }
                .onDisappear { DockPolicy.windowClosed() }
        }
        .defaultSize(width: 1100, height: 760)
        .commands {
            CommandGroup(after: .newItem) {
                Button("Scan Mail Now") { Task { await model.scanNow() } }
                    .keyboardShortcut("r", modifiers: [.command, .shift])
                Button("Send WhatsApp Digest Now") { Task { await model.sendDigest() } }
            }
        }
    }
}

@MainActor
struct MenuBarLabel: View {
    let reviewCount: Int
    let engineUp: Bool

    var body: some View {
        if !engineUp {
            Image(systemName: "figure.2.and.child.holdinghands")
                .symbolRenderingMode(.hierarchical)
                .opacity(0.4)
        } else if reviewCount > 0 {
            HStack(spacing: 2) {
                Image(systemName: "figure.2.and.child.holdinghands")
                Text("\(reviewCount)")
            }
        } else {
            Image(systemName: "figure.2.and.child.holdinghands")
        }
    }
}

/// Show a Dock icon only while the main window is open (LSUIElement app otherwise).
@MainActor
enum DockPolicy {
    static func windowOpened() {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }

    static func windowClosed() {
        NSApp.setActivationPolicy(.accessory)
    }
}
