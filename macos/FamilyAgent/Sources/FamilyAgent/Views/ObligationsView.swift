import FamilyAgentKit
import SwiftUI

@MainActor
struct ObligationsView: View {
    @Environment(AppModel.self) private var model
    @State private var filter = "upcoming"
    @State private var rows: [Obligation] = []
    @State private var selection = Set<Obligation.ID>()
    @State private var editing: Obligation?
    @State private var adding = false
    @State private var search = ""

    private let filters: [(String, String)] = [
        ("upcoming", "Upcoming"), ("proposed", "Needs Review"), ("approved", "Approved"),
        ("cancelled", "Cancelled"), ("rejected", "Dismissed"), ("past", "Past"),
    ]

    var body: some View {
        Table(visibleRows, selection: $selection) {
            TableColumn("When") { ob in Text(Fmt.when(ob)).monospacedDigit().help(Fmt.when(ob)) }
                .width(min: 150, ideal: 215)
            TableColumn("Children") { ob in Text(ob.child ?? "").help(ob.child ?? "") }
                .width(min: 80, ideal: 130)
            TableColumn("Title") { ob in
                VStack(alignment: .leading, spacing: 2) {
                    Text(ob.title).fontWeight(.medium)
                    if let a = ob.actionRequired { Text(a).font(.caption).foregroundStyle(.orange) }
                    if let e = ob.syncError { Text(e).font(.caption).foregroundStyle(.red).lineLimit(1) }
                }
            }
            TableColumn("Type") { ob in Text(ob.kind.label) }.width(60)
            TableColumn("Location") { ob in Text(ob.location ?? "").foregroundStyle(.secondary) }
            TableColumn("Status") { ob in
                HStack(spacing: 4) {
                    StatusPill(status: ob.status)
                    if ob.onCalendar { Image(systemName: "calendar.badge.checkmark").foregroundStyle(.secondary) }
                }
            }
            .width(min: 110, ideal: 120)
            TableColumn("Confidence") { ob in Text(ob.confidence, format: .percent.precision(.fractionLength(0))) }
                .width(70)
            TableColumn("Source") { ob in Text(ob.sourceSubject ?? "").foregroundStyle(.secondary).lineLimit(1) }
        }
        .contextMenu(forSelectionType: Obligation.ID.self) { ids in
            let items = rows.filter { ids.contains($0.id) }
            Button("Approve") { Task { for ob in items { await model.approve(ob) }; await reload() } }
            Button("Dismiss") { Task { for ob in items { await model.reject(ob) }; await reload() } }
            if items.count == 1, let ob = items.first {
                Divider()
                Button("Edit…") { editing = ob }
            }
        } primaryAction: { ids in
            if let id = ids.first, let ob = rows.first(where: { $0.id == id }) { editing = ob }
        }
        .searchable(text: $search, prompt: "Filter by title, child, location")
        .navigationTitle("Obligations")
        .toolbar {
            ToolbarItem(placement: .navigation) {
                Picker("Show", selection: $filter) {
                    ForEach(filters, id: \.0) { Text($0.1).tag($0.0) }
                }
                .pickerStyle(.segmented)
            }
            ToolbarItem {
                Button { adding = true } label: { Label("Add", systemImage: "plus") }.help("Add an obligation manually")
            }
        }
        .task(id: filter) { await reload() }
        .onChange(of: model.status?.upcomingCount) { Task { await reload() } }
        .sheet(item: $editing, onDismiss: { Task { await reload() } }) { ob in ObligationEditor(existing: ob) }
        .sheet(isPresented: $adding, onDismiss: { Task { await reload() } }) { ObligationEditor(existing: nil) }
        .overlay {
            if visibleRows.isEmpty {
                ContentUnavailableView("Nothing here", systemImage: "tray", description: Text("No obligations match this filter."))
            }
        }
    }

    private var visibleRows: [Obligation] {
        let q = search.trimmingCharacters(in: .whitespaces).lowercased()
        guard !q.isEmpty else { return rows }
        return rows.filter {
            [$0.title, $0.child ?? "", $0.location ?? "", $0.sourceSubject ?? ""].joined(separator: " ").lowercased().contains(q)
        }
    }

