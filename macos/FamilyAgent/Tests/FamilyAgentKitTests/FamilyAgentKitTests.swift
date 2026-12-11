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

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let reencoded = try JSONSerialization.jsonObject(with: encoder.encode(settings)) as? NSDictionary
        let original = try JSONSerialization.jsonObject(with: raw) as? NSDictionary
        XCTAssertEqual(reencoded, original, "Settings must round-trip losslessly because PUT replaces them whole")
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
        XCTAssertEqual(done.counts.changes, 3)
        XCTAssertEqual(done.calendar?.created, 2)
        XCTAssertEqual(done.recent.map(\.outcome), ["Error: Gmail said: message not found", "1 new, 1 updated", "1 new"])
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
