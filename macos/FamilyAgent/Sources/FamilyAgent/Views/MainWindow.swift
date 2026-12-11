import AppKit
import FamilyAgentKit
import SwiftUI

@MainActor
struct MainWindow: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        NavigationSplitView {
            // Rows are keyed and tagged by the AppSection value itself. The previous
            // NavigationLink(value:) rows, keyed by the String id, never matched the selection:
            // every click set it to nil, so the page fell back to the Dashboard while the
            // highlight moved. Nil (clicking empty space) is ignored so a section stays selected.
            List(selection: Binding<AppSection?>(get: { model.section }, set: { if let s = $0 { model.section = s } })) {
                ForEach(AppSection.allCases, id: \.self) { section in
                    Label(section.title, systemImage: section.symbol)
                        .badge(section == .dashboard ? (model.status?.reviewCount ?? 0) : 0)
                        .tag(section)
                }
            }
            .navigationSplitViewColumnWidth(min: 180, ideal: 200)
            .safeAreaInset(edge: .bottom) { EngineFooter().padding(10) }
        } detail: {
            VStack(spacing: 0) {
                BannerView()
                if model.engineUp {
                    detail(for: model.section)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    EngineDownView()
                }
            }
            .animation(.default, value: model.banner)
        }
        .toolbar {
            ToolbarItemGroup {
                if model.isBusy { ProgressView().controlSize(.small) }
                Button { Task { await model.scanNow() } } label: { Label("Scan Mail", systemImage: "arrow.clockwise") }
                    .help(model.isScanning ? "A scan is running" : "Scan all Gmail accounts now")
                    .disabled(model.isScanning)
                Button { Task { await model.syncCalendar() } } label: { Label("Sync Calendar", systemImage: "calendar.badge.clock") }
                    .help("Push pending changes to Google Calendar")
                Button { Task { await model.sendDigest() } } label: { Label("Send Digest", systemImage: "paperplane") }
                    .help("Send the WhatsApp digest now")
            }
        }
        .task { await model.refresh() }
    }

    @ViewBuilder
    private func detail(for section: AppSection) -> some View {
        switch section {
        case .dashboard: DashboardView()
        case .obligations: ObligationsView()
        case .accounts: AccountsView()
        case .calendar: CalendarSettingsView()
        case .whatsapp: WhatsAppView()
        case .settings: SettingsView()
        case .activity: ActivityView()
        }
    }
}

@MainActor
private struct EngineFooter: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                if model.engineUp, let p = model.progress, p.running {
                    ProgressView().controlSize(.mini)
                    Text(p.shortStatus).font(.caption).lineLimit(1)
                } else {
                    Circle().fill(model.engineUp ? Color.green : Color.red).frame(width: 7, height: 7)
                    Text(model.engineUp ? "Engine running" : "Engine stopped").font(.caption)
                }
                Spacer()
                if let v = model.status?.version { Text("v\(v)").font(.caption2).foregroundStyle(.tertiary) }
            }
            if model.engineUp, let p = model.progress, p.running, let f = p.fraction {
                ProgressView(value: f).progressViewStyle(.linear).controlSize(.small)
            }
        }
        .foregroundStyle(.secondary)
        .contentShape(Rectangle())
        .onTapGesture { if model.isScanning { model.section = .activity } }
        .help(model.isScanning ? "Show scan progress" : "")
    }
}

// MARK: - Menu bar

