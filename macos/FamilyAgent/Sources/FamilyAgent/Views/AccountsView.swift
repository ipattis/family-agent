import AppKit
import FamilyAgentKit
import SwiftUI
import UniformTypeIdentifiers

@MainActor
struct AccountsView: View {
    @Environment(AppModel.self) private var model
    @State private var data: AccountsResponse?
    @State private var importing = false
    @State private var waitingForGoogle = false
    @State private var confirmDelete: Account?

    var body: some View {
        Form {
            Section {
                HStack {
                    Image(systemName: data?.hasOauthClient == true ? "checkmark.seal.fill" : "key")
                        .foregroundStyle(data?.hasOauthClient == true ? .green : .secondary)
                    VStack(alignment: .leading) {
                        Text(data?.hasOauthClient == true ? "Google OAuth client installed" : "No Google OAuth client yet")
                        Text("Create a Desktop-app OAuth client in Google Cloud Console with the Gmail and Calendar APIs enabled, then choose its downloaded JSON file.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(data?.hasOauthClient == true ? "Replace…" : "Choose JSON…") { importing = true }
                }
                Link("Setup guide", destination: URL(string: "https://github.com/ipattis/family-agent/blob/main/docs/GOOGLE_SETUP.md")!)
                    .font(.caption)
            } header: {
                Text("1 · Google OAuth client")
            }

            Section {
                if let accounts = data?.accounts, !accounts.isEmpty {
                    ForEach(accounts) { acct in
                        AccountEditor(account: acct, onChange: { Task { await reload() } }, onDelete: { confirmDelete = acct })
                    }
                } else {
                    Text("No accounts connected.").foregroundStyle(.secondary)
                }
                HStack {
                    Button {
                        Task { await connect(hint: nil) }
                    } label: {
                        Label("Connect Google Account…", systemImage: "plus")
                    }
                    .disabled(data?.hasOauthClient != true)
                    if waitingForGoogle {
                        ProgressView().controlSize(.small)
                        Text("Finish signing in in your browser…").font(.caption).foregroundStyle(.secondary)
                    }
                }
            } header: {
                Text("2 · Gmail accounts to scan")
            } footer: {
                Text("Read-only Gmail access plus permission to manage calendar events. Tokens are stored in your Keychain.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Gmail Accounts")
        .task { await reload() }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            Task { await upload(result) }
        }
        .confirmationDialog(
            "Disconnect \(confirmDelete?.email ?? "")?",
            isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } }),
            presenting: confirmDelete
        ) { acct in
            Button("Disconnect", role: .destructive) {
                Task {
                    await model.perform("Disconnected \(acct.email).") { try await model.api.deleteAccount(id: acct.id) }
                    confirmDelete = nil
                    await reload()
                }
            }
            Button("Cancel", role: .cancel) { confirmDelete = nil }
        } message: { _ in
            Text("Its Google token is deleted. Obligations already found are kept.")
        }
    }

    private func reload() async {
        do { data = try await model.api.accounts() } catch { model.show(error) }
    }

    private func upload(_ result: Result<URL, Error>) async {
        do {
            let url = try result.get()
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            try await model.api.uploadGoogleClient(json: Data(contentsOf: url))
            model.flash("Google OAuth client saved. Now connect an account.")
            await reload()
        } catch {
            model.show(error)
        }
    }

    func connect(hint: String?) async {
        do {
            let url = try await model.api.googleAuthURL(loginHint: hint)
            NSWorkspace.shared.open(url)
            let before = data?.accounts.count ?? 0
            waitingForGoogle = true
            defer { waitingForGoogle = false }
            // Poll for up to 3 minutes for the browser round-trip to land.
            for _ in 0..<90 {
                try await Task.sleep(for: .seconds(2))
                await reload()
                let added = (data?.accounts.count ?? 0) > before
                let refreshed = hint != nil && (data?.accounts.contains(where: { $0.email == hint && $0.lastError == nil }) ?? false)
                if added || refreshed {
                    model.flash(hint == nil ? "Account connected." : "Reconnected \(hint!).")
                    return
                }
            }
        } catch is CancellationError {
        } catch {
            model.show(error)
        }
    }
}

@MainActor
private struct AccountEditor: View {
    @Environment(AppModel.self) private var model
    let account: Account
    var onChange: () -> Void
    var onDelete: () -> Void

    @State private var label = ""
    @State private var query = ""
    @State private var lookback = 14
    @State private var scanEnabled = true

