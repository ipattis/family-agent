import AppKit
import CoreImage.CIFilterBuiltins
import SwiftUI

/// Keep the topic out of the settings draft and fetch it only for pairing.
@MainActor
struct NtfySetup: View {
    @Environment(AppModel.self) private var model
    @State private var fetching = false
    @State private var visibleTopic: Topic?
    @State private var feedback: Banner?

    private struct Topic: Identifiable {
        let id = UUID()
        let name: String
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Install [ntfy](https://docs.ntfy.sh/subscribe/phone/) on your phone. Copy or scan the topic, subscribe on **ntfy.sh**, then choose **Test Push**.")
                .font(.callout)
            HStack {
                Button("Copy Topic", systemImage: "doc.on.doc") { Task { await fetchTopic(copy: true) } }
                Button("Show Topic", systemImage: "qrcode") { Task { await fetchTopic(copy: false) } }
                    .popover(item: $visibleTopic) { topic in
                        NtfyTopicView(name: topic.name)
                    }
                if fetching { ProgressView().controlSize(.small) }
            }
            .disabled(fetching)
            if let feedback {
                Text(feedback.text).font(.caption).foregroundStyle(feedback.isError ? Color.red : .secondary)
            }
            Text("Family Agent generates a random topic and saves it in Keychain. Keep it private. Anyone with its name can read or send alerts.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private func fetchTopic(copy: Bool) async {
        guard !fetching else { return }
        fetching = true
        feedback = nil
        defer { fetching = false }
        do {
            let name = try await model.api.ntfyTopic()
            if copy {
                let item = NSPasteboardItem()
                item.setString(name, forType: .string)
                item.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
                NSPasteboard.general.clearContents()
                let copied = NSPasteboard.general.writeObjects([item])
                feedback = Banner(text: copied ? "Topic copied." : "Couldn’t copy the topic. Choose Show Topic.", isError: !copied)
            } else {
                visibleTopic = Topic(name: name)
            }
        } catch {
            feedback = Banner(text: error.localizedDescription, isError: true)
        }
    }
}

struct NtfyTopicView: View {
    let name: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 12) {
            Text("ntfy topic").font(.headline)
            if let image = qrCode(name) {
                Image(nsImage: image).interpolation(.none)
                    .padding(24).background(.white)  // Keep a white border in dark mode.
                    .accessibilityHidden(true)
                Text("Scan to copy the name, then paste it into ntfy.").font(.callout)
            }
            Text(verbatim: name)
                .font(.system(.body, design: .monospaced))
                .textSelection(.enabled)
            Button("Done") { dismiss() }.keyboardShortcut(.defaultAction)
        }
        .privacySensitive()
        .padding(20)
    }

    /// Encode plain text locally. Neither a QR service nor a browser needs the topic.
    private func qrCode(_ name: String) -> NSImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(name.utf8)
        guard let code = filter.outputImage else { return nil }
        let scaled = code.transformed(by: CGAffineTransform(scaleX: 6, y: 6))
        guard let image = CIContext().createCGImage(scaled, from: scaled.extent) else { return nil }
        return NSImage(cgImage: image, size: scaled.extent.size)
    }
}
