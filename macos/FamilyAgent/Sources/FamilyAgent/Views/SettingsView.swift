import FamilyAgentKit
import SwiftUI

@MainActor
struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @State private var draft: AgentSettings?
    @State private var childrenText = ""
    @State private var timezones: [String] = []
    @State private var secrets: SecretsPresent?
    @State private var llmKey = ""
    @State private var testResult: LLMTestResult?
    @State private var testing = false
    @State private var launchAtLogin = LoginItem.isEnabled

    var body: some View {
        Form {
            if let s = Binding($draft) {
                Section("Family") {
                    Picker("Time zone", selection: s.timezone) {
                        ForEach(timezones.isEmpty ? [s.wrappedValue.timezone] : timezones, id: \.self) { Text($0).tag($0) }
                    }
                    TextField("Children", text: $childrenText, prompt: Text("Ava, Leo"))
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Family context for the model")
                        TextEditor(text: s.familyContext)
                            .font(.body)
                            .frame(minHeight: 140)
                            .scrollContentBackground(.hidden)
                            .padding(6)
                            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 6))
                        Text("Schools, grades, teams, teachers, coaches, lesson days. The more specific, the better it separates your obligations from noise.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                Section("Scanning") {
                    Stepper("Scan every \(s.wrappedValue.scanIntervalMinutes) minutes", value: s.scanIntervalMinutes, in: 1...1440, step: 5)
                    Stepper("At most \(s.wrappedValue.maxMessagesPerScan) emails per scan", value: s.maxMessagesPerScan, in: 5...500, step: 5)
                }
                Section {
                    TextField("Server URL", text: s.llm.baseUrl)
                    TextField("Model", text: s.llm.model)
                    Picker("Reasoning effort", selection: s.llm.reasoningEffort) {
                        ForEach(ReasoningEffort.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                    }
                    LabeledContent("Temperature") {
                        HStack {
                            Slider(value: s.llm.temperature, in: 0...1, step: 0.05)
                            Text(s.wrappedValue.llm.temperature, format: .number.precision(.fractionLength(2))).monospacedDigit().frame(width: 40)
                        }
                    }
                    Stepper("Max email length \(s.wrappedValue.llm.maxEmailChars) chars", value: s.llm.maxEmailChars, in: 2000...200_000, step: 2000)
                    Toggle("Constrain output with JSON schema", isOn: s.llm.useJsonSchema)
                    SecureField("API key", text: $llmKey, prompt: Text(secrets?.llmApiKey == true ? "Saved – leave blank to keep" : "Only if your server needs one"))
                    HStack {
                        Button("Test Connection") { Task { await test() } }.disabled(testing)
                        if testing { ProgressView().controlSize(.small) }
                        if let r = testResult {
                            if r.ok {
                                Label("Answered in \(r.seconds, specifier: "%.1f")s", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                                if s.wrappedValue.llm != model.settings?.llm || !llmKey.isEmpty {
                                    Text("Choose Save to use this connection.").font(.caption)
                                }
                            } else {
                                Label(r.error ?? "Failed", systemImage: "xmark.octagon.fill").foregroundStyle(.red).lineLimit(3)
                            }
                        }
                    }
                } header: {
                    Text("Local model (Qwen4)")
                } footer: {
                    Text("oMLX: http://127.0.0.1:8000/v1 · llama-server: http://127.0.0.1:8080/v1. \"low\" reasoning is plenty for extraction and much faster.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Section("App") {
                    Toggle("Open Family Agent at login", isOn: $launchAtLogin)
                        .onChange(of: launchAtLogin) { _, on in
                            do { try LoginItem.set(on) } catch {
                                model.show(error)
                                launchAtLogin = LoginItem.isEnabled
                            }
                        }
                    HStack {
                        Text("Background engine")
                        Spacer()
                        Button("Restart Engine") { Task { await model.restartEngine() } }
                        Button("Open Logs") { model.engine.openLogs() }
                    }
                }
                Section {
                    HStack {
                        Button("Revert") { load() }.disabled(!dirty && llmKey.isEmpty)
                        Spacer()
                        Button("Save") { Task { await save() } }
                            .keyboardShortcut("s")
                            .buttonStyle(.borderedProminent)
                            .disabled(!dirty && llmKey.isEmpty)
                    }
                }
            } else {
                ProgressView()
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Settings")
        .onChange(of: draft?.llm) { _, _ in testResult = nil }
        .onChange(of: llmKey) { _, _ in testResult = nil }
        .task {
            if model.settings == nil { await model.reloadSettings() }
            load()
            timezones = (try? await model.api.timezones()) ?? []
            secrets = try? await model.api.secretsPresent()
        }
    }

    private var parsedChildren: [String] {
        childrenText.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    private var dirty: Bool {
        guard var d = draft else { return false }
        d.children = parsedChildren
        return d != model.settings
    }

    private func load() {
        llmKey = ""
        draft = model.settings
        childrenText = model.settings?.children.joined(separator: ", ") ?? ""
    }

    private func save() async {
        guard var d = draft else { return }
        d.children = parsedChildren
        let key = llmKey.trimmingCharacters(in: .whitespacesAndNewlines)
        if !key.isEmpty {
            do {
                try await model.api.setSecret(SecretsPresent.llmApiKeyName, key)
            } catch {
                model.show(error)
                return
            }
            llmKey = ""
            secrets = try? await model.api.secretsPresent()
            if !dirty {
                model.flash("Model API key saved.")
                return
            }
        }
        if await model.saveSettings(d) { load() }
    }

    private func test() async {
        guard let settings = draft?.llm else { return }
        let key = llmKey
        testResult = nil
        testing = true
        defer { testing = false }
        do {
            let result = try await model.api.testLLM(settings: settings, apiKey: key)
            guard settings == draft?.llm, key == llmKey else { return }
            testResult = result
        } catch { model.show(error) }
    }
}

// MARK: - Activity

@MainActor
struct ActivityView: View {
    @Environment(AppModel.self) private var model
    @State private var messages: [ProcessedMessage] = []
    @State private var runs: [Run] = []
    @State private var tab = 0

    var body: some View {
        VStack(spacing: 0) {
            if let p = model.progress {
                ScanProgressCard(progress: p, recentLimit: 0)
                    .padding([.horizontal, .top], 12)
            }
            Picker("", selection: $tab) {
                Text("Emails").tag(0)
                Text("Runs").tag(1)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .frame(width: 220)
            .padding(10)
            if tab == 0 {
                Table(messages) {
                    TableColumn("Processed") { m in Text(Fmt.stamp(m.processedAt)) }.width(min: 120, ideal: 140)
                    TableColumn("Account") { m in Text(m.email).foregroundStyle(.secondary) }.width(min: 120, ideal: 170)
                    TableColumn("Subject") { m in Text(m.subject ?? m.messageId) }
                    TableColumn("Relevant") { m in
                        if m.relevant { Image(systemName: "checkmark") }
                    }
                    .width(60)
                    TableColumn("Summary / error") { m in
                        Text(m.error ?? m.summary ?? "").foregroundStyle(m.error == nil ? Color.secondary : Color.red)
                            .lineLimit(3).help(m.error ?? m.summary ?? "")
                    }
                    .width(min: 220, ideal: 360)
                }
            } else {
                Table(runs) {
                    TableColumn("Job") { r in Text(r.kind) }.width(60)
                    TableColumn("Started") { r in Text(Fmt.stamp(r.startedAt)) }.width(min: 120, ideal: 140)
                    TableColumn("Finished") { r in Text(Fmt.stamp(r.finishedAt)) }.width(min: 120, ideal: 140)
                    TableColumn("Status") { r in Text(r.status) }.width(70)
                    TableColumn("Detail") { r in Text(r.detail ?? "").font(.caption).foregroundStyle(.secondary).lineLimit(3).textSelection(.enabled) }
                }
            }
        }
        .navigationTitle("Activity")
        .toolbar {
            Button { Task { await load() } } label: { Label("Refresh", systemImage: "arrow.clockwise") }
        }
        .task { await load() }
        // Keep the tables live while a scan runs: reload after each email and when it ends.
        .onChange(of: model.progress?.counts.messages) { Task { await load() } }
        .onChange(of: model.progress?.running) { Task { await load() } }
    }

    private func load() async {
        do {
            async let m = model.api.messages()
            async let r = model.api.runs()
            (messages, runs) = try await (m, r)
        } catch {
            model.show(error)
        }
    }
}