    var dirty: Bool {
        label != account.label || query != account.query || lookback != account.lookbackDays || scanEnabled != account.scanEnabled
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: "envelope.fill").foregroundStyle(.tint)
                Text(account.email).font(.headline)
                Spacer()
                Toggle("Scan", isOn: $scanEnabled).toggleStyle(.switch).controlSize(.small)
            }
            Text("Last scan \(Fmt.relative(account.lastScanAt))").font(.caption).foregroundStyle(.secondary)
            if let err = account.lastError {
                Label(err, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.red).textSelection(.enabled)
            }
            TextField("Label", text: $label)
            TextField("Gmail search filter", text: $query, prompt: Text("-category:promotions"))
                .font(.system(.body, design: .monospaced))
            Text("Gmail search syntax. Narrow it to the senders that matter, e.g. from:(school.org OR teamsnap.com) OR label:kids")
                .font(.caption).foregroundStyle(.secondary)
            Stepper("Initial lookback: \(lookback) days", value: $lookback, in: 1...365)
            HStack {
                Button("Save") {
                    Task {
                        await model.perform("Saved \(account.email).") {
                            _ = try await model.api.updateAccount(
                                id: account.id,
                                AccountPatch(label: label, query: query, lookbackDays: lookback, scanEnabled: scanEnabled)
                            )
                        }
                        onChange()
                    }
                }
                .disabled(!dirty)
                Button("Reconnect") {
                    Task {
                        if let url = try? await model.api.googleAuthURL(loginHint: account.email) { NSWorkspace.shared.open(url) }
                    }
                }
                Button("Re-scan Lookback Window") {
                    Task {
                        await model.perform("History cleared – the next scan re-reads the last \(lookback) days.") {
                            try await model.api.rescanAccount(id: account.id)
                        }
                    }
                }
                Spacer()
                Button("Disconnect", role: .destructive, action: onDelete)
            }
            .controlSize(.small)
        }
        .padding(.vertical, 6)
        .onAppear(perform: load)
        .onChange(of: account) { load() }
    }

    private func load() {
        label = account.label
        query = account.query
        lookback = account.lookbackDays
        scanEnabled = account.scanEnabled
    }
}

// MARK: - Calendar

@MainActor
struct CalendarSettingsView: View {
    @Environment(AppModel.self) private var model
    @State private var draft: CalendarSettings?
    @State private var accounts: [Account] = []
    @State private var calendars: [GoogleCalendar] = []
    @State private var calendarError: String?
    @State private var reminders = ""

    var body: some View {
        Form {
            if let binding = Binding($draft) {
                Section("Where to post") {
                    Picker("Google account", selection: binding.accountEmail) {
                        Text("Choose…").tag("")
                        ForEach(accounts) { Text($0.email).tag($0.email) }
                    }
                    Picker("Calendar", selection: binding.calendarId) {
                        Text("Choose…").tag("")
                        ForEach(calendars) { cal in
                            Text(cal.primary ? "\(cal.summary) (primary)" : cal.summary).tag(cal.id)
                        }
                        if !binding.wrappedValue.calendarId.isEmpty && !calendars.contains(where: { $0.id == binding.wrappedValue.calendarId }) {
                            Text(binding.wrappedValue.calendarId).tag(binding.wrappedValue.calendarId)
                        }
                    }
                    if let calendarError {
                        Label(calendarError, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.red)
                    }
                    Text("Tip: create a dedicated “Family” calendar in Google Calendar and share it with your partner.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Section("Posting") {
                    Picker("Mode", selection: binding.mode) {
                        Text("Automatic above confidence threshold").tag(CalendarMode.auto)
                        Text("Always ask me first").tag(CalendarMode.review)
                    }
                    .pickerStyle(.radioGroup)
                    if binding.wrappedValue.mode == .auto {
                        LabeledContent("Confidence threshold") {
                            HStack {
                                Slider(value: binding.autoConfidenceThreshold, in: 0.3...1.0, step: 0.05)
                                Text(binding.wrappedValue.autoConfidenceThreshold, format: .percent.precision(.fractionLength(0)))
                                    .monospacedDigit().frame(width: 44)
                            }
                        }
                    }
                    TextField("Reminders (minutes before, comma separated)", text: $reminders)
                    Toggle("Delete events that get cancelled (otherwise retitle “CANCELLED – …”)", isOn: binding.deleteOnCancel)
                    Toggle("Prefix event titles with the child's name", isOn: binding.prefixChildName)
                }
                Section {
                    HStack {
                        Spacer()
                        Button("Save") { Task { await save() } }
                            .keyboardShortcut("s")
                            .disabled(binding.wrappedValue == model.settings?.calendar && reminders == reminderText(model.settings?.calendar))
                    }
                } footer: {
                    Text("Events carry a private tag so later emails move or cancel the same event. Deleting an event in Google Calendar dismisses it here.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            } else {
                ProgressView()
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Calendar")
        .task {
            if model.settings == nil { await model.reloadSettings() }
            draft = model.settings?.calendar
            reminders = reminderText(draft)
            accounts = (try? await model.api.accounts().accounts) ?? []
        }
        .task(id: draft?.accountEmail) { await loadCalendars() }
    }

    private func reminderText(_ c: CalendarSettings?) -> String {
        (c?.reminderMinutes ?? []).map(String.init).joined(separator: ", ")
    }

    private func loadCalendars() async {
        guard let email = draft?.accountEmail, !email.isEmpty else { calendars = []; return }
        do {
            calendars = try await model.api.calendars(accountEmail: email)
            calendarError = nil
        } catch {
            calendars = []
            calendarError = error.localizedDescription
        }
    }

    private func save() async {
        guard var s = model.settings, var c = draft else { return }
        let parts = reminders.split(whereSeparator: { $0 == "," || $0 == " " })
        let mins = parts.compactMap { Int($0) }
        guard mins.count == parts.count else {
            model.banner = Banner(text: "Reminders must be whole minutes separated by commas.", isError: true)
            return
        }
        c.reminderMinutes = mins
        if c.accountEmail != s.calendar.accountEmail && !calendars.contains(where: { $0.id == c.calendarId }) {
            c.calendarId = ""
        }
        s.calendar = c
        if await model.saveSettings(s, message: "Calendar settings saved.") {
            draft = model.settings?.calendar
        }
    }
}
