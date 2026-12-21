import FamilyAgentKit
import Foundation
import Observation

enum AppSection: String, CaseIterable, Identifiable, Hashable {
    case dashboard, obligations, accounts, calendar, whatsapp, settings, activity

    var id: String { rawValue }

    var title: String {
        switch self {
        case .dashboard: "Dashboard"
        case .obligations: "Obligations"
        case .accounts: "Gmail Accounts"
        case .calendar: "Calendar"
        case .whatsapp: "WhatsApp"
        case .settings: "Settings"
        case .activity: "Activity"
        }
    }

    var symbol: String {
        switch self {
        case .dashboard: "house"
        case .obligations: "checklist"
        case .accounts: "envelope"
        case .calendar: "calendar"
        case .whatsapp: "message"
        case .settings: "gearshape"
        case .activity: "clock.arrow.circlepath"
        }
    }

    init?(engineSection: String) {
        self.init(rawValue: engineSection)
    }
}

struct Banner: Equatable {
    var text: String
    var isError: Bool
}

/// Shared app state. Polls the engine and exposes async actions to the views.
@Observable
@MainActor
final class AppModel {
    let api = APIClient()
    let engine = EngineController()

    var engineUp = true
    var status: EngineStatus?
    var upcoming: [Obligation] = []
    var review: [Obligation] = []
    var settings: AgentSettings?
    var section: AppSection = .dashboard
    var banner: Banner?
    var isBusy = false
    /// Live state of the current or last mail scan.
    var progress: ScanProgress?

    var isScanning: Bool { progress?.running == true }

    private var pollTask: Task<Void, Never>?
    private var progressTask: Task<Void, Never>?
    private var lastReviewCount: Int?
    private var lastRefresh = Date.distantPast
    private var changesAtLastRefresh = 0