@MainActor
struct MenuBarView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Family Agent").font(.headline)
                Spacer()
                Circle().fill(model.engineUp ? Color.green : Color.red).frame(width: 8, height: 8)
            }
            if !model.engineUp {
                Text("Engine not running").foregroundStyle(.secondary)
                Button("Start Engine") { Task { await model.restartEngine() } }
            } else {
                if let s = model.status {
                    if s.reviewCount > 0 {
                        Button {
                            model.section = .dashboard
                            open()
                        } label: {
                            Label("\(s.reviewCount) item\(s.reviewCount == 1 ? "" : "s") to review", systemImage: "exclamationmark.circle.fill")
                                .foregroundStyle(.orange)
                        }
                        .buttonStyle(.plain)
                    }
                    if let p = model.progress, p.running {
                        Button {
                            model.section = .activity
                            open()
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                HStack(spacing: 6) {
                                    ProgressView().controlSize(.mini)
                                    Text(p.shortStatus)
                                }
                                if let f = p.fraction { ProgressView(value: f).progressViewStyle(.linear) }
                            }
                        }
                        .buttonStyle(.plain)
                    }
                    if let next = s.nextDigest {
                        Label("Next digest \(Fmt.stamp(next))", systemImage: "message").font(.caption).foregroundStyle(.secondary)
                    }
                }
                Divider()
                let soon = Array(model.upcoming.prefix(6))
                if soon.isEmpty {
                    Text("Nothing coming up.").foregroundStyle(.secondary)
                } else {
                    ForEach(soon) { ob in
                        VStack(alignment: .leading, spacing: 1) {
                            Text([ob.child, ob.title].compactMap { $0 }.joined(separator: ": "))
                                .lineLimit(1)
                            Text(Fmt.when(ob)).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
            Divider()
            HStack {
                Button("Scan Now") { Task { await model.scanNow() } }.disabled(model.isScanning)
                Button("Send Digest") { Task { await model.sendDigest() } }
            }
            .disabled(!model.engineUp)
            Divider()
            HStack {
                Button("Open Family Agent…") { open() }.keyboardShortcut("o")
                Spacer()
                Button("Quit") { NSApplication.shared.terminate(nil) }.keyboardShortcut("q")
            }
            Text("The engine keeps running after you quit.").font(.caption2).foregroundStyle(.tertiary)
        }
        .padding(14)
        .frame(width: 320)
    }

    private func open() {
        openWindow(id: "main")
        DockPolicy.windowOpened()
    }
}

// MARK: - Dashboard

@MainActor
struct DashboardView: View {
    @Environment(AppModel.self) private var model
    @State private var editing: Obligation?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let problems = model.status?.problems, !problems.isEmpty {
                    GroupBox {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(problems, id: \.self) { p in
                                Button {
                                    model.section = AppSection(engineSection: p.section) ?? .settings
                                } label: {
                                    Label(p.text, systemImage: "circle")
                                }
                                .buttonStyle(.link)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    } label: {
                        Label("Finish setup", systemImage: "wand.and.stars").font(.headline)
                    }
                }

                if let p = model.progress, p.running {
                    ScanProgressCard(progress: p, recentLimit: 5)
                }

                HStack(spacing: 14) {
                    StatTile(title: "Next mail scan", value: Fmt.stamp(model.status?.nextScan), symbol: "envelope.badge")
                    StatTile(title: "Next WhatsApp digest", value: model.status?.nextDigest.map { Fmt.stamp($0) } ?? "Off", symbol: "message")
                    StatTile(title: "Last scan", value: lastScan, symbol: "clock")
                }

                if let p = model.progress, !p.running, p.finishedAt != nil {
                    LastScanSummary(progress: p) { model.section = .activity }
                }

                if !model.review.isEmpty {
                    GroupBox {
                        VStack(spacing: 0) {
                            ForEach(model.review) { ob in
                                ObligationRow(ob: ob, onEdit: { editing = $0 })
                                if ob.id != model.review.last?.id { Divider() }
                            }
                            HStack {
                                Spacer()
                                Button("Approve All") { Task { await model.approveAll() } }
                            }
                            .padding(.top, 8)
                        }
                    } label: {
                        Label("Needs your review (\(model.review.count))", systemImage: "exclamationmark.circle")
                            .font(.headline).foregroundStyle(.orange)
                    }
                }

                GroupBox {
                    if model.upcoming.isEmpty {
                        Text("Nothing scheduled yet. Connect Gmail and run a scan.")
                            .foregroundStyle(.secondary).frame(maxWidth: .infinity, minHeight: 60)
                    } else {
                        VStack(alignment: .leading, spacing: 12) {
                            ForEach(groupedByDay(model.upcoming), id: \.day) { group in
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(Fmt.dayTitle(group.day)).font(.subheadline.weight(.semibold)).foregroundStyle(.secondary)
                                    ForEach(group.items) { ob in
                                        ObligationRow(ob: ob, showDate: false, onEdit: { editing = $0 })
                                    }
                                }
                            }
                        }
                    }
                } label: {
                    Label("Coming up", systemImage: "calendar").font(.headline)
                }
            }
            .padding(20)
        }
        .navigationTitle("Dashboard")
        .sheet(item: $editing) { ob in ObligationEditor(existing: ob) }
    }

    private var lastScan: String {
        guard let run = model.status?.lastScan else { return "Never" }
        let when = Fmt.relative(run.finishedAt ?? run.startedAt)
        return run.status == "ok" ? when : "\(when) (\(run.status))"
    }
}

@MainActor
struct StatTile: View {
    let title: String
    let value: String
    let symbol: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Label(title, systemImage: symbol).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.title3.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
    }
}
