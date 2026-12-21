@testable import FamilyAgentKit
import Foundation
import XCTest

/// Decodes fixtures captured from the real engine API (scripts/dump_api_fixtures.py),
/// so a field renamed on either side fails here.
final class DecodingTests: XCTestCase {
    private func fixture<T: Decodable>(_ name: String, as type: T.Type = T.self) throws -> T {
        let url = try XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures"))
        return try APIClient.makeDecoder().decode(T.self, from: Data(contentsOf: url))
    }

    func testStatus() throws {
        let s: EngineStatus = try fixture("status")
        XCTAssertEqual(s.reviewCount, 1)  // the "Permission slip" fixture item is proposed
        XCTAssertEqual(s.lastScan?.kind, "scan")
    }

    func testObligations() throws {
        let obs: [Obligation] = try fixture("obligations")
        XCTAssertEqual(obs.count, 2)
        let soccer = try XCTUnwrap(obs.first { $0.title == "Soccer practice" })
        XCTAssertFalse(soccer.allDay)
        XCTAssertEqual(soccer.child, "Ava")
        XCTAssertTrue(soccer.onCalendar)
        XCTAssertEqual(LocalDateTime.timePart(soccer.start), "17:00")
        let slip = try XCTUnwrap(obs.first { $0.kind == .deadline })
        XCTAssertTrue(slip.allDay)
        XCTAssertEqual(slip.actionRequired, "Return signed slip")
        let result: ObligationResult = try fixture("obligation_result")
        XCTAssertNil(result.syncWarning)
    }

