import Foundation

/// The engine stores obligation times as *local wall-clock* strings in the family's
/// timezone: "2026-12-10" (all day) or "2026-12-10T17:00". Run/scheduler timestamps are
/// full ISO-8601 with offsets. These helpers parse both.
public enum LocalDateTime {
    private static func formatter(_ format: String) -> DateFormatter {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.calendar = Calendar(identifier: .gregorian)
        f.timeZone = .current
        f.dateFormat = format
        return f
    }

    /// Parses a local "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM[:SS]" string in `timeZone`.
    public static func parse(_ s: String, timeZone: TimeZone = .current) -> Date? {
        let formats = ["yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd'T'HH:mm", "yyyy-MM-dd"]
        for fmt in formats {
            let f = formatter(fmt)
            f.timeZone = timeZone
            if let d = f.date(from: s) { return d }
        }
        return nil
    }

    /// "HH:MM" part of a local datetime string, if it has one.
    public static func timePart(_ s: String) -> String? {
        guard s.count >= 16, let t = s.firstIndex(of: "T") else { return nil }
        return String(s[s.index(after: t)...].prefix(5))
    }

    public static func dateString(_ d: Date, timeZone: TimeZone = .current) -> String {
        let f = formatter("yyyy-MM-dd")
        f.timeZone = timeZone
        return f.string(from: d)
    }

    public static func timeString(_ d: Date, timeZone: TimeZone = .current) -> String {
        let f = formatter("HH:mm")
        f.timeZone = timeZone
        return f.string(from: d)
    }
}

public enum Timestamp {
    /// Parses ISO-8601 timestamps with or without fractional seconds / offset.
    public static func parse(_ s: String?) -> Date? {
        guard let s, !s.isEmpty else { return nil }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        if let d = plain.date(from: s) { return d }
        let frac = ISO8601DateFormatter()
        frac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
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
