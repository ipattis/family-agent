import FamilyAgentKit
import SwiftUI

/// The three stages of a mail scan, in the order the engine runs them.
enum ScanStep: Int, CaseIterable {
    case find = 1, read, calendar

    var title: String {
        switch self {
        case .find: "Find new emails"
        case .read: "Read each email with the local model"
        case .calendar: "Update Google Calendar"
        }
    }
}

enum StepState { case pending, active, done, warning }

extension ScanProgress {
    private var activeStep: ScanStep? {
        switch phase {
        case "finding": .find
        case "reading": .read
        case "calendar": .calendar
        default: nil
        }
    }

    private var isOver: Bool { phase == "finished" || phase == "failed" }

    func state(of step: ScanStep) -> StepState {
        if step == .find, failedSearchCount > 0, phase != "finding" { return .warning }
        if step == .read, allSearchesFailed { return .pending }
        if let active = activeStep {
            if step.rawValue < active.rawValue { return .done }
            return step == active ? .active : .pending
        }
        guard isOver else { return .pending }
        switch step {
        case .find:
            return .done
        case .read:
            return messageErrorCount > 0 ? .warning : .done
        case .calendar:
            guard let calendar else { return phase == "failed" ? .pending : .done }
            if calendar.skipped != nil { return .pending }
            return (calendar.errors ?? 0) > 0 ? .warning : .done
        }
    }

    func detail(of step: ScanStep) -> String? {
        let accountPrefix = accountCount > 1 ? "Account \(accountIndex) of \(accountCount) · " : ""
        switch step {
        case .find:
            if phase == "idle" { return nil }
            if accountCount == 0 { return "No Gmail accounts to scan" }
            if phase == "finding" { return "\(accountPrefix)Checking \(account ?? "Gmail")…" }
            if allSearchesFailed { return "Couldn’t check Gmail" }
            if failedSearchCount > 0 { return "Couldn’t check \(failedSearchCount) of \(plural(accountCount, "account"))" }
            if running, let account { return "\(accountPrefix)\(plural(messageCount, "new email")) in \(account)" }
            return "Checked \(plural(accountCount, "account")) · \(plural(counts.messages, "new email"))"
        case .read:
            if allSearchesFailed { return "Skipped because Gmail could not be checked" }
            switch phase {
            case "idle", "finding":
                return nil
            case "reading":
                if messageCount == 0 { return "No new emails" }
                var text = "\(messageIndex) of \(messageCount) done"
                if let per = secondsPerMessage, messageIndex > 0 { text += String(format: " · about %.1f s each", per) }
                return text
            default:
                if counts.messages == 0 { return "No new emails" }
                var text = "\(plural(counts.messages, "email")) read, \(counts.relevant) relevant"
                if messageErrorCount > 0 { text += ", \(messageErrorCount) failed" }
                if let per = secondsPerMessage, per > 0 { text += String(format: " · %.1f s each", per) }
                return text
            }
        case .calendar:
            guard let c = calendar else { return phase == "calendar" ? "Sending changes…" : nil }
            if let skipped = c.skipped { return "Skipped: \(skipped)" }
            // Typed in steps: the older Swift compiler on the macos-15 CI runner timed out inferring this as one chain.
            let counts: [(n: Int, label: String)] = [
                (c.created ?? 0, "added"), (c.updated ?? 0, "changed"),
                (c.deleted ?? 0, "removed"), (c.errors ?? 0, "failed"),
            ]
            let parts: [String] = counts.filter { $0.n > 0 }.map { "\($0.n) \($0.label)" }
            return parts.isEmpty ? "No changes needed" : parts.joined(separator: ", ")
        }
    }

    /// One line for the sidebar footer and the menu bar.
    var shortStatus: String {
        switch phase {
        case "finding": "Checking for new mail…"
        case "reading": messageCount > 0 ? "Reading email \(min(messageIndex + 1, messageCount)) of \(messageCount)" : "No new emails"
        case "calendar": "Updating calendar…"
        default: "Scanning…"
        }
    }

