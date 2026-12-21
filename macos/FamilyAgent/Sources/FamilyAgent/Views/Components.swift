import FamilyAgentKit
import SwiftUI

enum Fmt {
    static let dayHeader: DateFormatter = {
        let f = DateFormatter()
        f.setLocalizedDateFormatFromTemplate("EEEEMMMd")
        return f
    }()

    static let shortDay: DateFormatter = {
        let f = DateFormatter()
        f.setLocalizedDateFormatFromTemplate("EEEMMMd")
        return f
    }()

    static let time: DateFormatter = {
        let f = DateFormatter()
        f.timeStyle = .short
        return f
    }()

    static let stampFormatter: DateFormatter = {
        let f = DateFormatter()
        f.setLocalizedDateFormatFromTemplate("EEEMMMdjmm")
        return f
    }()

    /// Obligation times are wall-clock in the family timezone, which on this Mac is normally the local zone.
    static func when(_ ob: Obligation, showDate: Bool = true) -> String {
        guard let d = ob.startDate else { return ob.start }
        var s = showDate ? shortDay.string(from: d) : (ob.allDay ? "All day" : "")
        if !ob.allDay { s += (showDate ? " · " : "") + time.string(from: d) }
        if let e = ob.endDate, e > d {
            if ob.end?.prefix(10) != ob.start.prefix(10) {
                s += " → " + shortDay.string(from: e)
                if !ob.allDay, ob.end?.contains("T") == true { s += " · " + time.string(from: e) }
            } else if !ob.allDay {
                s += "–" + time.string(from: e)
            }
        }
        return s
    }

    static func dayTitle(_ day: String) -> String {
        guard let d = LocalDateTime.parse(day) else { return day }
        let cal = Calendar.current
        if cal.isDateInToday(d) { return "Today · " + shortDay.string(from: d) }
        if cal.isDateInTomorrow(d) { return "Tomorrow · " + shortDay.string(from: d) }
        return dayHeader.string(from: d)
    }

    static func stamp(_ iso: String?) -> String {
        guard let d = Timestamp.parse(iso) else { return "—" }
        return stampFormatter.string(from: d)
    }

    static func relative(_ iso: String?) -> String {
        guard let d = Timestamp.parse(iso) else { return "—" }
        return d.formatted(.relative(presentation: .named))
    }
}

@MainActor
struct StatusPill: View {
    let status: ObligationStatus

    var body: some View {
        Text(status.label)
            .font(.caption.weight(.medium))
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(color.opacity(0.15), in: Capsule())
            .foregroundStyle(color)
    }

    private var color: Color {
        switch status {
        case .proposed: .orange
        case .approved: .green
        case .rejected, .cancelled: .secondary
        }
    }
}

/// One obligation with its details and (optionally) approve / dismiss buttons.
@MainActor
struct ObligationRow: View {
    @Environment(AppModel.self) private var model
    let ob: Obligation
    var showDate = true
    var onEdit: ((Obligation) -> Void)?

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    if let child = ob.child, !child.isEmpty {
                        Text(child).font(.callout.weight(.semibold)).foregroundStyle(.tint)
                    }
                    Text(ob.title).font(.body.weight(.medium))
                    if ob.kind != .event {
                        Text(ob.kind.label).font(.caption2).padding(.horizontal, 5).padding(.vertical, 1)
                            .background(.quaternary, in: Capsule())
                    }
                }
                HStack(spacing: 10) {
                    Label(Fmt.when(ob, showDate: showDate), systemImage: "clock")
                    if let loc = ob.location, !loc.isEmpty { Label(loc, systemImage: "mappin") }
                }
                .font(.caption).foregroundStyle(.secondary)
                if let act = ob.actionRequired, !act.isEmpty {
                    Label(act, systemImage: "checkmark.circle").font(.caption).foregroundStyle(.orange)
                }
                if let subj = ob.sourceSubject {
                    Label(subj, systemImage: "envelope").font(.caption2).foregroundStyle(.tertiary).lineLimit(1)
                }
                if let err = ob.syncError {
                    Label(err, systemImage: "exclamationmark.triangle").font(.caption2).foregroundStyle(.red).lineLimit(2)
                }
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 4) {
                StatusPill(status: ob.status)
                if ob.onCalendar {
                    Image(systemName: "calendar.badge.checkmark").foregroundStyle(.secondary).help("On Google Calendar")
                }
            }
            HStack(spacing: 6) {
                if ob.status != .approved {
                    Button("Approve") { Task { await model.approve(ob) } }
                        .buttonStyle(.borderedProminent)
                }
                if ob.status != .rejected {
                    Button("Dismiss") { Task { await model.reject(ob) } }
                }
                if let onEdit {
                    Button { onEdit(ob) } label: { Image(systemName: "pencil") }.help("Edit")
                }
            }
            .controlSize(.small)
            .disabled(model.isBusy)
        }
        .padding(.vertical, 4)
    }
}

/// Error / success banner shown at the top of the main window.
@MainActor
struct BannerView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if let banner = model.banner {
            HStack {
                Image(systemName: banner.isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                Text(banner.text).textSelection(.enabled)
                Spacer()
                Button { model.banner = nil } label: { Image(systemName: "xmark") }.buttonStyle(.plain)
            }
            .padding(10)
            .foregroundStyle(banner.isError ? Color.red : Color.primary)
            .background((banner.isError ? Color.red : Color.green).opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
            .padding([.horizontal, .top])
            .transition(.move(edge: .top).combined(with: .opacity))
        }
    }
}

@MainActor
struct EngineDownView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        ContentUnavailableView {
            Label("Engine not running", systemImage: "bolt.slash")
        } description: {
            Text("The Family Agent engine (mail scanning, calendar sync, WhatsApp) runs in the background as a LaunchAgent. It isn't answering on 127.0.0.1:8765.")
        } actions: {
            Button("Start Engine") { Task { await model.restartEngine() } }.buttonStyle(.borderedProminent)
            Button("Open Logs") { model.engine.openLogs() }
            Button("Retry") { Task { await model.refresh() } }
        }
    }
}

/// Groups obligations by local day, preserving order.
func groupedByDay(_ obs: [Obligation]) -> [(day: String, items: [Obligation])] {
    var out: [(day: String, items: [Obligation])] = []
    for ob in obs {
        if out.last?.day == ob.day {
            out[out.count - 1].items.append(ob)
        } else {
            out.append((ob.day, [ob]))
        }
    }
    return out
}
