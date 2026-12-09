import AppKit
import Foundation
import ServiceManagement
import UserNotifications

/// Controls the engine LaunchAgent installed by macos/install.sh.
struct EngineController {
    static let label = "com.familyagent.engine"

    enum Failure: LocalizedError {
        case launchctl(String)
        var errorDescription: String? {
            switch self {
            case .launchctl(let m): "Couldn't restart the engine: \(m). Re-run macos/install.sh if it isn't installed."
            }
        }
    }

    var logsDirectory: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/FamilyAgent/logs")
    }

    func restart() throws {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        p.arguments = ["kickstart", "-k", "gui/\(getuid())/\(Self.label)"]
        let err = Pipe()
        p.standardError = err
        try p.run()
        p.waitUntilExit()
        if p.terminationStatus != 0 {
            let msg = String(data: err.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
            throw Failure.launchctl(msg.isEmpty ? "exit \(p.terminationStatus)" : msg.trimmingCharacters(in: .whitespacesAndNewlines))
        }
    }

    func openLogs() {
        NSWorkspace.shared.open(logsDirectory)
    }
}

/// Opens Family Agent at login (System Settings → General → Login Items).
enum LoginItem {
    static var isEnabled: Bool { SMAppService.mainApp.status == .enabled }

    static func set(_ enabled: Bool) throws {
        if enabled {
            try SMAppService.mainApp.register()
        } else {
            try SMAppService.mainApp.unregister()
        }
    }
}

/// Local notifications (only when running as a bundled .app; `swift run` has no bundle id).
enum Notifier {
    private static var available: Bool { Bundle.main.bundleIdentifier != nil }

    static func requestAuthorization() {
        guard available else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge, .sound]) { _, _ in }
    }

    static func post(title: String, body: String) {
        guard available else { return }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        let req = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(req)
    }
}
