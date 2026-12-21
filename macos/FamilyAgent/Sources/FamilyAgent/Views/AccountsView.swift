import AppKit
import FamilyAgentKit
import SwiftUI
import UniformTypeIdentifiers

@MainActor
struct AccountsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var scenePhase
    @State private var data: AccountsResponse?
    @State private var importing = false
    @State private var settingUpGmail = false
    @State private var waitingForGoogle = false
    @State private var confirmDelete: Account?
    @State private var projectKey = ""
    @State private var newAddress = ""
    @State private var connecting: String?
    @State private var connectionTask: Task<Void, Never>?
    @State private var replacingKey = false
    @State private var savingKey = false

    var body: some View {
        Form {
            if let configured = data?.hasComposioKey {
                Section {
                    HStack {
                        Label(configured ? "Composio project key saved" : "Composio project key",
                              systemImage: configured ? "checkmark.seal.fill" : "key")
                        Spacer()
                        Link("Dashboard", destination: URL(string: "https://dashboard.composio.dev/")!)
                        if configured {
                            Button(replacingKey ? "Cancel" : "Replace key…") {
                                replacingKey.toggle()
                                projectKey = ""
                            }
                        }
                    }
                    if !configured || replacingKey {
                        HStack {
                            SecureField("Project API key", text: $projectKey)
                            Button("Verify and Save") { Task { await saveKey() } }
                                .disabled(projectKey.isEmpty || savingKey || connecting != nil)
                        }
                    }
                    if configured {
                        HStack {
                            Text("Read-only Gmail requires a custom Google web client in Composio.")
                            Spacer()
                            Button("Set Up Gmail…") { settingUpGmail = true }
                                .disabled(connecting != nil || savingKey)
                        }
                        .font(.caption)
                        HStack {
                            TextField("Google email address", text: $newAddress)
                                .textContentType(.emailAddress)
                            Button("Connect Gmail…") { start(.gmail, email: newAddress) }
                                .disabled(!newAddress.contains("@") || connecting != nil)
                        }
                        if let connecting {
                            HStack {
                                ProgressView().controlSize(.small)
                                Text(connecting)
                                Spacer()
                                Button("Stop waiting") { connectionTask?.cancel() }
                            }
                            Text("If Google blocks sign-in, choose Stop waiting. Your current connection stays active.")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                } header: {
                    Text("Composio sign-in")
                } footer: {
                    Text("Calendar uses Composio’s managed sign-in and can stay connected alongside direct Gmail. Composio holds Google tokens and processes requests. Its logs may include mail, attachments and calendar details. The project key stays in Keychain.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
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
                Text("Direct Google sign-in")
            }

            Section {
                if let accounts = data?.accounts, !accounts.isEmpty {
                    ForEach(accounts) { acct in
                        AccountEditor(
                            account: acct,
                            managedAvailable: data?.hasComposioKey == true,
                            connecting: connecting != nil,
                            onManaged: { start($0, email: acct.email) },
                            onDirect: { Task { await useDirect(acct) } },
                            onChange: { Task { await reload() } },
                            onReconnect: {
                                if acct.composioGmail == true { start(.gmail, email: acct.email) }
                                else { Task { await connect(hint: acct.email) } }
                            },
                            onDelete: { confirmDelete = acct }
                        )
                    }
                } else {
                    Text("No accounts connected.").foregroundStyle(.secondary)
                }
                HStack {
                    Button {
                        Task { await connect(hint: nil) }
                    } label: {
                        Label("Connect Google Account Directly…", systemImage: "plus")
                    }
                    .disabled(data?.hasOauthClient != true || waitingForGoogle)
                    if waitingForGoogle {
                        ProgressView().controlSize(.small)
                        Text("Finish signing in in your browser…").font(.caption).foregroundStyle(.secondary)
                    }
                }
            } header: {
                Text("Gmail accounts to scan")
            } footer: {
                Text("Direct Google sign-in stores Google tokens in Keychain. Changing providers keeps the account’s filters and scan history.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Gmail Accounts")
        .task { await reload() }
        .onChange(of: model.progress?.finishedAt) { _, time in
            if time != nil { Task { await reload() } }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await reload() } }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            Task { await upload(result) }
        }
        .sheet(isPresented: $settingUpGmail) { ComposioGmailSetup() }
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
        } message: { acct in
            Text("This removes the local sign-in, scan history and filters. Obligations are kept." +
                 (acct.usesComposio ? " Remove the connection in Composio separately to revoke remote access." : ""))
        }
    }

    private func saveKey() async {
        savingKey = true
        defer { savingKey = false; projectKey = "" }
        do {
            try await model.api.saveComposioKey(projectKey)
            replacingKey = false
            await reload()
            model.flash("Composio project verified. Gmail and Calendar connect separately.")
        } catch { model.show(error) }
    }

    private func start(_ service: GoogleService, email: String) {
        guard connecting == nil else { return }
        model.banner = nil
        connecting = "Opening \(service.title) sign-in for \(email)…"
        connectionTask = Task {
            defer { connecting = nil; connectionTask = nil }
            do {
                let link = try await model.api.composioLink(service, email: email)
                try Task.checkCancellation()
                guard NSWorkspace.shared.open(link.url) else {
                    model.banner = Banner(text: "Couldn’t open the Composio sign-in page.", isError: true)
                    return
                }
                connecting = "Finish \(service.title) sign-in as \(email) in your browser."
                for _ in 0..<150 {
                    try await Task.sleep(for: .seconds(4))
                    if try await model.api.composioConnected(ticket: link.ticket) {
                        if newAddress == email { newAddress = "" }
                        await reload()
                        await model.refresh()
                        model.flash("\(service.title) connected through Composio for \(email).")
                        return
                    }
                }
                model.banner = Banner(text: "Sign-in timed out. Existing connections are unchanged. Check the Google account and the permissions in Composio.", isError: true)
            } catch is CancellationError {
            } catch { model.show(error) }
        }
    }

    private func useDirect(_ account: Account) async {
        await model.perform("Using direct Google sign-in. Remove any unused connections from Composio separately.") {
            try await model.api.useDirectGoogle(id: account.id)
        }
        await reload()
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
        guard !waitingForGoogle else { return }
        let before = data?.accounts ?? []
        do {
            let url = try await model.api.googleAuthURL(loginHint: hint)
            NSWorkspace.shared.open(url)
            // A healthy account already has no error. Opening a browser alone
            // doesn't prove the user has signed in again.
            if let hint, !before.contains(where: { $0.email == hint && $0.lastError != nil }) { return }
            waitingForGoogle = true
            defer { waitingForGoogle = false }
            // Poll for up to 3 minutes for the browser round-trip to land.
            for _ in 0..<90 {
                try await Task.sleep(for: .seconds(2))
                await reload()
                let added = hint == nil && (data?.accounts.count ?? 0) > before.count
                let refreshed = hint != nil && (data?.accounts.contains(where: { $0.email == hint && $0.lastError == nil }) ?? false)
                if added || refreshed {
                    await model.refresh()
                    model.flash("Google account connected. Choose Scan Mail to scan now.")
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
private struct ComposioGmailSetup: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var choosingFile = false
    @State private var saving = false
    @State private var errorText: String?
    private let callback = "https://backend.composio.dev/api/v1/auth-apps/add"

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Read-only Gmail through Composio", systemImage: "lock.shield")
                .font(.title2.bold())
            Text("Set this up once for the family. Each person then signs in to their own inbox.")
            Text("1. In your family Google Cloud project, enable Gmail and create a Web application client.")
            Link("Open Google Cloud Clients", destination: URL(string: "https://console.cloud.google.com/auth/clients")!)
            Text("2. Add this authorized redirect URI, then create the client and download its JSON file.")
            HStack {
                Text(callback).font(.callout.monospaced()).textSelection(.enabled)
                Spacer()
                Button("Copy") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(callback, forType: .string)
                }
            }
            Text("3. Choose the downloaded web client file. Family Agent sends its client ID and secret to Composio to request only gmail.readonly. Your direct sign-in and Calendar stay connected.")
            Text("Google authorizations expire after seven days while your project is in Testing.")
                .foregroundStyle(.secondary).font(.caption)
            if let errorText {
                Label(errorText, systemImage: "exclamationmark.triangle").foregroundStyle(.red).textSelection(.enabled)
            }
            HStack {
                if saving { ProgressView().controlSize(.small) }
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Choose Web JSON and Set Up…") { choosingFile = true }.keyboardShortcut(.defaultAction)
            }
            .disabled(saving)
        }
        .padding(24)
        .frame(width: 550)
        .interactiveDismissDisabled(saving)
        .fileImporter(isPresented: $choosingFile, allowedContentTypes: [.json]) { result in
            Task {
                saving = true
                errorText = nil
                defer { saving = false }
                do {
                    let url = try result.get()
                    let scoped = url.startAccessingSecurityScopedResource()
                    defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                    let json = try Data(contentsOf: url)
                    try await model.api.setupComposioGmail(json: json)
                    model.flash("Read-only Gmail is ready. Choose the account to connect.")
                    dismiss()
                } catch { errorText = error.localizedDescription }
            }
        }
    }
}

@MainActor
private struct AccountEditor: View {
    @Environment(AppModel.self) private var model
    let account: Account
    let managedAvailable: Bool
    let connecting: Bool
    var onManaged: (GoogleService) -> Void
    var onDirect: () -> Void
    var onChange: () -> Void
    var onReconnect: () -> Void
    var onDelete: () -> Void

    @State private var label = ""
    @State private var query = ""
    @State private var lookback = 14
    @State private var scanEnabled = true

    func hasEdits(comparedTo account: Account) -> Bool {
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
            if let lastScan = account.lastScanAt {
                Text("Last successful mail scan \(Fmt.relative(lastScan))").font(.caption).foregroundStyle(.secondary)
            } else if account.lastError == nil && account.scanEnabled && !model.isScanning {
                Text("No completed scan yet. Choose Scan Mail to start now.").font(.caption).foregroundStyle(.secondary)
            }
            if let err = account.lastError {
                Label(err, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.red).textSelection(.enabled)
            }
            if managedAvailable || account.usesComposio {
                HStack {
                    Label(account.composioGmail == true ? "Gmail via Composio" : "Gmail via Google", systemImage: "envelope")
                    if account.composioCalendar == true {
                        Label("Calendar via Composio", systemImage: "calendar")
                    }
                    Spacer()
                    if managedAvailable {
                        if account.composioGmail != true {
                            Button("Use Composio for Gmail…") { onManaged(.gmail) }
                        }
                        Button(account.composioCalendar == true ? "Reconnect Calendar…" : "Connect Calendar…") {
                            onManaged(.calendar)
                        }
                    }
                    if account.usesComposio {
                        Button("Use Direct Google", action: onDirect)
                    }
                }
                .font(.caption).controlSize(.small).disabled(connecting)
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
                .disabled(!hasEdits(comparedTo: account))
                Button("Reconnect", action: onReconnect).disabled(connecting)
                Button("Re-scan Lookback Window") {
                    Task {
                        await model.perform("History cleared – the next scan re-reads the last \(lookback) days.") {
                            try await model.api.rescanAccount(id: account.id)
                        }
                        onChange()
                    }
                }
                .help("Clears past scan results. Choose Scan Mail to start the scan.")
                Spacer()
                Button("Disconnect", role: .destructive, action: onDelete)
            }
            .controlSize(.small)
        }
        .padding(.vertical, 6)
        .onAppear(perform: load)
        .onChange(of: account) { previous, _ in
            if !hasEdits(comparedTo: previous) { load() }
        }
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
                        Text("Automatic at or above confidence threshold").tag(CalendarMode.auto)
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
                    Toggle("Start event titles with the children's names", isOn: binding.prefixChildName)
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
