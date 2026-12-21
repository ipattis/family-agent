import Foundation

// Mirrors the engine's JSON (snake_case on the wire; decoded with .convertFromSnakeCase).
// Property names avoid all-caps acronyms (baseUrl, not baseURL) so the key strategies round-trip.

public enum ObligationStatus: String, Codable, CaseIterable, Sendable {
    case proposed, approved, rejected, cancelled

    public var label: String {
        switch self {
        case .proposed: "Needs review"
        case .approved: "Approved"
        case .rejected: "Dismissed"
        case .cancelled: "Cancelled"
        }
    }
}

public enum ObligationKind: String, Codable, CaseIterable, Sendable {
    case event, deadline, task

    public var label: String { rawValue.capitalized }
}

public struct Obligation: Codable, Identifiable, Hashable, Sendable {
    public var id: Int
    public var accountId: Int?
    public var messageId: String?
    public var threadId: String?
    public var sourceSubject: String?
    public var sourceFrom: String?
    public var title: String
    public var kind: ObligationKind
    public var start: String
    public var end: String?
    public var allDay: Bool
    public var location: String?
    public var child: String?
    public var organization: String?
    public var notes: String?
    public var actionRequired: String?
    public var confidence: Double
    public var status: ObligationStatus
    public var calendarEventId: String?
    public var syncError: String?
    public var onCalendar: Bool
    public var createdAt: String?
    public var updatedAt: String?

    public var startDate: Date? { LocalDateTime.parse(start) }
    public var endDate: Date? { end.flatMap { LocalDateTime.parse($0) } }
    /// Calendar day (local) the obligation falls on, for grouping.
    public var day: String { String(start.prefix(10)) }
}

/// Keep all children for a shared session on a single calendar event.
public enum ChildSelection {
    public static func preferredName(_ entry: String) -> String {
        String(entry.prefix { $0 != "(" }).trimmingCharacters(in: .whitespaces)
    }

    public static func names(_ label: String) -> [String] {
        label.replacingOccurrences(of: " and ", with: ",", options: .caseInsensitive)
            .replacingOccurrences(of: "&", with: ",")
            .split(separator: ",").map { preferredName(String($0)) }.filter { !$0.isEmpty }
    }

    public static func setting(_ name: String, selected: Bool, in label: String) -> String {
        var kids = names(label)
        if selected {
            if !kids.contains(name) { kids.append(name) }
        } else {
            kids.removeAll { $0 == name }
        }
        guard kids.count > 1, let last = kids.popLast() else { return kids.first ?? "" }
        return kids.joined(separator: ", ") + " and " + last
    }
}

/// Body for creating or editing an obligation.
public struct ObligationInput: Codable, Sendable, Equatable {
    public var title: String
    public var kind: ObligationKind
    public var startDate: String  // YYYY-MM-DD
    public var startTime: String?  // HH:MM, nil = all day
    public var endDate: String?
    public var endTime: String?
    public var location: String?
    public var child: String?
    public var organization: String?
    public var notes: String
    public var actionRequired: String?
    public var status: ObligationStatus

    public init(
        title: String = "", kind: ObligationKind = .event, startDate: String, startTime: String? = nil,
        endDate: String? = nil, endTime: String? = nil, location: String? = nil, child: String? = nil,
        organization: String? = nil, notes: String = "", actionRequired: String? = nil, status: ObligationStatus = .approved
    ) {
        self.title = title; self.kind = kind; self.startDate = startDate; self.startTime = startTime
        self.endDate = endDate; self.endTime = endTime; self.location = location; self.child = child
        self.organization = organization; self.notes = notes; self.actionRequired = actionRequired; self.status = status
    }

    public init(from ob: Obligation) {
        self.init(
            title: ob.title, kind: ob.kind, startDate: String(ob.start.prefix(10)),
            startTime: ob.allDay ? nil : LocalDateTime.timePart(ob.start),
            endDate: ob.end.map { String($0.prefix(10)) },
            endTime: ob.allDay ? nil : ob.end.flatMap(LocalDateTime.timePart),
            location: ob.location, child: ob.child, organization: ob.organization, notes: ob.notes ?? "",
            actionRequired: ob.actionRequired, status: ob.status
        )
    }
}

public struct ObligationResult: Codable, Sendable {
    public var obligation: Obligation
    public var syncWarning: String?
}

public struct SetupProblem: Codable, Hashable, Sendable {
    public var text: String
    public var section: String
}

public struct Run: Codable, Identifiable, Hashable, Sendable {
    public var id: Int
    public var kind: String
    public var startedAt: String
    public var finishedAt: String?
    public var status: String
    public var detail: String?
}

