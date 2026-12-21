import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum APIError: LocalizedError, Sendable {
    case engineUnreachable(String)
    case noToken(String)
    case server(status: Int, message: String)
    case decoding(String)

    public var errorDescription: String? {
        switch self {
        case .engineUnreachable(let m): "The Family Agent engine isn't running (\(m))."
        case .noToken(let path): "No API token found at \(path). Start the engine once to create it."
        case .server(_, let m): m
        case .decoding(let m): "Unexpected response from the engine: \(m)"
        }
    }
}

/// Where the engine keeps its data and how to reach it.
public struct EngineConfig: Sendable {
    public var baseURL: URL
    public var tokenFile: URL

    public static var dataDirectory: URL {
        if let override = ProcessInfo.processInfo.environment["FAMILYAGENT_HOME"] {
            return URL(fileURLWithPath: override)
        }
        #if os(macOS)
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/FamilyAgent")
        #else
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/share/familyagent")
        #endif
    }

    /// 8765 unless FAMILYAGENT_PORT is set, so a development copy of the app can talk to a
    /// development engine while the installed engine keeps 8765.
    public static var defaultPort: Int {
        ProcessInfo.processInfo.environment["FAMILYAGENT_PORT"].flatMap(Int.init) ?? 8765
    }

    public init(port: Int = EngineConfig.defaultPort, dataDirectory: URL = EngineConfig.dataDirectory) {
        baseURL = URL(string: "http://127.0.0.1:\(port)")!
        tokenFile = dataDirectory.appendingPathComponent("api_token")
    }