    init() {
        Notifier.requestAuthorization()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: .seconds(20))
            }
        }
        progressTask = Task { [weak self] in
            while !Task.isCancelled {
                let running = await self?.pollProgress() ?? false
                try? await Task.sleep(for: .seconds(running ? 1.5 : 4))
            }
        }
    }

    /// Fetches scan progress; returns whether a scan is running. While one runs, the
    /// lists are refreshed as new items arrive (at most every 5 s) and once at the end.
    @discardableResult
    func pollProgress() async -> Bool {
        guard engineUp, let new = try? await api.progress() else { return false }
        // A rejected Google sign-in can start and finish between two polls.
        let justFinished = !new.running && new.finishedAt != nil && (isScanning || new.runId != progress?.runId)
        if new != progress { progress = new }
        let changes = new.counts.changes
        if justFinished {
            await refresh()
        } else if new.running, changes != changesAtLastRefresh, Date().timeIntervalSince(lastRefresh) >= 5 {
            await refresh()
        }
        return new.running
    }

    // MARK: refresh

    func refresh() async {
        guard await api.isEngineUp() else {
            engineUp = false
            return
        }
        engineUp = true
        lastRefresh = Date()
        changesAtLastRefresh = progress?.counts.changes ?? 0
        do {
            async let s = api.status()
            async let u = api.obligations(filter: "upcoming")
            async let r = api.obligations(filter: "proposed")
            let (newStatus, newUpcoming, newReview) = try await (s, u, r)
            notifyIfNewReviews(newStatus.reviewCount)
            // Assign only on change: each assignment redraws every view that reads it.
            if newStatus != status { status = newStatus }
            if newUpcoming != upcoming { upcoming = newUpcoming }
            if newReview != review { review = newReview }
            if settings == nil { settings = try await api.settings() }
        } catch {
            show(error)
        }
    }

    private func notifyIfNewReviews(_ count: Int) {
        defer { lastReviewCount = count }
        guard let last = lastReviewCount, count > last else { return }
        let n = count - last
        Notifier.post(
            title: "Family Agent",
            body: n == 1 ? "1 new item needs your review." : "\(n) new items need your review."
        )
    }

    // MARK: feedback

    func show(_ error: Error) {
        banner = Banner(text: error.localizedDescription, isError: true)
    }

    func flash(_ text: String) {
        banner = Banner(text: text, isError: false)
        Task {
            try? await Task.sleep(for: .seconds(4))
            if banner?.text == text { banner = nil }
        }
    }

    /// Runs an engine call with busy state + error banner, then refreshes.
    func perform(_ success: String? = nil, refreshAfter: Bool = true, _ op: () async throws -> Void) async {
        isBusy = true
        defer { isBusy = false }
        do {
            try await op()
            if let success { flash(success) }
        } catch {
            show(error)
        }
        if refreshAfter { await refresh() }
    }

    private func warn(_ result: ObligationResult, else text: String) {
        if let w = result.syncWarning {
            banner = Banner(text: "Saved, but calendar sync failed: \(w)", isError: true)
        } else {
            flash(text)
        }
    }

    // MARK: actions

    func scanNow() async {
        await perform { try await api.scanNow() }
        // The scan starts on the engine's scheduler a moment later; show it straight away.
        try? await Task.sleep(for: .milliseconds(400))
        await pollProgress()
    }

    func syncCalendar() async {
        await perform {
            let r = try await api.syncCalendar()
            if let skipped = r.skipped {
                flash("Calendar sync skipped: \(skipped)")
            } else if let failed = r.errors, failed > 0 {
                banner = Banner(text: "Calendar sync had \(failed) \(failed == 1 ? "error" : "errors"). Check the affected dates and retry sync.", isError: true)
            } else {
                flash("Calendar: \(r.created ?? 0) created, \(r.updated ?? 0) updated, \(r.deleted ?? 0) removed")
            }
        }
    }

    func sendDigest() async {
        await perform {
            let r = try await api.sendDigest()
            if r.sent == true {
                if let error = r.pushError {
                    banner = Banner(text: "Digest sent to WhatsApp. \(error)", isError: true)
                } else {
                    flash(r.pushSent == true ? "Digest sent to WhatsApp. Phone alert accepted." : "Digest sent to WhatsApp.")
                }
            } else {
                banner = Banner(text: "Digest not sent: \(r.error ?? r.skipped ?? "unknown error")", isError: true)
            }
        }
    }

    func approve(_ ob: Obligation) async {
        await perform { warn(try await api.approve(id: ob.id), else: "Approved “\(ob.title)”.") }
    }

    func reject(_ ob: Obligation) async {
        await perform { warn(try await api.reject(id: ob.id), else: "Dismissed “\(ob.title)”.") }
    }

    func approveAll() async {
        await perform {
            let r = try await api.approveAll()
            if let w = r.syncWarning {
                banner = Banner(text: "Approved \(r.approved), but calendar sync failed: \(w)", isError: true)
            } else {
                flash("Approved \(r.approved) item(s).")
            }
        }
    }

    /// Creates (id == nil) or updates an obligation. Returns true on success.
    func save(_ input: ObligationInput, id: Int?) async -> Bool {
        var ok = false
        await perform {
            let r: ObligationResult
            if let id {
                r = try await api.updateObligation(id: id, input)
            } else {
                r = try await api.createObligation(input)
            }
            warn(r, else: "Saved “\(input.title)”.")
            ok = true
        }
        return ok
    }

    func saveSettings(_ new: AgentSettings, message: String = "Settings saved.") async -> Bool {
        var ok = false
        await perform(message) {
            settings = try await api.saveSettings(new)
            ok = true
        }
        return ok
    }

    func reloadSettings() async {
        do { settings = try await api.settings() } catch { show(error) }
    }

    func restartEngine() async {
        do {
            try engine.restart()
            flash("Restarting engine…")
            try? await Task.sleep(for: .seconds(3))
            await refresh()
        } catch {
            show(error)
        }
    }
}