    func testSettingsRoundTripKeepsEveryKey() throws {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "settings", withExtension: "json", subdirectory: "Fixtures"))
        let raw = try Data(contentsOf: url)
        let settings = try APIClient.makeDecoder().decode(AgentSettings.self, from: raw)
        XCTAssertEqual(settings.children, ["Ava", "Leo"])
        XCTAssertEqual(settings.whatsapp.provider, .bridge)
        XCTAssertEqual(settings.whatsapp.pushProvider, .ntfy)
        XCTAssertEqual(settings.whatsapp.pushEnabled, false)
        XCTAssertNil(settings.whatsapp.activePushProvider)
        XCTAssertEqual(settings.whatsapp.pushoverEnabled, false)

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let reencoded = try JSONSerialization.jsonObject(with: encoder.encode(settings)) as? NSDictionary
        let original = try JSONSerialization.jsonObject(with: raw) as? NSDictionary
        XCTAssertEqual(reencoded, original, "Settings must round-trip losslessly because PUT replaces them whole")
    }

    func testPhoneAlertsUseSeparateCredentialsAndPreserveDeliveryOutcome() throws {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let decoder = APIClient.makeDecoder()
        let draft = APIClient.PushTestInput(appToken: "draft-token", userKey: "")
        let payload = try JSONSerialization.jsonObject(with: encoder.encode(draft)) as? [String: String]
        XCTAssertEqual(payload, ["app_token": "draft-token", "user_key": ""])
        let secrets: SecretsPresent = try fixture("secrets")
        XCTAssertEqual(secrets.pushoverUserKey, false)
        XCTAssertEqual(secrets.pushoverAppToken, false)

        var settings: AgentSettings = try fixture("settings")
        settings.whatsapp.pushEnabled = true
        XCTAssertEqual(settings.whatsapp.activePushProvider, .ntfy)
        let ntfy = try encoder.encode(settings)
        XCTAssertEqual(try decoder.decode(AgentSettings.self, from: ntfy), settings)
        XCTAssertFalse(String(decoding: ntfy, as: UTF8.self).contains("topic"))
        settings.whatsapp.pushProvider = .pushover
        settings.whatsapp.pushoverEnabled = true
        XCTAssertEqual(settings.whatsapp.activePushProvider, .pushover)
        let saved = try encoder.encode(settings)
        XCTAssertEqual(try decoder.decode(AgentSettings.self, from: saved), settings)
        let json = String(decoding: saved, as: UTF8.self)
        XCTAssertFalse(json.contains(SecretsPresent.pushoverAppTokenName))
        XCTAssertFalse(json.contains(SecretsPresent.pushoverUserKeyName))

        let warning = #"{"sent":true,"chars":200,"push_sent":false,"push_error":"Check the keys."}"#
        let result = try decoder.decode(DigestResult.self, from: Data(warning.utf8))
        XCTAssertEqual(result.sent, true)
        XCTAssertEqual(result.pushSent, false)
        XCTAssertEqual(result.pushError, "Check the keys.")
        XCTAssertNil(result.error)
    }

    func testOlderEngineWithoutPhoneAlerts() throws {
        let decoder = APIClient.makeDecoder()
        let oldSecrets = #"{"llm_api_key":false,"whatsapp_bridge_token":true,"whatsapp_cloud_token":false}"#
        let secrets = try decoder.decode(SecretsPresent.self, from: Data(oldSecrets.utf8))
        XCTAssertNil(secrets.pushoverAppToken)
        XCTAssertNil(secrets.pushoverUserKey)
        let sent = try decoder.decode(DigestResult.self, from: Data(#"{"sent":true,"chars":20}"#.utf8))
        XCTAssertNil(sent.pushSent)
        XCTAssertNil(sent.pushError)
        let settings: AgentSettings = try fixture("settings")
        var old = settings.whatsapp
        old.pushEnabled = nil
        old.pushProvider = nil
        old.pushoverEnabled = true
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let legacy = try decoder.decode(WhatsAppSettings.self, from: encoder.encode(old))
        XCTAssertNil(legacy.pushProvider)
        XCTAssertNil(legacy.pushEnabled)
        XCTAssertEqual(legacy.pushoverEnabled, true)
        old.pushoverEnabled = nil
        XCTAssertNil(try decoder.decode(WhatsAppSettings.self, from: encoder.encode(old)).pushoverEnabled)
    }

    func testModelConnectionUsesJustTheDraftModelAndKey() throws {
        let saved: AgentSettings = try fixture("settings")
        var draft = saved.llm
        draft.model = "draft-model"
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        func payload(_ key: String) throws -> [String: Any] {
            let data = try encoder.encode(APIClient.ModelTestInput(settings: draft, apiKey: key))
            return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        }
        let body = try payload(" trial-key\n")
        XCTAssertEqual(Set(body.keys), ["settings", "api_key"])
        XCTAssertEqual(body["api_key"] as? String, "trial-key")
        let settings = try XCTUnwrap(body["settings"] as? [String: Any])
        XCTAssertEqual(settings["model"] as? String, "draft-model")
        XCTAssertNil(settings["family_context"])
        XCTAssertNil(try payload("   ")["api_key"])
    }

    func testManagedConnectionChoiceIsPerService() throws {
        let data: AccountsResponse = try fixture("accounts")
        XCTAssertEqual(data.hasComposioKey, false)
        var account = try XCTUnwrap(data.accounts.first)
        XCTAssertFalse(account.usesComposio)
        account.composioGmail = true
        XCTAssertTrue(account.usesComposio)
        XCTAssertEqual(account.composioCalendar, false)
        let json = #"{"url":"https://connect.composio.dev/link/ln_test","ticket":"local_test"}"#
        let link = try APIClient.makeDecoder().decode(ComposioLink.self, from: Data(json.utf8))
        XCTAssertEqual(link.url.host, "connect.composio.dev")
        XCTAssertEqual(link.ticket, "local_test")
        XCTAssertEqual(GoogleService.calendar.rawValue, "googlecalendar")
    }

    func testOtherEndpoints() throws {
        let accounts: AccountsResponse = try fixture("accounts")
        XCTAssertEqual(accounts.accounts.first?.email, "parent@example.com")
        XCTAssertTrue(accounts.accounts.first?.scanEnabled ?? false)
        let secrets: SecretsPresent = try fixture("secrets")
        XCTAssertFalse(secrets.llmApiKey)
        let cron: CronPreview = try fixture("cron_next")
        XCTAssertTrue(cron.valid)
        XCTAssertEqual(cron.next.count, 3)
        XCTAssertNotNil(Timestamp.parse(cron.next[0]))
        let wa: WhatsAppStatus = try fixture("whatsapp_status")
        XCTAssertFalse(wa.connected)
        XCTAssertNotNil(wa.qrPNGData)
        let chats: [WhatsAppChat] = try fixture("whatsapp_chats")
        XCTAssertTrue(chats[0].group)
        let digests: [Digest] = try fixture("digests")
        XCTAssertEqual(digests.first?.status, "sent")
        let runs: [Run] = try fixture("runs")
        XCTAssertFalse(runs.isEmpty)
        XCTAssertNotNil(Timestamp.parse(runs[0].startedAt))
        let messages: [ProcessedMessage] = try fixture("messages")
        XCTAssertTrue(messages[0].relevant)
        let calendars: [GoogleCalendar] = try fixture("calendars")
        XCTAssertEqual(calendars.count, 2)
    }

    func testScanProgress() throws {
        let live: ScanProgress = try fixture("progress")
        XCTAssertTrue(live.running)
        XCTAssertEqual(live.phase, "reading")
        XCTAssertEqual(live.currentStep, "reading")
        XCTAssertEqual(live.currentSubject, "Permission slip due Friday")
        XCTAssertEqual(live.messageIndex, 1)
        XCTAssertEqual(live.messageCount, 3)
        XCTAssertEqual(try XCTUnwrap(live.fraction), 1.0 / 3.0, accuracy: 0.001)
        XCTAssertNil(live.calendar)
        XCTAssertNotNil(Timestamp.parse(live.startedAt))
        XCTAssertEqual(live.recent.first?.outcome, "1 new")

        let done: ScanProgress = try fixture("progress_finished")
        XCTAssertFalse(done.running)
        XCTAssertEqual(done.phase, "finished")
        XCTAssertNil(done.currentSubject)
        XCTAssertNil(done.secondsRemaining)
        XCTAssertEqual(done.counts.messages, 3)
        XCTAssertEqual(done.counts.errors, 1)
        XCTAssertEqual(done.messageErrorCount, 1)
        XCTAssertFalse(done.allSearchesFailed)
        XCTAssertEqual(done.counts.changes, 3)
        XCTAssertEqual(done.calendar?.created, 2)
        XCTAssertEqual(done.recent.map(\.outcome), ["Error: Gmail said: message not found", "1 new, 1 updated", "1 new"])
    }

    func testFailedGmailLookupIsNotAnEmptyInboxOrMessageError() throws {
        var p: ScanProgress = try fixture("progress_auth_failed")
        XCTAssertEqual(p.phase, "failed")
        XCTAssertEqual(p.counts.messages, 0)
        XCTAssertEqual(p.counts.errors, 1)
        XCTAssertEqual(p.failedSearchCount, 1)
        XCTAssertTrue(p.allSearchesFailed)
        XCTAssertEqual(p.messageErrorCount, 0)
        XCTAssertTrue(try XCTUnwrap(p.error).contains("Reconnect"))
        XCTAssertNotNil(p.calendar?.skipped)

        p.accountCount = 2
        p.counts.errors = 2
        XCTAssertFalse(p.allSearchesFailed)
        XCTAssertEqual(p.messageErrorCount, 1)
    }

    func testScanProgressTimeRemaining() throws {
        var p: ScanProgress = try fixture("progress")
        p.secondsPerMessage = 2.5
        p.messageIndex = 10
        p.messageCount = 40
        XCTAssertEqual(p.secondsRemaining, 75)
        p.phase = "calendar"
        XCTAssertNil(p.secondsRemaining)
    }

    func testCalendarAndGmailFailuresAreCountedSeparately() throws {
        var p: ScanProgress = try fixture("progress_finished")
        p.calendar?.errors = 1
        p.counts.errors = 1
        XCTAssertEqual(p.failedSearchCount, 0)
        XCTAssertEqual(p.messageErrorCount, 0)
        p.counts.errors = 3
        p.findingErrors = 1
        XCTAssertEqual(p.messageErrorCount, 1)
    }

    func testSharedSessionKeepsAllSelectedNames() {
        XCTAssertEqual(ChildSelection.preferredName("Sam (Samuel)"), "Sam")
        XCTAssertEqual(ChildSelection.names("Alex & Sam (Samuel)"), ["Alex", "Sam"])
        let group = ChildSelection.setting("Sam", selected: true, in: "Alex")
        XCTAssertEqual(group, "Alex and Sam")
        XCTAssertEqual(ChildSelection.setting("Alex", selected: true, in: group), group)
        XCTAssertEqual(ChildSelection.setting("Jo", selected: true, in: group), "Alex, Sam and Jo")
        XCTAssertEqual(ChildSelection.setting("Alex", selected: false, in: group), "Sam")
        XCTAssertEqual(ChildSelection.setting("Sam", selected: false, in: "Sam"), "")
    }

    func testObligationInputEncodesSnakeCaseAndOmitsNils() throws {
        let input = ObligationInput(title: "Dentist", startDate: "2099-01-05", startTime: "15:30", child: "Leo")
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: encoder.encode(input)) as? [String: Any])
        XCTAssertEqual(obj["start_date"] as? String, "2099-01-05")
        XCTAssertEqual(obj["start_time"] as? String, "15:30")
        XCTAssertNil(obj["end_date"])
        XCTAssertEqual(obj["status"] as? String, "approved")
    }
}