public struct EngineStatus: Codable, Equatable, Sendable {
    public var version: String
    public var reviewCount: Int
    public var upcomingCount: Int
    public var syncErrorCount: Int
    public var nextScan: String?
    public var nextDigest: String?
    public var lastScan: Run?
    public var problems: [SetupProblem]
}

public struct Account: Codable, Identifiable, Hashable, Sendable {
    public var id: Int
    public var email: String
    public var label: String
    public var scanEnabled: Bool
    public var query: String
    public var lookbackDays: Int
    public var lastScanAt: String?
    public var lastError: String?
    public var composioGmail: Bool?
    public var composioCalendar: Bool?

    public var usesComposio: Bool { composioGmail == true || composioCalendar == true }
}

public struct AccountsResponse: Codable, Sendable {
    public var hasOauthClient: Bool
    public var hasComposioKey: Bool?
    public var accounts: [Account]
}

public enum GoogleService: String, Encodable, Sendable {
    case gmail
    case calendar = "googlecalendar"

    public var title: String { self == .gmail ? "Gmail" : "Calendar" }
}

public struct ComposioLink: Decodable, Sendable {
    public let url: URL
    public let ticket: String
}

public struct AccountPatch: Codable, Sendable {
    public var label: String?
    public var query: String?
    public var lookbackDays: Int?
    public var scanEnabled: Bool?

    public init(label: String? = nil, query: String? = nil, lookbackDays: Int? = nil, scanEnabled: Bool? = nil) {
        self.label = label; self.query = query; self.lookbackDays = lookbackDays; self.scanEnabled = scanEnabled
    }
}

public struct GoogleCalendar: Codable, Identifiable, Hashable, Sendable {
    public var id: String
    public var summary: String
    public var primary: Bool
}

public struct WhatsAppStatus: Codable, Sendable {
    public var reachable: Bool
    public var connected: Bool
    public var state: String?
    public var me: String?
    /// PNG data URL while the bridge is waiting to be linked.
    public var qr: String?
    public var error: String?

    public var qrPNGData: Data? {
        guard let qr, let comma = qr.firstIndex(of: ",") else { return nil }
        return Data(base64Encoded: String(qr[qr.index(after: comma)...]))
    }
}

public struct WhatsAppChat: Codable, Identifiable, Hashable, Sendable {
    public var id: String
    public var name: String
    public var group: Bool
}

public struct Digest: Codable, Identifiable, Hashable, Sendable {
    public var id: Int
    public var sentAt: String
    public var provider: String?
    public var target: String?
    public var body: String?
    public var status: String
    public var error: String?
}

public struct ProcessedMessage: Codable, Hashable, Sendable, Identifiable {
    public var accountId: Int
    public var messageId: String
    public var processedAt: String
    public var relevant: Bool
    public var subject: String?
    public var summary: String?
    public var error: String?
    public var email: String

    public var id: String { "\(accountId)/\(messageId)" }
}

public struct CronPreview: Codable, Sendable {
    public var valid: Bool
    public var error: String?
    public var next: [String]
}

public struct LLMTestResult: Codable, Sendable {
    public var ok: Bool
    public var seconds: Double
    public var reply: String?
    public var error: String?
}

public struct DigestResult: Codable, Sendable {
    public var sent: Bool?
    public var chars: Int?
    public var skipped: String?
    public var error: String?
    public var pushSent: Bool?
    public var pushError: String?
}

public struct SyncResult: Codable, Equatable, Sendable {
    public var created: Int?
    public var updated: Int?
    public var deleted: Int?
    public var errors: Int?
    public var skipped: String?
}

/// Live state of the current (or last) mail scan, from GET /api/progress.
public struct ScanProgress: Codable, Equatable, Sendable {
    public struct Counts: Codable, Equatable, Sendable {
        public var messages: Int
        public var relevant: Int
        public var created: Int
        public var updated: Int
        public var cancelled: Int
        public var errors: Int

        public var changes: Int { created + updated + cancelled }
    }

    public struct RecentEmail: Codable, Equatable, Sendable {
        public var subject: String?
        public var account: String?
        public var relevant: Bool
        public var created: Int
        public var updated: Int
        public var cancelled: Int
        public var error: String?
        public var seconds: Double
        public var finishedAt: String