    var currentLine: String? {
        guard running else { return nil }
        let verb: String? = switch currentStep {
        case "fetching": "Downloading"
        case "reading": "Model is reading"
        case "saving": "Saving results of"
        default: nil
        }
        guard let verb else { return nil }
        if let s = currentSubject, !s.isEmpty { return "\(verb) “\(s)”" }
        return "\(verb) email \(messageIndex + 1)"
    }
}

private func plural(_ n: Int, _ word: String) -> String { "\(n) \(word)\(n == 1 ? "" : "s")" }

/// "1:05" or "12 s"
private func clock(_ seconds: Double) -> String {
    let s = max(0, Int(seconds.rounded()))
    return s < 60 ? "\(s) s" : String(format: "%d:%02d", s / 60, s % 60)
}

private func remaining(_ seconds: Double) -> String {
    if seconds < 60 { return "less than a minute left" }
    let m = Int((seconds / 60).rounded())
    return "about \(m) min left"
}

// MARK: - Full card

/// Step-by-step view of the current (or last) mail scan.
@MainActor
struct ScanProgressCard: View {
    let progress: ScanProgress
    /// How many recently read emails to list (0 hides the list).
    var recentLimit = 6

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                header
                if progress.running, let f = progress.fraction {
                    ProgressView(value: f)
                        .progressViewStyle(.linear)
                        .accessibilityLabel("\(progress.messageIndex) of \(progress.messageCount) emails read")
                }
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(ScanStep.allCases, id: \.self) { step in
                        StepRow(step: step, state: progress.state(of: step), detail: progress.detail(of: step))
                    }
                }
                if let line = progress.currentLine {
                    TimelineView(.periodic(from: .now, by: 1)) { ctx in
                        HStack(spacing: 6) {
                            Image(systemName: "text.viewfinder").foregroundStyle(.blue)
                            Text(line).lineLimit(1).truncationMode(.middle)
                            if let since = Timestamp.parse(progress.currentSince) {
                                Text(clock(ctx.date.timeIntervalSince(since))).monospacedDigit().foregroundStyle(.secondary)
                            }
                        }
                        .font(.callout)
                    }
                }
                if progress.phase != "idle" { CountsRow(counts: progress.counts) }
                if let error = progress.error {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .font(.callout).foregroundStyle(.red).textSelection(.enabled)
                }
                if recentLimit > 0, !progress.recent.isEmpty {
                    RecentEmails(items: Array(progress.recent.prefix(recentLimit)))
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(4)
        } label: {
            Label("Engine activity", systemImage: "gearshape.2").font(.headline)
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            if progress.running {
                ProgressView().controlSize(.small)
            } else if progress.phase == "failed" {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
            } else if progress.phase == "finished" {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
            } else {
                Image(systemName: "moon.zzz").foregroundStyle(.secondary)
            }
            Text(headline).font(.title3.weight(.semibold))
            Spacer()
            TimelineView(.periodic(from: .now, by: progress.running ? 1 : 30)) { ctx in
                Text(timing(at: ctx.date)).font(.callout).monospacedDigit().foregroundStyle(.secondary)
            }
        }
    }

    private var headline: String {
        switch progress.phase {
        case "finished": "Last scan finished"
        case "failed": "Last scan had problems"
        case "idle": "Waiting for the next scan"
        default: "Scanning mail"
        }
    }

    private func timing(at now: Date) -> String {
        guard let start = Timestamp.parse(progress.startedAt) else { return "" }
        if progress.running {
            var text = "\(clock(now.timeIntervalSince(start))) elapsed"
            if let left = progress.secondsRemaining { text += " · " + remaining(left) }
            return text
        }
        guard let end = Timestamp.parse(progress.finishedAt) else { return "" }
        return "\(end.formatted(.relative(presentation: .named))) · took \(clock(end.timeIntervalSince(start)))"
    }
}