    public func token() throws -> String {
        guard let raw = try? String(contentsOf: tokenFile, encoding: .utf8) else {
            throw APIError.noToken(tokenFile.path)
        }
        return raw.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

/// Thin async client for the engine's local JSON API.
public final class APIClient: @unchecked Sendable {
    public let config: EngineConfig
    private let session: URLSession
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder

    public init(config: EngineConfig = EngineConfig(), session: URLSession? = nil) {
        self.config = config
        if let session {
            self.session = session
        } else {
            let c = URLSessionConfiguration.ephemeral
            c.timeoutIntervalForRequest = 60
            c.timeoutIntervalForResource = 600  // LLM test / digest can be slow
            self.session = URLSession(configuration: c)
        }
        decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
    }

    public static func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    // MARK: core

    private struct ErrorBody: Decodable { var error: String?; var detail: String? }
    private struct Empty: Encodable {}

    func request<T: Decodable>(
        _ method: String, _ path: String, query: [String: String] = [:], body: Data? = nil,
        contentType: String = "application/json", as type: T.Type = T.self
    ) async throws -> T {
        var comps = URLComponents(url: config.baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty {
            comps.queryItems = query.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) }
        }
        let token = try config.token()
        var req = URLRequest(url: comps.url!)
        req.httpMethod = method
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        if let body {
            req.httpBody = body
            req.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: req)
        } catch {
            throw APIError.engineUnreachable(error.localizedDescription)
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let parsed = try? JSONDecoder().decode(ErrorBody.self, from: data)
            let message = parsed?.error ?? parsed?.detail ?? String(data: data, encoding: .utf8) ?? "HTTP \(status)"
            throw APIError.server(status: status, message: message)
        }
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decoding("\(path): \(error)")
        }
    }

    func send<T: Decodable, B: Encodable>(_ method: String, _ path: String, _ body: B, as type: T.Type = T.self) async throws -> T {
        try await request(method, path, body: try encoder.encode(body))
    }

    struct OK: Decodable { var ok: Bool? }

    // MARK: health

    /// True if the engine answers at all (no token needed).
    public func isEngineUp() async -> Bool {
        var req = URLRequest(url: config.baseURL.appendingPathComponent("healthz"))
        req.timeoutInterval = 3
        guard let (_, resp) = try? await session.data(for: req) else { return false }
        return (resp as? HTTPURLResponse)?.statusCode == 200
    }

    // MARK: status & obligations

    public func status() async throws -> EngineStatus { try await request("GET", "api/status") }

    public func obligations(filter: String = "upcoming") async throws -> [Obligation] {
        try await request("GET", "api/obligations", query: ["status": filter])
    }

    public func createObligation(_ input: ObligationInput) async throws -> ObligationResult {
        try await send("POST", "api/obligations", input)
    }

    public func updateObligation(id: Int, _ input: ObligationInput) async throws -> ObligationResult {
        try await send("PUT", "api/obligations/\(id)", input)
    }

    public func approve(id: Int) async throws -> ObligationResult { try await request("POST", "api/obligations/\(id)/approve") }
    public func reject(id: Int) async throws -> ObligationResult { try await request("POST", "api/obligations/\(id)/reject") }

    public struct ApproveAll: Decodable, Sendable { public var approved: Int; public var syncWarning: String? }
    public func approveAll() async throws -> ApproveAll { try await request("POST", "api/obligations/approve-all") }

    // MARK: actions

    private struct Started: Decodable { var started: Bool }
    public func scanNow() async throws { let _: Started = try await request("POST", "api/actions/scan") }
    public func syncCalendar() async throws -> SyncResult { try await request("POST", "api/actions/sync") }
    public func progress() async throws -> ScanProgress { try await request("GET", "api/progress") }
    public func sendDigest() async throws -> DigestResult { try await request("POST", "api/actions/digest") }

    private struct Preview: Decodable { var text: String }
    public func digestPreview() async throws -> String { try await request("GET", "api/digest/preview", as: Preview.self).text }
    public func digests() async throws -> [Digest] { try await request("GET", "api/digests") }

    // MARK: accounts & Google

    public func accounts() async throws -> AccountsResponse { try await request("GET", "api/accounts") }

    public func uploadGoogleClient(json: Data) async throws {
        let _: OK = try await request("PUT", "api/google/client", body: json)
    }

    private struct AuthURL: Decodable { var url: String }
    private struct Hint: Encodable { var loginHint: String? }
    public func googleAuthURL(loginHint: String? = nil) async throws -> URL {
        let r: AuthURL = try await send("POST", "api/google/auth-url", Hint(loginHint: loginHint))
        guard let url = URL(string: r.url) else { throw APIError.decoding("bad auth url") }
        return url
    }

    public func saveComposioKey(_ key: String) async throws {
        let _: OK = try await request("PUT", "api/composio/key", body: Data(key.utf8), contentType: "text/plain")
    }

    public func setupComposioGmail(json: Data) async throws {
        let _: OK = try await request("PUT", "api/composio/gmail-client", body: json)
    }

    private struct LinkRequest: Encodable { var toolkit: GoogleService; var email: String }
    public func composioLink(_ toolkit: GoogleService, email: String) async throws -> ComposioLink {
        let link: ComposioLink = try await send("POST", "api/composio/link", LinkRequest(toolkit: toolkit, email: email))
        guard link.url.scheme == "https", link.url.host == "connect.composio.dev" else {
            throw APIError.decoding("Invalid Composio sign-in link")
        }
        return link
    }

    private struct Checked: Decodable { var connected: Bool }
    public func composioConnected(ticket: String) async throws -> Bool {
        let result: Checked = try await send("POST", "api/composio/check", ["ticket": ticket])
        return result.connected
    }

    public func useDirectGoogle(id: Int) async throws {
        let _: OK = try await request("POST", "api/accounts/\(id)/direct")
    }

    public func updateAccount(id: Int, _ patch: AccountPatch) async throws -> Account {
        try await send("PATCH", "api/accounts/\(id)", patch)
    }

    public func rescanAccount(id: Int) async throws { let _: OK = try await request("POST", "api/accounts/\(id)/rescan") }
    public func deleteAccount(id: Int) async throws { let _: OK = try await request("DELETE", "api/accounts/\(id)") }

    public func calendars(accountEmail: String) async throws -> [GoogleCalendar] {
        try await request("GET", "api/calendars", query: ["account_email": accountEmail])
    }

    // MARK: settings & secrets

    public func settings() async throws -> AgentSettings { try await request("GET", "api/settings") }
    public func saveSettings(_ s: AgentSettings) async throws -> AgentSettings {
        var settings = s
        if s.whatsapp.pushProvider != nil {
            // Send one source of truth. The old switch is only for Pushover-only engines.
            settings.whatsapp.pushoverEnabled = nil
        }
        return try await send("PUT", "api/settings", settings)
    }

    /// Which secrets are stored (values are never returned).
    public func secretsPresent() async throws -> SecretsPresent { try await request("GET", "api/secrets") }

    private struct SecretBody: Encodable { var name: String; var value: String }
    public func setSecret(_ name: String, _ value: String) async throws {
        let _: OK = try await send("PUT", "api/secrets", SecretBody(name: name, value: value))
    }

    public func timezones() async throws -> [String] { try await request("GET", "api/timezones") }

    public func cronPreview(_ cron: String) async throws -> CronPreview {
        try await request("GET", "api/cron/next", query: ["cron": cron])
    }

    public func testLLM() async throws -> LLMTestResult { try await request("POST", "api/llm/test") }

    struct ModelTestInput: Encodable {
        let settings: LLMSettings
        let apiKey: String?

        init(settings: LLMSettings, apiKey: String) {
            self.settings = settings
            let trimmed = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
            self.apiKey = trimmed.isEmpty ? nil : trimmed
        }
    }

    public func testLLM(settings: LLMSettings, apiKey: String) async throws -> LLMTestResult {
        try await send("POST", "api/llm/test", ModelTestInput(settings: settings, apiKey: apiKey))
    }

    // MARK: WhatsApp & activity

    private struct Topic: Decodable { let topic: String }

    /// The topic is a secret. Keep it separate from settings and only fetch it for setup.
    public func ntfyTopic() async throws -> String {
        try await request("POST", "api/ntfy/topic", as: Topic.self).topic
    }

    public func testNtfy() async throws {
        let _: OK = try await request("POST", "api/ntfy/test")
    }

    struct PushTestInput: Encodable {
        let appToken: String
        let userKey: String
    }

    public func testPushover(appToken: String, userKey: String) async throws {
        let _: OK = try await send("POST", "api/pushover/test", PushTestInput(appToken: appToken, userKey: userKey))
    }

    public func whatsAppStatus() async throws -> WhatsAppStatus { try await request("GET", "api/whatsapp/status") }
    public func whatsAppChats() async throws -> [WhatsAppChat] { try await request("GET", "api/whatsapp/chats") }
    public func runs(limit: Int = 50) async throws -> [Run] { try await request("GET", "api/runs", query: ["limit": "\(limit)"]) }
    public func messages(limit: Int = 150) async throws -> [ProcessedMessage] {
        try await request("GET", "api/messages", query: ["limit": "\(limit)"])
    }
}