final class CadenceTests: XCTestCase {
    func testPresetsToCron() {
        XCTAssertEqual(Cadence(preset: .daily, hour: 7, minute: 30).cron, "30 7 * * *")
        XCTAssertEqual(Cadence(preset: .weekdays, hour: 6, minute: 45).cron, "45 6 * * mon-fri")
        XCTAssertEqual(Cadence(preset: .weekly, hour: 18, minute: 0, weekday: "sun").cron, "0 18 * * sun")
        XCTAssertEqual(Cadence(preset: .twiceDaily, hour: 17, minute: 0, secondHour: 7).cron, "0 7,17 * * *")
        XCTAssertEqual(Cadence(preset: .custom, custom: " 0 8 1 * * ").cron, "0 8 1 * *")
    }

    func testCronToPreset() {
        XCTAssertEqual(Cadence(cron: "30 7 * * *").preset, .daily)
        XCTAssertEqual(Cadence(cron: "45 6 * * mon-fri").preset, .weekdays)
        let weekly = Cadence(cron: "0 18 * * sun")
        XCTAssertEqual(weekly.preset, .weekly)
        XCTAssertEqual(weekly.weekday, "sun")
        let twice = Cadence(cron: "0 7,17 * * *")
        XCTAssertEqual(twice.preset, .twiceDaily)
        XCTAssertEqual(twice.secondHour, 17)
        XCTAssertEqual(Cadence(cron: "0 8 1 * *").preset, .custom)
        XCTAssertEqual(Cadence(cron: "*/15 * * * *").preset, .custom)
    }