@MainActor
private struct StepRow: View {
    let step: ScanStep
    let state: StepState
    let detail: String?

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            icon.frame(width: 18)
            VStack(alignment: .leading, spacing: 1) {
                Text("\(step.rawValue). \(step.title)")
                    .fontWeight(state == .active ? .semibold : .regular)
                    .foregroundStyle(state == .pending ? .secondary : .primary)
                if let detail {
                    Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var icon: some View {
        switch state {
        case .pending: Image(systemName: "circle").foregroundStyle(.tertiary)
        case .active: ProgressView().controlSize(.mini)
        case .done: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case .warning: Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.orange)
        }
    }
}

@MainActor
private struct CountsRow: View {
    let counts: ScanProgress.Counts

    var body: some View {
        HStack(spacing: 8) {
            chip("Read", counts.messages, .secondary)
            chip("Relevant", counts.relevant, .blue)
            chip("New", counts.created, .green)
            chip("Updated", counts.updated, .teal)
            chip("Cancelled", counts.cancelled, .purple)
            chip("Errors", counts.errors, counts.errors > 0 ? .red : .secondary)
        }
    }

    private func chip(_ title: String, _ n: Int, _ color: Color) -> some View {
        VStack(spacing: 1) {
            Text("\(n)").font(.headline).monospacedDigit().foregroundStyle(n > 0 ? color : .secondary)
            Text(title).font(.caption2).foregroundStyle(.secondary)
        }
        .frame(minWidth: 62)
        .padding(.vertical, 5)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 7))
        .accessibilityElement(children: .combine)
    }
}

@MainActor
private struct RecentEmails: View {
    let items: [ScanProgress.RecentEmail]

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text("Recently read").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                HStack(spacing: 8) {
                    icon(item).frame(width: 16)
                    Text(item.subject ?? "(no subject)").lineLimit(1).truncationMode(.tail)
                    Spacer(minLength: 8)
                    Text(item.outcome)
                        .foregroundStyle(item.error != nil ? Color.red : .secondary)
                        .lineLimit(1)
                    Text(String(format: "%.1f s", item.seconds))
                        .monospacedDigit().foregroundStyle(.tertiary).frame(width: 46, alignment: .trailing)
                }
                .font(.callout)
                .help(item.error ?? item.outcome)
            }
        }
    }

    @ViewBuilder private func icon(_ item: ScanProgress.RecentEmail) -> some View {
        if item.error != nil {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.red)
        } else if item.created + item.updated + item.cancelled > 0 {
            Image(systemName: "calendar.badge.plus").foregroundStyle(.green)
        } else if item.relevant {
            Image(systemName: "checkmark").foregroundStyle(.blue)
        } else {
            Image(systemName: "minus").foregroundStyle(.tertiary)
        }
    }
}

// MARK: - Compact forms

/// One row summarising the last finished scan, for the dashboard.
@MainActor
struct LastScanSummary: View {
    let progress: ScanProgress
    var onDetails: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: progress.phase == "failed" ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                .foregroundStyle(progress.phase == "failed" ? .orange : .green)
            Text(summary).lineLimit(progress.phase == "failed" ? 3 : 1)
            Spacer()
            Button("Details…", action: onDetails).buttonStyle(.link)
        }
        .font(.callout)
        .padding(10)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
    }

    private var summary: String {
        if progress.allSearchesFailed { return "Last scan couldn’t check Gmail. No emails were read." }
        if progress.phase == "failed", let error = progress.error {
            return "Last scan had problems. \(error)"
        }
        let c = progress.counts
        var parts = ["Last scan: \(plural(c.messages, "email")) read", "\(c.relevant) relevant"]
        if c.created > 0 { parts.append("\(c.created) new") }
        if c.updated > 0 { parts.append("\(c.updated) updated") }
        if c.cancelled > 0 { parts.append("\(c.cancelled) cancelled") }
        if c.errors > 0 { parts.append("\(c.errors) failed") }
        if let start = Timestamp.parse(progress.startedAt), let end = Timestamp.parse(progress.finishedAt) {
            parts.append("took \(clock(end.timeIntervalSince(start)))")
        }
        return parts.joined(separator: " · ")
    }
}
