import AppKit
import FamilyAgentKit
import SwiftUI

@MainActor
struct WhatsAppView: View {
    @Environment(AppModel.self) private var model
    @State private var draft: WhatsAppSettings?
    @State private var cadence = Cadence()
    @State private var cronPreview: CronPreview?
    @State private var status: WhatsAppStatus?
    @State private var chats: [WhatsAppChat] = []
    @State private var secrets: SecretsPresent?
    @State private var bridgeToken = ""
    @State private var cloudToken = ""
    @State private var pushToken = ""
    @State private var pushKey = ""
    @State private var testingPush = false
    @State private var pushTest: Banner?
    @State private var saving = false
    @State private var preview = ""
    @State private var history: [Digest] = []

    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            settingsForm
            Divider()
            sidePanel.frame(width: 360)
        }
        .navigationTitle("WhatsApp")
        .task { await load() }
        .task(id: draft?.provider) { await pollStatus() }
        .task(id: cadence.cron) {
            try? await Task.sleep(for: .milliseconds(300))
            cronPreview = try? await model.api.cronPreview(cadence.cron)
        }
    }

    // MARK: form

    @ViewBuilder private var settingsForm: some View {
        Form {
            if let w = Binding($draft) {
                Section {
                    Toggle("Send scheduled digests", isOn: w.enabled)
                    Picker("Delivery", selection: w.provider) {
                        Text("Linked device (posts into any chat or group)").tag(WhatsAppProvider.bridge)
                        Text("WhatsApp Business Cloud API (official, 1:1 only)").tag(WhatsAppProvider.cloudApi)
                    }
                }
                if w.wrappedValue.provider == .bridge {
                    Section("Linked device bridge") {
                        TextField("Bridge URL", text: w.bridgeUrl)
                        SecureField("Bridge token", text: $bridgeToken, prompt: Text(secrets?.whatsappBridgeToken == true ? "Saved – leave blank to keep" : "Same value as WA_BRIDGE_TOKEN"))
                        Picker("Chat", selection: w.target) {
                            Text("Choose…").tag("")
                            ForEach(chats) { chat in
                                Label(chat.name, systemImage: chat.group ? "person.3" : "person").tag(chat.id)
                            }
                            if !w.wrappedValue.target.isEmpty && !chats.contains(where: { $0.id == w.wrappedValue.target }) {
                                Text(w.wrappedValue.targetName.isEmpty ? w.wrappedValue.target : w.wrappedValue.targetName)
                                    .tag(w.wrappedValue.target)
                            }
                        }
                        .disabled(chats.isEmpty && w.wrappedValue.target.isEmpty)
                        if chats.isEmpty {
                            Text("Link the bridge (QR code on the right) to choose from your chats.").font(.caption).foregroundStyle(.secondary)
                        }
                    }
                } else {
                    Section("Cloud API") {
                        TextField("Phone number ID", text: w.cloudPhoneNumberId)
                        SecureField("Access token", text: $cloudToken, prompt: Text(secrets?.whatsappCloudToken == true ? "Saved – leave blank to keep" : "Permanent system-user token"))
                        TextField("Recipient phone", text: w.target, prompt: Text("+15551234567"))
                        Text("Meta only delivers free-form messages within 24 hours of the recipient last messaging your business number. Groups aren't supported.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                Section("Cadence") {
                    Picker("How often", selection: $cadence.preset) {
                        ForEach(Cadence.Preset.allCases) { Text($0.label).tag($0) }
                    }
                    if cadence.preset == .custom {
                        TextField("Cron (minute hour day month weekday)", text: $cadence.custom)
                            .font(.system(.body, design: .monospaced))
                    } else {
                        DatePicker("Time", selection: timeBinding(hour: $cadence.hour), displayedComponents: .hourAndMinute)
                        if cadence.preset == .twiceDaily {
                            DatePicker("Second time", selection: timeBinding(hour: $cadence.secondHour), displayedComponents: .hourAndMinute)
                            Text("Both sends use the same minute past the hour.").font(.caption).foregroundStyle(.secondary)
                        }
                        if cadence.preset == .weekly {
                            Picker("Day", selection: $cadence.weekday) {
                                ForEach(Cadence.weekdays, id: \.self) { Text(dayName($0)).tag($0) }
                            }
                        }
                    }
                    if let p = cronPreview {
                        if p.valid {
                            LabeledContent("Next sends", value: p.next.map { Fmt.stamp($0) }.joined(separator: " · "))
                                .font(.caption)
                        } else {
                            Label(p.error ?? "Invalid schedule", systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.red)
                        }
                    }
                    Stepper("Look ahead \(w.wrappedValue.horizonDays) days", value: w.horizonDays, in: 1...60)
                    Toggle("Open with a short AI-written heads-up", isOn: w.useLlmSummary)
                    Toggle("Skip when nothing is coming up", isOn: w.skipIfEmpty)
                }
                phoneAlerts(w)
                Section {
                    HStack {
                        Button("Send Now") { Task { await model.sendDigest(); await loadHistory() } }
                        Spacer()
                        Button("Save") { Task { await save() } }
                            .keyboardShortcut("s")
                            .buttonStyle(.borderedProminent)
                            .disabled(cronPreview?.valid == false || testingPush || pushSetupIssue != nil)
                    }
                }
            } else {
                ProgressView()
            }
        }
        .formStyle(.grouped)
        .disabled(saving)
    }

    // MARK: phone alerts

    private var appToken: String { pushToken.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var userKey: String { pushKey.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var pushSetupIssue: String? {
        guard draft?.activePushProvider == .pushover else { return nil }
        if (appToken.isEmpty && secrets?.pushoverAppToken != true) ||
           (userKey.isEmpty && secrets?.pushoverUserKey != true) {
            return "Enter both Pushover keys to enable alerts."
        }
        for value in [appToken, userKey] where !value.isEmpty {
            if value.count != 30 || !value.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber) }) {
                return "Each key must contain 30 letters or numbers."
            }
        }
        return nil
    }

    @ViewBuilder private func phoneAlerts(_ w: Binding<WhatsAppSettings>) -> some View {
        Section("Phone alerts") {
            if let enabled = Binding(w.pushEnabled), let provider = Binding(w.pushProvider) {
                Toggle("Notify me after each digest", isOn: enabled)
                if enabled.wrappedValue {
                    Picker("Service", selection: provider) {
                        Text("ntfy (free)").tag(PushProvider.ntfy)
                        Text("Pushover").tag(PushProvider.pushover)
                    }
                    switch provider.wrappedValue {
                    case .ntfy:
                        NtfySetup()
                    case .pushover:
                        Text("Install [Pushover](https://pushover.net/clients) on your phone and allow sounds. [Register Family Agent](https://pushover.net/apps/build) for an app token and copy your [user key](https://pushover.net/).")
                            .font(.callout).fixedSize(horizontal: false, vertical: true)
                        SecureField("App token", text: $pushToken, prompt: Text(secrets?.pushoverAppToken == true ? "Saved – leave blank to keep" : "30 characters"))
                        SecureField("User key", text: $pushKey, prompt: Text(secrets?.pushoverUserKey == true ? "Saved – leave blank to keep" : "30 characters"))
                    }
                    HStack {
                        Button("Test Push") { Task { await testPush() } }
                            .disabled(pushSetupIssue != nil)
                            .help("Send a test to the selected service without sending a WhatsApp message")
                        if testingPush {
                            ProgressView().controlSize(.small)
                        } else if let issue = pushSetupIssue {
                            Text(issue).font(.caption).foregroundStyle(.secondary)
                        } else if let result = pushTest {
                            Label(result.text, systemImage: result.isError ? "exclamationmark.triangle" : "checkmark.circle")
                                .font(.caption).foregroundStyle(result.isError ? Color.red : Color.green)
                        }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                }
                Text("Get a phone alert even when you’re the sender. The alert includes no agenda or chat details.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else {
                Text("Restart the background engine to choose a phone alert service.").font(.callout)
                Button("Restart Engine") {
                    Task {
                        await model.restartEngine()
                        await model.reloadSettings()
                        draft?.pushEnabled = model.settings?.whatsapp.pushEnabled
                        draft?.pushProvider = model.settings?.whatsapp.pushProvider
                        draft?.pushoverEnabled = model.settings?.whatsapp.pushoverEnabled
                        secrets = try? await model.api.secretsPresent()
                    }
                }
                .disabled(model.isScanning)
            }
        }
        .disabled(testingPush)
        .onChange(of: pushToken) { _, _ in pushTest = nil }
        .onChange(of: pushKey) { _, _ in pushTest = nil }
        .onChange(of: w.wrappedValue.activePushProvider) { _, _ in pushTest = nil }
    }

    private func testPush() async {
        guard !testingPush, pushSetupIssue == nil, let provider = draft?.activePushProvider else { return }
        testingPush = true
        pushTest = nil
        defer { testingPush = false }
        do {
            switch provider {
            case .ntfy:
                try await model.api.testNtfy()
            case .pushover:
                try await model.api.testPushover(appToken: appToken, userKey: userKey)
            }
            let needsSave = model.settings?.whatsapp.activePushProvider != provider ||
                (provider == .pushover && (!appToken.isEmpty || !userKey.isEmpty))
            pushTest = Banner(text: needsSave ? "Check your phone, then choose Save to use these alerts." : "Test sent. Check your phone.", isError: false)
        } catch {
            pushTest = Banner(text: error.localizedDescription, isError: true)
        }
    }

    // MARK: side panel

    private var sidePanel: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if draft?.provider == .bridge {
                    GroupBox("Bridge") { bridgeStatus.frame(maxWidth: .infinity, alignment: .leading) }
                }
                GroupBox {
                    Text(preview.isEmpty ? "…" : preview)
                        .font(.callout)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                } label: {
                    HStack {
                        Text("Preview")
                        Spacer()
                        Button { Task { await loadPreview() } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(.plain)
                    }
                }
                GroupBox("History") {
                    if history.isEmpty {
                        Text("Nothing sent yet.").foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
                    } else {
                        VStack(alignment: .leading, spacing: 6) {
                            ForEach(history) { d in
                                HStack(alignment: .top) {
                                    Image(systemName: d.status == "sent" ? "checkmark.circle.fill" : "xmark.octagon.fill")
                                        .foregroundStyle(d.status == "sent" ? Color.green : Color.red)
                                    VStack(alignment: .leading) {
                                        Text(Fmt.stamp(d.sentAt)).font(.caption)
                                        if let e = d.error { Text(e).font(.caption2).foregroundStyle(.red).lineLimit(3) }
                                    }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            .padding()
        }
    }

    @ViewBuilder private var bridgeStatus: some View {
        if let s = status {
            if !s.reachable {
                Label("Bridge not reachable", systemImage: "bolt.slash").foregroundStyle(.red)
                Text(s.error ?? "").font(.caption).foregroundStyle(.secondary)
                Text("It runs as the com.familyagent.whatsapp-bridge LaunchAgent (installed by macos/install.sh).")
                    .font(.caption).foregroundStyle(.secondary)
            } else if s.connected {
                let who = s.me.map { "Linked as \($0)" } ?? "Linked"
                Label(who, systemImage: "checkmark.circle.fill").foregroundStyle(.green)
            } else if let png = s.qrPNGData, let image = NSImage(data: png) {
                Text("On your phone: WhatsApp → Settings → Linked devices → Link a device, then scan:")
                    .font(.caption)
                Image(nsImage: image)
                    .interpolation(.none)
                    .resizable()
                    .frame(width: 240, height: 240)
                    .frame(maxWidth: .infinity)
            } else {
                HStack {
                    ProgressView().controlSize(.small)
                    Text(s.state ?? "Waiting for bridge…").foregroundStyle(.secondary)
                }
            }
        } else {
            ProgressView()
        }
    }

    // MARK: helpers

    private func timeBinding(hour: Binding<Int>) -> Binding<Date> {
        Binding {
            Calendar.current.date(bySettingHour: hour.wrappedValue, minute: cadence.minute, second: 0, of: .now) ?? .now
        } set: { date in
            let c = Calendar.current.dateComponents([.hour, .minute], from: date)
            hour.wrappedValue = c.hour ?? 0
            cadence.minute = c.minute ?? 0
        }
    }

    private func dayName(_ d: String) -> String {
        let names = ["mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday", "sat": "Saturday", "sun": "Sunday"]
        return names[d] ?? d
    }

    private func load() async {
        if model.settings?.whatsapp.pushProvider == nil { await model.reloadSettings() }
        draft = model.settings?.whatsapp
        cadence = Cadence(cron: draft?.cron ?? "0 7 * * *")
        secrets = try? await model.api.secretsPresent()
        await loadPreview()
        await loadHistory()
    }

    private func loadPreview() async {
        preview = (try? await model.api.digestPreview()) ?? ""
    }

    private func loadHistory() async {
        history = (try? await model.api.digests()) ?? []
    }

    /// Polls bridge status (QR refreshes every ~20s while unlinked); loads chats once linked.
    private func pollStatus() async {
        while !Task.isCancelled {
            if let s = try? await model.api.whatsAppStatus() {
                status = s
                if s.connected && chats.isEmpty && draft?.provider == .bridge {
                    chats = (try? await model.api.whatsAppChats()) ?? []
                }
            }
            try? await Task.sleep(for: .seconds(status?.connected == true ? 30 : 4))
        }
    }

    private func save() async {
        guard !saving, !testingPush, pushSetupIssue == nil, var s = model.settings, var w = draft else { return }
        saving = true
        defer { saving = false }
        w.cron = cadence.cron
        if let chat = chats.first(where: { $0.id == w.target }) { w.targetName = chat.name }
        do {
            if !bridgeToken.isEmpty { try await model.api.setSecret(SecretsPresent.whatsappBridgeTokenName, bridgeToken) }
            if !cloudToken.isEmpty { try await model.api.setSecret(SecretsPresent.whatsappCloudTokenName, cloudToken) }
            if w.activePushProvider == .pushover {
                if !appToken.isEmpty { try await model.api.setSecret(SecretsPresent.pushoverAppTokenName, appToken) }
                if !userKey.isEmpty { try await model.api.setSecret(SecretsPresent.pushoverUserKeyName, userKey) }
            }
        } catch {
            model.show(error)
            return
        }
        s.whatsapp = w
        if await model.saveSettings(s, message: "WhatsApp settings saved.") {
            draft = model.settings?.whatsapp
            bridgeToken = ""
            cloudToken = ""
            pushToken = ""
            pushKey = ""
            pushTest = nil
            secrets = try? await model.api.secretsPresent()
            chats = []
            await loadPreview()
        }
    }
}