        /// "2 new, 1 updated", "Not relevant", "Error: …"
        public var outcome: String {
            if let error { return "Error: \(error)" }
            let counts: [(n: Int, label: String)] = [(created, "new"), (updated, "updated"), (cancelled, "cancelled")]
            let parts: [String] = counts.filter { $0.n > 0 }.map { "\($0.n) \($0.label)" }
            if !parts.isEmpty { return parts.joined(separator: ", ") }
            return relevant ? "Relevant, nothing new" : "Not relevant"
        }
    }

    public var running: Bool
    /// idle | finding | reading | calendar | finished | failed
    public var phase: String
    public var runId: Int?
    public var startedAt: String?
    public var finishedAt: String?
    public var account: String?
    public var accountIndex: Int
    public var accountCount: Int
    public var findingErrors: Int?  // absent on older engines
    public var messageIndex: Int
    public var messageCount: Int
    public var currentSubject: String?
    /// fetching | reading | saving
    public var currentStep: String?
    public var currentSince: String?
    public var counts: Counts
    public var secondsPerMessage: Double?
    public var calendar: SyncResult?
    public var recent: [RecentEmail]
    public var error: String?

    public var failedSearchCount: Int { findingErrors ?? 0 }
    public var allSearchesFailed: Bool { accountCount > 0 && failedSearchCount == accountCount }
    public var messageErrorCount: Int { max(0, counts.errors - failedSearchCount - (calendar?.errors ?? 0)) }

    /// Share of the current account's new emails already read, when there are any.
    public var fraction: Double? {
        guard messageCount > 0 else { return nil }
        return min(1, Double(messageIndex) / Double(messageCount))
    }

    /// Rough time left for the current account, from the average time per email so far.
    public var secondsRemaining: Double? {
        guard running, phase == "reading", let per = secondsPerMessage, per > 0, messageIndex > 0 else { return nil }
        return Double(max(0, messageCount - messageIndex)) * per
    }
}

// MARK: - Settings (sent back whole on save, so every field is modelled)

public enum ReasoningEffort: String, Codable, CaseIterable, Sendable { case off, low, high, xhigh }
public enum CalendarMode: String, Codable, CaseIterable, Sendable { case auto, review }
public enum WhatsAppProvider: String, Codable, CaseIterable, Sendable {
    case bridge
    case cloudApi = "cloud_api"
}

public enum PushProvider: String, Codable, Sendable { case ntfy, pushover }

public struct LLMSettings: Codable, Equatable, Sendable {
    public var baseUrl: String
    public var model: String
    public var reasoningEffort: ReasoningEffort
    public var temperature: Double
    public var maxTokens: Int
    public var timeoutSeconds: Double
    public var useJsonSchema: Bool
    public var maxEmailChars: Int
}

public struct CalendarSettings: Codable, Equatable, Sendable {
    public var accountEmail: String
    public var calendarId: String
    public var mode: CalendarMode
    public var autoConfidenceThreshold: Double
    public var deleteOnCancel: Bool
    public var reminderMinutes: [Int]
    public var prefixChildName: Bool
}

public struct WhatsAppSettings: Codable, Equatable, Sendable {
    public var enabled: Bool
    public var provider: WhatsAppProvider
    public var bridgeUrl: String
    public var target: String
    public var targetName: String
    public var cloudPhoneNumberId: String
    public var cloudApiVersion: String
    public var cron: String
    public var horizonDays: Int
    public var useLlmSummary: Bool
    public var skipIfEmpty: Bool
    public var pushEnabled: Bool?  // absent until an older engine is restarted
    public var pushProvider: PushProvider?
    public var pushoverEnabled: Bool?  // preserve the toggle when saving against a Pushover-only engine

    public var activePushProvider: PushProvider? {
        pushEnabled == true ? pushProvider : nil
    }
}

public struct AgentSettings: Codable, Equatable, Sendable {
    public var timezone: String
    public var familyContext: String
    public var children: [String]
    public var scanIntervalMinutes: Int
    public var maxMessagesPerScan: Int
    public var uiPort: Int
    public var llm: LLMSettings
    public var calendar: CalendarSettings
    public var whatsapp: WhatsAppSettings
}

/// Names match the engine's secret names (snake_case on the wire).
public struct SecretsPresent: Codable, Sendable {
    public var llmApiKey: Bool
    public var whatsappBridgeToken: Bool
    public var whatsappCloudToken: Bool
    public var pushoverAppToken: Bool?
    public var pushoverUserKey: Bool?

    public static let llmApiKeyName = "llm_api_key"
    public static let whatsappBridgeTokenName = "whatsapp_bridge_token"
    public static let whatsappCloudTokenName = "whatsapp_cloud_token"
    public static let pushoverAppTokenName = "pushover_app_token"
    public static let pushoverUserKeyName = "pushover_user_key"
}
