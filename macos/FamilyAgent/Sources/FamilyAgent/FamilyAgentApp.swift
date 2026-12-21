import AppKit
import FamilyAgentKit
import SwiftUI

@main
@MainActor
struct FamilyAgentApp: App {
    @State private var model = AppModel()
    @NSApplicationDelegateAdaptor(WindowDelegate.self) private var windowDelegate

    var body: some Scene {
        // Give a normal launch a window, even when the menu item is hidden.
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

        MenuBarExtra {
            MenuBarView()
                .environment(model)
        } label: {
            MenuBarLabel(reviewCount: model.status?.reviewCount ?? 0, engineUp: model.engineUp,
                         windowDelegate: windowDelegate)
        }
        .menuBarExtraStyle(.window)
    }
}

/// Finder and Spotlight can send a reopen event while only the menu bar
/// item exists. Reuse the single SwiftUI window, including when minimized.
@MainActor
final class WindowDelegate: NSObject, NSApplicationDelegate {
    var openWindow: OpenWindowAction?

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        DockPolicy.windowOpened()
        guard let openWindow else { return true }
        openWindow(id: "main")
        return false
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}

@MainActor
struct MenuBarLabel: View {
    @Environment(\.openWindow) private var openWindow
    let reviewCount: Int
    let engineUp: Bool
    let windowDelegate: WindowDelegate

    var body: some View {
        label.onAppear { windowDelegate.openWindow = openWindow }
    }

    @ViewBuilder private var label: some View {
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

/// Keep the menu bar item after the window closes.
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
