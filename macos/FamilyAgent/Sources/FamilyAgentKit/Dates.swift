import Foundation

/// The engine stores obligation times as *local wall-clock* strings in the family's
/// timezone: "2026-12-10" (all day) or "2026-12-10T17:00". Run/scheduler timestamps are
/// full ISO-8601 with offsets. These helpers parse both.
public enum LocalDateTime {
    /// DateFormatter is expensive to create (~0.1 ms) but safe to share for parsing and
    /// formatting once configured, so keep one per (format, time zone).
    private final class Cache: @unchecked Sendable {
        private let lock = NSLock()
        private var store: [String: DateFormatter] = [:]

        func formatter(_ format: String, _ timeZone: TimeZone) -> DateFormatter {
            let key = format + "|" + timeZone.identifier
            lock.lock()
            defer { lock.unlock() }
            if let f = store[key] { return f }
            let f = DateFormatter()
            f.locale = Locale(identifier: "en_US_POSIX")
            f.calendar = Calendar(identifier: .gregorian)
            f.timeZone = timeZone
            f.dateFormat = format
            store[key] = f
            return f
        }
    }

    private static let cache = Cache()
    private static let formats = ["yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd'T'HH:mm", "yyyy-MM-dd"]

    private static func formatter(_ format: String, _ timeZone: TimeZone) -> DateFormatter {
        cache.formatter(format, timeZone)
    }

    /// Parses a local "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM[:SS]" string in `timeZone`.
    public static func parse(_ s: String, timeZone: TimeZone = .current) -> Date? {
        // Try the format matching the length first; the others only for odd input.
        let likely: String? = switch s.utf8.count {
        case 19: formats[0]
        case 16: formats[1]
        case 10: formats[2]
        default: nil
        }
        if let likely, let d = formatter(likely, timeZone).date(from: s) { return d }
        for fmt in formats where fmt != likely {
            if let d = formatter(fmt, timeZone).date(from: s) { return d }
        }
        return nil
    }

    /// "HH:MM" part of a local datetime string, if it has one.
    public static func timePart(_ s: String) -> String? {
        guard s.count >= 16, let t = s.firstIndex(of: "T") else { return nil }
        return String(s[s.index(after: t)...].prefix(5))
    }

    public static func dateString(_ d: Date, timeZone: TimeZone = .current) -> String {
        formatter("yyyy-MM-dd", timeZone).string(from: d)
    }

    public static func timeString(_ d: Date, timeZone: TimeZone = .current) -> String {
        formatter("HH:mm", timeZone).string(from: d)
    }
}

public enum Timestamp {
    // ISO8601DateFormatter is thread-safe once configured.
    nonisolated(unsafe) private static let plain: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    nonisolated(unsafe) private static let frac: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    /// Parses ISO-8601 timestamps with or without fractional seconds / offset.
    public static func parse(_ s: String?) -> Date? {
        guard let s, !s.isEmpty else { return nil }
        if let d = plain.date(from: s) { return d }
        if let d = frac.date(from: s) { return d }
        // Python's isoformat() may emit microseconds (6 digits); trim to milliseconds.
        if let dot = s.firstIndex(of: "."), let end = s[dot...].firstIndex(where: { $0 == "+" || $0 == "-" || $0 == "Z" }) {
            let digits = s[s.index(after: dot)..<end]
            let trimmed: String = String(s[..<dot]) + "." + String(digits.prefix(3)) + String(s[end...])
            if let d = frac.date(from: trimmed) { return d }
        }
        return nil
    }
}