    func testRoundTrip() {
        for cron in ["30 7 * * *", "45 6 * * mon-fri", "0 18 * * sun", "0 7,17 * * *"] {
            XCTAssertEqual(Cadence(cron: cron).cron, cron)
        }
    }
}

final class DateTests: XCTestCase {
    func testLocalParsing() throws {
        let tz = try XCTUnwrap(TimeZone(identifier: "America/New_York"))
        let d = try XCTUnwrap(LocalDateTime.parse("2026-12-10T17:00", timeZone: tz))
        XCTAssertEqual(LocalDateTime.timeString(d, timeZone: tz), "17:00")
        XCTAssertEqual(LocalDateTime.dateString(d, timeZone: tz), "2026-12-10")
        XCTAssertNotNil(LocalDateTime.parse("2026-12-10"))
        XCTAssertNil(LocalDateTime.timePart("2026-12-10"))
        // Cached formatters must still honour each call's time zone.
        let utc = try XCTUnwrap(TimeZone(identifier: "UTC"))
        let u = try XCTUnwrap(LocalDateTime.parse("2026-12-10T17:00", timeZone: utc))
        XCTAssertEqual(u.timeIntervalSince(d), -5 * 3600)
        XCTAssertNotNil(LocalDateTime.parse("2026-12-10T17:00:30", timeZone: tz))
        XCTAssertNil(LocalDateTime.parse("2026-12-10 17:00"))
    }

    func testTimestampWithMicroseconds() {
        XCTAssertNotNil(Timestamp.parse("2026-12-09T15:36:19.220871-05:00"))
        XCTAssertNotNil(Timestamp.parse("2026-12-09T20:21:19+00:00"))
        XCTAssertNil(Timestamp.parse("nope"))
    }
}