    private func reload() async {
        do { rows = try await model.api.obligations(filter: filter) } catch { model.show(error) }
    }
}

// MARK: - Editor

@MainActor
struct ObligationEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let existing: Obligation?

    @State private var title = ""
    @State private var kind: ObligationKind = .event
    @State private var status: ObligationStatus = .approved
    @State private var child = ""
    @State private var allDay = true
    @State private var start = Calendar.current.startOfDay(for: .now)
    @State private var hasEnd = false
    @State private var end = Calendar.current.startOfDay(for: .now)
    @State private var location = ""
    @State private var organization = ""
    @State private var actionRequired = ""
    @State private var notes = ""
    @State private var saving = false

    var body: some View {
        VStack(spacing: 0) {
            Form {
                Section {
                    TextField("Title", text: $title)
                    Picker("Type", selection: $kind) {
                        ForEach(ObligationKind.allCases, id: \.self) { Text($0.label).tag($0) }
                    }
                    HStack {
                        TextField("Children", text: $child)
                        if let kids = model.settings?.children, !kids.isEmpty {
                            Menu("Pick") {
                                ForEach(kids, id: \.self) { kid in
                                    let name = ChildSelection.preferredName(kid)
                                    Toggle(name, isOn: Binding(
                                        get: { ChildSelection.names(child).contains(name) },
                                        set: { child = ChildSelection.setting(name, selected: $0, in: child) }
                                    ))
                                }
                            }
                            .fixedSize()
                        }
                    }
                    Picker("Status", selection: $status) {
                        ForEach(ObligationStatus.allCases, id: \.self) { Text($0.label).tag($0) }
                    }
                }
                Section("When") {
                    Toggle("All day", isOn: $allDay)
                    DatePicker("Starts", selection: $start, displayedComponents: allDay ? [.date] : [.date, .hourAndMinute])
                    Toggle("Has end", isOn: $hasEnd)
                    if hasEnd {
                        DatePicker("Ends", selection: $end, in: start..., displayedComponents: allDay ? [.date] : [.date, .hourAndMinute])
                    }
                }
                Section("Details") {
                    TextField("Location", text: $location)
                    TextField("Organization", text: $organization)
                    TextField("Action required", text: $actionRequired, prompt: Text("e.g. Return signed slip"))
                    TextField("Notes", text: $notes, axis: .vertical).lineLimit(3...8)
                }
                if let ob = existing, let subject = ob.sourceSubject {
                    Section("Source") {
                        LabeledContent("Email", value: subject)
                        if let from = ob.sourceFrom { LabeledContent("From", value: from) }
                        LabeledContent("Confidence", value: ob.confidence.formatted(.percent.precision(.fractionLength(0))))
                    }
                }
            }
            .formStyle(.grouped)
            HStack {
                if saving { ProgressView().controlSize(.small) }
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(existing == nil ? "Add" : "Save") { Task { await save() } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty || saving)
            }
            .padding()
        }
        .frame(width: 520, height: 640)
        .onAppear(perform: load)
    }

    private func load() {
        guard let ob = existing else { return }
        title = ob.title
        kind = ob.kind
        status = ob.status
        child = ob.child ?? ""
        allDay = ob.allDay
        start = ob.startDate ?? start
        if let e = ob.endDate { hasEnd = true; end = e } else { end = start }
        location = ob.location ?? ""
        organization = ob.organization ?? ""
        actionRequired = ob.actionRequired ?? ""
        notes = ob.notes ?? ""
    }

    private func save() async {
        saving = true
        defer { saving = false }
        func blankToNil(_ s: String) -> String? {
            let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
            return t.isEmpty ? nil : t
        }
        let input = ObligationInput(
            title: title.trimmingCharacters(in: .whitespaces), kind: kind,
            startDate: LocalDateTime.dateString(start),
            startTime: allDay ? nil : LocalDateTime.timeString(start),
            endDate: hasEnd ? LocalDateTime.dateString(end) : nil,
            endTime: hasEnd && !allDay ? LocalDateTime.timeString(end) : nil,
            location: blankToNil(location), child: blankToNil(child), organization: blankToNil(organization),
            notes: notes, actionRequired: blankToNil(actionRequired), status: status
        )
        if await model.save(input, id: existing?.id) { dismiss() }
    }
}
